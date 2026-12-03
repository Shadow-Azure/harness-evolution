"""Probes, cache keys, and latest reads are scoped by evolution object and member."""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path

import pytest_asyncio
from sqlalchemy import select

from app.config import DatabaseDialect, Settings
from app.db.base import Database
from app.db.crud.attributions import (
    AttributionRepository,
    ProbeWrite,
    attribution_cache_key,
)
from app.db.factory import create_database
from app.db.migrate import upgrade_database
from app.db.models.domain import bad_cases, probe_reports
from app.utils.time import SHANGHAI

NOW = datetime(2026, 12, 2, 9, 0, tzinfo=SHANGHAI)
LATER = datetime(2026, 12, 2, 10, 0, tzinfo=SHANGHAI)
WORKSPACE_ID = "ws-default"
SESSION_ID = "session-1"
CASE_ID = "case-1"


def probe_write(
    probe_id: str,
    *,
    evolution_object_id: str | None = None,
    member_id: str | None = None,
    created_at: datetime = NOW,
) -> ProbeWrite:
    """Build one legacy-rule probe write with deterministic identity fields."""
    return ProbeWrite(
        probe_id=probe_id,
        workspace_id=WORKSPACE_ID,
        session_id=SESSION_ID,
        bad_case_id=CASE_ID,
        probe_type="skill",
        probe_object="deep-research",
        object_version="v1",
        attribute_type="prompt",
        conclusion="attributed",
        confidence=0.8,
        probe_description="description",
        probe_analysis="analysis",
        policy_version="v1",
        attribution_engine="rule",
        created_run_id=None,
        created_at=created_at,
        updated_at=created_at,
        evolution_object_id=evolution_object_id,
        member_id=member_id,
        legacy_rule=True,
    )


def test_same_member_in_two_objects_gets_distinct_probe_cache_keys() -> None:
    """The same member identity in two evolution objects must not share a probe."""
    a = probe_write("p-a", evolution_object_id="obj-a", member_id="member-1")
    b = probe_write("p-b", evolution_object_id="obj-b", member_id="member-1")

    assert a.cache_key != b.cache_key


def test_legacy_cache_key_without_object_ids_is_unchanged() -> None:
    """Probes without object/member ids keep the historical seven-part hash."""
    expected = hashlib.sha256(b"ws-1case-1skilldeep-researchdigest:abcv1rule").hexdigest()

    assert (
        attribution_cache_key(
            "ws-1",
            "case-1",
            "skill",
            "deep-research",
            "digest:abc",
            "v1",
            "rule",
        )
        == expected
    )


@pytest_asyncio.fixture
async def probe_database(tmp_path: Path) -> AsyncIterator[Database]:
    """Provide a migrated SQLite database with one shared bad case."""
    database = create_database(
        Settings(
            db_dialect=DatabaseDialect.SQLITE,
            db_url=f"sqlite+aiosqlite:///{tmp_path / 'probe-ownership.db'}",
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
    try:
        yield database
    finally:
        await database.dispose()


async def test_probe_row_persists_object_and_member(probe_database: Database) -> None:
    """The probe upsert stores the evolution-object and member ownership columns."""
    repository = AttributionRepository(probe_database)

    await repository.upsert_probe(
        probe_write("p-a", evolution_object_id="obj-a", member_id="member-1"),
    )

    async with probe_database.session() as session:
        row = (
            (await session.execute(select(probe_reports).where(probe_reports.c.probe_id == "p-a")))
            .mappings()
            .one()
        )
    assert row["evolution_object_id"] == "obj-a"
    assert row["member_id"] == "member-1"


async def test_latest_reports_are_scoped_to_evolution_object(
    probe_database: Database,
) -> None:
    """A cache-only read returns object A's probe, never object B's newer one."""
    repository = AttributionRepository(probe_database)
    await repository.upsert_probe(
        probe_write("probe-a", evolution_object_id="obj-a", member_id="member-1"),
    )
    await repository.upsert_probe(
        probe_write(
            "probe-b",
            evolution_object_id="obj-b",
            member_id="member-1",
            created_at=LATER,
        ),
    )
    await repository.upsert_link(CASE_ID, "probe-a", NOW)
    await repository.upsert_link(CASE_ID, "probe-b", LATER)

    scoped = await repository.latest_reports(
        WORKSPACE_ID,
        "skill",
        "deep-research",
        "v1",
        (CASE_ID,),
        evolution_object_id="obj-a",
        member_id="member-1",
    )
    other_member = await repository.latest_reports(
        WORKSPACE_ID,
        "skill",
        "deep-research",
        "v1",
        (CASE_ID,),
        evolution_object_id="obj-a",
        member_id="member-2",
    )

    assert scoped[CASE_ID][0] == "probe-a"
    assert other_member == {}
