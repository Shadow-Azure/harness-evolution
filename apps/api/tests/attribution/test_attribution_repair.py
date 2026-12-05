"""Legacy first-member attribution repair: dry-run, cleanup, and idempotency."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.db.base import Database
from app.db.crud.attributions import (
    AttributionRepository,
    EvolutionRunCandidateRepository,
    ProbeWrite,
)
from app.db.crud.evolution import EvolutionRepository
from app.service.evolution.attribution_repair import AttributionRepairService
from tests.attribution.support import NOW, WORKSPACE_ID
from tests.attribution.test_object_level_attribution import (
    DISCOVERY_CASE_ID,
    EVOLUTION_OBJECT_ID,
    MEMBER_CASE_ID,
    MEMBER_ONE_ID,
    MEMBER_ONE_NAME,
    MEMBER_TWO_ID,
    MEMBER_TWO_NAME,
    RecordingEngine,
    _member_target,
    _open_database,
    _seed_run,
)

pytestmark = pytest.mark.asyncio

RUN_ID = "run-repair-legacy"


async def _seed_legacy_fallback(database: Database, run_id: str) -> str:
    """Attach one old first-member report to the object-level candidate."""
    probe_id = "probe-legacy-first-member"
    await AttributionRepository(database).write_probe_and_link(
        ProbeWrite(
            probe_id=probe_id,
            workspace_id=WORKSPACE_ID,
            session_id="96000000-0000-4000-8000-000000000001",
            bad_case_id=DISCOVERY_CASE_ID,
            probe_type="agent",
            probe_object=MEMBER_ONE_NAME,
            object_version="tag:code-generator",
            attribute_type="prompt",
            conclusion="attributed",
            confidence=0.8,
            probe_description="legacy first-member fallback",
            probe_analysis="legacy fallback analysis",
            policy_version="candidate-policy/v1",
            attribution_engine="rule-v1",
            created_run_id=run_id,
            created_at=NOW,
            updated_at=NOW,
            evolution_object_id=EVOLUTION_OBJECT_ID,
            member_id=MEMBER_ONE_ID,
        ),
        run_id,
        NOW,
    )
    return probe_id


async def _service(database: Database, engine: RecordingEngine) -> AttributionRepairService:
    from app.service.evolution.attribution import AttributionRunner

    runner = AttributionRunner(
        AttributionRepository(database),
        engine_factory=lambda _: engine,
    )
    return AttributionRepairService(
        EvolutionRepository(database),
        EvolutionRunCandidateRepository(database),
        AttributionRepository(database),
        runner,
    )


async def test_dry_run_lists_without_cleaning(tmp_path: Path) -> None:
    """Dry-run reports the fallback pointer and leaves every row untouched."""
    database = await _open_database(tmp_path, "repair-dry")
    try:
        await _seed_run(
            database,
            RUN_ID,
            targets=[
                _member_target(MEMBER_ONE_ID, MEMBER_ONE_NAME, "agents/code-generator"),
                _member_target(MEMBER_TWO_ID, MEMBER_TWO_NAME, "skills/codespec"),
            ],
        )
        await _seed_legacy_fallback(database, RUN_ID)
        engine = RecordingEngine()
        report = await (await _service(database, engine)).repair(RUN_ID, dry_run=True)
        assert report.dry_run is True
        assert report.cleaned == 1
        assert [match.bad_case_id for match in report.matches] == [DISCOVERY_CASE_ID]
        assert engine.items == []
        candidates = {
            item.bad_case_id: item
            for item in await EvolutionRunCandidateRepository(database).list(RUN_ID)
        }
        assert candidates[DISCOVERY_CASE_ID].probe_id == "probe-legacy-first-member"
    finally:
        await database.dispose()


async def test_repair_cleans_and_regenerates_object_report(tmp_path: Path) -> None:
    """Repair detaches the wrong pointer, regenerates member reports, and is idempotent."""
    database = await _open_database(tmp_path, "repair-run")
    try:
        await _seed_run(
            database,
            RUN_ID,
            targets=[
                _member_target(MEMBER_ONE_ID, MEMBER_ONE_NAME, "agents/code-generator"),
                _member_target(MEMBER_TWO_ID, MEMBER_TWO_NAME, "skills/codespec"),
            ],
        )
        await _seed_legacy_fallback(database, RUN_ID)
        engine = RecordingEngine()
        service = await _service(database, engine)
        report = await service.repair(RUN_ID)
        assert report.dry_run is False
        assert report.cleaned == 1
        assert report.object_level_attributed == 0
        assert report.created + report.reused >= 2
        assert len(report.report_ids) >= 2
        candidates = {
            item.bad_case_id: item
            for item in await EvolutionRunCandidateRepository(database).list(RUN_ID)
        }
        assert candidates[DISCOVERY_CASE_ID].probe_id is not None
        assert candidates[DISCOVERY_CASE_ID].probe_id != "probe-legacy-first-member"
        records = [
            record
            for record in await AttributionRepository(database).list_run_attributions(RUN_ID)
            if record.bad_case_id == DISCOVERY_CASE_ID
        ]
        assert {record.member_id for record in records} == {
            MEMBER_ONE_ID,
            MEMBER_TWO_ID,
            None,
        }
        # The legacy report is no longer part of the joint case; if the repair
        # kept it, it must still be a legitimate member-one row.
        legacy = next(
            (record for record in records if record.probe_id == "probe-legacy-first-member"),
            None,
        )
        assert legacy is None or legacy.member_id == MEMBER_ONE_ID

        second = await service.repair(RUN_ID)
        assert second.matches == ()
        assert second.cleaned == 0
        records_after = {
            record.probe_id
            for record in await AttributionRepository(database).list_run_attributions(RUN_ID)
            if record.bad_case_id == DISCOVERY_CASE_ID
        }
        assert records_after == set(report.report_ids)
    finally:
        await database.dispose()


async def test_repair_preserves_legitimate_member_report(tmp_path: Path) -> None:
    """A member-bound report is not a fallback and must survive repair."""
    database = await _open_database(tmp_path, "repair-member")
    try:
        await _seed_run(
            database,
            RUN_ID,
            targets=[
                _member_target(MEMBER_ONE_ID, MEMBER_ONE_NAME, "agents/code-generator"),
                _member_target(MEMBER_TWO_ID, MEMBER_TWO_NAME, "skills/codespec"),
            ],
        )
        await AttributionRepository(database).write_probe_and_link(
            ProbeWrite(
                probe_id="probe-member-self",
                workspace_id=WORKSPACE_ID,
                session_id="96000000-0000-4000-8000-000000000001",
                bad_case_id=MEMBER_CASE_ID,
                probe_type="agent",
                probe_object=MEMBER_ONE_NAME,
                object_version="tag:code-generator",
                attribute_type="prompt",
                conclusion="attributed",
                confidence=0.8,
                probe_description="member self case",
                probe_analysis="member self analysis",
                policy_version="candidate-policy/v1",
                attribution_engine="rule-v1",
                created_run_id=RUN_ID,
                created_at=NOW,
                updated_at=NOW,
                evolution_object_id=EVOLUTION_OBJECT_ID,
                member_id=MEMBER_ONE_ID,
            ),
            RUN_ID,
            NOW,
        )
        engine = RecordingEngine()
        report = await (await _service(database, engine)).repair(RUN_ID)
        assert report.matches == ()
        candidates = {
            item.bad_case_id: item
            for item in await EvolutionRunCandidateRepository(database).list(RUN_ID)
        }
        assert candidates[MEMBER_CASE_ID].probe_id == "probe-member-self"
    finally:
        await database.dispose()
