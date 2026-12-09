"""Seed a step-4 attribution layout run for the issue #833 browser smoke.

The run deliberately covers one row shape per case: a joint-attributed case
(findings expand inside the joint row), a failed case that also carries a
historical object-scope report with an intentionally long description, and a
case without any report. Since #867 both included cases run one joint
attribution over the two frozen members: the success case persists one joint
row, the failure raises the real ``TimeoutError`` and records one case-level
annotation over the frozen member set. The historical object row keeps the
clamped-description layout exercisable without a live provider.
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
    ProbeWrite,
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
from app.service.evolution.attribution_contracts import canonical_json_hash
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

RUN_ID = "run-step4-layout-smoke"
MULTI_CASE_ID = "bc-step4-multi"
FAILED_CASE_ID = "bc-step4-failure"
SKIPPED_CASE_ID = "bc-step4-skipped"
JOB_ID = "job-step4-layout-smoke"
HISTORICAL_PROBE_ID = "probe-step4-historical-object"
TIMEOUT_MESSAGE = "attribution timed out after 1200 seconds"
LONG_DESCRIPTION = (
    "报告确认检索索引在上下文拼接之前已经越界，并且同一次调用里的证据链没有覆盖快照字段；"
    "分析同时指出成员在错误分支上重复读取索引，导致后续输出与用户问题偏移。"
    "问题定位：失败发生在参数校验阶段，模型把上游返回的可选字段当成必填字段，导致后续调用全部提前退出；"
    "复核轨迹可见，模型先读取了接口说明，但没有把「可选」与「缺省」的差别写进中间结论，随后连续三次用同一个错误假设重试。"
    "每次重试都只补充了日志，没有重新核对契约；改进方向是在工具返回结构变化时先做字段级对比，把差异写进任务上下文，"
    "并在重试前记录上一次假设与失败证据，避免重复同一路径。"
) * 2


class LayoutEngine(RecordingEngine):
    """Deterministic engine that times out on exactly one joint case."""

    async def attribute(self, item: AttributionInput) -> AttributionResult:
        """Record the multi-member report and raise the timeout for the failure."""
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
            MULTI_CASE_ID,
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
    *,
    member_id: str | None,
    member_name: str | None,
    included_reason: str = "self_report",
) -> CandidateWrite:
    """Build one included candidate snapshot."""
    return CandidateWrite(
        id=f"candidate-{RUN_ID}-{case_id}",
        run_id=RUN_ID,
        workspace_id=WORKSPACE_ID,
        session_id=SESSION_ID,
        bad_case_id=case_id,
        order_state="comparable",
        included=True,
        included_reason=included_reason,
        created_at=NOW,
        object_trigger_agent_id="agent-m10-03-main",
        object_trigger_event_index=0,
        object_trigger_at=NOW,
        case_trigger_agent_id="agent-m10-03-main",
        case_trigger_event_index=1,
        case_trigger_at=NOW,
        case_anchor_kind="post_process",
        object_type="agent",
        object_name=member_name,
        evolution_object_id=None,
        member_id=member_id,
        source_evidence={"name": member_name, "type": "self"} if member_name else None,
    )


def _run_stats() -> dict[str, object]:
    """Return the persisted V2 stats the step-4 run exposes."""
    return {
        "sessions": 1,
        "badCases": 3,
        "potential": 3,
        "attributed": 3,
        "failed": 1,
        "reused": 0,
        "byCategory": {"prompt": 3},
        "sessionRows": [
            {
                "sessionId": SESSION_ID,
                "title": "第 4 步布局冒烟",
                "members": [MEMBER_ONE_NAME, MEMBER_TWO_NAME],
                "badCaseCount": 3,
                "potentialCount": 3,
            },
        ],
    }


async def _run_exists(database) -> bool:
    """Return whether the fixed smoke run already exists for replay safety."""
    async with database.session() as session:
        value = (
            await session.execute(
                select(evolution_runs.c.id).where(evolution_runs.c.id == RUN_ID),
            )
        ).scalar_one_or_none()
    return value is not None


async def _seed(database) -> None:
    """Create the fixed run, its three cases and the failure annotation."""
    main_agent_id = await seed_session(database)
    async with database.transaction() as session:
        await session.execute(
            update(session_families)
            .where(session_families.c.id == SESSION_ID)
            .values(status="ok"),
        )
    await seed_knowledge_event(database, main_agent_id)
    await seed_case(
        database,
        MULTI_CASE_ID,
        case_type="self",
        object_name=MEMBER_ONE_NAME,
        object_type="agent",
        title="多成员联合 case",
    )
    await seed_case(
        database,
        FAILED_CASE_ID,
        case_type="self",
        object_name=MEMBER_TWO_NAME,
        object_type="agent",
        title="归因超时成员 case",
    )
    await seed_case(
        database,
        SKIPPED_CASE_ID,
        case_type="discovery",
        object_name="external-agent",
        object_type="agent",
        title="无归因报告的对象级 case",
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
            _candidate(
                MULTI_CASE_ID,
                member_id=MEMBER_ONE_ID,
                member_name=MEMBER_ONE_NAME,
            ),
            _candidate(
                FAILED_CASE_ID,
                member_id=MEMBER_TWO_ID,
                member_name=MEMBER_TWO_NAME,
            ),
            _candidate(
                SKIPPED_CASE_ID,
                member_id=None,
                member_name="external-agent",
                included_reason="after_object",
            ),
        ),
    )

    run = await EvolutionRepository(database).get_run(RUN_ID)
    assert run is not None
    clock = [NOW]

    def tick():
        """Advance the injected clock one second per runner observation."""
        clock[0] = clock[0] + timedelta(seconds=1)
        return clock[0]

    engine = LayoutEngine()
    summary = await AttributionRunner(
        AttributionRepository(database),
        engine_factory=lambda _: engine,
        now=tick,
    ).run(run, _runner_cases(), cache_enabled=True)
    assert summary.processed == 2, summary
    assert summary.created == 3, summary
    assert summary.reports == 3, summary
    assert summary.member_reports == 2, summary
    assert summary.joint_cases == 1, summary
    assert summary.multi_object_cases == 1, summary
    assert summary.failed == 1, summary
    (failure,) = summary.failures
    assert failure.bad_case_id == FAILED_CASE_ID, failure
    assert failure.member_id is None, failure
    assert failure.member_ids == (MEMBER_ONE_ID, MEMBER_TWO_ID), failure

    failures = persisted_failure_payloads(
        (replace(failure, job_id=JOB_ID, attempt=1),),
    )
    await EvolutionRunCandidateRepository(database).record_attribution_failures(
        RUN_ID,
        failures,
    )
    # The failed case keeps one historical object-scope report from a pre-#867
    # pass; its long description drives the clamped-description layout while
    # the fresh joint failure renders next to it as its own row.
    await AttributionRepository(database).write_probe_and_link(
        ProbeWrite(
            probe_id=HISTORICAL_PROBE_ID,
            workspace_id=WORKSPACE_ID,
            session_id=SESSION_ID,
            bad_case_id=FAILED_CASE_ID,
            probe_type="agent",
            probe_object=RUN_ID,
            object_version="digest:members",
            attribute_type="prompt",
            conclusion="attributed",
            confidence=0.77,
            probe_description=LONG_DESCRIPTION,
            probe_analysis="历史对象级报告：提示词缺少快照字段约束。",
            policy_version="v2",
            attribution_engine="rule-v1",
            created_run_id=RUN_ID,
            created_at=NOW,
            updated_at=NOW,
            report_payload={"targetScope": "object", "outcome": "attributed"},
            execution_manifest={"scope": "object"},
            execution_manifest_hash=canonical_json_hash({"scope": "object"}),
            member_id=None,
        ),
        RUN_ID,
        NOW,
    )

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

    failure_payload = failures[FAILED_CASE_ID]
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
                result={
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
                    "evidenceCoverageRate": 1.0,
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
                },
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
            print(MULTI_CASE_ID)
            return
        await _seed(database)
        print(RUN_ID)
        print(MULTI_CASE_ID)
    finally:
        await database.dispose()


if __name__ == "__main__":
    os.environ.setdefault("HE_DB_DIALECT", "sqlite")
    asyncio.run(main())
