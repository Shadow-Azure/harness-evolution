"""``UpstreamPayloadStore`` refetch semantics against hash-drifted rows."""

from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from app.third_party_api.bad_case_sync_source import BaseBadCaseSyncSource

import httpx
import pytest
import pytest_asyncio
from pydantic import SecretStr

from app.config import DatabaseDialect, Settings
from app.db.base import Database
from app.db.crud.local_sessions import write_local_payloads
from app.db.factory import create_database
from app.db.migrate import upgrade_database
from app.db.models.domain import trajectory_payloads
from app.errors import AppError, ErrorCode
from app.service.acquisition.bad_case_sync import SnapshotSessionFetcher
from app.service.acquisition.local_sessions import LocalAgentPayload
from app.service.acquisition.payload_store import (
    PayloadIdentity,
    ReportUrlLocator,
    SessionQueryLocator,
    UnresolvedLocator,
    UpstreamPayloadStore,
)
from app.service.acquisition.upstream import package_to_payloads
from app.third_party_api.session_query.models import SessionTrajectory
from app.third_party_api.session_source import SessionInfo, SessionSourceSnapshot
from app.third_party_api.trajectory.http import HttpTrajectorySource
from app.third_party_api.trajectory.models import TrajectoryPackage
from app.utils.time import now_shanghai

ROOT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
AGENT = "agent-1"


@pytest_asyncio.fixture
async def database(tmp_path: Path) -> AsyncIterator[Database]:
    settings = Settings(
        db_dialect=DatabaseDialect.SQLITE,
        data_dir=tmp_path,
        jwt_secret=SecretStr("payload-store-test-secret"),
    )
    database = create_database(settings)
    await database.start()
    await upgrade_database(database)
    try:
        yield database
    finally:
        await database.dispose()


def _trajectory_source(handler: object) -> HttpTrajectorySource:
    client = httpx.AsyncClient(
        base_url="https://up.test",
        transport=httpx.MockTransport(handler),  # type: ignore[arg-type]
    )
    return HttpTrajectorySource(client, max_retries=0)


def _package_payload(content: str) -> LocalAgentPayload:
    package = TrajectoryApiPackageBuilder(content).build()
    payloads = package_to_payloads(package, base_url="https://up.test")
    return payloads[0]


class TrajectoryApiPackageBuilder:
    """Build one minimal upstream package carrying the given content."""

    def __init__(self, content: str) -> None:
        self._content = content

    def build(self) -> TrajectoryPackage:
        from app.third_party_api.trajectory.models import (
            TrajectoryPackage,
        )

        ended = datetime.now(UTC)
        return TrajectoryPackage.model_validate(
            {
                "sessionId": ROOT,
                "metadata": {
                    "project": "demo",
                    "model": "claude",
                    "startedAt": ended.isoformat(),
                    "endedAt": ended.isoformat(),
                },
                "transcripts": [
                    {"kind": "main", "lines": self._content.splitlines()},
                ],
            },
        )


async def _seed(
    database: Database,
    payload: LocalAgentPayload,
    *,
    source_type: str = "http_api",
) -> None:
    await write_local_payloads(database, (payload,), source_type=source_type)


async def _row(database: Database, agent: str) -> dict[str, object]:
    async with database.session() as session:
        row = (
            (
                await session.execute(
                    trajectory_payloads.select().where(
                        trajectory_payloads.c.agent_id == agent,
                    ),
                )
            )
            .mappings()
            .one()
        )
    return dict(row)


@pytest.mark.asyncio
async def test_unresolved_locator_raises_stable_error(database: Database) -> None:
    content = json.dumps({"type": "user"}) + "\n"
    encoded = content.encode("utf-8")
    now = now_shanghai()
    await _seed(
        database,
        LocalAgentPayload(
            root_session_id=ROOT,
            agent_id=ROOT,
            agent_kind="main",
            content=content,
            content_hash=hashlib.sha256(encoded).hexdigest(),
            line_count=1,
            agent_meta=None,
            source_updated_at=now,
            discovered_at=now,
            locator=UnresolvedLocator(),
        ),
    )
    store = UpstreamPayloadStore(database)
    with pytest.raises(AppError) as error:
        await store.get(PayloadIdentity("claude-code", ROOT, ROOT))
    assert error.value.code is ErrorCode.PAYLOAD_LOCATOR_UNRESOLVED


