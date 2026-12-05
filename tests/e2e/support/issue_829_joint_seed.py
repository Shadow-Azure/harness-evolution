"""Seed one joint multi-member attribution run for the issue #829 E2E smoke."""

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
)
from app.db.crud.evolution import EvolutionRepository
from app.db.factory import create_database
from app.db.models.evolution import (
    evolution_runs,
    probe_cluster_probes,
    probe_clusters,
)
from app.service.evolution.attribution import (
    AttributionInput,
    AttributionResult,
    AttributionRunner,
    RuleBasedEngine,
)
from app.service.evolution.attribution_contracts import AttributionFinding
from tests.attribution.support import NOW
from tests.attribution.test_object_level_attribution import (
    DISCOVERY_CASE_ID,
    MEMBER_CASE_ID,
    MEMBER_ONE_ID,
    MEMBER_ONE_NAME,
    MEMBER_TWO_ID,
    MEMBER_TWO_NAME,
    _member_target,
    _runner_cases,
    _seed_run,
)

RUN_ID = "run-joint-attribution-smoke"


class JointSeedEngine(RuleBasedEngine):
    """Deterministic engine that returns two joint findings for the smoke run."""

    key = "rule-v1"

    async def attribute(self, item: AttributionInput) -> AttributionResult:
        """Return two member findings for a joint case; delegate everything else."""
        if item.scope != "joint":
            return await super().attribute(item)
        findings = tuple(
            AttributionFinding(
                member_id=member.member_id,
                object_type=member.object_type,
                object_name=member.object_name,
                object_version=member.object_revision or member.object_version,
                role="primary" if index == 0 else "contributing",
                conclusion="attributed",
                category="prompt" if index == 0 else "error",
                problem=f"{member.object_name} 的联合归因问题",
                analysis=f"{member.object_name} 在同一 case 中的证据分析",
                evidence=["event:review:12"],
                confidence=0.8,
            )
            for index, member in enumerate(item.object_members)
        )
        return AttributionResult(
            conclusion="attributed",
            category="prompt",
            confidence=0.8,
            reason="两个成员共同导致该 case",
            reasoning="联合分析说明主因与次因",
            findings=findings,
            case_summary="两个成员共同导致该 case",
            outcome="attributed",
        )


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
            "title": "联合归因冒烟",
            "members": [MEMBER_ONE_NAME, MEMBER_TWO_NAME, MEMBER_ONE_NAME],
            "badCaseCount": 2,
            "potentialCount": 2,
        },
    ]


async def _seed_cluster(
    database,
    run_id: str,
    discovery_probe_id: str,
    member_probe_id: str,
) -> None:
    async with database.transaction() as session:
        await session.execute(
            insert(probe_clusters).values(
                probe_cluster_id=f"cluster-{run_id}",
                run_id=run_id,
                seq=1,
                probe_cluster_description="代码生成检索越界",
                probe_cluster_type="prompt",
                confidence=0.8,
                impact=1.0,
                severity=0.8,
                rank=1,
                member_id=MEMBER_ONE_ID,
                created_at=NOW,
            ),
        )
        for probe_id in (discovery_probe_id, member_probe_id):
            if not probe_id:
                continue
            await session.execute(
                insert(probe_cluster_probes).values(
                    probe_cluster_id=f"cluster-{run_id}",
                    probe_id=probe_id,
                ),
            )


async def _seed_joint_run(database) -> None:
    await _seed_run(database, RUN_ID, targets=_targets())
    run = await EvolutionRepository(database).get_run(RUN_ID)
    assert run is not None
    await AttributionRunner(
        AttributionRepository(database),
        engine_factory=lambda _: JointSeedEngine(),
    ).run(run, _runner_cases(), cache_enabled=True)
    candidates = await EvolutionRunCandidateRepository(database).list(RUN_ID)
    probes = {item.bad_case_id: item.probe_id for item in candidates}
    discovery_probes = [
        record.probe_id
        for record in await AttributionRepository(database).list_run_attributions(RUN_ID)
        if record.bad_case_id == DISCOVERY_CASE_ID
        and record.member_id == MEMBER_ONE_ID
    ]
    await _seed_cluster(
        database,
        RUN_ID,
        discovery_probes[0] if discovery_probes else "",
        probes[MEMBER_CASE_ID] or "",
    )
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
                    "byCategory": {"prompt": 1, "error": 1},
                },
            ),
        )


async def main() -> None:
    """Create the joint smoke run and leave steps 4/5 readable."""
    database = create_database(Settings())
    await database.start()
    try:
        await _seed_joint_run(database)
        print(RUN_ID)
    finally:
        await database.dispose()


if __name__ == "__main__":
    os.environ.setdefault("HE_DB_DIALECT", "sqlite")
    asyncio.run(main())
