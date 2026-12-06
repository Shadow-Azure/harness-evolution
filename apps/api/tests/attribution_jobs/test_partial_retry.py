"""Retry admission and execution for completed partial attribution batches."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy import update

from app.config import DatabaseDialect, Settings
from app.db.crud.attributions import AttributionRepository, EvolutionRunCandidateRepository
from app.db.crud.evolution import EvolutionRepository
from app.db.crud.jobs import JobRepository
from app.db.factory import create_database
from app.db.migrate import upgrade_database
from app.db.models.evolution import EvolutionRunRecord, evolution_runs
from app.db.models.jobs import JobRunRecord
from app.errors import AppError
from app.service.events import EventBus
from app.service.evolution.attribution import (
    AttributionInput,
    AttributionResult,
    AttributionRunner,
)
from app.service.evolution.attribution_failure import (
    AttributionCaseFailure,
    persisted_failure_payloads,
)
from app.service.evolution.attribution_jobs import AttributionJobService
from app.service.jobs import JobRunner
from tests.attribution.support import (
    CASE_ID,
    NOW,
    OTHER_CASE_ID,
    OTHER_RUN_ID,
    RUN_ID,
    Harness,
    potential_case,
    seed_candidate,
    seed_case,
    seed_knowledge_event,
    seed_run,
    seed_session,
)

pytestmark = pytest.mark.asyncio


class RaisingRunner:
    """Fail the batch while carrying one already-classified case failure."""

    def __init__(self, failure: AttributionCaseFailure) -> None:
        """Store the failure the job handler should persist before re-raising."""
        self.failure = failure

    async def run(self, *args: object, **kwargs: object) -> None:
        """Raise a run-level error with the durable failure attached."""
        exc = RuntimeError("batch exploded")
        exc.attribution_failures = (self.failure,)  # type: ignore[attr-defined]
        raise exc


class RecordingEngine:
    """Fail the configured case once, then succeed on the retry."""

    key = "rule-v1"

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.fail_case: str | None = None

    async def attribute(self, item: AttributionInput) -> AttributionResult:
        self.calls.append(item.bad_case_id)
        if self.fail_case == item.bad_case_id:
            raise TimeoutError("attribution timed out after 1200 seconds")
        return AttributionResult(
            conclusion="attributed",
            category="error",
            confidence=0.8,
            reason=f"归因 {item.bad_case_id}",
            reasoning="reasoning",
        )


@pytest_asyncio.fixture
async def retry_harness(
    tmp_path: Path,
) -> AsyncIterator[tuple[Harness, JobRunner, AttributionJobService, RecordingEngine]]:
    """Provide a run with one durable failed case and a live attribution service."""
    database = create_database(
        Settings(
            db_dialect=DatabaseDialect.SQLITE,
            db_url=f"sqlite+aiosqlite:///{tmp_path / 'partial-retry.db'}",
        ),
    )
    await database.start()
    await upgrade_database(database)
    main_agent_id = await seed_session(database)
    await seed_knowledge_event(database, main_agent_id)
    await seed_case(database, CASE_ID, metadata={"error": "ENOENT"})
    await seed_case(database, OTHER_CASE_ID, case_type="discovery")
    await seed_run(database, RUN_ID)
    for case_id in (CASE_ID, OTHER_CASE_ID):
        await seed_candidate(database, RUN_ID, case_id)
    harness = Harness(database=database)
    runs = EvolutionRepository(harness.database)
    candidates = EvolutionRunCandidateRepository(harness.database)
    attributions = AttributionRepository(harness.database)
    engine = RecordingEngine()
    engine.fail_case = OTHER_CASE_ID
    runner = AttributionRunner(attributions, engine_factory=lambda _key: engine)
    jobs = JobRunner(JobRepository(harness.database), EventBus())
    service = AttributionJobService(jobs, runs, candidates, attributions, runner)
    jobs.register_handler("attribution_batch", service.handle, concurrency_limit=1)

    first = await runner.run(
        await _run(runs),
        (potential_case(CASE_ID), potential_case(OTHER_CASE_ID)),
        cache_enabled=True,
    )
    assert first.created == 1
    assert first.failed == 1
    (failure,) = first.failures
    await candidates.record_attribution_failures(
        RUN_ID,
        persisted_failure_payloads(
            (replace(failure, attempt=1, job_id="job-partial"),),
        ),
    )
    async with harness.database.transaction() as session:
        await session.execute(
            update(evolution_runs)
            .where(evolution_runs.c.id == RUN_ID)
            .values(progress_unit=4, status="running", stats={"attributed": 1, "failed": 1}),
        )
    try:
        yield harness, jobs, service, engine
    finally:
        await jobs.close()
        await harness.database.dispose()


async def _run(runs: EvolutionRepository) -> EvolutionRunRecord:
    """Load the shared run snapshot."""
    run = await runs.get_run(RUN_ID)
    assert run is not None
    return run


async def _completed_job(
    jobs: JobRunner,
    *,
    failed: int = 1,
    source: str = "prepare",
) -> JobRunRecord:
    """Insert and complete one partial attribution job row."""
    job = await jobs.repository.insert(
        kind="attribution_batch",
        payload={"runId": RUN_ID, "source": source},
        ref_id=RUN_ID,
        created_by=None,
    )
    assert await jobs.repository.claim(job.id, owner="test") is not None
    assert await jobs.repository.complete(
        job.id,
        {"processed": 2, "created": 1, "failed": failed, "executor": "rule-v1"},
        owner="test",
    )
    completed = await jobs.get(job.id)
    assert completed.status == "completed"
    return completed


async def test_completed_partial_job_submits_a_new_retry_batch(
    retry_harness: tuple[Harness, JobRunner, AttributionJobService, RecordingEngine],
) -> None:
    """A completed failed>0 batch is retryable while the run sits at step 4."""
    harness, jobs, service, engine = retry_harness
    job = await _completed_job(jobs)
    engine.fail_case = None

    view = await service.retry(RUN_ID, job.id)

    assert view.source == "retry"
    assert view.job_id != job.id
    retried = await jobs.wait(view.job_id)
    assert retried.status == "completed", retried.error
    assert engine.calls[-1] == OTHER_CASE_ID
    assert engine.calls.count(CASE_ID) == 1
    candidates = await EvolutionRunCandidateRepository(harness.database).list(RUN_ID)
    assert all(candidate.attribution_failure is None for candidate in candidates)
    run = await EvolutionRepository(harness.database).get_run(RUN_ID)
    assert run is not None
    assert run.stats["failed"] == 0
    assert run.stats["attributed"] == 2


async def test_retry_is_rejected_after_the_run_leaves_step_four(
    retry_harness: tuple[Harness, JobRunner, AttributionJobService, RecordingEngine],
) -> None:
    """Late retries must not inject reports into a run that already clustered."""
    harness, jobs, service, _engine = retry_harness
    job = await _completed_job(jobs)
    async with harness.database.transaction() as session:
        await session.execute(
            update(evolution_runs).where(evolution_runs.c.id == RUN_ID).values(progress_unit=5),
        )

    with pytest.raises(AppError) as refused:
        await service.retry(RUN_ID, job.id)

    assert refused.value.status_code == 409
    assert refused.value.details == {"progressUnit": 5, "reviewPhase": None}


async def test_retry_is_rejected_while_attribution_review_is_open(
    retry_harness: tuple[Harness, JobRunner, AttributionJobService, RecordingEngine],
) -> None:
    """A frozen or open review closes the attribution input set."""
    harness, jobs, service, _engine = retry_harness
    job = await _completed_job(jobs)
    async with harness.database.transaction() as session:
        await session.execute(
            update(evolution_runs)
            .where(evolution_runs.c.id == RUN_ID)
            .values(stats={"attributionReview": {"phase": "frozen"}}),
        )

    with pytest.raises(AppError) as refused:
        await service.retry(RUN_ID, job.id)

    assert refused.value.status_code == 409
    assert refused.value.details is not None
    assert refused.value.details["reviewPhase"] == "frozen"


async def test_completed_job_without_failures_is_not_retryable(
    retry_harness: tuple[Harness, JobRunner, AttributionJobService, RecordingEngine],
) -> None:
    """There is nothing to retry when the completed batch has zero failures."""
    _harness, jobs, service, _engine = retry_harness
    job = await _completed_job(jobs, failed=0)

    with pytest.raises(AppError) as refused:
        await service.retry(RUN_ID, job.id)

    assert refused.value.status_code == 409
    assert refused.value.details == {"jobId": job.id, "failed": 0}


async def test_retry_requires_the_run_to_be_running(
    retry_harness: tuple[Harness, JobRunner, AttributionJobService, RecordingEngine],
) -> None:
    """Paused runs keep the existing control-state conflict."""
    harness, jobs, service, _engine = retry_harness
    job = await _completed_job(jobs)
    async with harness.database.transaction() as session:
        await session.execute(
            update(evolution_runs)
            .where(evolution_runs.c.id == RUN_ID)
            .values(control_state="paused"),
        )

    with pytest.raises(AppError) as refused:
        await service.retry(RUN_ID, job.id)

    assert refused.value.status_code == 409
    assert refused.value.details == {"controlState": "paused"}


async def test_unknown_run_or_foreign_job_keeps_a_404(
    retry_harness: tuple[Harness, JobRunner, AttributionJobService, RecordingEngine],
) -> None:
    """Ownership checks precede retry admission."""
    _harness, jobs, service, _engine = retry_harness
    job = await _completed_job(jobs)

    with pytest.raises(AppError) as wrong_run:
        await service.retry(OTHER_RUN_ID, job.id)
    assert wrong_run.value.status_code == 404

    with pytest.raises(AppError) as missing:
        await service.retry("run-missing", job.id)
    assert missing.value.status_code == 404


async def test_retry_that_still_fails_is_a_completed_partial_job(
    retry_harness: tuple[Harness, JobRunner, AttributionJobService, RecordingEngine],
) -> None:
    """A second timeout keeps the job completed with bounded failure details."""
    harness, jobs, service, _engine = retry_harness
    job = await _completed_job(jobs)

    view = await service.retry(RUN_ID, job.id)
    retried = await jobs.wait(view.job_id)

    assert retried.status == "completed"
    assert retried.error is None
    observation = service.public(retried).observation
    assert observation.failed == 1
    assert observation.failure_reasons == {"timeout": 1}
    assert [item.bad_case_id for item in observation.failed_cases] == [OTHER_CASE_ID]
    assert observation.failed_cases[0].reason == "timeout"
    assert observation.failed_cases_truncated == 0
    candidates = await EvolutionRunCandidateRepository(harness.database).list(RUN_ID)
    failed = next(item for item in candidates if item.bad_case_id == OTHER_CASE_ID)
    assert failed.attribution_failure is not None
    run = await EvolutionRepository(harness.database).get_run(RUN_ID)
    assert run is not None
    assert run.blocked_stage is None


async def test_job_persists_classified_failures_before_batch_error(
    retry_harness: tuple[Harness, JobRunner, AttributionJobService, RecordingEngine],
) -> None:
    """A failed batch still writes the timeout annotation it collected first."""
    harness, jobs, _service, _engine = retry_harness
    failure = AttributionCaseFailure(
        bad_case_id=OTHER_CASE_ID,
        reason="timeout",
        error_type="TimeoutError",
        detail="attribution timed out after 1200 seconds",
        started_at=NOW,
        finished_at=NOW,
        duration_ms=1200,
    )
    candidates = EvolutionRunCandidateRepository(harness.database)
    service = AttributionJobService(
        jobs,
        EvolutionRepository(harness.database),
        candidates,
        AttributionRepository(harness.database),
        RaisingRunner(failure),  # type: ignore[arg-type]
    )
    jobs.register_handler("attribution_batch", service.handle, concurrency_limit=1)

    submission = await jobs.submit(
        kind="attribution_batch",
        payload={"runId": RUN_ID, "source": "manual"},
        ref_id=RUN_ID,
        created_by=None,
    )
    terminal = await jobs.wait(submission.job.id)

    assert terminal.status == "failed"
    rows = await candidates.list(RUN_ID)
    annotated = next(item for item in rows if item.bad_case_id == OTHER_CASE_ID)
    assert annotated.attribution_failure is not None
    assert annotated.attribution_failure["reason"] == "timeout"
    assert annotated.attribution_failure["jobId"] == submission.job.id
