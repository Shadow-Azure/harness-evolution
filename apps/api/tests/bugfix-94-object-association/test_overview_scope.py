"""Object-scoped probe preview, attribution links, and overview totals."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import date, datetime
from pathlib import Path

import pytest_asyncio
from sqlalchemy import insert

from app.config import DatabaseDialect, Settings
from app.db.base import Database
from app.db.crud.evolution_targets import EvolutionTargetRepository
from app.db.crud.overview_targets import TargetOverviewRepository
from app.db.crud.potential import PotentialRepository
from app.db.crud.probe_query import ProbeQueryRepository
from app.db.factory import create_database
from app.db.migrate import upgrade_database
from app.db.models.domain import bad_case_analysis, bad_cases, probe_reports
from app.service.evolution.potential import PotentialMatcher
from app.service.evolution.probe_query import ProbeQueryRequest, ProbeQueryService
from app.service.evolution.targets import (
    EvolutionTargetMemberWrite,
    EvolutionTargetService,
    EvolutionTargetWrite,
)
from app.service.overview.targets import TargetOverviewQuery, TargetOverviewService
from app.service.overview.window import Window
from app.utils.time import SHANGHAI
from tests.m10_02_potential_support import (
    FakeGitRemote,
    seed_case,
    seed_event,
    seed_session,
    seed_target,
    seed_workspace,
)
from tests.target_content_support import FakeTargetVersionResolver

WORKSPACE_ID = "ws-bugfix-94-scope"
SESSION_ID = "session-scope"
NOW = datetime(2026, 12, 2, 9, 0, tzinfo=SHANGHAI)
LATER = datetime(2026, 12, 2, 10, 0, tzinfo=SHANGHAI)
OBJECT_NAME = "deep-research"
OBJECT_VERSION = "v2.4.0"


def _settings(tmp_path: Path, name: str) -> Settings:
    """Return one isolated SQLite database target for a focused test."""
    return Settings(
        db_dialect=DatabaseDialect.SQLITE,
        db_url=f"sqlite+aiosqlite:///{tmp_path / name}",
    )


@pytest_asyncio.fixture
async def database(tmp_path: Path) -> AsyncIterator[Database]:
    """Provide one migrated database per focused scenario."""
    database = create_database(_settings(tmp_path, "overview-scope.db"))
    await database.start()
    await upgrade_database(database)
    try:
        yield database
    finally:
        await database.dispose()


async def _seed_bad_case(database: Database, *, case_id: str, session_id: str) -> None:
    """Insert one reported case used as the probe's analysis link."""
    async with database.transaction() as session:
        await session.execute(
            insert(bad_cases).values(
                bad_case_id=case_id,
                workspace_id="ws-default",
                bad_case_session_id=session_id,
                bad_case_type="self",
                object_name=OBJECT_NAME,
                object_type="skill",
                object_version=OBJECT_VERSION,
                bad_case_agent_id=None,
                title=f"case {case_id}",
                bad_case_description="reason",
                created_at=NOW,
                updated_at=NOW,
            ),
        )


async def _seed_probe(
    database: Database,
    *,
    probe_id: str,
    case_id: str,
    session_id: str,
    evolution_object_id: str | None,
    member_id: str | None,
) -> None:
    """Insert one analyzed probe linked to its case and evolution object."""
    async with database.transaction() as session:
        await session.execute(
            insert(probe_reports).values(
                probe_id=probe_id,
                workspace_id="ws-default",
                session_id=session_id,
                probe_type="skill",
                probe_object=OBJECT_NAME,
                object_version=OBJECT_VERSION,
                attribute_type="prompt",
                conclusion="attributed",
                probe_description="description",
                probe_analysis="analysis",
                evolution_object_id=evolution_object_id,
                member_id=member_id,
                created_at=NOW,
                updated_at=NOW,
            ),
        )
        await session.execute(
            insert(bad_case_analysis).values(
                bad_case_id=case_id,
                probe_id=probe_id,
                analysis_status="analyzed_issue",
                updated_at=NOW,
            ),
        )


def _target_write() -> EvolutionTargetWrite:
    """Build one enabled object with a single deep-research member."""
    return EvolutionTargetWrite(
        repo_url="https://git.example.com/agent-skills.git",
        default_ref=OBJECT_VERSION,
        validation_project_id="val-skills",
        test_project_id="test-skills",
        primary_metric_key="resolved_rate",
        enabled=True,
        members=[
            EvolutionTargetMemberWrite(
                object_type="skill",
                object_name=OBJECT_NAME,
                sub_dir=f"skills/{OBJECT_NAME}",
            ),
        ],
    )