@pytest.mark.asyncio
async def test_trajectory_api_refetch_returns_matching_hash(database: Database) -> None:
    content = json.dumps({"type": "user"})
    payload = _package_payload(content)
    await _seed(database, payload)
    store = UpstreamPayloadStore(
        database,
        trajectory_source=_trajectory_source(_package_handler(content)),
    )
    result = await store.get(PayloadIdentity("claude-code", ROOT, ROOT))
    assert result == content
    row = await _row(database, ROOT)
    assert row["content_hash"] == payload.content_hash


@pytest.mark.asyncio
async def test_drifted_content_updates_index_hash_and_lines(database: Database) -> None:
    original = json.dumps({"type": "user"})
    drifted = "\n".join([original, json.dumps({"type": "assistant", "text": "more"})])
    payload = _package_payload(original)
    await _seed(database, payload)
    store = UpstreamPayloadStore(
        database,
        trajectory_source=_trajectory_source(_package_handler(drifted)),
    )
    result = await store.get(PayloadIdentity("claude-code", ROOT, ROOT))
    assert result == drifted
    row = await _row(database, ROOT)
    assert row["content_hash"] == hashlib.sha256(drifted.encode("utf-8")).hexdigest()
    assert row["line_count"] == 2


@pytest.mark.asyncio
async def test_missing_upstream_session_reports_stable_error(database: Database) -> None:
    content = json.dumps({"type": "user"}) + "\n"
    payload = _package_payload(content)
    await _seed(database, payload)

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "not found"})

    store = UpstreamPayloadStore(
        database,
        trajectory_source=_trajectory_source(handler),
    )
    with pytest.raises(AppError) as error:
        await store.get(PayloadIdentity("claude-code", ROOT, ROOT))
    assert error.value.code is ErrorCode.UPSTREAM_REQUEST_FAILED


@pytest.mark.asyncio
async def test_report_url_failure_falls_back_to_session_query(
    database: Database,
    caplog: pytest.LogCaptureFixture,
) -> None:
    content = json.dumps({"type": "user"}) + "\n"
    encoded = content.encode("utf-8")
    now = now_shanghai()
    await _seed(
        database,
        LocalAgentPayload(
            root_session_id=ROOT,
            agent_id=ROOT,
            agent_kind="main",
            content=content,
            content_hash=hashlib.sha256(encoded).hexdigest(),
            line_count=1,
            agent_meta=None,
            source_updated_at=now,
            discovered_at=now,
            locator=ReportUrlLocator(
                template="https://report.test/s/{sessionId}",
                runtime="claude-code",
            ),
        ),
    )
    fetcher = FailingThenGlobalFetcher(content)
    store = UpstreamPayloadStore(
        database,
        session_fetcher=SnapshotSessionFetcher(
            report=fetcher,
            global_source=cast("BaseBadCaseSyncSource", fetcher),
        ),
    )
    result = await store.get(PayloadIdentity("claude-code", ROOT, ROOT))
    assert result == content
    assert fetcher.report_calls == 1
    assert fetcher.global_calls == 1
    assert any(
        "payload.refetch_fallback" in str(record.__dict__.get("event", ""))
        for record in caplog.records
    )


@dataclass
class RecordingReportFetcher:
    """Return one session projection and record the report client call."""

    content: str
    calls: list[dict[str, object]] = field(default_factory=list)

    async def fetch(
        self,
        *,
        session_url_template: str,
        session_id: str,
        expected_parent_id: str | None,
        declared_runtime: str | None = None,
    ) -> SessionInfo:
        """Return the captured content and keep the call coordinates."""
        self.calls.append(
            {
                "template": session_url_template,
                "session_id": session_id,
                "parent": expected_parent_id,
                "runtime": declared_runtime,
            },
        )
        return _session_info(self.content)


