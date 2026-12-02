"""Revision 0042 renames object FKs, backfills ownership, and relaxes uniqueness."""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import inspect, text

from alembic import command
from app.config import DatabaseDialect, Settings
from app.db.base import Database
from app.db.factory import create_database
from app.utils.time import SHANGHAI
from tests.m10_02_potential_support import seed_case

NOW = datetime(2026, 12, 2, 9, 0, tzinfo=SHANGHAI)


def alembic_config(database: Database) -> Config:
    """Build an Alembic config for explicit revision-path migration tests."""
    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", database.url.replace("%", "%%"))
    config.attributes["configure_logger"] = False
    return config


def _settings(tmp_path: Path) -> Settings:
    """Return one isolated SQLite database target."""
    return Settings(
        db_dialect=DatabaseDialect.SQLITE,
        db_url=f"sqlite+aiosqlite:///{tmp_path / 'object-association.db'}",
    )


async def _insert_legacy_rows(database: Database) -> None:
    """Seed one object, member, run, run target, candidate, and two probes."""
    async with database.transaction() as session:
        await session.execute(
            text(
                "INSERT INTO evolution_targets ("
                "id, workspace_id, object_type, object_name, repo_url, sub_dir,"
                " default_ref, enabled, primary_metric_key, created_at, updated_at"
                ") VALUES ("
                "'obj-1', 'ws-default', 'skill', 'deep-research',"
                " 'https://git.example.com/agent-skills.git', 'skills/deep-research',"
                " 'v1', 1, 'resolved_rate', :now, :now"
                ")",
            ),
            {"now": NOW},
        )
        await session.execute(
            text(
                "INSERT INTO evolution_target_members ("
                "id, workspace_id, target_id, seq, object_type, object_name,"
                " sub_dir, created_at"
                ") VALUES ("
                "'member-1', 'ws-default', 'obj-1', 0, 'skill', 'deep-research',"
                " 'skills/deep-research', :now"
                ")",
            ),
            {"now": NOW},
        )
        await session.execute(
            text(
                "INSERT INTO evolution_runs ("
                "id, title, mode, engine_key, eval_config, target_config_id,"
                " target_type, target_name, target_version, repo_url, sub_dir, created_at"
                ") VALUES ("
                "'run-1', 'legacy', 'full', 'full', '{}', 'obj-1',"
                " 'skill', 'deep-research', 'v1',"
                " 'https://git.example.com/agent-skills.git', 'skills/deep-research', :now"
                ")",
            ),
            {"now": NOW},
        )
        await session.execute(
            text(
                "INSERT INTO evolution_run_targets ("
                "id, run_id, seq, target_config_id, member_id, object_type,"
                " object_name, target_version, sub_dir"
                ") VALUES ("
                "'run-target-1', 'run-1', 0, 'obj-1', 'member-1', 'skill',"
                " 'deep-research', 'v1', 'skills/deep-research'"
                ")",
            ),
        )
        await session.execute(
            text(
                "INSERT INTO evolution_run_candidates ("
                "id, run_id, workspace_id, session_id, bad_case_id, order_state,"
                " included, included_reason, object_type, object_name, created_at"
                ") VALUES ("
                "'candidate-1', 'run-1', 'ws-default', 'session-1', 'case-1',"
                " 'comparable', 1, 'self_report', 'skill', 'deep-research', :now"
                ")",
            ),
            {"now": NOW},
        )
        for probe_id, cache_key, created_run_id in (
            ("probe-1", "c" * 64, "run-1"),
            ("probe-orphan", "legacy-orphan", None),
        ):
            await session.execute(
                text(
                    "INSERT INTO probe_reports ("
                    "probe_id, workspace_id, session_id, probe_type, probe_object,"
                    " probe_description, probe_analysis, cache_key, created_run_id,"
                    " created_at, updated_at"
                    ") VALUES ("
                    ":probe_id, 'ws-default', 'session-1', 'skill', 'deep-research',"
                    " 'probe', 'analysis', :cache_key, :created_run_id, :now, :now"
                    ")",
                ),
                {
                    "probe_id": probe_id,
                    "cache_key": cache_key,
                    "created_run_id": created_run_id,
                    "now": NOW,
                },
            )


