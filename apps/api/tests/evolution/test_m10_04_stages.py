"""Seven-step projection: shared envelope, V2 facts, and legacy adaptation."""

from __future__ import annotations

from dataclasses import asdict
from typing import cast

import pytest
from sqlalchemy import update

from app.db.base import Database
from app.db.crud.attributions import AttributionRepository, EvolutionRunCandidateRepository
from app.db.crud.bad_cases import BadCaseRepository
from app.db.crud.evolution import EvolutionRepository
from app.db.crud.probe_query import ProbeQueryRepository
from app.db.crud.report_snapshots import revision_of
from app.db.models.domain import bad_case_analysis, bad_cases, probe_reports
from app.db.models.evolution import evolution_runs
from app.errors import AppError
from app.service.evolution.attribution import AttributionRunner, RuleBasedEngine
from app.service.evolution.prepare import EvolutionPrepareService
from app.service.evolution.stages import (
    EvolutionStageService,
    StepAttributionPayload,
    StepClustersPayload,
    StepIterationPayload,
    StepSessionRow,
)
from app.service.evolution.state import STEP_KEYS
from tests.evolution.test_m10_04_prepare import (
    FailingEngine,
    FakeWorkspacePreparer,
    _create_run,
    _job,
    _seed_self_case,
)
from tests.m10_02_potential_support import Harness
from tests.six_step_seed import (
    load_fixture,
    seed_external_corpus,
    seed_fixture,
)

pytestmark = pytest.mark.asyncio


def _stage_service(database: Database) -> EvolutionStageService:
    """Compose the seven-step projection over one migrated database."""
    return EvolutionStageService(
        EvolutionRepository(database),
        ProbeQueryRepository(database),
        EvolutionRunCandidateRepository(database),
        AttributionRepository(database),
        BadCaseRepository(database),
    )


def _prepare_service(database: Database, harness: Harness) -> EvolutionPrepareService:
    """Compose the prepare service used to reach the durable V2 state."""
    candidates = EvolutionRunCandidateRepository(database)
    attributions = AttributionRepository(database)
    return EvolutionPrepareService(
        EvolutionRepository(database),
        candidates,
        attributions,
        harness.matcher,
        AttributionRunner(attributions, engine_factory=lambda _: RuleBasedEngine()),
        FakeWorkspacePreparer(),
    )


async def test_v2_run_returns_all_seven_steps_in_order(harness: Harness) -> None:
    """A prepared V2 run exposes every step with the documented envelope."""
    await _seed_self_case(harness)
    await _create_run(harness.database)
    await _prepare_service(harness.database, harness).handle(_job())
    service = _stage_service(harness.database)

    envelopes = []
    for key in STEP_KEYS[:-1]:
        step = await service.step("run-m10-04", key)  # type: ignore[arg-type]
        envelopes.append(step)
        assert step.key == key
        assert step.index == STEP_KEYS.index(key)
        assert step.status in {"done", "active"}

    assert [step.key for step in envelopes] == list(STEP_KEYS[:-1])
    with pytest.raises(AppError) as pending_final:
        await service.step("run-m10-04", "final")
    assert pending_final.value.code.value == "STEP_NOT_READY"
    sessions = await service.step("run-m10-04", "sessions")
    assert sessions.payload.summary.associated == 1  # type: ignore[union-attr]
    assert sessions.payload.rows[0].bad_case_count == 1  # type: ignore[union-attr]
    assert sessions.payload.rows[0].short == "七步 prepare"  # type: ignore[union-attr]
    potential = await service.step("run-m10-04", "potential")
    assert potential.payload.total == 1  # type: ignore[union-attr]
    assert potential.payload.rows[0].hit_reason == "self_report"  # type: ignore[union-attr]
    attribution = await service.step("run-m10-04", "attribution")
    assert attribution.payload.summary.potential == 1  # type: ignore[union-attr]
    assert attribution.payload.summary.non_target == 0  # type: ignore[union-attr]
    assert attribution.payload.rows[0].session_id == "session-m10-04"  # type: ignore[union-attr]
    clusters = await service.step("run-m10-04", "clusters")
    cluster = clusters.payload.clusters[0]  # type: ignore[union-attr]
    assert cluster.case_count == 1
    assert cluster.cases[0].bad_case_id == "case-m10-04"
    iteration = await service.step("run-m10-04", "iteration")
    assert iteration.payload.rounds[0].case_count == 1  # type: ignore[union-attr]


