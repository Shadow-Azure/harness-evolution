"""Startup heals legacy NULL locators through the idempotent backfill (#bugfix-101).

0041 tolerates NULL locators, so a deployment that never ran the administrator
backfill keeps legacy rows unattributable forever. These tests pin the startup
tick: a derivable query origin backfills once, a missing origin writes
nothing, and a failing backfill never blocks startup. Every assertion stays
inside the lifespan because exiting it disposes the injected database.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.config import DatabaseDialect, Settings
from app.db.base import Database
from app.db.factory import create_database
from app.db.migrate import upgrade_database
from app.db.models.domain import trajectory_payloads
from app.main import create_app
from tests.support.seed_payload import seed_payload

ROOT = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
CONTENT = '{"type": "user"}\n'


def _settings(tmp_path: Path, *, session_query_base_url: str | None) -> Settings:
    return Settings(
        db_dialect=DatabaseDialect.SQLITE,
        data_dir=tmp_path,
        jwt_secret=SecretStr("startup-backfill-test-secret"),
        session_query_base_url=session_query_base_url,
        sync_interval_seconds=0,
        bad_case_sync_interval_seconds=0,
        bad_case_catalog_sync_interval_seconds=0,
        external_contract_check_interval_seconds=30,
    )


async def _prepared_database(settings: Settings) -> Database:
    """Return a migrated database holding one legacy NULL-locator row."""
    database = create_database(settings)
    await database.start()
    await upgrade_database(database)
    async with database.transaction() as session:
        await seed_payload(
            session,
            root_session_id=ROOT,
            agent_id=ROOT,
            agent_kind="main",
            content=CONTENT,
            source_type="http_api",
            omit_locator=True,
        )
    return database


async def _seeded_locator(database: Database) -> object:
    """Return the stored locator document of the seeded legacy row."""
    async with database.session() as session:
        row = (
            (
                await session.execute(
                    select(trajectory_payloads.c.source_locator).where(
                        trajectory_payloads.c.root_session_id == ROOT,
                    ),
                )
            )
            .mappings()
            .one()
        )
    return row["source_locator"]


def _backfill_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    """Return the structured locator.backfill log records of this capture."""
    return [
        record for record in caplog.records if getattr(record, "event", None) == "locator.backfill"
    ]


@pytest.mark.asyncio
async def test_startup_backfills_null_locators_when_origin_configured(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """One startup writes the session_query locator; a restart changes nothing."""
    settings = _settings(tmp_path, session_query_base_url="http://query.test")
    database = await _prepared_database(settings)
    with caplog.at_level("INFO", logger="app.main"):
        app = create_app(settings, database=database)
        async with app.router.lifespan_context(app):
            finished = _backfill_records(caplog)
            assert [getattr(record, "updated") for record in finished] == [1]
            assert [getattr(record, "unresolved") for record in finished] == [0]
            locator = await _seeded_locator(database)
            assert locator == {
                "kind": "session_query",
                "baseUrl": "http://query.test",
                "sessionId": ROOT,
            }

    # A second boot over the same data dir re-derives the same locator and
    # must report zero updates (idempotent backfill).
    restart_database = create_database(settings)
    await restart_database.start()
    caplog.clear()
    with caplog.at_level("INFO", logger="app.main"):
        restart = create_app(settings, database=restart_database)
        async with restart.router.lifespan_context(restart):
            finished = _backfill_records(caplog)
            assert [getattr(record, "updated") for record in finished] == [0]
            assert await _seeded_locator(restart_database) == locator


@pytest.mark.asyncio
async def test_startup_without_query_origin_keeps_rows_null(tmp_path: Path) -> None:
    """Without a derivable origin the startup pass writes nothing."""
    settings = _settings(tmp_path, session_query_base_url=None)
    database = await _prepared_database(settings)
    app = create_app(settings, database=database)
    async with app.router.lifespan_context(app):
        assert await _seeded_locator(database) is None


@pytest.mark.asyncio
async def test_startup_survives_backfill_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A raising backfill logs a warning and never sets the startup error."""
    settings = _settings(tmp_path, session_query_base_url="http://query.test")
    database = await _prepared_database(settings)

    async def _boom(*args: object, **kwargs: object) -> object:
        raise RuntimeError("backfill exploded")

    monkeypatch.setattr("app.main.backfill_source_locators", _boom)
    app = create_app(settings, database=database)
    async with app.router.lifespan_context(app):
        assert app.state.database_start_error is None
        assert await _seeded_locator(database) is None
