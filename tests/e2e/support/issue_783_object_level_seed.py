"""Seed a historical object-report run and a legacy-repair run for issue #783.

Since #867 a two-member run attributes every case jointly and never writes a
new object-scope report. The smoke run therefore models a pre-#867 run: its two
cases carry persisted historical object-scope reports, so the retired read
path (object-level chips in steps 3-4, the object cluster, and the run-card
member chips) stays verifiable exactly as historical runs render today. The
repair run keeps its legacy first-member report, which the repair service
detaches and re-runs jointly under the unconditional-joint rule.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from sqlalchemy import insert, update

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "apps/api"))
sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.db.crud.attributions import (
    AttributionRepository,
    EvolutionRunCandidateRepository,
    ProbeWrite,
)
from app.db.crud.evolution import EvolutionRepository
from app.db.factory import create_database
from app.db.models.evolution import (
    evolution_runs,
    probe_cluster_probes,
    probe_clusters,
)
from app.service.evolution.attribution import (
    AttributionRunner,
    RuleBasedEngine,
)
from app.service.evolution.attribution_contracts import canonical_json_hash
from app.service.evolution.attribution_repair import (
    AttributionRepairService,
)
from tests.attribution.support import NOW
from tests.attribution.test_object_level_attribution import (
    DISCOVERY_CASE_ID,
    MEMBER_CASE_ID,
    MEMBER_ONE_ID,
    MEMBER_ONE_NAME,
    MEMBER_TWO_ID,
    MEMBER_TWO_NAME,
    _create_run,
    _member_target,
    _seed_candidates,
    _seed_run,
)

RUN_ID = "run-object-level-smoke"
REPAIR_RUN_ID = "run-object-level-repair"


def _targets() -> list[dict[str, object]]:
    """Return one agent member and one skill member for the run card chips."""
    agent = _member_target(MEMBER_ONE_ID, MEMBER_ONE_NAME, "agents/code-generator")
    skill = _member_target(MEMBER_TWO_ID, MEMBER_TWO_NAME, "skills/codespec")
    skill["object_type"] = "skill"
    return [agent, skill]


def _session_rows() -> list[dict[str, object]]:
    return [
        {
            "sessionId": "96000000-0000-4000-8000-000000000001",
            "title": "对象级归因冒烟",
            "members": [MEMBER_ONE_NAME, MEMBER_TWO_NAME, MEMBER_ONE_NAME],
            "badCaseCount": 2,
            "potentialCount": 2,
        },
    ]


async def _seed_cluster(database, run_id: str, object_probe_id: str, member_probe_id: str) -> None:
    async with database.transaction() as session:
        await session.execute(
            insert(probe_clusters).values(
                probe_cluster_id=f"cluster-{run_id}",
                run_id=run_id,
                seq=1,
                probe_cluster_description="对象级归因簇",
                probe_cluster_type="prompt",
                confidence=0.8,
                impact=1.0,
                severity=0.8,
                rank=1,
                created_at=NOW,
            ),
        )
        for probe_id in (object_probe_id, member_probe_id):
            await session.execute(
                insert(probe_cluster_probes).values(
                    probe_cluster_id=f"cluster-{run_id}",
                    probe_id=probe_id,
                ),
            )


def _historical_object_probe(case_id: str, probe_id: str) -> ProbeWrite:
    """Build one pre-#867 object-scope report row for the retired read path."""
    return ProbeWrite(
        probe_id=probe_id,
        workspace_id="ws-default",
        session_id="96000000-0000-4000-8000-000000000001",
        bad_case_id=case_id,
        probe_type="agent",
        probe_object=RUN_ID,
        object_version="digest:members",
        attribute_type="prompt",
        conclusion="attributed",
        confidence=0.8,
        probe_description="历史对象级报告：联合改造前的对象级兜底结论",
        probe_analysis="历史对象级分析",
        policy_version="candidate-policy/v1",
        attribution_engine="rule-v1",
        created_run_id=RUN_ID,
        created_at=NOW,
        updated_at=NOW,
        report_payload={"targetScope": "object", "outcome": "attributed"},
        execution_manifest={"scope": "object"},
        execution_manifest_hash=canonical_json_hash({"scope": "object"}),
        member_id=None,
    )


async def _seed_healthy_run(database) -> None:
    await _seed_run(
        database,
        RUN_ID,
        targets=_targets(),
        session_members=[],
    )
    # A pre-#867 run never re-runs: its object-scope reports stay the read
    # path for steps 3-5, and no new report (joint or object) is written here.
    repository = AttributionRepository(database)
    discovery_probe = "probe-historical-object-discovery"
    member_probe = "probe-historical-object-member"
    await repository.write_probe_and_link(
        _historical_object_probe(DISCOVERY_CASE_ID, discovery_probe),
        RUN_ID,
        NOW,
    )
    await repository.write_probe_and_link(
        _historical_object_probe(MEMBER_CASE_ID, member_probe),
        RUN_ID,
        NOW,
    )
    await _seed_cluster(database, RUN_ID, discovery_probe, member_probe)
    async with database.transaction() as session:
        await session.execute(
            update(evolution_runs)
            .where(evolution_runs.c.id == RUN_ID)
            .values(
                status="running",
                progress_unit=5,
                stats={
                    "sessions": 1,
                    "badCases": 2,
                    "potential": 2,
                    "attributed": 2,
                    "clusters": 1,
                    "sessionRows": _session_rows(),
                    "byCategory": {"prompt": 2},
                },
            ),
        )


async def _seed_repair_run(database) -> None:
    await _create_run(
        database,
        REPAIR_RUN_ID,
        targets=_targets(),
        session_members=[],
    )
    await _seed_candidates(database, REPAIR_RUN_ID)
    await AttributionRepository(database).write_probe_and_link(
        ProbeWrite(
            probe_id="probe-repair-first-member",
            workspace_id="ws-default",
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
            created_run_id=REPAIR_RUN_ID,
            created_at=NOW,
            updated_at=NOW,
            member_id=MEMBER_ONE_ID,
        ),
        REPAIR_RUN_ID,
        NOW,
    )
    run = await EvolutionRepository(database).get_run(REPAIR_RUN_ID)
    assert run is not None
    repair = AttributionRepairService(
        EvolutionRepository(database),
        EvolutionRunCandidateRepository(database),
        AttributionRepository(database),
        AttributionRunner(
            AttributionRepository(database),
            engine_factory=lambda _: RuleBasedEngine(),
        ),
    )
    await repair.repair(REPAIR_RUN_ID)
    async with database.transaction() as session:
        await session.execute(
            update(evolution_runs)
            .where(evolution_runs.c.id == REPAIR_RUN_ID)
            .values(
                status="running",
                progress_unit=4,
                stats={
                    "sessions": 1,
                    "badCases": 2,
                    "potential": 2,
                    "attributed": 0,
                    "sessionRows": _session_rows(),
                    "byCategory": {},
                },
            ),
        )


async def main() -> None:
    """Create both smoke runs and leave step 4/5 readable."""
    database = create_database(Settings())
    await database.start()
    try:
        await _seed_healthy_run(database)
        await _seed_repair_run(database)
        print(RUN_ID)
        print(REPAIR_RUN_ID)
    finally:
        await database.dispose()


if __name__ == "__main__":
    os.environ.setdefault("HE_DB_DIALECT", "sqlite")
    asyncio.run(main())