async def test_failed_attribution_is_an_explicit_failed_row(harness: Harness) -> None:
    """A case failure is visible with its reason and never blocks the run."""
    await _seed_self_case(harness)
    await _create_run(harness.database, mode="cluster_only")
    reports = AttributionRepository(harness.database)
    prepare = EvolutionPrepareService(
        EvolutionRepository(harness.database),
        EvolutionRunCandidateRepository(harness.database),
        reports,
        harness.matcher,
        AttributionRunner(reports, engine_factory=lambda _: FailingEngine()),
        FakeWorkspacePreparer(),
    )
    await prepare.handle(_job())
    run = await EvolutionRepository(harness.database).get_run("run-m10-04")
    assert run is not None
    assert run.status == "completed"
    assert run.blocked_stage is None
    step = await _stage_service(harness.database).step("run-m10-04", "attribution")
    assert step.key == "attribution"
    assert step.payload.summary.potential == 1
    assert step.payload.summary.fresh == 0
    assert step.payload.summary.object_level == 0
    assert step.payload.summary.failed == 1
    assert step.payload.summary.failed_cases
    (row,) = step.payload.rows
    assert row.bad_case_id == "case-m10-04"
    assert row.source == "failed"
    assert row.conclusion == "failed"
    assert row.attribution_id is None
    assert row.object_level is False
    assert row.member_id is None
    assert row.member_name == "deep-research"
    assert row.case_object_name == "deep-research"
    assert row.failure is not None
    assert row.failure.reason == "timeout"
    assert row.failure.error_type == "TimeoutError"
    assert len(row.failure.detail) <= 200


async def test_step_keeps_inconclusive_reports_out_of_non_target_count(harness: Harness) -> None:
    """A V2 insufficient-evidence report is completed and distinct from a negative result."""
    await _seed_self_case(harness)
    await _create_run(harness.database)
    await _prepare_service(harness.database, harness).handle(_job())
    async with harness.database.transaction() as session:
        await session.execute(
            update(probe_reports)
            .where(probe_reports.c.created_run_id == "run-m10-04")
            .values(conclusion="inconclusive", attribute_type=None)
        )
    step = await _stage_service(harness.database).step("run-m10-04", "attribution")
    assert step.key == "attribution"
    (row,) = step.payload.rows
    assert row.conclusion == "inconclusive"
    assert row.category is None
    assert step.payload.summary.non_target == 0
    assert step.payload.summary.fresh == 1


async def test_historical_session_rows_fall_back_to_bounded_title(
    harness: Harness,
) -> None:
    """Rows prepared before `short` existed still render a bounded label."""
    await _seed_self_case(harness)
    await _create_run(harness.database)
    await _prepare_service(harness.database, harness).handle(_job())
    runs = EvolutionRepository(harness.database)
    prepared = await runs.get_run("run-m10-04")
    assert prepared is not None
    long_title = ("SWE-bench astropy-12907 修复任务 " * 200)[:3337]
    historical = []
    for row in prepared.stats["sessionRows"]:
        legacy_row = {**row, "title": long_title}
        legacy_row.pop("short", None)
        historical.append(legacy_row)
    await runs.write_stats(
        "run-m10-04",
        {**dict(prepared.stats), "sessionRows": historical},
    )

    sessions = await _stage_service(harness.database).step("run-m10-04", "sessions")

    row = sessions.payload.rows[0]  # type: ignore[union-attr]
    assert isinstance(row, StepSessionRow)
    assert row.title == long_title
    assert row.short == long_title[:120]


