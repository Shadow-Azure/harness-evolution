"""Root-streaming replay and same-job in-memory passthrough (issue #704)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
from pydantic import SecretStr
from sqlalchemy import event, select

from app.config import DatabaseDialect, Settings
from app.db.base import Database
from app.db.crud.bad_case_sync import BadCaseRootSyncRepository
from app.db.crud.local_sessions import write_local_payloads
from app.db.factory import create_database
from app.db.migrate import upgrade_database
from app.db.models.domain import agents, bad_cases, session_families, source_records
from app.db.models.jobs import JobRunRecord
from app.service.acquisition.bad_case_sync import BadCaseRootSyncService
from app.service.acquisition.local_sessions import LocalAgentPayload
from app.service.acquisition.normalize import CURRENT_PARSER_VERSION
from app.service.acquisition.payload_store import PayloadIdentity, RootIdentity
from app.service.acquisition.replay import replay_pending_payloads
from app.service.acquisition.upstream_pull import UpstreamPullService
from app.service.evolution.attribution import AttributionInput
from app.service.evolution.local_attribution import LocalAttribution
from app.third_party_api.session_source import SessionInfo, SessionSourceSnapshot
from app.third_party_api.trajectory.models import FetchManyResult, TrajectoryPackage
from app.utils.ids import new_id
from app.utils.time import now_shanghai
from tests.bad_case_sync_fakes import StubBadCaseSyncSource
from tests.support.fake_payload_store import FakeUpstreamPayloadStore

SUB_META: dict[str, object] = {
    "agentType": "Explore",
    "description": "private delegated task",
    "spawnDepth": 1,
    "toolUseId": "tool-agent-a",
}

ROOT = "33333333-3333-4333-8333-333333333301"
SUB = "c1111111111111111"
SIBLING = "c2222222222222222"
ATTR_ROOT = "33333333-3333-4333-8333-333333333302"
ATTR_SUB = "c3333333333333331"


def settings_for(tmp_path: Path, name: str) -> Settings:
    """Return an isolated SQLite database for one streaming-replay test."""
    return Settings(
        db_dialect=DatabaseDialect.SQLITE,
        db_url=f"sqlite+aiosqlite:///{tmp_path / name}",
        data_dir=tmp_path,
        jwt_secret=SecretStr("root-streaming-replay-test-secret"),
    )


def jsonl(*records: object) -> str:
    """Encode deterministic JSONL content."""
    return "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n"


def main_content(session_id: str = ROOT, extra: str = "private assistant text") -> str:
    """Return a complete main transcript with one user turn and Agent trigger."""
    return jsonl(
        {
            "type": "user",
            "sessionId": session_id,
            "timestamp": "2026-10-20T01:00:00Z",
            "cwd": "/workspace/repository",
            "gitBranch": "main",
            "message": {"content": "private user prompt"},
        },
        {
            "type": "assistant",
            "sessionId": session_id,
            "timestamp": "2026-10-20T01:01:00Z",
            "message": {
                "id": "main-message",
                "model": "main-model",
                "content": [
                    {"type": "text", "text": extra},
                    {
                        "type": "tool_use",
                        "id": "tool-agent-a",
                        "name": "Agent",
                        "input": {
                            "description": "private delegated task",
                            "subagent_type": "Explore",
                        },
                    },
                ],
                "usage": {"input_tokens": 10, "output_tokens": 5},
            },
        },
    )


def sub_content(session_id: str, agent_id: str) -> str:
    """Return one child transcript with a stable parent call."""
    return jsonl(
        {
            "type": "assistant",
            "sessionId": session_id,
            "timestamp": "2026-10-20T01:02:00Z",
            "message": {
                "id": f"child-{agent_id}",
                "model": "child-model",
                "content": [{"type": "text", "text": "private child text"}],
                "usage": {"input_tokens": 7, "output_tokens": 0},
            },
        },
    )


def local_payload(
    root_id: str,
    agent_id: str,
    agent_kind: str,
    content: str,
    *,
    meta: dict[str, object] | None = None,
) -> LocalAgentPayload:
    """Build one raw payload with a stable digest and timestamp."""
    stamp = datetime(2026, 10, 20, 1, tzinfo=UTC)
    return LocalAgentPayload(
        root_session_id=root_id,
        agent_id=agent_id,
        agent_kind=agent_kind,  # type: ignore[arg-type]
        content=content,
        content_hash=hashlib.sha256(content.encode("utf-8")).hexdigest(),
        line_count=content.count("\n"),
        agent_meta=meta,
        source_updated_at=stamp,
        discovered_at=stamp,
    )


async def write(database: Database, *payloads: LocalAgentPayload) -> None:
    """Persist payloads through the production write path."""
    await write_local_payloads(database, tuple(payloads), source_type="http_api")


async def mark_processed(
    database: Database,
    root_id: str,
    agent_id: str,
    content_hash: str,
) -> None:
    """Pretend one payload row was already replayed by an earlier batch."""
    async with database.transaction() as session:
        await session.execute(
            source_records.update()
            .where(
                source_records.c.root_session_id == root_id,
                source_records.c.agent_id == agent_id,
            )
            .values(
                processed_at=datetime(2026, 10, 20, 2, tzinfo=UTC),
                processed_hash=content_hash,
                parser_version=CURRENT_PARSER_VERSION,
            ),
        )


async def canonical_ids(database: Database) -> tuple[set[str], set[str]]:
    """Return canonical family and agent identities."""
    async with database.session() as session:
        families = (await session.execute(select(session_families.c.id))).all()
        agent_rows = (await session.execute(select(agents.c.id))).all()
    return {row[0] for row in families}, {row[0] for row in agent_rows}


async def test_replay_sql_never_reads_the_payload_column(tmp_path: Path) -> None:
    """Pending replay selects index rows only; raw bytes come from the store."""
    database = create_database(settings_for(tmp_path, "streaming.db"))
    await database.start()
    try:
        await upgrade_database(database)
        await write(
            database,
            local_payload(ROOT, ROOT, "main", main_content()),
            local_payload(ROOT, SUB, "subagent", sub_content(ROOT, SUB), meta=dict(SUB_META)),
        )
        store = FakeUpstreamPayloadStore()
        store.seed(PayloadIdentity("claude-code", ROOT, ROOT), main_content().encode())
        store.seed(
            PayloadIdentity("claude-code", ROOT, SUB),
            sub_content(ROOT, SUB).encode(),
            agent_kind="subagent",
            agent_meta=dict(SUB_META),
        )

        statements: list[str] = []

        def record_statement(
            conn: object,
            cursor: object,
            statement: str,
            parameters: object,
            context: object,
            executemany: object,
        ) -> None:
            statements.append(statement)

        event.listen(database.engine.sync_engine, "before_cursor_execute", record_statement)
        try:
            result = await replay_pending_payloads(database, store=store)
        finally:
            event.remove(database.engine.sync_engine, "before_cursor_execute", record_statement)

        assert result.imported == 2
        assert result.errors == 0
        selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
        assert selects, "replay must issue SELECT statements"
        payload_reads = [
            s for s in selects if " payload" in s.lower() and "trajectory_payloads" in s.lower()
        ]
        assert payload_reads == []
        assert len(store.get_root_calls) == 1
        families, agent_ids = await canonical_ids(database)
        assert families == {ROOT}
        assert agent_ids == {ROOT, SUB}
    finally:
        await database.dispose()


@dataclass
class StubJobs:
    """Progress-only job runner double for direct pull handling."""

    updates: list[tuple[str, float]] = field(default_factory=list)

    async def update_progress(self, job_id: str, progress: float, **_: Any) -> None:
        """Record progress updates without durable storage."""
        self.updates.append((job_id, progress))


@dataclass
class StubSource:
    """One-package trajectory source double."""

    package: TrajectoryPackage

    async def fetch_many(self, session_ids: list[str]) -> FetchManyResult:
        """Return the single preset package."""
        return FetchManyResult(packages=(self.package,), issues=())

    async def close(self) -> None:
        """Match the production source shutdown contract."""


def pull_package() -> TrajectoryPackage:
    """Return one upstream package with a main transcript."""
    return TrajectoryPackage.model_validate(
        {
            "sessionId": ROOT,
            "metadata": {
                "project": "fixture-project",
                "model": "fixture-model",
                "startedAt": "2026-10-20T01:00:00+08:00",
                "endedAt": "2026-10-20T01:01:00+08:00",
                "problemFlag": True,
                "problemTags": [],
            },
            "transcripts": [
                {
                    "kind": "main",
                    "agentId": None,
                    "lines": main_content(extra="upstream reply").splitlines(),
                },
            ],
        },
    )


def job_record() -> JobRunRecord:
    """Build a pull job record selecting the preset root."""
    return JobRunRecord(
        id=new_id(),
        kind="pull",
        ref_id=None,
        status="running",
        progress=0.0,
        executor="test",
        external_job_id=None,
        attempt=1,
        payload={"sessionIds": [ROOT]},
        result=None,
        error=None,
        created_by=None,
        created_at=now_shanghai(),
        started_at=now_shanghai(),
        finished_at=None,
        updated_at=now_shanghai(),
    )


@pytest.mark.asyncio
async def test_pull_of_a_new_root_never_reads_bytes_back(tmp_path: Path) -> None:
    """A freshly pulled root replays entirely from the in-memory batch."""
    database = create_database(settings_for(tmp_path, "pull.db"))
    await database.start()
    try:
        await upgrade_database(database)
        store = FakeUpstreamPayloadStore()
        service = UpstreamPullService(
            database,
            StubJobs(),  # type: ignore[arg-type]
            StubSource(package=pull_package()),  # type: ignore[arg-type]
            settings=settings_for(tmp_path, "pull.db"),
            payload_store=store,
        )

        result = await service.handle(job_record())

        assert store.get_root_calls == []
        assert result["replayed"] == 1
        assert result["payloadsInserted"] == 1
        assert result["failed"] == 0
        families, _ = await canonical_ids(database)
        assert families == {ROOT}
    finally:
        await database.dispose()


@pytest.mark.asyncio
async def test_replay_supplements_only_agents_missing_from_memory(tmp_path: Path) -> None:
    """A root with in-memory pending agents fetches only the missing sibling."""
    database = create_database(settings_for(tmp_path, "sibling.db"))
    await database.start()
    try:
        await upgrade_database(database)
        sub_payload = local_payload(
            ROOT, SUB, "subagent", sub_content(ROOT, SUB), meta=dict(SUB_META)
        )
        sibling_content = sub_content(ROOT, SIBLING)
        sibling_payload = local_payload(
            ROOT,
            SIBLING,
            "subagent",
            sibling_content,
            meta=dict(SUB_META),
        )
        await write(
            database,
            local_payload(ROOT, ROOT, "main", main_content()),
            sub_payload,
            sibling_payload,
        )
        await mark_processed(database, ROOT, SIBLING, sibling_payload.content_hash)
        store = FakeUpstreamPayloadStore()
        store.seed(PayloadIdentity("claude-code", ROOT, ROOT), main_content().encode())
        store.seed(
            PayloadIdentity("claude-code", ROOT, SUB),
            sub_content(ROOT, SUB).encode(),
            agent_kind="subagent",
            agent_meta=dict(SUB_META),
        )
        store.seed(
            PayloadIdentity("claude-code", ROOT, SIBLING),
            sibling_content.encode(),
            agent_kind="subagent",
        )

        result = await replay_pending_payloads(
            database,
            store=store,
            in_memory={
                ("claude-code", ROOT): (
                    local_payload(ROOT, ROOT, "main", main_content()),
                    sub_payload,
                ),
            },
        )

        assert result.imported == 2
        assert result.failed == 0
        assert store.get_root_calls == [RootIdentity("claude-code", ROOT)]
        _, agent_ids = await canonical_ids(database)
        assert agent_ids == {ROOT, SUB, SIBLING}
    finally:
        await database.dispose()


@dataclass
class MainOnlySyncSource(StubBadCaseSyncSource):
    """Serve one main-session trajectory for the bad-case sync."""

    async def fetch_session(
        self,
        *,
        session_id: str,
        expected_parent_id: str | None,
        snapshot: SessionSourceSnapshot,
    ) -> SessionInfo:
        """Return one main session envelope."""
        from app.third_party_api.session_query.models import SessionTrajectory

        content = main_content(ROOT, extra="synced reply")
        return SessionInfo(
            runtime_key="claude-code",
            agent_kind="main" if expected_parent_id is None else "subagent",
            parent_agent_id=expected_parent_id,
            child_session_ids=(),
            agent_meta=None,
            trajectory=SessionTrajectory(content=content, line_count=content.count("\n")),
        )


@pytest.mark.asyncio
async def test_bad_case_sync_replays_from_the_same_job_memory(tmp_path: Path) -> None:
    """Bad-case root sync never refetches the payloads it just wrote."""
    database = create_database(settings_for(tmp_path, "badcase.db"))
    await database.start()
    try:
        await upgrade_database(database)
        now = now_shanghai()
        async with database.transaction() as session:
            await session.execute(
                bad_cases.insert().values(
                    bad_case_id="case-87",
                    bad_case_session_id=ROOT,
                    bad_case_type="error",
                    object_name="deep-research",
                    object_type="skill",
                    object_version="v1",
                    bad_case_agent_id=None,
                    title="case",
                    bad_case_description="description",
                    meta_data=None,
                    source="test",
                    created_at=now,
                    updated_at=now,
                ),
            )
        store = FakeUpstreamPayloadStore()
        service = BadCaseRootSyncService(
            database,
            BadCaseRootSyncRepository(database),
            MainOnlySyncSource(),
            payload_store=store,
            batch_size=5,
            time_budget_seconds=60,
        )

        result = await service.run(owner="job-87", now=now_shanghai())

        assert result.roots_synced == 1
        assert result.replayed == 1
        assert store.get_root_calls == []
        families, _ = await canonical_ids(database)
        assert families == {ROOT}
    finally:
        await database.dispose()


@pytest.mark.asyncio
async def test_attribution_reads_traces_through_the_store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Attribution evidence comes from the store; missing agents stay partial."""
    database = create_database(settings_for(tmp_path, "attribution.db"))
    await database.start()
    try:
        await upgrade_database(database)
        await write(
            database,
            local_payload(ATTR_ROOT, ATTR_ROOT, "main", main_content(ATTR_ROOT)),
            local_payload(ATTR_ROOT, ATTR_SUB, "subagent", sub_content(ATTR_ROOT, ATTR_SUB)),
        )
        replay_store = FakeUpstreamPayloadStore()
        replay_store.seed(
            PayloadIdentity("claude-code", ATTR_ROOT, ATTR_ROOT),
            main_content(ATTR_ROOT).encode(),
        )
        replay_store.seed(
            PayloadIdentity("claude-code", ATTR_ROOT, ATTR_SUB),
            sub_content(ATTR_ROOT, ATTR_SUB).encode(),
            agent_kind="subagent",
        )
        await replay_pending_payloads(database, store=replay_store)

        # The upstream now serves only the main transcript: the subagent
        # refetch would 404, so its trace is missing and coverage is partial.
        store = FakeUpstreamPayloadStore()
        store.seed(
            PayloadIdentity("claude-code", ATTR_ROOT, ATTR_ROOT),
            main_content(ATTR_ROOT).encode(),
        )
        service = LocalAttribution(
            Settings(
                db_dialect=DatabaseDialect.SQLITE,
                db_url="sqlite+aiosqlite://",
                data_dir=tmp_path,
            ),
            Mock(),
            Mock(),
            database,
            Mock(),
            Mock(),
            store,
        )
        item = AttributionInput(
            bad_case_id="case-87",
            run_id="batch-1",
            session_id=ATTR_ROOT,
            workspace_id="ws-default",
            probe_type="skill",
            probe_object="example",
            object_version="r1",
            policy_version="v1",
            attribution_engine="local-agent-skill-v1",
            bad_case_type="self",
            title="Case",
            description="",
            hit_reason="self_report",
            order_state="unknown",
            attribution_skill_content_hash="a" * 64,
            attribution_skill_key="example-skill",
        )

        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        @dataclass
        class Agent:
            id: str

        @dataclass
        class Tree:
            session: Any
            agents: list[Agent]
            events: list[Any]

        tree = Tree(
            session=SimpleNamespace(runtime_key="claude-code"),
            agents=[Agent(ATTR_ROOT), Agent(ATTR_SUB)],
            events=[],
        )
        monkeypatch.setattr(service.sessions, "tree_snapshot", AsyncMock(return_value=tree))
        _, status, data = await service._session_evidence(item)

        assert status == "partial"
        assert len(store.get_root_calls) == 1
        traces = json.loads(data["traces.json"])
        assert set(traces) == {ATTR_ROOT}
        coverage = json.loads(data["trace_coverage.json"])
        assert coverage["missing_agent_ids"] == [ATTR_SUB]
        assert coverage["available_agent_ids"] == [ATTR_ROOT]
    finally:
        await database.dispose()
