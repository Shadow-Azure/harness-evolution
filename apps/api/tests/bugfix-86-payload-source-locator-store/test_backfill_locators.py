"""Idempotent locator backfill for legacy payload rows."""

from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio
from pydantic import SecretStr
from sqlalchemy import func, select

from app.config import DatabaseDialect, Settings
from app.db.base import Database
from app.db.factory import create_database
from app.db.migrate import upgrade_database
from app.db.models.domain import bad_case_root_sync, trajectory_payloads
from app.service.acquisition.payload_store import (
    SessionQueryLocator,
    backfill_source_locators,
)
from app.utils.time import now_shanghai

ROOT_REPORT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
ROOT_GLOBAL = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
ROOT_SCRIPT = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"


@pytest_asyncio.fixture
async def database(tmp_path: Path) -> AsyncIterator[Database]:
    settings = Settings(
        db_dialect=DatabaseDialect.SQLITE,
        data_dir=tmp_path,
        jwt_secret=SecretStr("backfill-locators-test-secret"),
    )
    database = create_database(settings)
    await database.start()
    await upgrade_database(database)
    try:
        yield database
    finally:
        await database.dispose()


async def _insert_payload(
    database: Database,
    root: str,
    agent: str,
    source_type: str,
) -> None:
    content = json.dumps({"type": "user"}) + "\n"
    now = now_shanghai()
    async with database.transaction() as session:
        await session.execute(
            trajectory_payloads.insert().values(
                runtime_key="claude-code",
                root_session_id=root,
                agent_id=agent,
                agent_kind="main",
                payload=content,
                agent_meta=None,
                content_hash=hashlib.sha256(content.encode("utf-8")).hexdigest(),
                line_count=1,
                source_type=source_type,
                updated_at=now,
            ),
        )


async def _insert_snapshot(
    database: Database,
    root: str,
    snapshot: dict[str, object],
) -> None:
    async with database.transaction() as session:
        await session.execute(
            bad_case_root_sync.insert().values(
                root_session_id=root,
                status="synced",
                source_kind="report" if snapshot.get("kind") == "report" else "global",
                source_snapshot=snapshot,
                attempts=1,
                last_error=None,
                agent_count=1,
                updated_at=now_shanghai(),
            ),
        )


@pytest.mark.asyncio
async def test_backfill_derives_report_global_and_unresolved(database: Database) -> None:
    await _insert_payload(database, ROOT_REPORT, ROOT_REPORT, "http_api")
    await _insert_payload(database, ROOT_GLOBAL, ROOT_GLOBAL, "http_api")
    await _insert_payload(database, ROOT_SCRIPT, ROOT_SCRIPT, "script")
    await _insert_snapshot(
        database,
        ROOT_REPORT,
        {
            "kind": "report",
            "runtime": "claude-code",
            "session_url_template": "https://report.test/s/{sessionId}",
        },
    )
    await _insert_snapshot(database, ROOT_GLOBAL, {"kind": "global"})

    result = await backfill_source_locators(
        database,
        session_query_base_url="https://query.test/global",
    )
    assert (result.updated, result.unresolved, result.skipped) == (3, 1, 0)

    async with database.session() as session:
        rows = (
            (
                await session.execute(
                    trajectory_payloads.select().where(
                        trajectory_payloads.c.source_locator.is_not(None),
                    ),
                )
            )
            .mappings()
            .all()
        )
    by_root = {str(row["root_session_id"]): row["source_locator"] for row in rows}
    assert by_root[ROOT_REPORT]["kind"] == "report_url"
    assert by_root[ROOT_REPORT]["template"] == "https://report.test/s/{sessionId}"
    assert by_root[ROOT_GLOBAL] == {
        "kind": "session_query",
        "baseUrl": "https://query.test",
        "sessionId": ROOT_GLOBAL,
    }
    assert by_root[ROOT_SCRIPT] == {"kind": "unresolved"}


@pytest.mark.asyncio
async def test_backfill_is_idempotent(database: Database) -> None:
    await _insert_payload(database, ROOT_SCRIPT, ROOT_SCRIPT, "script")
    first = await backfill_source_locators(database)
    assert first.updated == 1
    second = await backfill_source_locators(database)
    assert (second.updated, second.unresolved, second.skipped) == (0, 0, 0)
    async with database.session() as session:
        remaining = await session.execute(
            select(func.count())
            .select_from(trajectory_payloads)
            .where(
                trajectory_payloads.c.source_locator.is_(None),
            ),
        )
    assert remaining.scalar_one() == 0


@pytest.mark.asyncio
async def test_http_api_without_snapshot_falls_back_to_session_query(
    database: Database,
) -> None:
    await _insert_payload(database, ROOT_GLOBAL, ROOT_GLOBAL, "http_api")
    result = await backfill_source_locators(
        database,
        session_query_base_url="https://query.test",
    )
    assert result.updated == 1
    async with database.session() as session:
        row = (
            (
                await session.execute(
                    trajectory_payloads.select().where(
                        trajectory_payloads.c.agent_id == ROOT_GLOBAL,
                    ),
                )
            )
            .mappings()
            .one()
        )
    locator = SessionQueryLocator.model_validate(row["source_locator"])
    assert locator.session_id == ROOT_GLOBAL


@pytest.mark.asyncio
async def test_rerun_after_config_upgrades_unresolved_http_api_rows(
    database: Database,
) -> None:
    """A rerun after the config lands re-derives unresolved http_api rows."""
    await _insert_payload(database, ROOT_GLOBAL, ROOT_GLOBAL, "http_api")
    first = await backfill_source_locators(database)
    assert first.updated == 1
    async with database.session() as session:
        row = (
            (
                await session.execute(
                    trajectory_payloads.select().where(
                        trajectory_payloads.c.agent_id == ROOT_GLOBAL,
                    ),
                )
            )
            .mappings()
            .one()
        )
    assert row["source_locator"] == {"kind": "unresolved"}

    second = await backfill_source_locators(
        database,
        session_query_base_url="https://query.test/global",
    )
    assert (second.updated, second.unresolved, second.skipped) == (1, 0, 0)
    async with database.session() as session:
        row = (
            (
                await session.execute(
                    trajectory_payloads.select().where(
                        trajectory_payloads.c.agent_id == ROOT_GLOBAL,
                    ),
                )
            )
            .mappings()
            .one()
        )
    assert row["source_locator"] == {
        "kind": "session_query",
        "baseUrl": "https://query.test",
        "sessionId": ROOT_GLOBAL,
    }

    third = await backfill_source_locators(
        database,
        session_query_base_url="https://query.test/global",
    )
    assert (third.updated, third.unresolved, third.skipped) == (0, 0, 1)