async def test_probe_preview_scopes_to_one_evolution_object(database: Database) -> None:
    """Preview with evolutionObjectId returns only that object's probe."""
    targets = EvolutionTargetService(EvolutionTargetRepository(database), FakeGitRemote())
    first = await targets.create(_target_write(), created_by=None)
    second = await targets.create(_target_write(), created_by=None)
    await _seed_bad_case(database, case_id="case-a", session_id="session-a")
    await _seed_bad_case(database, case_id="case-b", session_id="session-b")
    await _seed_probe(
        database,
        probe_id="probe-a",
        case_id="case-a",
        session_id="session-a",
        evolution_object_id=first.id,
        member_id="member-a",
    )
    await _seed_probe(
        database,
        probe_id="probe-b",
        case_id="case-b",
        session_id="session-b",
        evolution_object_id=second.id,
        member_id="member-b",
    )

    service = ProbeQueryService(ProbeQueryRepository(database), targets)
    result = await service.preview(ProbeQueryRequest(evolution_object_id=first.id))

    assert [item.probe_id for item in result.items] == ["probe-a"]
    assert result.total == 1


async def test_overview_attribution_links_do_not_cross_objects(database: Database) -> None:
    """Attribution reads for object A never return object B's same-case probe."""
    await _seed_bad_case(database, case_id="shared-case", session_id=SESSION_ID)
    await _seed_probe(
        database,
        probe_id="probe-a",
        case_id="shared-case",
        session_id=SESSION_ID,
        evolution_object_id="obj-a",
        member_id="member-1",
    )
    await _seed_probe(
        database,
        probe_id="probe-b",
        case_id="shared-case",
        session_id=SESSION_ID,
        evolution_object_id="obj-b",
        member_id="member-1",
    )

    repository = TargetOverviewRepository(database)
    links = await repository.list_attributions(
        workspace_id="ws-default",
        object_type="skill",
        object_name=OBJECT_NAME,
        case_ids=("shared-case",),
        evolution_object_id="obj-a",
    )

    assert [link.attribution_id for link in links] == ["probe-a"]


async def test_same_case_is_counted_once_per_evolution_object(database: Database) -> None:
    """Two objects sharing a member each aggregate the same case without dedupe."""
    await seed_workspace(database, WORKSPACE_ID)
    for target_id in ("obj-a", "obj-b"):
        await seed_target(
            database,
            workspace_id=WORKSPACE_ID,
            target_id=target_id,
            object_type="skill",
            object_name=OBJECT_NAME,
            default_ref=OBJECT_VERSION,
            match_by_name=False,
        )
    main_id = await seed_session(database, session_id=SESSION_ID, started_at=NOW)
    await seed_event(
        database,
        agent_id=main_id,
        event_index=0,
        kind="skill",
        name=OBJECT_NAME,
        object_version=OBJECT_VERSION,
        triggered_at=NOW,
    )
    await seed_case(
        database,
        case_id="shared-case",
        session_id=SESSION_ID,
        workspace_id=WORKSPACE_ID,
        case_type="self",
        object_name=OBJECT_NAME,
        object_type="skill",
        created_at=LATER,
    )

    service = TargetOverviewService(
        EvolutionTargetRepository(database),
        TargetOverviewRepository(database),
        PotentialMatcher(PotentialRepository(database)),
        FakeTargetVersionResolver(),
    )
    window = Window(date(2026, 12, 1), date(2026, 12, 31), "day")
    result = await service.list_targets(
        WORKSPACE_ID,
        TargetOverviewQuery(window=window),
    )
    cases = await service.cases(
        WORKSPACE_ID,
        TargetOverviewQuery(window=window),
    )

    assert {item.target_id for item in result.items} == {"obj-a", "obj-b"}
    assert [item.potential for item in result.items] == [1, 1]
    assert result.summary.potential == 2
    assert {(item.target_id, item.member_id, item.object_name) for item in cases.items} == {
        ("obj-a", "member-obj-a", OBJECT_NAME),
        ("obj-b", "member-obj-b", OBJECT_NAME),
    }