async def test_legacy_run_maps_six_step_progress_onto_seven_steps(
    harness: Harness,
) -> None:
    """A V1 run that finished severity renders as a prepared seven-step run."""
    await seed_external_corpus(harness.database)
    data = load_fixture("clusters")
    await seed_fixture(harness.database, data)
    service = _stage_service(harness.database)

    clusters = await service.step(data["run"]["id"], "clusters")
    assert clusters.index == 4
    assert clusters.status == "done"
    cluster = clusters.payload.clusters[0]  # type: ignore[union-attr]
    assert cluster.category == "error"
    assert cluster.cases

    iteration = await service.step(data["run"]["id"], "iteration")
    assert iteration.status == "active"

    sessions = await service.step(data["run"]["id"], "sessions")
    assert sessions.status == "done"
    assert sessions.payload.summary.associated == 1  # type: ignore[union-attr]

    attribution = await service.step(data["run"]["id"], "attribution")
    attribution_rows = cast(StepAttributionPayload, attribution.payload).rows
    assert attribution_rows
    assert attribution_rows[0].session_id == "050b81ba-0000-4000-8000-0000000000c3"

    range_step = await service.step(data["run"]["id"], "range")
    assert range_step.status == "done"
    assert range_step.payload.condition.target_version == "v2.0.0"  # type: ignore[union-attr]


async def test_cluster_only_hides_iteration_and_final(harness: Harness) -> None:
    """Cluster-only runs stop after the cluster step."""
    await _seed_self_case(harness)
    await _create_run(harness.database, mode="cluster_only")
    await _prepare_service(harness.database, harness).handle(_job())
    service = _stage_service(harness.database)

    clusters = await service.step("run-m10-04", "clusters")
    assert clusters.status == "done"
    with pytest.raises(AppError) as hidden:
        await service.step("run-m10-04", "iteration")
    assert hidden.value.code.value == "STEP_NOT_READY"


async def test_pending_step_is_not_readable(harness: Harness) -> None:
    """A run that has not reached a step returns STEP_NOT_READY."""
    await _create_run(harness.database, run_id="run-preparing")
    service = _stage_service(harness.database)
    for key in ("sessions", "potential", "attribution", "clusters", "iteration", "final"):
        with pytest.raises(AppError) as pending:
            await service.step("run-preparing", key)
        assert pending.value.code.value == "STEP_NOT_READY"


async def test_failed_cluster_step_reports_the_strict_failure(harness: Harness) -> None:
    """The clusters step exposes a strict failure and its policy instead of a 404."""
    await _create_run(harness.database)
    async with harness.database.transaction() as session:
        await session.execute(
            update(evolution_runs)
            .where(evolution_runs.c.id == "run-m10-04")
            .values(
                status="failed",
                error_stage="cluster",
                error_message="cluster.review failed: AgentProviderError: could not start",
                stats={"clusterFailurePolicy": "strict"},
            ),
        )
    service = _stage_service(harness.database)

    step = await service.step("run-m10-04", "clusters")
    payload = cast(StepClustersPayload, step.payload)

    assert step.status == "active"
    assert payload.failure_policy == "strict"
    assert payload.failure == ("cluster.review failed: AgentProviderError: could not start")
    assert payload.clusters == []
    assert payload.degraded == []
    assert payload.algorithm is None


