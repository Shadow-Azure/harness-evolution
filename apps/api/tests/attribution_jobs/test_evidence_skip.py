"""Job-level projection of cases skipped for unavailable attribution evidence."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.db.models.jobs import JobRunRecord
from app.service.evolution import attribution_jobs
from app.service.evolution.attribution import (
    AttributionRunProgress,
    AttributionRunSummary,
    AttributionSkippedCase,
)
from app.service.evolution.attribution_failure import AttributionCaseFailure
from app.service.evolution.attribution_jobs import AttributionJobService
from app.service.evolution.prepare import EvolutionPrepareService
from app.utils.time import now_shanghai


def skipped_summary() -> AttributionRunSummary:
    """Build one completed batch with two evidence skips."""
    return AttributionRunSummary(
        processed=3,
        created=1,
        reused=0,
        non_target=0,
        skipped=0,
        evidence_skipped=2,
        evidence_skip_reasons={"UPSTREAM_NOT_AVAILABLE": 1, "SESSION_TREE_UNAVAILABLE": 1},
        evidence_skips=(
            AttributionSkippedCase("bc-1", "UPSTREAM_NOT_AVAILABLE", "trace expired"),
            AttributionSkippedCase("bc-2", "SESSION_TREE_UNAVAILABLE", "tree missing"),
        ),
        evidence_skips_truncated=1,
        context_hash="ctx-hash",
    )


def job_record(result: dict[str, Any]) -> JobRunRecord:
    """Build one terminal attribution job row carrying a result."""
    now = now_shanghai()
    return JobRunRecord(
        id="job-skip",
        kind=attribution_jobs.ATTRIBUTION_JOB_KIND,
        ref_id="run-skip",
        status="completed",
        progress=1.0,
        executor="local",
        external_job_id=None,
        attempt=1,
        payload={"runId": "run-skip", "source": "prepare"},
        result=result,
        error=None,
        created_by=None,
        created_at=now,
        started_at=now,
        finished_at=now,
        updated_at=now,
    )


def test_job_view_reads_the_bounded_skip_observation() -> None:
    """A persisted result restores counts, reason buckets, rows, and truncation."""
    unused = cast(Any, SimpleNamespace())
    service = AttributionJobService(unused, unused, unused, unused, unused)
    result = {
        "processed": 3,
        "created": 1,
        "nonTarget": 0,
        "skipped": 0,
        "failed": 0,
        "evidenceSkipped": 2,
        "evidenceSkipReasons": {"UPSTREAM_NOT_AVAILABLE": 1, "SESSION_TREE_UNAVAILABLE": 1},
        "evidenceSkips": [
            {"badCaseId": "bc-1", "reason": "UPSTREAM_NOT_AVAILABLE", "detail": "trace expired"},
            {"badCaseId": "bc-2", "reason": "SESSION_TREE_UNAVAILABLE", "detail": "tree missing"},
        ],
        "evidenceSkipsTruncated": 1,
        "executor": "local-agent-skill-v1",
        "skillRevision": None,
    }

    view = service._view(job_record(result))

    assert view.observation.evidence_skipped == 2
    assert view.observation.evidence_skip_reasons == {
        "UPSTREAM_NOT_AVAILABLE": 1,
        "SESSION_TREE_UNAVAILABLE": 1,
    }
    assert [item.bad_case_id for item in view.observation.evidence_skips] == ["bc-1", "bc-2"]
    assert view.observation.evidence_skips_truncated == 1


def test_historical_object_level_unattributed_reason_stays_readable() -> None:
    """A result persisted before the object-scope executor keeps its legacy reason."""
    unused = cast(Any, SimpleNamespace())
    service = AttributionJobService(unused, unused, unused, unused, unused)
    result = {
        "processed": 1,
        "created": 0,
        "nonTarget": 0,
        "skipped": 1,
        "failed": 0,
        "evidenceSkipped": 1,
        "evidenceSkipReasons": {"OBJECT_LEVEL_UNATTRIBUTED": 1},
        "evidenceSkips": [
            {
                "badCaseId": "bc-legacy",
                "reason": "OBJECT_LEVEL_UNATTRIBUTED",
                "detail": "object:unknown does not identify one member",
            },
        ],
        "evidenceSkipsTruncated": 0,
        "executor": "local-agent-skill-v1",
        "skillRevision": None,
    }

    view = service._view(job_record(result))

    assert view.observation.evidence_skip_reasons == {"OBJECT_LEVEL_UNATTRIBUTED": 1}
    assert view.observation.evidence_skips[0].reason == "OBJECT_LEVEL_UNATTRIBUTED"


async def test_handle_persists_skip_fields_into_the_job_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The runner summary lands in the durable result with camelCase keys."""
    run = SimpleNamespace(
        id="run-skip",
        control_state="running",
        progress_unit=3,
        cache_enabled=True,
        attribution_engine="local-agent-skill-v1",
        attribution_skill_key="test-skill",
        attribution_skill_revision=1,
    )

    class Runs:
        async def get_run(self, run_id: str) -> object:
            assert run_id == "run-skip"
            return run

    class Candidates:
        def __init__(self) -> None:
            self.cleared: list[tuple[str, tuple[str, ...]]] = []
            self.recorded: list[tuple[str, dict[str, dict[str, Any]]]] = []

        async def clear_attribution_failures(
            self, run_id: str, bad_case_ids: tuple[str, ...]
        ) -> int:
            self.cleared.append((run_id, tuple(bad_case_ids)))
            return len(bad_case_ids)

        async def record_attribution_failures(
            self, run_id: str, failures: dict[str, dict[str, Any]]
        ) -> int:
            self.recorded.append((run_id, dict(failures)))
            return len(failures)

    class Jobs:
        def __init__(self) -> None:
            self.observations: list[dict[str, Any]] = []

        async def update_progress(
            self,
            _job_id: str,
            _progress: float,
            *,
            observation: dict[str, Any],
        ) -> None:
            self.observations.append(dict(observation))

    class Runner:
        async def run(
            self,
            _run: object,
            _candidates: object,
            _cache_enabled: bool,
            *,
            on_progress: Callable[[AttributionRunProgress], Awaitable[None]],
            **_kwargs: object,
        ) -> AttributionRunSummary:
            await on_progress(
                AttributionRunProgress(
                    total=3,
                    completed=3,
                    created=1,
                    evidence_coverage_rate=0.5,
                    context_hash="ctx-hash",
                    evidence_skipped=2,
                    evidence_skip_reasons={
                        "UPSTREAM_NOT_AVAILABLE": 1,
                        "SESSION_TREE_UNAVAILABLE": 1,
                    },
                    evidence_skips=(
                        AttributionSkippedCase("bc-1", "UPSTREAM_NOT_AVAILABLE", "trace expired"),
                        AttributionSkippedCase("bc-2", "SESSION_TREE_UNAVAILABLE", "tree missing"),
                    ),
                    evidence_skips_truncated=1,
                ),
            )
            return skipped_summary()

    async def no_snapshot(*_args: object, **_kwargs: object) -> tuple[object, ...]:
        return ()

    async def no_checkpoint(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(attribution_jobs, "candidate_snapshot", no_snapshot)
    monkeypatch.setattr(attribution_jobs, "checkpoint", no_checkpoint)
    jobs = Jobs()
    candidates = Candidates()
    service = AttributionJobService(
        jobs,  # type: ignore[arg-type]
        Runs(),  # type: ignore[arg-type]
        candidates,  # type: ignore[arg-type]
        SimpleNamespace(),  # type: ignore[arg-type]
        Runner(),  # type: ignore[arg-type]
    )

    result = await service.handle(job_record({}))

    assert result["evidenceSkipped"] == 2
    assert result["evidenceSkipReasons"] == {
        "UPSTREAM_NOT_AVAILABLE": 1,
        "SESSION_TREE_UNAVAILABLE": 1,
    }
    assert result["evidenceSkips"] == [
        {"badCaseId": "bc-1", "reason": "UPSTREAM_NOT_AVAILABLE", "detail": "trace expired"},
        {"badCaseId": "bc-2", "reason": "SESSION_TREE_UNAVAILABLE", "detail": "tree missing"},
    ]
    assert result["evidenceSkipsTruncated"] == 1
    observation = service._view(job_record(dict(result))).observation
    assert observation.evidence_skipped == 2
    assert jobs.observations[0]["evidenceSkipped"] == 2


async def test_prepare_records_one_bounded_attribution_skipped_event() -> None:
    """The prepare event carries only the count, reason buckets, and truncation."""

    class Events:
        def __init__(self) -> None:
            self.calls: list[tuple[str, str, dict[str, Any]]] = []

        async def record(
            self,
            run_id: str,
            event_type: str,
            **kwargs: Any,
        ) -> None:
            self.calls.append((run_id, event_type, dict(kwargs)))

    unused = cast(Any, SimpleNamespace())
    events = Events()
    service = EvolutionPrepareService(
        unused,
        unused,
        unused,
        unused,
        unused,
        unused,
        events=events,
    )
    run = cast(Any, SimpleNamespace(id="run-skip"))

    await service._record_attribution_batches(run, skipped_summary(), "job-skip")

    assert [call[1] for call in events.calls] == ["attribution_created", "attribution_skipped"]
    skipped_event = events.calls[-1][2]
    assert skipped_event["level"] == "warn"
    assert skipped_event["payload"] == {
        "count": 2,
        "reasons": {"UPSTREAM_NOT_AVAILABLE": 1, "SESSION_TREE_UNAVAILABLE": 1},
        "truncated": 1,
    }


def failure_summary() -> AttributionRunSummary:
    """Build one completed batch with a durable timeout failure."""
    return AttributionRunSummary(
        processed=2,
        created=1,
        reused=0,
        non_target=0,
        skipped=0,
        failed=1,
        failures=(
            AttributionCaseFailure(
                bad_case_id="bc-timeout",
                reason="timeout",
                error_type="TimeoutError",
                detail="TimeoutError: attribution timed out after 1200 seconds",
                started_at=now_shanghai(),
                finished_at=now_shanghai(),
                duration_ms=1_200_000,
                member_id="member-1",
                object_name="code-generator",
            ),
        ),
        failure_reasons={"timeout": 1},
        context_hash="ctx-hash",
    )


def test_job_view_restores_bounded_failure_observation() -> None:
    """A persisted result restores failure rows, reason buckets, and truncation."""
    unused = cast(Any, SimpleNamespace())
    service = AttributionJobService(unused, unused, unused, unused, unused)
    result = {
        "processed": 3,
        "created": 1,
        "failed": 2,
        "executor": "local-agent-skill-v1",
        "skillRevision": None,
        "failedCases": [
            {
                "badCaseId": "bc-1",
                "reason": "timeout",
                "errorType": "TimeoutError",
                "detail": "timed out",
                "startedAt": "2026-11-17T09:00:00+08:00",
                "finishedAt": "2026-11-17T09:20:00+08:00",
                "durationMs": 1_200_000,
                "jobId": "job-timeout",
                "attempt": 2,
            },
            {
                "badCaseId": "bc-2",
                "reason": "report_invalid",
                "errorType": "AttributionReportInvalid",
                "detail": "invalid report field",
                "startedAt": "2026-11-17T09:00:00+08:00",
                "finishedAt": "2026-11-17T09:00:01+08:00",
                "durationMs": 1_000,
                "jobId": "job-timeout",
                "attempt": 2,
            },
        ],
        "failureReasons": {"timeout": 1, "report_invalid": 1},
        "failedCasesTruncated": 1,
    }

    view = service._view(job_record(result))

    assert view.observation.failed == 2
    assert [item.bad_case_id for item in view.observation.failed_cases] == ["bc-1", "bc-2"]
    assert view.observation.failure_reasons == {"timeout": 1, "report_invalid": 1}
    assert view.observation.failed_cases_truncated == 1


def test_old_job_result_defaults_to_an_empty_failure_list() -> None:
    """A result written before #828 deserializes with no failure rows."""
    unused = cast(Any, SimpleNamespace())
    service = AttributionJobService(unused, unused, unused, unused, unused)

    view = service._view(job_record({"processed": 1, "created": 1}))

    assert view.observation.failed_cases == []
    assert view.observation.failure_reasons == {}
    assert view.observation.failed_cases_truncated == 0


async def test_handle_persists_failure_cases_with_job_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The runner's failures land in the durable result and candidate JSON."""
    run = SimpleNamespace(
        id="run-failure",
        control_state="running",
        progress_unit=3,
        cache_enabled=True,
        attribution_engine="rule-v1",
        attribution_skill_key=None,
        attribution_skill_revision=None,
    )

    class Runs:
        async def get_run(self, run_id: str) -> object:
            assert run_id == "run-skip"
            return run

    class Jobs:
        async def update_progress(self, *_args: object, **_kwargs: object) -> None:
            return None

    class Candidates:
        def __init__(self) -> None:
            self.recorded: dict[str, dict[str, Any]] = {}

        async def clear_attribution_failures(
            self, _run_id: str, _bad_case_ids: tuple[str, ...]
        ) -> int:
            return 0

        async def record_attribution_failures(
            self, _run_id: str, failures: dict[str, dict[str, Any]]
        ) -> int:
            self.recorded.update(failures)
            return len(failures)

    class Runner:
        async def run(
            self,
            _run: object,
            _candidates: object,
            _cache_enabled: bool,
            **_kwargs: object,
        ) -> AttributionRunSummary:
            return failure_summary()

    async def snapshot(*_args: object, **_kwargs: object) -> tuple[object, ...]:
        return (SimpleNamespace(bad_case_id="bc-timeout"), SimpleNamespace(bad_case_id="bc-ok"))

    async def no_checkpoint(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(attribution_jobs, "candidate_snapshot", snapshot)
    monkeypatch.setattr(attribution_jobs, "checkpoint", no_checkpoint)
    candidates = Candidates()
    service = AttributionJobService(
        Jobs(),  # type: ignore[arg-type]
        Runs(),  # type: ignore[arg-type]
        candidates,  # type: ignore[arg-type]
        SimpleNamespace(),  # type: ignore[arg-type]
        Runner(),  # type: ignore[arg-type]
    )

    result = await service.handle(job_record({}))

    assert result["failed"] == 1
    (case_id, payload) = next(iter(candidates.recorded.items()))
    assert case_id == "bc-timeout"
    assert payload["reason"] == "timeout"
    assert payload["jobId"] == "job-skip"
    assert payload["attempt"] == 1
    observation = service._view(job_record(dict(result))).observation
    assert observation.failed == 1
    assert observation.failure_reasons == {"timeout": 1}
    assert observation.failed_cases[0].bad_case_id == "bc-timeout"
