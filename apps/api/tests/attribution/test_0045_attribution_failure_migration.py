"""Migration 0045 adds the nullable per-case attribution failure column."""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any

from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncConnection

from alembic import command
from app.config import DatabaseDialect, Settings
from app.db.base import Database
from app.db.factory import create_database
from app.db.migrate import upgrade_database
from app.utils.time import SHANGHAI
from tests.attribution.support import SESSION_ID, seed_case, seed_session

NOW = datetime(2026, 12, 5, 9, tzinfo=SHANGHAI)
RUN_ID = "run-migration-0045"
CANDIDATE_ID = "candidate-migration-0045"


def settings_for(tmp_path: Path) -> Settings:
    """Return an isolated SQLite database target."""
    return Settings(
        db_dialect=DatabaseDialect.SQLITE,
        db_url=f"sqlite+aiosqlite:///{tmp_path / 'attribution-0045.db'}",
    )


def alembic_config(database: Database) -> Config:
    """Build an Alembic config for explicit revision-path migration tests."""
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", database.url.replace("%", "%%"))
    return config


async def reflected(connection: AsyncConnection, table: str) -> dict[str, Any]:
    """Return the reflected columns of one table."""

    def read(sync: Connection) -> dict[str, Any]:
        inspector = inspect(sync)
        return {column["name"]: column for column in inspector.get_columns(table)}

    return await connection.run_sync(read)


async def test_0045_adds_a_nullable_failure_column_and_keeps_old_rows(
    tmp_path: Path,
) -> None:
    """Existing candidates survive the upgrade with no annotation; downgrade is safe."""
    database = create_database(settings_for(tmp_path))
    await database.start()
    try:
        await asyncio.to_thread(command.upgrade, alembic_config(database), "0044")
        await seed_session(database)
        await seed_case(database, "case-legacy")
        async with database.transaction() as session:
            await session.execute(
                text(
                    "INSERT INTO evolution_runs ("
                    "id, workspace_id, title, mode, engine_key, eval_config, target_type, "
                    "target_name, target_version, repo_url, sub_dir, status, created_at"
                    ") VALUES ("
                    ":run_id, 'ws-default', 'legacy run', 'full', 'full', '{}', 'skill', "
                    "'deep-research', 'v2.0.0', 'https://example.invalid/skills.git', "
                    "'skills/deep-research', 'running', :now"
                    ")",
                ),
                {"run_id": RUN_ID, "now": NOW},
            )
            await session.execute(
                text(
                    "INSERT INTO evolution_run_candidates ("
                    "id, run_id, workspace_id, session_id, bad_case_id, order_state, "
                    "included, included_reason, is_cached, created_at"
                    ") VALUES ("
                    ":candidate_id, :run_id, 'ws-default', :session_id, "
                    "'case-legacy', 'comparable', 1, 'self_report', 0, :now"
                    ")",
                ),
                {
                    "candidate_id": CANDIDATE_ID,
                    "run_id": RUN_ID,
                    "session_id": SESSION_ID,
                    "now": NOW,
                },
            )

        await upgrade_database(database)

        async with database.engine.connect() as connection:
            columns = await reflected(connection, "evolution_run_candidates")
        assert "attribution_failure" in columns
        assert columns["attribution_failure"]["nullable"] is True
        async with database.session() as session:
            value: object = (
                await session.execute(
                    text(
                        "SELECT attribution_failure FROM evolution_run_candidates "
                        "WHERE id = :candidate_id",
                    ),
                    {"candidate_id": CANDIDATE_ID},
                )
            ).scalar_one()
            revision = str(
                (
                    await session.execute(text("SELECT version_num FROM alembic_version"))
                ).scalar_one(),
            )
        assert value is None
        assert revision == "0046"

        payload = '{"reason": "timeout", "detail": "timed out"}'
        async with database.transaction() as session:
            await session.execute(
                text(
                    "UPDATE evolution_run_candidates "
                    "SET attribution_failure = :payload "
                    "WHERE id = :candidate_id",
                ),
                {"payload": payload, "candidate_id": CANDIDATE_ID},
            )
        async with database.session() as session:
            stored: str | None = (
                await session.execute(
                    text(
                        "SELECT json_extract(attribution_failure, '$.reason') "
                        "FROM evolution_run_candidates WHERE id = :candidate_id",
                    ),
                    {"candidate_id": CANDIDATE_ID},
                )
            ).scalar_one()
        assert stored == "timeout"

        await asyncio.to_thread(command.downgrade, alembic_config(database), "0044")
        async with database.engine.connect() as connection:
            downgraded = await reflected(connection, "evolution_run_candidates")
        assert "attribution_failure" not in downgraded
        async with database.session() as session:
            kept = int(
                (
                    await session.execute(
                        text(
                            "SELECT COUNT(*) FROM evolution_run_candidates "
                            "WHERE id = :candidate_id",
                        ),
                        {"candidate_id": CANDIDATE_ID},
                    )
                ).scalar_one(),
            )
        assert kept == 1
    finally:
        await database.dispose()
