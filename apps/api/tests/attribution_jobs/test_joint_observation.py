"""Job observation carries the joint caliber with self cases included.

The runner counts a joint case regardless of whether its bad case is a self
report or a discovery, so the durable job result and the sanitized observation
must round-trip ``jointCases``/``multiObjectCases``/``unattributedCases``
without ever shrinking the self half of the batch.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.db.models.jobs import JobRunRecord
from app.service.evolution import attribution_jobs
from app.service.evolution.attribution import AttributionRunSummary
from app.service.evolution.attribution_jobs import AttributionJobService
from app.utils.time import now_shanghai


def joint_summary() -> AttributionRunSummary:
    """One batch: a self case stays unattributed and discovery splits two members."""
    return AttributionRunSummary(
        processed=2,
        created=3,
        reused=0,
        non_target=0,
        skipped=0,
        reports=3,
        member_reports=2,
        multi_member_cases=1,
        joint_cases=2,
        multi_object_cases=1,
        unattributed_cases=1,
    )


def joint_result() -> dict[str, Any]:
    """The durable result shape ``AttributionJobService.handle`` persists."""
    return {
        "processed": 2,
        "created": 3,
        "reused": 0,
        "nonTarget": 0,
        "skipped": 0,
        "failed": 0,
        "reports": 3,
        "memberReports": 2,
        "jointCases": 2,
        "multiObjectCases": 1,
        "unattributedCases": 1,
        "executor": "local-agent-skill-v1",
        "skillRevision": None,
    }


def job_record(result: dict[str, Any]) -> JobRunRecord:
    """Build one terminal attribution job row carrying a result."""
    now = now_shanghai()
    return JobRunRecord(
        id="job-joint",
        kind="attribution_batch",
        ref_id="run-joint",
        status="completed",
        progress=1.0,
        executor="local",
        external_job_id=None,
        attempt=1,
        payload={"runId": "run-joint", "source": "prepare"},
        result=result,
        error=None,
        created_by=None,
        created_at=now,
        started_at=now,
        finished_at=now,
        updated_at=now,
    )


def test_view_restores_the_joint_caliber_observation() -> None:
    """A persisted result restores joint, multi-object, and unattributed counts."""
    unused = cast(Any, SimpleNamespace())
    service = AttributionJobService(unused, unused, unused, unused, unused)

    observation = service._view(job_record(joint_result())).observation

    assert observation.joint_cases == 2
    assert observation.multi_object_cases == 1
    assert observation.unattributed_cases == 1
    assert observation.member_reports == 2
    assert observation.reports == 3


async def test_prepare_summary_restores_the_joint_caliber() -> None:
    """``run_for_prepare`` keeps the joint counts the runner published."""
    run = SimpleNamespace(id="run-joint", created_by=None)

    class WaitingJobs:
        async def submit(self, **_kwargs: Any) -> Any:
            return SimpleNamespace(id="job-joint")

        async def wait(self, _job_id: str) -> Any:
            return SimpleNamespace(status="completed", result=joint_result(), error=None)

    class WaitingRuns:
        async def get_run(self, run_id: str) -> Any:
            return SimpleNamespace(
                id=run_id,
                created_by=None,
                control_state="running",
                progress_unit=3,
                stats={},
            )

    unused = cast(Any, SimpleNamespace())
    service = AttributionJobService(
        WaitingJobs(),  # type: ignore[arg-type]
        WaitingRuns(),  # type: ignore[arg-type]
        unused,
        unused,
        unused,
    )

    summary = await service.run_for_prepare(cast(Any, run))

    assert summary.joint_cases == 2
    assert summary.multi_object_cases == 1
    assert summary.unattributed_cases == 1


async def test_handle_persists_joint_caliber_including_self_cases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The runner summary lands in the result with joint counts for both halves."""
    run = SimpleNamespace(
        id="run-joint",
        control_state="running",
        progress_unit=3,
        cache_enabled=True,
        attribution_engine="local-agent-skill-v1",
        attribution_skill_key="test-skill",
        attribution_skill_revision=1,
    )

    class Runs:
        async def get_run(self, run_id: str) -> object:
            assert run_id == "run-joint"
            return run

    class Candidates:
        async def clear_attribution_failures(
            self, _run_id: str, bad_case_ids: tuple[str, ...]
        ) -> int:
            return len(bad_case_ids)

        async def record_attribution_failures(
            self, _run_id: str, failures: dict[str, dict[str, Any]]
        ) -> int:
            return len(failures)

    class Jobs:
        async def update_progress(self, *_args: object, **_kwargs: object) -> None:
            return None

    class Runner:
        async def run(
            self,
            _run: object,
            _candidates: object,
            _cache_enabled: bool,
            **_kwargs: object,
        ) -> AttributionRunSummary:
            return joint_summary()

    async def no_snapshot(*_args: object, **_kwargs: object) -> tuple[object, ...]:
        return ()

    async def no_checkpoint(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(attribution_jobs, "candidate_snapshot", no_snapshot)
    monkeypatch.setattr(attribution_jobs, "checkpoint", no_checkpoint)
    service = AttributionJobService(
        Jobs(),  # type: ignore[arg-type]
        Runs(),  # type: ignore[arg-type]
        Candidates(),  # type: ignore[arg-type]
        SimpleNamespace(),  # type: ignore[arg-type]
        Runner(),  # type: ignore[arg-type]
    )

    result = await service.handle(job_record({}))

    assert result["jointCases"] == 2
    assert result["multiObjectCases"] == 1
    assert result["unattributedCases"] == 1
    assert result["memberReports"] == 2
    observation = service._view(job_record(dict(result))).observation
    assert observation.joint_cases == 2
    assert observation.multi_object_cases == 1
    assert observation.unattributed_cases == 1