async def test_v2_cluster_cases_use_bad_case_short_title(harness: Harness) -> None:
    """Steps 5/6 title source cases from bad_cases.title, while step 4 keeps the prose."""
    await _seed_self_case(harness)
    await _create_run(harness.database)
    await _prepare_service(harness.database, harness).handle(_job())
    long_description = "七步投影归因摘要" * 80
    async with harness.database.transaction() as session:
        await session.execute(
            update(bad_cases)
            .where(bad_cases.c.bad_case_id == "case-m10-04")
            .values(title="短标题：七步投影"),  # noqa: RUF001
        )
        await session.execute(
            update(probe_reports)
            .where(probe_reports.c.created_run_id == "run-m10-04")
            .values(probe_description=long_description),
        )

    service = _stage_service(harness.database)
    clusters = await service.step("run-m10-04", "clusters")
    cluster = cast(StepClustersPayload, clusters.payload).clusters[0]
    assert cluster.title == "prompt 类问题 · case case-m10-04"
    assert cluster.title == cluster.description
    assert cluster.title != "短标题：七步投影"  # noqa: RUF001
    cluster_cases = cluster.cases
    assert cluster_cases[0].title == "短标题：七步投影"  # noqa: RUF001

    iteration = await service.step("run-m10-04", "iteration")
    round_cases = cast(StepIterationPayload, iteration.payload).rounds[0].cases
    assert round_cases[0].title == "短标题：七步投影"  # noqa: RUF001

    attribution = await service.step("run-m10-04", "attribution")
    attribution_rows = cast(StepAttributionPayload, attribution.payload).rows
    assert attribution_rows[0].description == long_description
    assert len(attribution_rows[0].description) > 600

    # An abnormal empty title must degrade to the stable case id, never the prose.
    async with harness.database.transaction() as session:
        await session.execute(
            update(bad_cases).where(bad_cases.c.bad_case_id == "case-m10-04").values(title=""),
        )
    fallback = await service.step("run-m10-04", "clusters")
    fallback_cases = cast(StepClustersPayload, fallback.payload).clusters[0].cases
    assert fallback_cases[0].title == "case-m10-04"
    assert len(fallback_cases[0].title) < 600


_REPORT_FIELDS = (
    "attribution_id",
    "report_revision",
    "session_id",
    "report_category",
    "report_conclusion",
    "report_description",
    "report_confidence",
    "report_at",
)


async def test_v2_cluster_cases_project_attribution_report_rows(harness: Harness) -> None:
    """Steps 5/6 expose one row per attribution report with the full report projection."""
    await _seed_self_case(harness)
    await _create_run(harness.database)
    await _prepare_service(harness.database, harness).handle(_job())
    service = _stage_service(harness.database)

    attribution = cast(
        StepAttributionPayload,
        (await service.step("run-m10-04", "attribution")).payload,
    ).rows[0]
    (record,) = await AttributionRepository(harness.database).list_run_attributions("run-m10-04")
    expected_revision = revision_of(asdict(record))

    clusters = await service.step("run-m10-04", "clusters")
    cluster = cast(StepClustersPayload, clusters.payload).clusters[0]
    assert cluster.case_count == 1
    (case,) = cluster.cases
    assert case.bad_case_id == "case-m10-04"
    assert case.title == "case case-m10-04"
    assert case.attribution_id == record.probe_id
    assert case.attribution_id == attribution.attribution_id
    assert case.report_revision == expected_revision
    assert case.report_revision == attribution.report_revision
    assert case.session_id == "session-m10-04"
    assert case.report_category == "prompt"
    assert case.report_conclusion == "attributed"
    assert case.report_description == record.probe_description
    assert case.report_description == attribution.description
    assert case.report_confidence == record.confidence
    assert case.report_confidence == attribution.confidence
    assert case.report_at == (record.analyzed_at or record.created_at)

    round_ = cast(
        StepIterationPayload,
        (await service.step("run-m10-04", "iteration")).payload,
    ).rounds[0]
    assert round_.case_count == 1
    (round_case,) = round_.cases
    for field in _REPORT_FIELDS:
        assert getattr(round_case, field) == getattr(case, field)

    # The revision is derived from the persisted report, so reads stay stable.
    repeated = (
        cast(
            StepClustersPayload,
            (await service.step("run-m10-04", "clusters")).payload,
        )
        .clusters[0]
        .cases[0]
    )
    assert repeated.report_revision == expected_revision


