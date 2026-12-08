"""Seed a partial attribution-failure run for the issue #828 browser smoke.

The run holds two included cases of a two-member evolution object, and since
the unconditional-joint change (#867) both cases run one joint attribution
over the whole frozen member set. One case succeeds and persists one joint
row plus one clusterable row per member finding; the other raises the real
``TimeoutError`` that the provider boundary uses, so the ``AttributionRunner``
records one case-level failure annotation (``member_id=None`` carrying the
frozen member set, never a fabricated per-member fan-out). This script
persists that sanitized annotation, and the run stays at step 4 as a
non-blocked ``running`` run with a completed ``attribution_batch`` job and
the ``attribution_partial`` warn event.
"""

from __future__ import annotations

import asyncio
import os
import sys
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

from sqlalchemy import insert, select, update

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "apps/api"))
sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.db.crud.attributions import (
    AttributionRepository,
    CandidateWrite,
    EvolutionRunCandidateRepository,
)
from app.db.crud.evolution import EvolutionRepository
from app.db.factory import create_database
from app.db.models.domain import session_families
from app.db.models.evolution import evolution_runs
from app.db.models.jobs import job_runs
from app.db.models.run_events import evolution_run_events
from app.service.evolution.attribution import (
    AttributionInput,
    AttributionResult,
    AttributionRunner,
)
from app.service.evolution.attribution_failure import persisted_failure_payloads
from tests.attribution.support import (
    NOW,
    SESSION_ID,
    WORKSPACE_ID,
    potential_case,
    seed_case,
    seed_knowledge_event,
    seed_session,
)
from tests.attribution.test_object_level_attribution import (
    MEMBER_ONE_ID,
    MEMBER_ONE_NAME,
    MEMBER_TWO_ID,
    MEMBER_TWO_NAME,
    RecordingEngine,
    _create_run,
    _member_target,
)

RUN_ID = "run-attribution-partial-smoke"
SUCCESS_CASE_ID = "bc-attribution-partial-success"
FAILED_CASE_ID = "bc-attribution-partial-failure"
JOB_ID = "job-attribution-partial-smoke"
MAIN_AGENT_ID = "agent-m10-03-main"
TIMEOUT_MESSAGE = "attribution timed out after 1200 seconds"


class PartialFailureEngine(RecordingEngine):
    """Deterministic engine that times out on exactly one joint case."""

    async def attribute(self, item: AttributionInput) -> AttributionResult:
        """Record success for the sibling and raise the timeout for the failure.

        Both cases arrive as joint scope: the failure surfaces as one case-level
        failure over the frozen member set, not as a per-member fan-out.
        """
        if item.bad_case_id == FAILED_CASE_ID:
            raise TimeoutError(TIMEOUT_MESSAGE)
        return await super().attribute(item)


def _runner_cases():
    """Return the two included candidates the runner consumes.

    ``member_id`` stays the candidate-stage reporting hint; joint routing
    ignores it as a binding and only forwards it as ``reported_by``.
    """
    return (
        potential_case(
            SUCCESS_CASE_ID,
            bad_case_type="self",
            hit_reason="self_report",
            object_name=MEMBER_ONE_NAME,
            object_type="agent",
            member_id=MEMBER_ONE_ID,
        ),
        potential_case(
            FAILED_CASE_ID,
            bad_case_type="self",
            hit_reason="self_report",
            object_name=MEMBER_TWO_NAME,
            object_type="agent",
            member_id=MEMBER_TWO_ID,
        ),
    )


