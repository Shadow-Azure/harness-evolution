"""Runner cache reuse, cache-off rewrites, resume, and evidence plumbing."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime

import pytest
from sqlalchemy import func, select, update

from app.db.base import Database
from app.db.crud.attributions import (
    AttributionRepository,
    EvolutionRunCandidateRepository,
    ProbeWrite,
)
from app.db.crud.evolution import EvolutionRepository
from app.db.models.domain import bad_cases, probe_reports
from app.db.models.evolution import (
    EvolutionRunCandidateRecord,
    EvolutionRunRecord,
    evolution_runs,
)
from app.service.evolution import local_attribution
from app.service.evolution.attribution import (
    AttributionEvidenceUnavailable,
    AttributionInput,
    AttributionResult,
    AttributionRunner,
    AttributionRunProgress,
    AttributionSkillSnapshot,
)
from app.service.evolution.attribution_contracts import default_execution_manifest
from app.service.evolution.engine.contracts import ConfigError, RunBlocked
from app.utils.time import SHANGHAI
from tests.attribution.support import (
    CASE_ID,
    KNOWLEDGE_DOCUMENT_ID,
    ORPHAN_CASE_ID,
    OTHER_CASE_ID,
    OTHER_RUN_ID,
    RUN_ID,
    SESSION_ID,
    TARGET_REVISION,
    Harness,
    potential_case,
    seed_candidate,
    seed_case,
)


class CountingEngine:
    """Deterministic test engine that also counts calls."""

    key = "rule-v1"

    def __init__(self, *, fail_on_call: int | None = None) -> None:
        self.calls: list[str] = []
        self._fail_on_call = fail_on_call

    async def attribute(self, item: AttributionInput) -> AttributionResult:
        """Return a distinctive result or fail on the configured call."""
        self.calls.append(item.bad_case_id)
        if self._fail_on_call is not None and len(self.calls) == self._fail_on_call:
            raise RuntimeError("synthetic engine failure")
        if item.bad_case_id == OTHER_CASE_ID and "error" not in item.metadata:
            return AttributionResult(
                conclusion="non_target",
                category=None,
                confidence=0.7,
                reason="非该对象问题：证据不足",  # noqa: RUF001
                reasoning="证据不足，不进簇",  # noqa: RUF001
            )
        return AttributionResult(
            conclusion="attributed",
            category="error",
            confidence=0.8,
            reason=f"第 {len(self.calls)} 次归因",
            reasoning="reasoning",
            token_count=7,
        )


async def load_run(database: Database, run_id: str = RUN_ID) -> EvolutionRunRecord:
    """Load one seeded run through the production repository."""
    run = await EvolutionRepository(database).get_run(run_id)
    assert run is not None
    return run


async def probe_count(database: Database) -> int:
    """Count probe rows to detect duplicate cache writes."""
    async with database.session() as session:
        return int(
            (await session.execute(select(func.count()).select_from(probe_reports))).scalar_one(),
        )


async def candidate(
    database: Database,
    run_id: str,
    case_id: str = CASE_ID,
) -> EvolutionRunCandidateRecord:
    """Return the one candidate snapshot of a run and case."""
    records = await EvolutionRunCandidateRepository(database).list(run_id)
    return next(record for record in records if record.bad_case_id == case_id)


def runner_cache_key(case_id: str = CASE_ID) -> str:
    """Return the V2 manifest cache identity for one seeded candidate."""
    item = potential_case(case_id)
    return default_execution_manifest(
        workspace_id="ws-default",
        bad_case_id=case_id,
        target_type="skill",
        target_name="deep-research",
        target_version=TARGET_REVISION,
        policy_version="v1",
        engine="rule-v1",
        session_id=item.session_id,
        hit_reason=item.hit_reason,
        order_state=item.order_state,
        object_trigger_at=item.object_trigger.triggered_at,
        case_trigger_at=(item.case_trigger.triggered_at if item.case_trigger is not None else None),
    ).content_hash


async def test_runner_writes_revision_scoped_probe_and_candidate(
    attribution_harness: Harness,
    attribution_repository: AttributionRepository,
) -> None:
    """The first run writes one probe per included case and links the candidates."""
    run = await load_run(attribution_harness.database)
    engine = CountingEngine()
    runner = AttributionRunner(
        attribution_repository,
        engine_factory=lambda key: engine,
    )
    progress_rows = []

    async def observe(progress: AttributionRunProgress) -> None:
        progress_rows.append((progress.completed, progress.total))
        if progress.completed == 0:
            assert not engine.calls

    summary = await runner.run(
        run,
        (potential_case(), potential_case(OTHER_CASE_ID)),
        cache_enabled=True,
        on_progress=observe,
    )

    assert progress_rows == [(0, 2), (1, 2), (2, 2)]
    assert summary.processed == 2
    assert summary.created == 2
    assert summary.reused == 0
    assert summary.non_target == 1
    assert summary.skipped == 0
    assert summary.token_count == 7
    assert summary.context_hash is not None
    first = await attribution_repository.get_probe_by_cache_key(
        runner_cache_key(),
    )
    assert first is not None
    assert first.created_run_id == RUN_ID
    assert first.conclusion == "attributed"
    assert first.report_schema_version == "probe-report/v2"
    assert first.report_payload is not None
    assert first.execution_manifest_hash == first.cache_key
    linked = await attribution_repository.linked_probe_ids(RUN_ID)
    assert set(linked) == {CASE_ID, OTHER_CASE_ID}
    assert linked[CASE_ID] == first.probe_id
    assert await probe_count(attribution_harness.database) == 2


async def test_second_run_reuses_the_cache_and_counts_once(
    attribution_harness: Harness,
    attribution_repository: AttributionRepository,
) -> None:
    """A different run with the same case reuses the probe and marks is_cached."""
    first_run = await load_run(attribution_harness.database)
    runner = AttributionRunner(attribution_repository)
    await runner.run(first_run, (potential_case(),), cache_enabled=True)

    second_run = await load_run(attribution_harness.database, OTHER_RUN_ID)
    summary = await runner.run(second_run, (potential_case(),), cache_enabled=True)

    assert summary.reused == 1
    assert summary.created == 0
    cached = await attribution_repository.get_probe_by_cache_key(
        runner_cache_key(),
    )
    assert cached is not None
    assert cached.reused_count == 1
    assert cached.last_reused_run_id == OTHER_RUN_ID
    record = await candidate(attribution_harness.database, OTHER_RUN_ID)
    assert record.probe_id == cached.probe_id
    assert record.is_cached is True


async def test_rerunning_the_same_run_skips_already_linked_candidates(
    attribution_harness: Harness,
    attribution_repository: AttributionRepository,
) -> None:
    """Resume never recomputes or recounts a candidate that already has a probe."""
    run = await load_run(attribution_harness.database)
    engine = CountingEngine()
    runner = AttributionRunner(
        attribution_repository,
        engine_factory=lambda key: engine,
    )
    await runner.run(run, (potential_case(),), cache_enabled=True)

    summary = await runner.run(run, (potential_case(),), cache_enabled=True)

    assert summary.skipped == 1
    assert summary.created == 0
    assert summary.reused == 0
    assert engine.calls == [CASE_ID]


async def test_cache_off_recomputes_and_overwrites_the_same_key(
    attribution_harness: Harness,
    attribution_repository: AttributionRepository,
) -> None:
    """Disabling the cache refreshes the probe row instead of appending history."""
    first_run = await load_run(attribution_harness.database)
    engine = CountingEngine()
    runner = AttributionRunner(
        attribution_repository,
        engine_factory=lambda key: engine,
    )
    await runner.run(first_run, (potential_case(),), cache_enabled=True)

    where = probe_reports.c.session_id == SESSION_ID
    async with attribution_harness.database.session() as session:
        first_updated_at: datetime = (
            await session.execute(select(probe_reports.c.updated_at).where(where))
        ).scalar_one()

    second_run = await load_run(attribution_harness.database, OTHER_RUN_ID)
    runner_off = AttributionRunner(
        attribution_repository,
        engine_factory=lambda key: engine,
    )
    summary = await runner_off.run(second_run, (potential_case(),), cache_enabled=False)

    assert summary.reused == 0
    assert summary.created == 1
    async with attribution_harness.database.session() as session:
        rows = (await session.execute(select(probe_reports).where(where))).mappings().all()
    assert len(rows) == 1
    row = dict(rows[0])
    assert row["created_run_id"] == OTHER_RUN_ID
    assert row["reused_count"] == 0
    assert row["probe_description"] == "第 2 次归因"
    assert row["updated_at"] != first_updated_at
    record = await candidate(attribution_harness.database, OTHER_RUN_ID)
    assert record.is_cached is False


async def test_engine_failure_is_recorded_per_case_and_resume_only_fills_the_rest(
    attribution_harness: Harness,
    attribution_repository: AttributionRepository,
) -> None:
    """One failed member is a durable case failure; the batch keeps going."""
    run = await load_run(attribution_harness.database)
    failing = CountingEngine(fail_on_call=2)
    runner = AttributionRunner(
        attribution_repository,
        engine_factory=lambda key: failing,
    )

    summary = await runner.run(
        run,
        (potential_case(), potential_case(OTHER_CASE_ID)),
        cache_enabled=True,
    )

    assert summary.created == 1
    assert summary.failed == 1
    assert summary.failure_reasons == {"unknown": 1}
    (failure,) = summary.failures
    assert (failure.bad_case_id, failure.reason, failure.error_type) == (
        OTHER_CASE_ID,
        "unknown",
        "RuntimeError",
    )
    assert failure.detail
    assert failure.started_at <= failure.finished_at
    linked = await attribution_repository.linked_probe_ids(RUN_ID)
    assert set(linked) == {CASE_ID}
    async with attribution_harness.database.session() as session:
        first_updated_at: datetime = (
            await session.execute(
                select(probe_reports.c.updated_at).where(
                    probe_reports.c.probe_id == linked[CASE_ID],
                ),
            )
        ).scalar_one()

    resume = CountingEngine()
    resumed_runner = AttributionRunner(
        attribution_repository,
        engine_factory=lambda key: resume,
        now=lambda: datetime(2026, 11, 17, 11, 0, tzinfo=SHANGHAI),
    )
    resumed = await resumed_runner.run(
        run,
        (potential_case(), potential_case(OTHER_CASE_ID)),
        cache_enabled=True,
    )

    assert resumed.skipped == 1
    assert resumed.created == 1
    assert resumed.failed == 0
    assert resumed.failures == ()
    assert resume.calls == [OTHER_CASE_ID]
    async with attribution_harness.database.session() as session:
        unchanged: datetime = (
            await session.execute(
                select(probe_reports.c.updated_at).where(
                    probe_reports.c.probe_id == linked[CASE_ID],
                ),
            )
        ).scalar_one()
    assert unchanged == first_updated_at
    resumed_links = await attribution_repository.linked_probe_ids(RUN_ID)
    assert len(resumed_links) == 2
    assert resumed_links[CASE_ID] == linked[CASE_ID]


async def test_non_target_is_persisted_but_not_clusterable(
    attribution_harness: Harness,
    attribution_repository: AttributionRepository,
) -> None:
    """A non-target conclusion stays visible and stays out of the cluster input."""
    run = await load_run(attribution_harness.database)
    engine = CountingEngine()
    runner = AttributionRunner(
        attribution_repository,
        engine_factory=lambda key: engine,
    )
    summary = await runner.run(run, (potential_case(OTHER_CASE_ID),), cache_enabled=True)

    assert summary.non_target == 1
    records = await attribution_repository.list_attributions(OTHER_CASE_ID)
    assert len(records) == 1
    assert records[0].conclusion == "non_target"
    assert records[0].attribute_type is None
    assert await attribution_repository.list_clusterable_probe_ids(RUN_ID) == ()


async def test_rule_engine_receives_knowledge_evidence(
    attribution_harness: Harness,
    attribution_repository: AttributionRepository,
) -> None:
    """The runner batches knowledge document triggers into the pure engine input."""
    run = await load_run(attribution_harness.database)
    runner = AttributionRunner(attribution_repository)
    await runner.run(run, (potential_case(),), cache_enabled=True)

    records = await attribution_repository.list_attributions(CASE_ID)
    assert len(records) == 1
    assert KNOWLEDGE_DOCUMENT_ID in records[0].probe_analysis
    assert "/kb/retrieval.md" in records[0].probe_analysis


async def test_rule_engine_scores_evidence_completeness_from_persisted_rows(
    attribution_harness: Harness,
    attribution_repository: AttributionRepository,
) -> None:
    """The runner joins case identity and version proof before scoring confidence."""
    run = await load_run(attribution_harness.database)
    await AttributionRunner(attribution_repository).run(
        run,
        (potential_case(),),
        cache_enabled=True,
    )

    (cached,) = await attribution_repository.list_attributions(CASE_ID)
    assert cached.confidence == pytest.approx(0.9)


async def test_rule_engine_matches_a_bare_body_hash_against_a_digest_revision(
    attribution_harness: Harness,
    attribution_repository: AttributionRepository,
) -> None:
    """A content-resolved run accepts a case that records the bare body hash."""
    digest = "b" * 64
    async with attribution_harness.database.transaction() as session:
        await session.execute(
            update(evolution_runs)
            .where(evolution_runs.c.id == OTHER_RUN_ID)
            .values(target_revision=f"digest:{digest}"),
        )
        await session.execute(
            update(bad_cases)
            .where(bad_cases.c.bad_case_id == CASE_ID)
            .values(object_version=digest),
        )

    run = await load_run(attribution_harness.database, OTHER_RUN_ID)
    await AttributionRunner(attribution_repository).run(
        run,
        (potential_case(),),
        cache_enabled=True,
    )

    (cached,) = await attribution_repository.list_attributions(CASE_ID)
    assert cached.confidence == pytest.approx(0.9)


async def test_excluded_candidates_are_not_attributed(
    attribution_harness: Harness,
    attribution_repository: AttributionRepository,
) -> None:
    """Policy-excluded rows stay as candidates only; they get no probe."""
    run = await load_run(attribution_harness.database)
    summary = await AttributionRunner(attribution_repository).run(
        run,
        (potential_case(included=False, hit_reason="policy_excluded"),),
        cache_enabled=True,
    )

    assert summary.processed == 0
    assert summary.created == 0
    assert await probe_count(attribution_harness.database) == 0


async def test_two_runs_racing_on_one_case_keep_one_probe(
    attribution_harness: Harness,
    attribution_repository: AttributionRepository,
) -> None:
    """Concurrent first runs still converge on the cache-key unique row."""
    first = await load_run(attribution_harness.database)
    second = await load_run(attribution_harness.database, OTHER_RUN_ID)
    runner = AttributionRunner(attribution_repository)

    await asyncio.gather(
        runner.run(first, (potential_case(),), cache_enabled=True),
        runner.run(second, (potential_case(),), cache_enabled=True),
    )

    assert await probe_count(attribution_harness.database) == 1
    assert set(await attribution_repository.linked_probe_ids(RUN_ID)) == {CASE_ID}
    assert set(await attribution_repository.linked_probe_ids(OTHER_RUN_ID)) == {CASE_ID}


class InvalidResultEngine:
    """Engine double that violates the result contract."""

    key = "rule-v1"

    async def attribute(self, item: AttributionInput) -> AttributionResult:
        """Raise a validation error that must fail the job, not block the run."""
        del item
        return AttributionResult(
            conclusion="attributed",
            category=None,
            confidence=0.8,
            reason="invalid",
            reasoning="invalid",
        )


async def test_invalid_engine_result_becomes_a_report_invalid_case_failure(
    attribution_harness: Harness,
    attribution_repository: AttributionRepository,
) -> None:
    """A malformed report belongs to its case, not to the whole batch."""
    run = await load_run(attribution_harness.database)
    runner = AttributionRunner(
        attribution_repository,
        engine_factory=lambda key: InvalidResultEngine(),
    )

    summary = await runner.run(run, (potential_case(),), cache_enabled=True)

    assert summary.created == 0
    assert summary.failed == 1
    assert summary.failure_reasons == {"report_invalid": 1}
    (failure,) = summary.failures
    assert failure.bad_case_id == CASE_ID
    assert failure.reason == "report_invalid"
    assert failure.error_type == "ValueError"
    assert await probe_count(attribution_harness.database) == 0


class TimeoutEngine(CountingEngine):
    """Engine double that hits the 1200-second-style executor timeout."""

    async def attribute(self, item: AttributionInput) -> AttributionResult:
        """Raise the real timeout type used by the provider boundary."""
        self.calls.append(item.bad_case_id)
        raise TimeoutError("attribution timed out after 1200 seconds")


async def test_member_timeout_continues_and_keeps_sibling_reports(
    attribution_harness: Harness,
    attribution_repository: AttributionRepository,
) -> None:
    """The production TimeoutError becomes one timeout failure, not run_blocked."""
    run = await load_run(attribution_harness.database)
    engine = TimeoutEngine()
    runner = AttributionRunner(
        attribution_repository,
        engine_factory=lambda key: engine,
    )

    summary = await runner.run(
        run,
        (potential_case(), potential_case(OTHER_CASE_ID)),
        cache_enabled=True,
    )

    assert summary.processed == 2
    assert summary.created == 0
    assert summary.failed == 2
    assert summary.failure_reasons == {"timeout": 2}
    assert {failure.reason for failure in summary.failures} == {"timeout"}
    assert {failure.error_type for failure in summary.failures} == {"TimeoutError"}
    assert set(engine.calls) == {CASE_ID, OTHER_CASE_ID}
    assert await probe_count(attribution_harness.database) == 0


class ConfigFailureEngine(CountingEngine):
    """Engine double for a run-level frozen-Skill configuration error."""

    async def attribute(self, item: AttributionInput) -> AttributionResult:
        """Raise a fatal ConfigError that must never become a case failure."""
        self.calls.append(item.bad_case_id)
        raise ConfigError("frozen attribution Skill identity mismatch")


async def test_run_level_config_error_still_raises_without_failure_records(
    attribution_harness: Harness,
    attribution_repository: AttributionRepository,
) -> None:
    """Configuration identity errors stay fatal and write no fake case failure."""
    run = await load_run(attribution_harness.database)
    runner = AttributionRunner(
        attribution_repository,
        engine_factory=lambda key: ConfigFailureEngine(),
    )

    with pytest.raises(ConfigError, match="frozen attribution Skill"):
        await runner.run(
            run,
            (potential_case(), potential_case(OTHER_CASE_ID)),
            cache_enabled=True,
        )
    assert await probe_count(attribution_harness.database) == 0


class LocalCountingEngine(CountingEngine):
    """Counting engine registered under the real local-Agent executor key."""

    key = local_attribution.ENGINE


class FrozenSnapshotResolver:
    """Return a minimal frozen local-Agent snapshot without touching disk."""

    async def resolve_snapshot(
        self,
        workspace_id: str,
        skill_key: str,
        revision: int,
        content_hash: str,
    ) -> AttributionSkillSnapshot:
        """Yield the exact identity the runner already froze into the run."""
        del workspace_id, skill_key, revision, content_hash
        return AttributionSkillSnapshot("local_agent", {})


def local_agent_run(run: EvolutionRunRecord) -> EvolutionRunRecord:
    """Mark one seeded run as a local-Agent execution with a frozen Skill."""
    return replace(
        run,
        attribution_engine=local_attribution.ENGINE,
        attribution_skill_key="test-skill",
        attribution_skill_revision=1,
        attribution_skill_content_hash="test-hash",
    )


async def test_evidence_unavailable_skips_only_that_case_then_retries_it(
    attribution_harness: Harness,
    attribution_repository: AttributionRepository,
) -> None:
    """A missing trace skips its own case; siblings still persist and a retry retries it."""
    run = local_agent_run(await load_run(attribution_harness.database))
    await seed_candidate(attribution_harness.database, RUN_ID, ORPHAN_CASE_ID)
    engine = LocalCountingEngine()
    unavailable = {OTHER_CASE_ID}

    async def prepare(item: AttributionInput) -> AttributionInput:
        if item.bad_case_id in unavailable:
            raise AttributionEvidenceUnavailable(
                "UPSTREAM_NOT_AVAILABLE",
                "upstream trace window expired",
            )
        return item

    runner = AttributionRunner(
        attribution_repository,
        engine_factory=lambda key: engine,
        skill_resolver=FrozenSnapshotResolver(),
        prepare_input=prepare,
    )
    progress_rows: list[AttributionRunProgress] = []

    async def observe(progress: AttributionRunProgress) -> None:
        progress_rows.append(progress)

    summary = await runner.run(
        run,
        (potential_case(), potential_case(OTHER_CASE_ID), potential_case(ORPHAN_CASE_ID)),
        cache_enabled=True,
        on_progress=observe,
    )

    assert summary.created == 2
    assert summary.evidence_skipped == 1
    assert summary.evidence_skip_reasons == {"UPSTREAM_NOT_AVAILABLE": 1}
    assert [(item.bad_case_id, item.reason) for item in summary.evidence_skips] == [
        (OTHER_CASE_ID, "UPSTREAM_NOT_AVAILABLE"),
    ]
    assert summary.evidence_skips_truncated == 0
    assert set(engine.calls) == {CASE_ID, ORPHAN_CASE_ID}
    assert progress_rows[-1].completed == 3
    assert progress_rows[-1].total == 3
    assert progress_rows[-1].evidence_skipped == 1
    linked = await attribution_repository.linked_probe_ids(RUN_ID)
    assert set(linked) == {CASE_ID, ORPHAN_CASE_ID}
    skipped_candidate = await candidate(
        attribution_harness.database,
        RUN_ID,
        OTHER_CASE_ID,
    )
    assert skipped_candidate.probe_id is None
    assert await probe_count(attribution_harness.database) == 2

    unavailable.clear()
    resumed = await runner.run(
        run,
        (potential_case(), potential_case(OTHER_CASE_ID), potential_case(ORPHAN_CASE_ID)),
        cache_enabled=True,
    )
    assert resumed.created == 1
    assert resumed.evidence_skipped == 0
    assert set(engine.calls) == {CASE_ID, ORPHAN_CASE_ID, OTHER_CASE_ID}
    retried_candidate = await candidate(
        attribution_harness.database,
        RUN_ID,
        OTHER_CASE_ID,
    )
    assert retried_candidate.probe_id is not None


async def test_evidence_skip_list_is_bounded_and_counts_the_truncation(
    attribution_harness: Harness,
    attribution_repository: AttributionRepository,
) -> None:
    """The durable skip list stops at the cap while the reason buckets count every case."""
    run = local_agent_run(await load_run(attribution_harness.database))
    extra_cases = tuple(f"bc-skip-{index:02d}" for index in range(21))
    for case_id in extra_cases:
        await seed_case(attribution_harness.database, case_id)

    async def prepare(item: AttributionInput) -> AttributionInput:
        raise AttributionEvidenceUnavailable(
            "SESSION_SOURCE_TIMEOUT",
            "upstream Session source timed out",
        )

    runner = AttributionRunner(
        attribution_repository,
        engine_factory=lambda key: LocalCountingEngine(),
        skill_resolver=FrozenSnapshotResolver(),
        prepare_input=prepare,
    )
    summary = await runner.run(
        run,
        tuple(potential_case(case_id) for case_id in (CASE_ID, *extra_cases)),
        cache_enabled=True,
    )

    assert summary.created == 0
    assert summary.evidence_skipped == 22
    assert len(summary.evidence_skips) == 20
    assert summary.evidence_skips_truncated == 2
    assert summary.evidence_skip_reasons == {"SESSION_SOURCE_TIMEOUT": 22}
    assert await probe_count(attribution_harness.database) == 0


async def test_unexpected_evidence_read_error_becomes_an_evidence_failure(
    attribution_harness: Harness,
    attribution_repository: AttributionRepository,
) -> None:
    """Only unexpected per-case evidence reads map to evidence_unavailable."""
    run = local_agent_run(await load_run(attribution_harness.database))

    async def prepare(item: AttributionInput) -> AttributionInput:
        if item.bad_case_id == OTHER_CASE_ID:
            raise OSError("case evidence directory is unreadable")
        return item

    runner = AttributionRunner(
        attribution_repository,
        engine_factory=lambda key: LocalCountingEngine(),
        skill_resolver=FrozenSnapshotResolver(),
        prepare_input=prepare,
    )
    summary = await runner.run(
        run,
        (potential_case(), potential_case(OTHER_CASE_ID)),
        cache_enabled=True,
    )

    assert summary.created == 1
    assert summary.failed == 1
    assert summary.failure_reasons == {"evidence_unavailable": 1}
    (failure,) = summary.failures
    assert failure.bad_case_id == OTHER_CASE_ID
    assert failure.error_type == "OSError"
    assert "unreadable" in failure.detail


class FailingWriteStore(AttributionRepository):
    """Repository double whose report write fails like a database outage."""

    async def write_probe_and_link(
        self, write: ProbeWrite, run_id: str | None, now: datetime
    ) -> str:
        del write, run_id, now
        raise RuntimeError("database write failed")


async def test_database_write_failure_blocks_without_a_case_failure(
    attribution_harness: Harness,
) -> None:
    """Storage infrastructure errors stay fatal and never become case failures."""
    run = await load_run(attribution_harness.database)
    runner = AttributionRunner(
        FailingWriteStore(attribution_harness.database),
        engine_factory=lambda key: CountingEngine(),
    )

    with pytest.raises(RunBlocked) as blocked:
        await runner.run(run, (potential_case(),), cache_enabled=True)

    assert blocked.value.stage == "attribution"
    assert await probe_count(attribution_harness.database) == 0


async def test_failure_observation_is_bounded_and_counts_the_truncation(
    attribution_harness: Harness,
    attribution_repository: AttributionRepository,
) -> None:
    """The durable summary keeps every case; the live observation caps rows."""
    run = await load_run(attribution_harness.database)
    extra_cases = tuple(f"bc-failure-{index:02d}" for index in range(21))
    for case_id in extra_cases:
        await seed_case(attribution_harness.database, case_id)
    progress_rows: list[AttributionRunProgress] = []

    async def observe(progress: AttributionRunProgress) -> None:
        progress_rows.append(progress)

    summary = await AttributionRunner(
        attribution_repository,
        engine_factory=lambda key: TimeoutEngine(),
    ).run(
        run,
        tuple(potential_case(case_id) for case_id in (CASE_ID, *extra_cases)),
        cache_enabled=True,
        on_progress=observe,
    )

    assert summary.failed == 22
    assert len(summary.failures) == 22
    assert summary.failures_truncated == 2
    assert summary.failure_reasons == {"timeout": 22}
    assert len(progress_rows[-1].failed_cases) == 20
    assert progress_rows[-1].failed_cases_truncated == 2
    assert await probe_count(attribution_harness.database) == 0