async def test_v2_cluster_case_falls_back_when_attribution_report_is_missing(
    harness: Harness,
) -> None:
    """A linked candidate without its report keeps the bad-case fallback row."""
    await _seed_self_case(harness)
    await _create_run(harness.database)
    await _prepare_service(harness.database, harness).handle(_job())
    (candidate,) = await EvolutionRunCandidateRepository(harness.database).list("run-m10-04")
    assert candidate.probe_id is not None

    # Neutralize the report link while keeping the cluster link and candidate, so
    # the cluster still references the probe that has no readable report row.
    async with harness.database.transaction() as session:
        await session.execute(
            update(bad_case_analysis)
            .where(bad_case_analysis.c.probe_id == candidate.probe_id)
            .values(probe_id=None),
        )

    service = _stage_service(harness.database)
    cluster = cast(
        StepClustersPayload,
        (await service.step("run-m10-04", "clusters")).payload,
    ).clusters[0]
    assert cluster.case_count == 1
    (case,) = cluster.cases
    assert case.bad_case_id == "case-m10-04"
    assert case.title == "case case-m10-04"
    for field in _REPORT_FIELDS:
        assert getattr(case, field) is None

    round_ = cast(
        StepIterationPayload,
        (await service.step("run-m10-04", "iteration")).payload,
    ).rounds[0]
    assert round_.case_count == 1
    assert round_.cases[0].bad_case_id == "case-m10-04"
    for field in _REPORT_FIELDS:
        assert getattr(round_.cases[0], field) is None


async def test_legacy_cluster_cases_use_bad_case_short_title(harness: Harness) -> None:
    """The legacy probe projection also titles source cases from bad_cases.title."""
    await seed_external_corpus(harness.database)
    data = load_fixture("clusters")
    data["rounds"] = load_fixture("iteration")["rounds"]
    await seed_fixture(harness.database, data)
    long_description = "旧版归因摘要" * 120
    async with harness.database.transaction() as session:
        await session.execute(
            update(bad_cases)
            .where(bad_cases.c.bad_case_id == "bc-050b-03")
            .values(title="短标题：七步投影"),  # noqa: RUF001
        )
        await session.execute(
            update(probe_reports)
            .where(probe_reports.c.probe_id == "pr-050b-03")
            .values(probe_description=long_description),
        )

    service = _stage_service(harness.database)
    run_id = data["run"]["id"]
    clusters = await service.step(run_id, "clusters")
    cluster_cases = cast(StepClustersPayload, clusters.payload).clusters[0].cases
    assert cluster_cases[0].title == "短标题：七步投影"  # noqa: RUF001
    # Legacy V1 runs keep the bad-case row shape and never invent report fields.
    for field in _REPORT_FIELDS:
        assert getattr(cluster_cases[0], field) is None

    iteration = await service.step(run_id, "iteration")
    round_cases = cast(StepIterationPayload, iteration.payload).rounds[0].cases
    assert round_cases[0].title == "短标题：七步投影"  # noqa: RUF001

    attribution = await service.step(run_id, "attribution")
    attribution_rows = cast(StepAttributionPayload, attribution.payload).rows
    assert attribution_rows[0].description == long_description
    assert len(attribution_rows[0].description) > 600

    async with harness.database.transaction() as session:
        await session.execute(
            update(bad_cases).where(bad_cases.c.bad_case_id == "bc-050b-03").values(title=""),
        )
    fallback = await service.step(run_id, "clusters")
    fallback_cases = cast(StepClustersPayload, fallback.payload).clusters[0].cases
    assert fallback_cases[0].title == "bc-050b-03"
    assert len(fallback_cases[0].title) < 600