def _candidate(
    case_id: str,
    member_id: str,
    member_name: str,
) -> CandidateWrite:
    """Build one included candidate snapshot keeping its reporting-member hint."""
    return CandidateWrite(
        id=f"candidate-{RUN_ID}-{case_id}",
        run_id=RUN_ID,
        workspace_id=WORKSPACE_ID,
        session_id=SESSION_ID,
        bad_case_id=case_id,
        order_state="comparable",
        included=True,
        included_reason="self_report",
        created_at=NOW,
        object_trigger_agent_id=MAIN_AGENT_ID,
        object_trigger_event_index=0,
        object_trigger_at=NOW,
        case_trigger_agent_id=MAIN_AGENT_ID,
        case_trigger_event_index=1,
        case_trigger_at=NOW,
        case_anchor_kind="post_process",
        object_type="agent",
        object_name=member_name,
        evolution_object_id=None,
        member_id=member_id,
        source_evidence={"name": member_name, "type": "self"},
    )


async def _run_exists(database) -> bool:
    """Return whether the fixed smoke run already exists for replay safety."""
    async with database.session() as session:
        value = (
            await session.execute(
                select(evolution_runs.c.id).where(evolution_runs.c.id == RUN_ID),
            )
        ).scalar_one_or_none()
    return value is not None


def _run_stats() -> dict[str, object]:
    """Return the persisted V2 stats a partial step-4 run exposes."""
    return {
        "sessions": 1,
        "badCases": 2,
        "potential": 2,
        "attributed": 1,
        "failed": 1,
        "reused": 0,
        "byCategory": {"prompt": 1},
        "sessionRows": [
            {
                "sessionId": SESSION_ID,
                "title": "归因部分失败冒烟",
                "members": [MEMBER_ONE_NAME, MEMBER_TWO_NAME],
                "badCaseCount": 2,
                "potentialCount": 2,
            },
        ],
    }


def _job_result(failure_payload: dict[str, object]) -> dict[str, object]:
    """Return the completed attribution_batch result with one failed case.

    Counters follow the joint caliber (#867): the successful joint case writes
    one joint row plus one row per member finding, so ``reports`` counts all
    three rows while ``jointCases`` counts completed joint executions only.
    """
    return {
        "total": 4,
        "completed": 4,
        "processed": 2,
        "created": 3,
        "reused": 0,
        "nonTarget": 0,
        "skipped": 0,
        "failed": 1,
        "averageLatencyMs": 1200.0,
        "p95LatencyMs": 1200.0,
        "tokenCount": 3,
        "warningCount": 0,
        "evidenceCoverageRate": 0.0,
        "executor": "rule-v1",
        "skillRevision": None,
        "contextHash": None,
        "evidenceSkipped": 0,
        "evidenceSkipReasons": {},
        "evidenceSkips": [],
        "evidenceSkipsTruncated": 0,
        "objectLevelAttributed": 0,
        "objectLevelSkipped": 0,
        "reports": 3,
        "memberReports": 2,
        "jointCases": 1,
        "multiObjectCases": 1,
        "unattributedCases": 0,
        "failedCases": [failure_payload],
        "failureReasons": {"timeout": 1},
        "failedCasesTruncated": 0,
    }