class FailingThenGlobalFetcher:
    """Fail the report-template fetch once, then serve the global source."""

    def __init__(self, content: str) -> None:
        self._content = content
        self.report_calls = 0
        self.global_calls = 0

    async def fetch(
        self,
        *,
        session_url_template: str,
        session_id: str,
        expected_parent_id: str | None,
        declared_runtime: str | None = None,
    ) -> SessionInfo:
        """Report-fetch entry point: always fails as a non-auth upstream error."""
        self.report_calls += 1
        raise AppError(
            status_code=502,
            code=ErrorCode.SESSION_SOURCE_REQUEST_FAILED,
            message="report url is gone",
        )

    async def fetch_session(
        self,
        *,
        session_id: str,
        expected_parent_id: str | None,
        snapshot: SessionSourceSnapshot,
    ) -> SessionInfo:
        """Global-source entry point used by the session-query fallback."""
        self.global_calls += 1
        return _session_info(self._content)


def _package_handler(content: str) -> object:
    ended = datetime.now(UTC)

    async def handler(request: httpx.Request) -> httpx.Response:
        package = TrajectoryPackage.model_validate(
            {
                "sessionId": ROOT,
                "metadata": {
                    "project": "demo",
                    "model": "claude",
                    "startedAt": ended.isoformat(),
                    "endedAt": ended.isoformat(),
                },
                "transcripts": [
                    {"kind": "main", "lines": [line for line in content.splitlines() if line]},
                ],
            },
        )
        return httpx.Response(
            200,
            json=package.model_dump(mode="json", by_alias=True),
            headers={"X-Trajectory-Api-Version": "1.0"},
        )

    return handler


def _session_info(content: str) -> SessionInfo:
    return SessionInfo(
        runtime_key="claude-code",
        agent_kind="main",
        parent_agent_id=None,
        child_session_ids=(),
        agent_meta=None,
        trajectory=SessionTrajectory(content=content, line_count=len(content.splitlines())),
    )


@pytest.mark.asyncio
async def test_report_url_refetches_without_global_source(database: Database) -> None:
    """A report locator must not depend on the global source being configured."""
    content = json.dumps({"type": "user"}) + "\n"
    encoded = content.encode("utf-8")
    now = now_shanghai()
    template = "https://report.test/s/{sessionId}?run=run-1&exp=1&sig=s"
    await _seed(
        database,
        LocalAgentPayload(
            root_session_id=ROOT,
            agent_id=ROOT,
            agent_kind="main",
            content=content,
            content_hash=hashlib.sha256(encoded).hexdigest(),
            line_count=1,
            agent_meta=None,
            source_updated_at=now,
            discovered_at=now,
            locator=ReportUrlLocator(template=template, runtime="claude-code"),
        ),
    )
    report = RecordingReportFetcher(content)
    store = UpstreamPayloadStore(
        database,
        session_fetcher=SnapshotSessionFetcher(report=report, global_source=None),
    )

    result = await store.get(PayloadIdentity("claude-code", ROOT, ROOT))

    assert result == content
    assert report.calls == [
        {
            "template": template,
            "session_id": ROOT,
            "parent": None,
            "runtime": "claude-code",
        },
    ]


@pytest.mark.asyncio
async def test_session_query_locator_without_global_source_stays_unavailable(
    database: Database,
) -> None:
    """A global locator keeps the established unavailable error."""
    content = json.dumps({"type": "user"}) + "\n"
    encoded = content.encode("utf-8")
    now = now_shanghai()
    await _seed(
        database,
        LocalAgentPayload(
            root_session_id=ROOT,
            agent_id=ROOT,
            agent_kind="main",
            content=content,
            content_hash=hashlib.sha256(encoded).hexdigest(),
            line_count=1,
            agent_meta=None,
            source_updated_at=now,
            discovered_at=now,
            locator=SessionQueryLocator(
                baseUrl="https://query.test",
                sessionId=ROOT,
            ),
        ),
    )
    store = UpstreamPayloadStore(
        database,
        session_fetcher=SnapshotSessionFetcher(report=None, global_source=None),
    )

    with pytest.raises(AppError) as error:
        await store.get(PayloadIdentity("claude-code", ROOT, ROOT))

    assert error.value.code is ErrorCode.SESSION_QUERY_UNAVAILABLE
    assert error.value.message == "bad-case sync source is not configured"