async def _reflected_schema(database: Database) -> dict[str, object]:
    """Return the reflected columns, indexes, and unique constraints."""
    async with database.engine.connect() as connection:
        return await connection.run_sync(
            lambda sync: {
                "run_columns": {
                    column["name"] for column in inspect(sync).get_columns("evolution_runs")
                },
                "run_indexes": {
                    index["name"] for index in inspect(sync).get_indexes("evolution_runs")
                },
                "candidate_indexes": {
                    index["name"] for index in inspect(sync).get_indexes("evolution_run_candidates")
                },
                "probe_indexes": {
                    index["name"] for index in inspect(sync).get_indexes("probe_reports")
                },
                "member_uniques": {
                    constraint["name"]
                    for constraint in inspect(sync).get_unique_constraints(
                        "evolution_target_members",
                    )
                },
                "target_uniques": {
                    constraint["name"]
                    for constraint in inspect(sync).get_unique_constraints("evolution_targets")
                },
            },
        )


async def _row(database: Database, statement: str, key: str) -> dict[str, object]:
    """Return one reflected ownership row."""
    async with database.session() as session:
        result = await session.execute(text(statement), {"key": key})
        return dict(result.mappings().one())


@pytest.mark.asyncio
async def test_migration_renames_columns_and_backfills_candidate_and_probe_ownership(
    tmp_path: Path,
) -> None:
    """0042 names the object FK, backfills run-owned rows, and drops the old uniques."""
    database = create_database(_settings(tmp_path))
    await database.start()
    config = alembic_config(database)
    try:
        await asyncio.to_thread(command.upgrade, config, "0041")
        await seed_case(
            database,
            case_id="case-1",
            session_id="session-1",
            workspace_id="ws-default",
        )
        await _insert_legacy_rows(database)

        await asyncio.to_thread(command.upgrade, config, "0042")

        schema = await _reflected_schema(database)
        run_columns = schema["run_columns"]
        run_indexes = schema["run_indexes"]
        candidate_indexes = schema["candidate_indexes"]
        probe_indexes = schema["probe_indexes"]
        member_uniques = schema["member_uniques"]
        target_uniques = schema["target_uniques"]
        assert isinstance(run_columns, set)
        assert isinstance(run_indexes, set)
        assert isinstance(candidate_indexes, set)
        assert isinstance(probe_indexes, set)
        assert isinstance(member_uniques, set)
        assert isinstance(target_uniques, set)
        assert "evolution_object_id" in run_columns
        assert "target_config_id" not in run_columns
        assert "ix_evolution_runs_evolution_object" in run_indexes
        assert "ix_evolution_run_candidates_evolution_object" in candidate_indexes
        assert "ix_probe_reports_evolution_object" in probe_indexes
        assert "uq_evolution_target_members_workspace_object" not in member_uniques
        assert "uq_evolution_targets_workspace_object" not in target_uniques
        assert "uq_evolution_target_members_target_object" in member_uniques
        assert "uq_evolution_target_members_target_seq" in member_uniques

        candidate = await _row(
            database,
            "SELECT evolution_object_id, member_id FROM evolution_run_candidates WHERE id = :key",
            "candidate-1",
        )
        probe = await _row(
            database,
            "SELECT evolution_object_id, member_id FROM probe_reports WHERE probe_id = :key",
            "probe-1",
        )
        orphan = await _row(
            database,
            "SELECT evolution_object_id, member_id FROM probe_reports WHERE probe_id = :key",
            "probe-orphan",
        )
        assert candidate["evolution_object_id"] == "obj-1"
        assert candidate["member_id"] == "member-1"
        assert probe["evolution_object_id"] == "obj-1"
        assert probe["member_id"] == "member-1"
        assert orphan["evolution_object_id"] is None
        assert orphan["member_id"] is None

        # The SQLite parent rebuild must not cascade-delete the member row.
        async with database.session() as session:
            member_ids: list[str] = list(
                (
                    await session.execute(
                        text("SELECT id FROM evolution_target_members ORDER BY id"),
                    )
                )
                .scalars()
                .all(),
            )
        assert member_ids == ["member-1"]

        async with database.transaction() as session:
            await session.execute(
                text(
                    "INSERT INTO evolution_targets ("
                    "id, workspace_id, object_type, object_name, repo_url, sub_dir,"
                    " default_ref, enabled, primary_metric_key, created_at, updated_at"
                    ") VALUES ("
                    "'obj-2', 'ws-default', 'skill', 'deep-research',"
                    " 'https://git.example.com/agent-skills.git', 'skills/deep-research',"
                    " 'v1', 1, 'resolved_rate', :now, :now"
                    ")",
                ),
                {"now": NOW},
            )
            await session.execute(
                text(
                    "INSERT INTO evolution_target_members ("
                    "id, workspace_id, target_id, seq, object_type, object_name,"
                    " sub_dir, created_at"
                    ") VALUES ("
                    "'member-2', 'ws-default', 'obj-2', 0, 'skill', 'deep-research',"
                    " 'skills/deep-research', :now"
                    ")",
                ),
                {"now": NOW},
            )
    finally:
        await database.dispose()