async def _seed(database) -> None:
    """Create the fixed run, its two cases, the failure annotation, job, and event."""
    main_agent_id = await seed_session(database)
    # The attribution helper seeds a completed fixture session; the formal
    # Session read path speaks the ok/partial/fail vocabulary.
    async with database.transaction() as session:
        await session.execute(
            update(session_families)
            .where(session_families.c.id == SESSION_ID)
            .values(status="ok"),
        )
    await seed_knowledge_event(database, main_agent_id)
    await seed_case(
        database,
        SUCCESS_CASE_ID,
        case_type="self",
        object_name=MEMBER_ONE_NAME,
        object_type="agent",
        title="归因成功成员 case",
    )
    await seed_case(
        database,
        FAILED_CASE_ID,
        case_type="self",
        object_name=MEMBER_TWO_NAME,
        object_type="agent",
        title="归因超时成员 case",
    )
    await _create_run(
        database,
        RUN_ID,
        targets=[
            _member_target(MEMBER_ONE_ID, MEMBER_ONE_NAME, "agents/code-generator"),
            _member_target(MEMBER_TWO_ID, MEMBER_TWO_NAME, "skills/codespec"),
        ],
    )
    await EvolutionRunCandidateRepository(database).upsert_many(
        (
            _candidate(SUCCESS_CASE_ID, MEMBER_ONE_ID, MEMBER_ONE_NAME),
            _candidate(FAILED_CASE_ID, MEMBER_TWO_ID, MEMBER_TWO_NAME),
        ),
    )

    run = await EvolutionRepository(database).get_run(RUN_ID)
    assert run is not None
    clock = [NOW]

    def tick():
        """Advance the injected clock one second per runner observation."""
        clock[0] = clock[0] + timedelta(seconds=1)
        return clock[0]

    engine = PartialFailureEngine()
    summary = await AttributionRunner(
        AttributionRepository(database),
        engine_factory=lambda _: engine,
        now=tick,
    ).run(run, _runner_cases(), cache_enabled=True)
    # Both cases route joint (#867): the success case persists one joint row
    # plus one row per member finding, the failure stays one case-level fact.
    assert summary.processed == 2, summary
    assert summary.created == 3, summary
    assert summary.failed == 1, summary
    assert summary.reports == 3, summary
    assert summary.member_reports == 2, summary
    assert summary.joint_cases == 1, summary
    assert summary.multi_object_cases == 1, summary
    (failure,) = summary.failures
    assert failure.bad_case_id == FAILED_CASE_ID, failure
    assert failure.reason == "timeout", failure
    assert failure.member_id is None, failure
    assert failure.member_ids == (MEMBER_ONE_ID, MEMBER_TWO_ID), failure

    failures = persisted_failure_payloads(
        (replace(failure, job_id=JOB_ID, attempt=1),),
    )
    await EvolutionRunCandidateRepository(database).record_attribution_failures(
        RUN_ID,
        failures,
    )
    failure_payload = failures[FAILED_CASE_ID]

    async with database.transaction() as session:
        await session.execute(
            update(evolution_runs)
            .where(evolution_runs.c.id == RUN_ID)
            .values(
                status="running",
                control_state="running",
                progress_unit=4,
                stats=_run_stats(),
                error_stage=None,
                error_message=None,
                error_at=None,
            ),
        )

    async with database.transaction() as session:
        await session.execute(
            insert(job_runs).values(
                id=JOB_ID,
                kind="attribution_batch",
                ref_id=RUN_ID,
                status="completed",
                progress=1.0,
                executor="local",
                external_job_id=None,
                attempt=1,
                payload={"runId": RUN_ID, "source": "prepare"},
                result=_job_result(failure_payload),
                error=None,
                max_attempts=3,
                cancel_requested=False,
                created_by=None,
                created_at=NOW,
                started_at=NOW + timedelta(seconds=1),
                finished_at=NOW + timedelta(seconds=3),
                updated_at=NOW + timedelta(seconds=3),
            ),
        )
        await session.execute(
            insert(evolution_run_events).values(
                run_id=RUN_ID,
                workspace_id=WORKSPACE_ID,
                seq=1,
                event_type="attribution_partial",
                level="warn",
                stage="prepare",
                step_index=3,
                cluster_id=None,
                evolution_round_id=None,
                job_id=JOB_ID,
                message="归因失败 1 个，保留其他报告并继续",
                payload={"count": 1, "reasons": {"timeout": 1}, "truncated": False},
                error_type=None,
                error_message=None,
                error_detail=None,
                created_at=NOW + timedelta(seconds=2),
            ),
        )


async def main() -> None:
    """Seed the fixed run once and print its identifiers."""
    database = create_database(Settings())
    await database.start()
    try:
        if await _run_exists(database):
            print(RUN_ID)
            print(FAILED_CASE_ID)
            return
        await _seed(database)
        print(RUN_ID)
        print(FAILED_CASE_ID)
    finally:
        await database.dispose()


if __name__ == "__main__":
    os.environ.setdefault("HE_DB_DIALECT", "sqlite")
    asyncio.run(main())
