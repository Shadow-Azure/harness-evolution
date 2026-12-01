"""Production ``UpstreamPayloadStore`` reads: no payload column, refetch degrade.

Covers the PR #711 review findings D1 (explicit column projection — the SQL
issued by the production store must never select ``trajectory_payloads.payload``)
and D2 (a single agent whose refetch fails is skipped with a warning; only an
all-agent failure raises).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import SecretStr
from sqlalchemy import event

from app.config import DatabaseDialect, Settings
from app.db.base import Database
from app.db.crud.local_sessions import write_local_payloads
from app.db.factory import create_database
from app.db.migrate import upgrade_database
from app.errors import AppError, ErrorCode
from app.service.acquisition.local_sessions import LocalAgentPayload
from app.service.acquisition.payload_store import (
    PayloadIdentity,
    RootIdentity,
    SessionQueryLocator,
    UpstreamPayloadStore,
    backfill_source_locators,
)
from app.service.acquisition.replay import replay_pending_payloads
from app.service.evolution.attribution import AttributionInput
from app.service.evolution.local_attribution import LocalAttribution
from app.third_party_api.session_source import SessionInfo, SessionSourceSnapshot
from app.third_party_api.trajectory.models import FetchManyResult, TrajectoryPackage
from tests.support.fake_payload_store import FakeUpstreamPayloadStore

ORIGIN = "https://upstream.example.com"
ROOT = "34444444-4444-4444-8444-444444444401"
SUB = "d1111111111111111"


def settings_for(tmp_path: Path, name: str) -> Settings:
    """Return an isolated SQLite database for one production-store test."""
    return Settings(
        db_dialect=DatabaseDialect.SQLITE,
        db_url=f"sqlite+aiosqlite:///{tmp_path / name}",
        data_dir=tmp_path,
        jwt_secret=SecretStr("production-store-test-secret"),
    )


def jsonl(*records: object) -> str:
    """Encode deterministic JSONL content."""
    return "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n"


def main_content(session_id: str = ROOT) -> str:
    """Return one main transcript; replay only needs parseable lines."""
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
                "content": [{"type": "text", "text": "private assistant text"}],
                "usage": {"input_tokens": 10, "output_tokens": 5},
            },
        },
    )


def sub_content(session_id: str, agent_id: str) -> str:
    """Return one child transcript."""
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


async def write_with_locators(database: Database, *payloads: LocalAgentPayload) -> None:
    """Persist each payload with a session-query locator for its own agent."""
    for payload in payloads:
        await write_local_payloads(
            database,
            (payload,),
            source_type="http_api",
            locator=SessionQueryLocator(baseUrl=ORIGIN, sessionId=payload.agent_id),
        )


async def seed(database: Database) -> None:
    """Write one main and one subagent payload through the production path."""
    stamp = datetime(2026, 10, 20, 1, tzinfo=UTC)
    main = main_content()
    sub = sub_content(ROOT, SUB)

    def payload(agent_id: str, kind: str, content: str) -> LocalAgentPayload:
        return LocalAgentPayload(
            root_session_id=ROOT,
            agent_id=agent_id,
            agent_kind=kind,  # type: ignore[arg-type]
            content=content,
            content_hash=hashlib.sha256(content.encode("utf-8")).hexdigest(),
            line_count=content.count("\n"),
            agent_meta=None,
            source_updated_at=stamp,
            discovered_at=stamp,
        )

    await write_with_locators(
        database,
        payload(ROOT, "main", main),
        payload(SUB, "subagent", sub),
    )


@dataclass
class FailingSessionFetcher:
    """Serve preset transcripts; raise a 404 AppError for injected sessions."""

    ok: dict[str, str]
    failing: set[str]

    async def fetch(
        self,
        *,
        session_id: str,
        expected_parent_id: str | None,
        snapshot: SessionSourceSnapshot,
    ) -> SessionInfo:
        """Return one session envelope or fail with a stable 404."""
        from app.third_party_api.session_query.models import SessionTrajectory

        if session_id in self.failing:
            raise AppError(
                status_code=404,
                code=ErrorCode.SESSION_SOURCE_REQUEST_FAILED,
                message="session vanished upstream",
            )
        content = self.ok[session_id]
        return SessionInfo(
            runtime_key="claude-code",
            agent_kind="main" if expected_parent_id is None else "subagent",
            parent_agent_id=expected_parent_id,
            child_session_ids=(),
            agent_meta=None,
            trajectory=SessionTrajectory(content=content, line_count=content.count("\n")),
        )


async def started_database(tmp_path: Path, name: str) -> Database:
    """Return an upgraded isolated SQLite database."""
    database = create_database(settings_for(tmp_path, name))
    await database.start()
    await upgrade_database(database)
    return database


@pytest.mark.asyncio
async def test_production_store_sql_never_selects_the_payload_column(tmp_path: Path) -> None:
    """get_root / get(_index_row) / backfill issue SELECTs without the payload column."""
    database = await started_database(tmp_path, "production-store.db")
    try:
        await seed(database)
        store = UpstreamPayloadStore(
            database,
            session_fetcher=FailingSessionFetcher(
                ok={ROOT: main_content(), SUB: sub_content(ROOT, SUB)},
                failing=set(),
            ),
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
            payloads = await store.get_root(RootIdentity("claude-code", ROOT))
            content = await store.get(PayloadIdentity("claude-code", ROOT, ROOT))
            await backfill_source_locators(database, session_query_base_url=ORIGIN)
        finally:
            event.remove(database.engine.sync_engine, "before_cursor_execute", record_statement)

        assert [p.agent_id for p in payloads] == [ROOT, SUB]
        assert content == main_content()
        selects = [s for s in statements if s.lstrip().upper().startswith("SELECT")]
        assert selects, "the production store must issue SELECT statements"
        payload_reads = [s for s in selects if re.search(r"\bpayload\b", s)]
        assert payload_reads == []
    finally:
        await database.dispose()


@pytest.mark.asyncio
async def test_get_root_skips_one_failed_agent_and_warns(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """One vanished upstream session is skipped with payload.refetch_skip."""
    database = await started_database(tmp_path, "skip-one.db")
    try:
        await seed(database)
        store = UpstreamPayloadStore(
            database,
            session_fetcher=FailingSessionFetcher(ok={ROOT: main_content()}, failing={SUB}),
        )
        with caplog.at_level(logging.WARNING, logger="app.service.acquisition.payload_store"):
            payloads = await store.get_root(RootIdentity("claude-code", ROOT))

        assert [p.agent_id for p in payloads] == [ROOT]
        skips = [r for r in caplog.records if r.__dict__.get("event") == "payload.refetch_skip"]
        assert len(skips) == 1
        fields = skips[0].__dict__
        assert fields["runtime"] == "claude-code"
        assert fields["agent"] == SUB
        assert fields["reason"] == ErrorCode.SESSION_SOURCE_REQUEST_FAILED.value
    finally:
        await database.dispose()


@pytest.mark.asyncio
async def test_get_root_raises_only_when_every_agent_fails(tmp_path: Path) -> None:
    """A root whose every refetch fails keeps raising the last upstream error."""
    database = await started_database(tmp_path, "all-fail.db")
    try:
        await seed(database)
        store = UpstreamPayloadStore(
            database,
            session_fetcher=FailingSessionFetcher(ok={}, failing={ROOT, SUB}),
        )
        with pytest.raises(AppError) as exc_info:
            await store.get_root(RootIdentity("claude-code", ROOT))

        assert exc_info.value.code == ErrorCode.SESSION_SOURCE_REQUEST_FAILED
        assert exc_info.value.status_code == 404
    finally:
        await database.dispose()


@dataclass
class MainOnlySource:
    """One-package trajectory source double for the seeding replay."""

    async def fetch_many(self, session_ids: list[str]) -> FetchManyResult:
        """Return a single preset package."""
        package = TrajectoryPackage.model_validate(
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
                        "lines": main_content().splitlines(),
                    },
                ],
            },
        )
        return FetchManyResult(packages=(package,), issues=())

    async def close(self) -> None:
        """Match the production source shutdown contract."""


@pytest.mark.asyncio
async def test_attribution_upstream_404_yields_partial_coverage(tmp_path: Path) -> None:
    """A real 404 on one agent refetch keeps the attribution case partial."""
    database = await started_database(tmp_path, "attribution-404.db")
    try:
        await seed(database)
        fake = FakeUpstreamPayloadStore()
        fake.seed(PayloadIdentity("claude-code", ROOT, ROOT), main_content().encode())
        fake.seed(
            PayloadIdentity("claude-code", ROOT, SUB),
            sub_content(ROOT, SUB).encode(),
            agent_kind="subagent",
        )
        await replay_pending_payloads(database, store=fake, in_memory=None)

        store = UpstreamPayloadStore(
            database,
            session_fetcher=FailingSessionFetcher(ok={ROOT: main_content()}, failing={SUB}),
        )
        from types import SimpleNamespace
        from unittest.mock import AsyncMock, Mock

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
            bad_case_id="case-404",
            run_id="batch-1",
            session_id=ROOT,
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

        @dataclass
        class Agent:
            id: str

        tree = SimpleNamespace(
            session=SimpleNamespace(runtime_key="claude-code"),
            agents=[Agent(ROOT), Agent(SUB)],
            events=[],
        )
        service.sessions.tree_snapshot = AsyncMock(return_value=tree)  # type: ignore[method-assign]
        _, status, data = await service._session_evidence(item)

        assert status == "partial"
        assert len(store.get_root_calls) == 1
        traces = json.loads(data["traces.json"])
        assert set(traces) == {ROOT}
        coverage = json.loads(data["trace_coverage.json"])
        assert coverage["missing_agent_ids"] == [SUB]
    finally:
        await database.dispose()
