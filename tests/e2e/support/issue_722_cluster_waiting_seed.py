"""Seed the issue-722 clustering waiting state, or advance it into cluster cards.

Default mode plants one V2 full run ``run-v2-clustering`` whose cursor sits at
unit 4 (attribution done, clustering active) with zero persisted clusters, so
``GET .../steps/clusters`` returns an empty payload and the run detail shows the
clustering waiting panel. ``--advance`` connects to the same database, inserts
the three ``probe_clusters`` rows the clustering stage would have written and
moves the cursor to unit 5, which is what the REST polling on the open page
should pick up without a manual reload.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, insert, select, update

from app.config import Settings
from app.db.crud.fixtures import backfill_legacy_associations
from app.db.factory import create_database
from app.db.models.domain import (
    agents,
    bad_case_analysis,
    bad_cases,
    probe_reports,
    session_families,
    source_records,
)
from app.db.models.evolution import (
    evolution_finals,
    evolution_rounds,
    evolution_run_candidates,
    evolution_runs,
    probe_cluster_probes,
    probe_clusters,
)
from app.db.models.jobs import job_runs
from app.db.models.run_events import evolution_run_events
from app.db.models.users import users
from app.db.models.workspace import DEFAULT_WORKSPACE_ID

BASE = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
RUN_ID = "run-v2-clustering"
SESSION_IDS = tuple(f"v2-wait-session-{index}" for index in range(1, 4))
CASE_IDS = tuple(f"v2-wait-case-{index}" for index in range(1, 4))
PROBE_IDS = tuple(f"v2-wait-probe-{index}" for index in range(1, 4))
CANDIDATE_IDS = tuple(f"v2-wait-candidate-{index}" for index in range(1, 4))
CLUSTER_IDS = (
    "v2-wait-cluster-1",
    "v2-wait-cluster-2",
    "v2-wait-cluster-3",
)
JOB_ID = "job-v2-wait-clusters"
CLUSTER_ALGORITHM = "hybrid-lexical-llm-v1"

PROBES = (
    ("error", "检索索引读取失败", 0.82),
    ("prompt", "输出缺少来源引用", 0.74),
    ("model", "检索结果未去重", 0.66),
)


def _run(*, progress_unit: int, stats: dict[str, Any]) -> dict[str, Any]:
    """Build one deterministic V2 run row with a complete config snapshot."""
    created_at = BASE - timedelta(minutes=30)
    return {
        "id": RUN_ID,
        "workspace_id": DEFAULT_WORKSPACE_ID,
        "title": f"{RUN_ID} 聚类等待态",
        "mode": "full",
        "engine_key": "full",
        "eval_config": {},
        "potential_policy": {"preset": "default"},
        "cache_enabled": True,
        "attribution_engine": "rule-v1",
        "evolution_object_id": None,
        "target_type": "skill",
        "target_name": "deep-research",
        "target_version": "v2.0.0",
        "repo_url": "https://example.invalid/skills.git",
        "sub_dir": "skills/deep-research",
        "validation_project_id": "val-deep-research",
        "test_project_id": "test-deep-research",
        "repo_path": None,
        "base_ref": "v2.0.0",
        "base_commit": "9f3c2a1d8e7b6c5a4f3e2d1c0b9a8f7e6d5c4b3a",
        "branch_name": f"evo/{RUN_ID}",
        "workspace_path": None,
        "remote_name": "origin",
        "push_status": "succeeded",
        "pushed_at": created_at + timedelta(minutes=1),
        "push_error": None,
        "window_from": date(2026, 9, 1),
        "window_to": date(2026, 10, 20),
        "models": ["glm-5.3"],
        "status": "running",
        "blocked_stage": None,
        "retry_attempts": 0,
        "next_retry_at": None,
        "eval_status": "pending",
        "error_stage": None,
        "error_message": None,
        "error_at": None,
        "progress_unit": progress_unit,
        "stats": stats,
        "created_by": None,  # replaced by the admin id inside the transaction
        "created_at": created_at,
        "finished_at": None,
    }


def _base_stats() -> dict[str, Any]:
    """Return the waiting-state stats: attribution ready, clusters missing."""
    return {
        "sessions": 3,
        "versionUnresolvedSessions": 0,
        "badCases": 3,
        "potential": 3,
        "attributed": 3,
        "reused": 0,
        "clusters": 0,
        "byCategory": {"model": 1, "prompt": 1, "error": 1},
        "reportedSessions": 3,
        "skippedSessions": 0,
        "pendingSessions": 0,
        "byReason": {
            "self_report": 2,
            "after_object": 1,
            "both": 0,
            "policy_excluded": 0,
            "order_unknown": 0,
        },
        "sessionRows": [
            {
                "sessionId": session_id,
                "title": f"来源运行 {index}",
                "short": f"来源运行 {index}",
                "objectTriggerAt": (BASE + timedelta(minutes=index)).isoformat(),
                "badCaseCount": 1,
                "potentialCount": 1,
            }
            for index, session_id in enumerate(SESSION_IDS, start=1)
        ],
    }


async def _clear_run(session: Any) -> None:
    """Delete every seeded row so the script stays repeatable."""
    await session.execute(
        delete(evolution_run_events).where(evolution_run_events.c.run_id == RUN_ID),
    )
    await session.execute(
        delete(evolution_finals).where(evolution_finals.c.run_id == RUN_ID),
    )
    await session.execute(
        delete(evolution_rounds).where(evolution_rounds.c.run_id == RUN_ID),
    )
    await session.execute(
        delete(evolution_run_candidates).where(
            evolution_run_candidates.c.run_id == RUN_ID,
        ),
    )
    await session.execute(
        delete(job_runs).where(job_runs.c.id == JOB_ID),
    )
    await session.execute(
        delete(probe_cluster_probes).where(
            probe_cluster_probes.c.probe_cluster_id.in_(CLUSTER_IDS),
        ),
    )
    await session.execute(
        delete(probe_clusters).where(probe_clusters.c.run_id == RUN_ID),
    )
    await session.execute(
        delete(evolution_runs).where(evolution_runs.c.id == RUN_ID),
    )
    await session.execute(
        delete(bad_case_analysis).where(
            bad_case_analysis.c.bad_case_id.in_(CASE_IDS),
        ),
    )
    await session.execute(
        delete(bad_cases).where(bad_cases.c.bad_case_id.in_(CASE_IDS)),
    )
    await session.execute(
        delete(probe_reports).where(probe_reports.c.probe_id.in_(PROBE_IDS)),
    )
    await session.execute(
        delete(agents).where(agents.c.root_session_id.in_(SESSION_IDS)),
    )
    await session.execute(
        delete(session_families).where(session_families.c.id.in_(SESSION_IDS)),
    )
    await session.execute(
        delete(source_records).where(
            source_records.c.root_session_id.in_(SESSION_IDS),
        ),
    )


async def _seed_sources(session: Any) -> None:
    """Insert the three source Sessions with one bad case and probe each."""
    next_source_id = int(
        (
            await session.execute(
                select(func.coalesce(func.max(source_records.c.id), 0)),
            )
        ).scalar_one(),
    )
    source_rows: list[dict[str, Any]] = []
    session_rows: list[dict[str, Any]] = []
    agent_rows: list[dict[str, Any]] = []
    for index, session_id in enumerate(SESSION_IDS, start=1):
        next_source_id += 1
        source_rows.append(
            {
                "id": next_source_id,
                "root_session_id": session_id,
                "agent_id": session_id,
                "kind": "main",
                "source_type": "synthetic",
                "line_count": 1,
                "received_at": BASE,
            },
        )
        session_rows.append(
            {
                "id": session_id,
                "short_title": f"来源运行 {index}",
                "title": f"来源运行 {index}",
                "search_text": f"来源运行 {index}",
                "repo_name": "example/repo",
                "project_path": "/workspace/example",
                "model": "glm-5.3",
                "models": ["glm-5.3"],
                "started_at": BASE,
                "ended_at": BASE,
                "duration_seconds": 1,
                "status": "partial",
                "skill_names": ["deep-research"],
                "user_turns_count": 1,
                "messages_count": 1,
                "tools_count": 0,
                "errors_count": 1,
                "agents_count": 1,
                "tokens_total": 1,
                "source_type": "synthetic",
                "main_record_id": next_source_id,
                "imported_at": BASE,
                "updated_at": BASE,
            },
        )
        agent_rows.append(
            {
                "id": session_id,
                "root_session_id": session_id,
                "parent_agent_id": None,
                "kind": "main",
                "model": "glm-5.3",
                "spawn_depth": 0,
                "transcript_record_id": next_source_id,
                "lines": 1,
                "messages_count": 1,
                "tokens_total": 1,
                "tools_count": 0,
                "errors_count": 1,
                "meta": None,
                "sort_key": 0.0,
            },
        )
    await session.execute(insert(source_records), source_rows)
    await session.execute(insert(session_families), session_rows)
    await session.execute(insert(agents), agent_rows)

    bad_case_rows: list[dict[str, Any]] = []
    probe_rows: list[dict[str, Any]] = []
    analysis_rows: list[dict[str, Any]] = []
    for index, session_id in enumerate(SESSION_IDS, start=1):
        case_id = CASE_IDS[index - 1]
        probe_id = PROBE_IDS[index - 1]
        category, summary, confidence = PROBES[index - 1]
        title = f"v2-wait 用例 {index}：{summary}"
        bad_case_rows.append(
            {
                "bad_case_id": case_id,
                "workspace_id": DEFAULT_WORKSPACE_ID,
                "bad_case_session_id": session_id,
                "bad_case_type": "self",
                "object_name": "deep-research",
                "object_type": "skill",
                "object_version": "v2.0.0",
                "bad_case_agent_id": session_id,
                "title": title,
                "bad_case_description": title,
                "meta_data": {},
                "source": "fixtures",
                "created_at": BASE,
                "updated_at": BASE,
            },
        )
        probe_rows.append(
            {
                "probe_id": probe_id,
                "workspace_id": DEFAULT_WORKSPACE_ID,
                "session_id": session_id,
                "probe_type": "skill",
                "probe_object": "deep-research",
                "object_version": "v2.0.0",
                "attribute_type": category,
                "conclusion": "attributed",
                "confidence": confidence,
                "probe_description": f"{category} 类问题 · {summary}",
                "probe_analysis": f"**确认问题**\n\n- {case_id} {summary}",
                "policy_version": "v1",
                "attribution_engine": "rule-v1",
                "created_run_id": None,
                "last_reused_run_id": None,
                "reused_count": 0,
                "created_at": BASE,
                "updated_at": BASE,
            },
        )
        analysis_rows.append(
            {
                "bad_case_id": case_id,
                "analysis_status": "analyzed_issue",
                "probe_id": probe_id,
                "analysis_result": {"summary": f"{category} 类问题 · {summary}"},
                "updated_at": BASE,
            },
        )
    await session.execute(insert(bad_cases), bad_case_rows)
    await session.execute(insert(probe_reports), probe_rows)
    await session.execute(insert(bad_case_analysis), analysis_rows)


def _candidate_values() -> list[dict[str, Any]]:
    """Return the three included candidates pointing at their probes."""
    return [
        {
            "id": CANDIDATE_IDS[index - 1],
            "run_id": RUN_ID,
            "workspace_id": DEFAULT_WORKSPACE_ID,
            "session_id": session_id,
            "bad_case_id": CASE_IDS[index - 1],
            "object_trigger_agent_id": session_id,
            "object_trigger_event_index": 0,
            "object_trigger_at": BASE,
            "object_type": "skill",
            "object_name": "deep-research",
            "object_revision": "v2.0.0",
            "case_trigger_agent_id": session_id,
            "case_trigger_event_index": 1,
            "case_anchor_kind": None,
            "case_trigger_at": BASE + timedelta(minutes=1),
            "order_state": "comparable",
            "included": True,
            "included_reason": "self_report",
            "probe_id": PROBE_IDS[index - 1],
            "is_cached": False,
            "created_at": BASE,
        }
        for index, session_id in enumerate(SESSION_IDS, start=1)
    ]


async def _seed_waiting(session: Any, admin_id: str) -> None:
    """Insert the run at unit 4 with attribution rows but zero clusters."""
    run = _run(progress_unit=4, stats=_base_stats())
    run["created_by"] = admin_id
    await session.execute(insert(evolution_runs), [run])
    # Candidates carry a run foreign key, so they follow the run row.
    await session.execute(insert(evolution_run_candidates), _candidate_values())
    # Display-only running job row. The API must already be up when this seed
    # runs: jobs.recover only sweeps at startup, so a job written afterwards
    # survives instead of being reclaimed as orphaned.
    await session.execute(
        insert(job_runs).values(
            id=JOB_ID,
            kind="cluster_batch",
            ref_id=RUN_ID,
            status="running",
            progress=0.4,
            executor="local",
            external_job_id=None,
            attempt=1,
            lease_owner=None,
            lease_expires_at=None,
            max_attempts=3,
            cancel_requested=False,
            payload={"runId": RUN_ID, "source": "manual"},
            result=None,
            error=None,
            created_by=admin_id,
            created_at=BASE + timedelta(minutes=2),
            started_at=BASE + timedelta(minutes=2),
            finished_at=None,
            updated_at=BASE + timedelta(minutes=2),
        ),
    )
    await session.execute(
        insert(evolution_run_events),
        [
            {
                "run_id": RUN_ID,
                "workspace_id": DEFAULT_WORKSPACE_ID,
                "seq": 1,
                "event_type": "run_created",
                "level": "info",
                "stage": "step",
                "step_index": 0,
                "cluster_id": None,
                "evolution_round_id": None,
                "job_id": JOB_ID,
                "message": "运行已受理",
                "payload": None,
                "error_type": None,
                "error_message": None,
                "error_detail": None,
                "created_at": BASE,
            },
            {
                "run_id": RUN_ID,
                "workspace_id": DEFAULT_WORKSPACE_ID,
                "seq": 2,
                "event_type": "attribution_created",
                "level": "info",
                "stage": "step",
                "step_index": 3,
                "cluster_id": None,
                "evolution_round_id": None,
                "job_id": JOB_ID,
                "message": "已生成 3 条归因结论",
                "payload": {"durationMs": 800},
                "error_type": None,
                "error_message": None,
                "error_detail": None,
                "created_at": BASE + timedelta(minutes=3),
            },
        ],
    )


async def _seed_clusters(session: Any) -> int:
    """Insert the three clusters a finished clustering stage would persist."""
    await session.execute(
        delete(evolution_run_events).where(
            evolution_run_events.c.run_id == RUN_ID,
            evolution_run_events.c.seq >= 3,
        ),
    )
    cluster_rows = [
        {
            "probe_cluster_id": CLUSTER_IDS[index - 1],
            "run_id": RUN_ID,
            "seq": index,
            "probe_cluster_description": (
                f"{category} 类问题 · {summary} · 1 个 bad case 共同表现"
            ),
            "probe_cluster_type": category,
            "confidence": confidence,
            "impact": 9 - index,
            "severity": 9.2 - index,
            "rank": index,
            "created_at": BASE + timedelta(minutes=5),
        }
        for index, (category, summary, confidence) in enumerate(PROBES, start=1)
    ]
    await session.execute(insert(probe_clusters), cluster_rows)
    await session.execute(
        insert(probe_cluster_probes),
        [
            {"probe_cluster_id": CLUSTER_IDS[index - 1], "probe_id": probe_id}
            for index, probe_id in enumerate(PROBE_IDS, start=1)
        ],
    )
    current = (
        await session.execute(
            select(evolution_runs.c.stats).where(evolution_runs.c.id == RUN_ID),
        )
    ).scalar_one_or_none()
    stats = dict(current) if isinstance(current, dict) else _base_stats()
    stats.update(
        {
            "clusters": len(CLUSTER_IDS),
            "clusterAlgorithm": CLUSTER_ALGORITHM,
            "clusterFailurePolicy": "degrade",
            "clusterDegraded": [],
        },
    )
    await session.execute(
        update(evolution_runs)
        .where(evolution_runs.c.id == RUN_ID)
        .values(progress_unit=5, stats=stats),
    )
    await session.execute(
        insert(evolution_run_events),
        [
            {
                "run_id": RUN_ID,
                "workspace_id": DEFAULT_WORKSPACE_ID,
                "seq": 3,
                "event_type": "clusters_created",
                "level": "info",
                "stage": "cluster",
                "step_index": 4,
                "cluster_id": CLUSTER_IDS[0],
                "evolution_round_id": None,
                "job_id": JOB_ID,
                "message": f"已生成 {len(CLUSTER_IDS)} 个问题簇",
                "payload": {"durationMs": 90},
                "error_type": None,
                "error_message": None,
                "error_detail": None,
                "created_at": BASE + timedelta(minutes=6),
            },
        ],
    )
    return len(cluster_rows)


async def _seed(advance: bool) -> str:
    """Seed the waiting run into the configured database, or advance it."""
    settings = Settings()
    database = create_database(settings)
    await database.start()
    try:
        async with database.transaction() as session:
            admin_id = (
                await session.execute(
                    select(users.c.id).where(users.c.username == "admin"),
                )
            ).scalar_one()
            await _clear_run(session)
            await _seed_sources(session)
            await _seed_waiting(session, admin_id)
            message = f"seeded {RUN_ID} at unit 4 with zero clusters"
            if advance:
                inserted = await _seed_clusters(session)
                message = f"advanced {RUN_ID} to unit 5 with {inserted} clusters"
        await backfill_legacy_associations(database)
        return message
    finally:
        await database.dispose()


def main() -> None:
    """Parse --advance and run the seed against HE_DATA_DIR."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--advance",
        action="store_true",
        help="insert clusters and move the cursor to unit 5",
    )
    args = parser.parse_args()
    message = asyncio.run(_seed(args.advance))
    print(f"[issue-722] {message}", flush=True)


if __name__ == "__main__":
    main()
