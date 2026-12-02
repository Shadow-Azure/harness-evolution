"""Run candidates materialize their evolution-object and member ownership."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path

import pytest_asyncio
from sqlalchemy import select

from app.config import DatabaseDialect, Settings
from app.db.base import Database
from app.db.crud.attributions import CandidateWrite, EvolutionRunCandidateRepository
from app.db.factory import create_database
from app.db.migrate import upgrade_database
from app.db.models.domain import bad_cases, evolution_targets
from app.db.models.evolution import EvolutionRunRecord, evolution_run_candidates, evolution_runs
from app.service.evolution.potential import PotentialCase, TriggerPoint
from app.service.evolution.prepare import _candidate_writes
from app.utils.time import SHANGHAI

NOW = datetime(2026, 12, 2, 9, 0, tzinfo=SHANGHAI)
WORKSPACE_ID = "ws-default"
SESSION_ID = "session-1"
CASE_ID = "case-1"


def _run_record(*, id: str, evolution_object_id: str) -> EvolutionRunRecord:
    """Build a minimal run whose object identity is the legacy field."""
    return EvolutionRunRecord(
        id=id,
        title="候选归属测试",
        mode="full",
        engine_key="full",
        eval_config={},
        target_config_id=evolution_object_id,
        target_type="skill",
        target_name="deep-research",
        target_version="v1",
        repo_url="https://example.invalid/skills.git",
        sub_dir="skills/deep-research",
        repo_path=None,
        base_ref=None,
        base_commit=None,
        branch_name=None,
        workspace_path=None,
        remote_name="origin",
        push_status="not_pushed",
        pushed_at=None,
        push_error=None,
        window_from=None,
        window_to=None,
        models=[],
        status="running",
        blocked_stage=None,
        retry_attempts=0,
        next_retry_at=None,
        eval_status="idle",
        error_stage=None,
        error_message=None,
        error_at=None,
        progress_unit=0,
        stats={},
        created_by=None,
        created_at=NOW,
        finished_at=None,
    )


def test_candidate_write_carries_evolution_object_and_member() -> None:
    """One matcher case's write records the run object and owning member."""
    run = _run_record(id="run-a", evolution_object_id="obj-a")
    case = PotentialCase(
        bad_case_id="case-1",
        session_id="session-1",
        object_name="deep-research",
        bad_case_type="self",
        trigger_at=NOW,
        hit_reason="self_report",
        order_state="comparable",
        included=True,
        object_trigger=TriggerPoint(None, 0, NOW, 0),
        case_trigger=None,
        object_type="skill",
        object_revision="digest:" + "a" * 64,
        member_id="member-1",
    )

    write = _candidate_writes(run, (case,))[0]

    assert write.evolution_object_id == "obj-a"
    assert write.member_id == "member-1"


@pytest_asyncio.fixture
async def candidate_database(tmp_path: Path) -> AsyncIterator[Database]:
    """Provide a migrated SQLite database with two runs for one shared case."""
    database = create_database(
        Settings(
            db_dialect=DatabaseDialect.SQLITE,
            db_url=f"sqlite+aiosqlite:///{tmp_path / 'candidate-ownership.db'}",
        ),
    )
    await database.start()
    await upgrade_database(database)
    async with database.transaction() as session:
        await session.execute(
            bad_cases.insert().values(
                bad_case_id=CASE_ID,
                bad_case_session_id=SESSION_ID,
                bad_case_type="self",
                object_name="deep-research",
                object_type="skill",
                object_version="v1",
                bad_case_agent_id=None,
                title="case",
                bad_case_description="reason",
                meta_data=None,
                source="fixtures",
                created_at=NOW,
                updated_at=NOW,
            ),
        )
        for run_id, object_id in (("run-a", "obj-a"), ("run-b", "obj-b")):
            await session.execute(
                evolution_targets.insert().values(
                    id=object_id,
                    workspace_id=WORKSPACE_ID,
                    object_type="skill",
                    object_name="deep-research",
                    repo_url="https://example.invalid/skills.git",
                    sub_dir="skills/deep-research",
                    default_ref="v1",
                    enabled=True,
                    primary_metric_key="resolved_rate",
                    created_at=NOW,
                    updated_at=NOW,
                ),
            )
            await session.execute(
                evolution_runs.insert().values(
                    id=run_id,
                    title="候选归属测试",
                    mode="full",
                    engine_key="full",
                    eval_config={},
                    evolution_object_id=object_id,
                    target_type="skill",
                    target_name="deep-research",
                    target_version="v1",
                    repo_url="https://example.invalid/skills.git",
                    sub_dir="skills/deep-research",
                    status="running",
                    created_at=NOW,
                ),
            )
    try:
        yield database
    finally:
        await database.dispose()


async def test_two_runs_for_one_case_keep_separate_object_rows(
    candidate_database: Database,
) -> None:
    """The same case can belong to two evolution objects without overwriting."""
    repository = EvolutionRunCandidateRepository(candidate_database)
    for run_id, object_id, member_id in (
        ("run-a", "obj-a", "member-1"),
        ("run-b", "obj-b", "member-2"),
    ):
        await repository.upsert(
            CandidateWrite(
                id=f"candidate-{run_id}",
                run_id=run_id,
                workspace_id=WORKSPACE_ID,
                session_id=SESSION_ID,
                bad_case_id=CASE_ID,
                order_state="comparable",
                included=True,
                included_reason="self_report",
                created_at=NOW,
                object_type="skill",
                object_name="deep-research",
                evolution_object_id=object_id,
                member_id=member_id,
            ),
        )

    async with candidate_database.session() as session:
        rows = (await session.execute(select(evolution_run_candidates))).mappings().all()

    assert len(rows) == 2
    assert {row["bad_case_id"] for row in rows} == {CASE_ID}
    assert {row["evolution_object_id"] for row in rows} == {"obj-a", "obj-b"}
    assert {row["member_id"] for row in rows} == {"member-1", "member-2"}
