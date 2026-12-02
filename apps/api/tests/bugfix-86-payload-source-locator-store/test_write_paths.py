"""The three payload write paths fill the correct locator kinds."""

from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
import pytest_asyncio
from pydantic import SecretStr

from app.config import DatabaseDialect, Settings
from app.db.base import Database
from app.db.crud.local_sessions import write_local_payloads
from app.db.factory import create_database
from app.db.migrate import upgrade_database
from app.db.models.domain import trajectory_payloads
from app.service.acquisition.bad_case_sync import _payload_from_info
from app.service.acquisition.local_sessions import LocalAgentPayload
from app.service.acquisition.payload_store import (
    LocalFileLocator,
    ReportUrlLocator,
    SessionQueryLocator,
    TrajectoryApiLocator,
    http_origin,
)
from app.service.acquisition.upstream import package_to_payloads
from app.third_party_api.session_query.models import SessionTrajectory
from app.third_party_api.session_source import SessionInfo
from app.third_party_api.trajectory.models import (
    TrajectoryPackage,
)
from app.utils.time import now_shanghai

ROOT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
AGENT = "agent-1"


@pytest_asyncio.fixture
async def database(tmp_path: Path) -> AsyncIterator[Database]:
    settings = Settings(
        db_dialect=DatabaseDialect.SQLITE,
        data_dir=tmp_path,
        jwt_secret=SecretStr("locator-write-path-test-secret"),
    )
    database = create_database(settings)
    await database.start()
    await upgrade_database(database)
    try:
        yield database
    finally:
        await database.dispose()


def _payload(
    root: str,
    agent: str,
    content: str,
    **extra: object,
) -> LocalAgentPayload:
    encoded = content.encode("utf-8")
    now = now_shanghai()
    return LocalAgentPayload(
        root_session_id=root,
        agent_id=agent,
        agent_kind="main",
        content=content,
        content_hash=hashlib.sha256(encoded).hexdigest(),
        line_count=len(content.splitlines()),
        agent_meta=None,
        source_updated_at=now,
        discovered_at=now,
        **extra,  # type: ignore[arg-type]
    )


async def _locator(database: Database, agent: str) -> object:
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
    return row["source_locator"]


@pytest.mark.asyncio
async def test_local_import_writes_local_file_locator(database: Database, tmp_path: Path) -> None:
    source = tmp_path / "root.jsonl"
    content = json.dumps({"type": "user", "sessionId": ROOT}) + "\n"
    source.write_text(content, encoding="utf-8")
    payload = _payload(ROOT, ROOT, content, source_path=source)
    await write_local_payloads(database, (payload,))
    document = await _locator(database, ROOT)
    assert document is not None
    locator = LocalFileLocator.model_validate(document)
    assert locator.path == str(source)
    assert locator.fetched_at is not None


@pytest.mark.asyncio
async def test_script_source_without_path_writes_unresolved(database: Database) -> None:
    await write_local_payloads(
        database,
        (_payload(ROOT, ROOT, json.dumps({"type": "user"}) + "\n"),),
    )
    document = await _locator(database, ROOT)
    assert document == {"kind": "unresolved"}


@pytest.mark.asyncio
async def test_pull_writes_trajectory_api_locator_per_transcript(database: Database) -> None:
    base_url = "https://up.test/api/v1"
    ended = datetime.now(UTC)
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
                {"kind": "main", "lines": [json.dumps({"type": "user"})]},
                {
                    "kind": "subagent",
                    "agentId": AGENT,
                    "parentToolUseId": "tool-1",
                    "lines": [json.dumps({"type": "assistant"})],
                },
            ],
        },
    )
    payloads = package_to_payloads(package, base_url=base_url)
    await write_local_payloads(database, payloads, source_type="http_api")
    origin = http_origin(base_url)
    for payload in payloads:
        document = await _locator(database, payload.agent_id)
        locator = TrajectoryApiLocator.model_validate(document)
        assert locator.base_url == origin
        assert locator.base_url == "https://up.test"
        assert locator.session_id == ROOT
        assert locator.agent_id == payload.agent_id


@pytest.mark.asyncio
async def test_bad_case_paths_write_report_and_session_query_locators(
    database: Database,
) -> None:
    now = now_shanghai()
    report_payload = _payload_from_info(
        root_session_id=ROOT,
        session_id=ROOT,
        info=_session_info(),
        now=now,
        locator=ReportUrlLocator(
            template="https://report.test/s/{sessionId}",
            runtime="claude-code",
        ),
    )
    global_payload = _payload_from_info(
        root_session_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        session_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        info=_session_info(),
        now=now,
        locator=SessionQueryLocator(
            baseUrl="https://query.test",
            sessionId="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        ),
    )
    await write_local_payloads(
        database,
        (report_payload, global_payload),
        source_type="http_api",
    )
    report_document = await _locator(database, ROOT)
    report_locator = ReportUrlLocator.model_validate(report_document)
    assert report_locator.template == "https://report.test/s/{sessionId}"
    assert report_locator.runtime == "claude-code"
    global_document = await _locator(database, "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
    global_locator = SessionQueryLocator.model_validate(global_document)
    assert global_locator.base_url == "https://query.test"
    assert global_locator.session_id == "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


def _session_info() -> SessionInfo:
    content = json.dumps({"type": "user"}) + "\n"
    return SessionInfo(
        runtime_key="claude-code",
        agent_kind="main",
        parent_agent_id=None,
        child_session_ids=(),
        agent_meta=None,
        trajectory=SessionTrajectory(content=content, line_count=1),
    )
