"""Snapshot-kind routing shared by root sync and payload refetch."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from app.third_party_api.bad_case_sync_source import BaseBadCaseSyncSource

import pytest
from pydantic import SecretStr

from app.config import DatabaseDialect, Settings
from app.errors import AppError, ErrorCode
from app.main import create_app
from app.service.acquisition.bad_case_sync import (
    GlobalSessionFetcher,
    ReportSessionFetcher,
    SnapshotSessionFetcher,
)
from app.third_party_api.session_query.models import SessionTrajectory
from app.third_party_api.session_source import SessionInfo, SessionSourceSnapshot

ROOT = "root-session-1"
TEMPLATE = "https://report.test/s/{sessionId}?run=r&exp=e&sig=s"


@dataclass
class RecordingReportFetcher:
    """Record the report client call and return one projected session."""

    content: str = '{"type": "user"}\n'
    calls: list[dict[str, object]] = field(default_factory=list)

    async def fetch(
        self,
        *,
        session_url_template: str,
        session_id: str,
        expected_parent_id: str | None,
        declared_runtime: str | None = None,
    ) -> SessionInfo:
        """Return one runtime-agnostic session projection."""
        self.calls.append(
            {
                "template": session_url_template,
                "session_id": session_id,
                "parent": expected_parent_id,
                "runtime": declared_runtime,
            },
        )
        return SessionInfo(
            runtime_key="claude-code",
            agent_kind="main",
            parent_agent_id=expected_parent_id,
            child_session_ids=(),
            agent_meta=None,
            trajectory=SessionTrajectory(content=self.content, line_count=1),
        )


@dataclass
class RecordingGlobalSource:
    """Record the global source call and return one projected session."""

    content: str = '{"type": "user"}\n'
    calls: list[str] = field(default_factory=list)
    provider = "fake-provider"

    async def fetch_session(
        self,
        *,
        session_id: str,
        expected_parent_id: str | None,
        snapshot: SessionSourceSnapshot,
    ) -> SessionInfo:
        """Return one runtime-agnostic session projection."""
        self.calls.append(session_id)
        return SessionInfo(
            runtime_key="claude-code",
            agent_kind="main",
            parent_agent_id=expected_parent_id,
            child_session_ids=(),
            agent_meta=None,
            trajectory=SessionTrajectory(content=self.content, line_count=1),
        )


def report_snapshot() -> SessionSourceSnapshot:
    """Return one valid report snapshot."""
    return SessionSourceSnapshot(
        kind="report",
        runtime="claude-code",
        session_url_template=TEMPLATE,
    )


@pytest.mark.asyncio
async def test_report_snapshot_uses_report_client_without_global_source() -> None:
    """A report snapshot must not need the global source at all."""
    report = RecordingReportFetcher()
    fetcher = SnapshotSessionFetcher(report=report, global_source=None)

    info = await fetcher.fetch(
        session_id=ROOT,
        expected_parent_id=None,
        snapshot=report_snapshot(),
    )

    assert info.runtime_key == "claude-code"
    assert report.calls == [
        {
            "template": TEMPLATE,
            "session_id": ROOT,
            "parent": None,
            "runtime": "claude-code",
        },
    ]


@pytest.mark.asyncio
async def test_report_snapshot_without_report_client_keeps_unavailable_code() -> None:
    """A missing report client keeps the established unavailable error."""
    fetcher = SnapshotSessionFetcher(report=None, global_source=None)

    with pytest.raises(AppError) as error:
        await fetcher.fetch(
            session_id=ROOT,
            expected_parent_id=None,
            snapshot=report_snapshot(),
        )

    assert error.value.code is ErrorCode.SESSION_QUERY_UNAVAILABLE
    assert error.value.message == "session source client is not configured"


@pytest.mark.asyncio
async def test_report_snapshot_without_template_keeps_invalid_response_code() -> None:
    """A corrupt report snapshot keeps the established invalid-response error."""
    snapshot = SessionSourceSnapshot.model_construct(
        kind="report",
        runtime=None,
        session_url_template=None,
        provider=None,
    )
    fetcher = SnapshotSessionFetcher(
        report=RecordingReportFetcher(),
        global_source=None,
    )

    with pytest.raises(AppError) as error:
        await fetcher.fetch(
            session_id=ROOT,
            expected_parent_id=None,
            snapshot=snapshot,
        )

    assert error.value.code is ErrorCode.SESSION_SOURCE_INVALID_RESPONSE
    assert error.value.message == "root sync source snapshot has no session URL template"


@pytest.mark.asyncio
async def test_global_snapshot_without_global_source_keeps_unavailable_code() -> None:
    """A global snapshot still reports the unconfigured global line."""
    fetcher = SnapshotSessionFetcher(report=RecordingReportFetcher(), global_source=None)

    with pytest.raises(AppError) as error:
        await fetcher.fetch(
            session_id=ROOT,
            expected_parent_id=None,
            snapshot=SessionSourceSnapshot(kind="global"),
        )

    assert error.value.code is ErrorCode.SESSION_QUERY_UNAVAILABLE
    assert error.value.message == "bad-case sync source is not configured"


@pytest.mark.asyncio
async def test_global_snapshot_uses_global_source() -> None:
    """The global branch still delegates to the configured source."""
    global_source = RecordingGlobalSource()
    fetcher = SnapshotSessionFetcher(
        report=None,
        global_source=cast("BaseBadCaseSyncSource", global_source),
    )

    info = await fetcher.fetch(
        session_id=ROOT,
        expected_parent_id=None,
        snapshot=SessionSourceSnapshot(kind="global", provider="fake-provider"),
    )

    assert info.runtime_key == "claude-code"
    assert global_source.calls == [ROOT]


async def test_create_app_wires_snapshot_fetcher(tmp_path: Path) -> None:
    """Production composition routes payload refetch through the dispatcher."""
    settings = Settings(
        db_dialect=DatabaseDialect.SQLITE,
        data_dir=tmp_path,
        jwt_secret=SecretStr("snapshot-session-fetcher-test-secret"),
        sync_interval_seconds=0,
        bad_case_sync_interval_seconds=0,
        bad_case_catalog_sync_interval_seconds=0,
        external_contract_check_interval_seconds=30,
    )
    app = create_app(settings, bad_case_sync_source=None)

    async with app.router.lifespan_context(app):
        fetcher = app.state.payload_store._session_fetcher
        assert isinstance(fetcher, SnapshotSessionFetcher)
        assert fetcher.report is not None
        assert fetcher.global_source is None


@pytest.mark.asyncio
async def test_global_and_report_fetchers_remain_available_for_composition() -> None:
    """The two lower-level fetchers are still importable building blocks."""
    assert GlobalSessionFetcher(None).source is None
    assert ReportSessionFetcher.__name__ == "ReportSessionFetcher"
