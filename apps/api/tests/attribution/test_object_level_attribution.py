"""Object-level attribution: explicit skip, projection, and member resolution."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import cast

import pytest
import pytest_asyncio
from sqlalchemy import func, select

from app.config import DatabaseDialect, Settings
from app.db.base import Database
from app.db.crud.attributions import (
    AttributionRepository,
    CandidateWrite,
    EvolutionRunCandidateRepository,
    ProbeWrite,
    attribution_cache_key,
)
from app.db.crud.bad_cases import BadCaseRepository
from app.db.crud.evolution import EvolutionRepository
from app.db.crud.probe_query import ProbeQueryRepository
from app.db.factory import create_database
from app.db.migrate import upgrade_database
from app.db.models.domain import bad_case_analysis
from app.db.models.evolution import EvolutionRunCandidateRecord, EvolutionRunRecord
from app.service.evolution.attribution import (
    AttributionInput,
    AttributionResult,
    AttributionRunner,
    AttributionRunSummary,
    AttributionTarget,
    BindingBatch,
    _candidate_scope,
)
from app.service.evolution.attribution import (
    _member_target as resolve_member_target,
)
from app.service.evolution.attribution_contracts import (
    AttributionFinding,
    AttributionMemberRef,
    canonical_json_hash,
    default_execution_manifest,
)
from app.service.evolution.attribution_failure import persisted_failure_payloads
from app.service.evolution.potential import PotentialCase
from app.service.evolution.stages import (
    EvolutionStageService,
    StepAttributionPayload,
    _cluster_cases,
    _RunFacts,
    _v2_attribution_rows,
    _v2_potential_rows,
)
from tests.attribution.support import (
    NOW,
    SESSION_ID,
    WORKSPACE_ID,
    potential_case,
    seed_case,
    seed_knowledge_event,
    seed_session,
)

TWO_MEMBER_RUN_ID = "run-object-level-two"
SINGLE_MEMBER_RUN_ID = "run-object-level-single"
EVOLUTION_OBJECT_ID: str | None = None
MEMBER_ONE_ID = "member-code-generator"
MEMBER_TWO_ID = "member-codespec"
MEMBER_ONE_NAME = "code-generator"
MEMBER_TWO_NAME = "codespec-subagent-driven-development"
DISCOVERY_CASE_ID = "bc-object-level-discovery"
MEMBER_CASE_ID = "bc-object-level-member"
DISCOVERY_OBJECT = "claude-code"

pytestmark = pytest.mark.asyncio


class RecordingEngine:
    """Deterministic engine that records the member context it received."""

    key = "rule-v1"

    def __init__(self) -> None:
        self.items: list[AttributionInput] = []

    async def attribute(self, item: AttributionInput) -> AttributionResult:
        """Record the input and return a joint or single attributed report."""
        self.items.append(item)
        findings: tuple[AttributionFinding, ...] = ()
        if item.scope == "joint":
            findings = tuple(
                AttributionFinding(
                    member_id=member.member_id,
                    object_type=member.object_type,
                    object_name=member.object_name,
                    object_version=member.object_revision or member.object_version,
                    role="primary" if index == 0 else "contributing",
                    conclusion="attributed",
                    category="prompt",
                    problem=f"{member.object_name} 的问题",
                    analysis=f"{member.object_name} 的分析",
                    confidence=0.8,
                )
                for index, member in enumerate(item.object_members)
            )
            return AttributionResult(
                conclusion="attributed",
                category="prompt",
                confidence=0.8,
                reason="联合归因结论",
                reasoning="联合 reasoning",
                token_count=3,
                findings=findings,
                case_summary="两个成员共同导致该 case",
                outcome="attributed",
            )
        return AttributionResult(
            conclusion="attributed",
            category="prompt",
            confidence=0.8,
            reason="归因结论",
            reasoning="reasoning",
            token_count=3,
        )


@dataclass(frozen=True)
class ObjectLevelHarness:
    """One seeded and attributed run with the engine that handled it."""

    database: Database
    run_id: str
    engine: RecordingEngine
    summary: AttributionRunSummary


def _member_target(member_id: str, object_name: str, sub_dir: str) -> dict[str, object]:
    """Build one frozen run-member snapshot for ``create_run``."""
    return {
        "member_id": member_id,
        "object_type": "agent",
        "object_name": object_name,
        "target_version": "v2.0.0",
        "target_revision": f"tag:{object_name}",
        "sub_dir": sub_dir,
    }


async def _create_run(
    database: Database,
    run_id: str,
    *,
    targets: list[dict[str, object]],
    session_members: list[str] | None = None,
) -> None:
    """Insert one run whose member snapshots are the supplied targets."""
    hit_members = [str(target["object_name"]) for target in targets]
    if session_members is not None:
        hit_members = session_members
    await EvolutionRepository(database).create_run(
        {
            "id": run_id,
            "title": run_id,
            "workspace_id": WORKSPACE_ID,
            "mode": "full",
            "engine_key": "full",
            "eval_config": {},
            "potential_policy": {"preset": "default", "legacyRule": False},
            "cache_enabled": True,
            "attribution_engine": "rule-v1",
            "evolution_object_id": EVOLUTION_OBJECT_ID,
            "target_type": "agent",
            "target_name": targets[0]["object_name"],
            "target_version": targets[0]["target_version"],
            "target_revision": targets[0]["target_revision"],
            "repo_url": "https://example.invalid/targets.git",
            "sub_dir": targets[0]["sub_dir"],
            "window_from": date(2026, 11, 1),
            "window_to": date(2026, 11, 30),
            "models": ["glm-5.3"],
            "status": "preparing",
            "stats": {
                "sessionRows": [
                    {
                        "sessionId": SESSION_ID,
                        "title": "object-level session",
                        "members": ([*hit_members, hit_members[0]] if hit_members else []),
                        "badCaseCount": 2,
                        "potentialCount": 2,
                    },
                ],
            },
            "targets": targets,
        },
    )


async def _seed_candidates(database: Database, run_id: str) -> None:
    """Store the object-level discovery candidate and the member-bound candidate."""
    await EvolutionRunCandidateRepository(database).upsert_many(
        (
            CandidateWrite(
                id=f"candidate-{run_id}-{DISCOVERY_CASE_ID}",
                run_id=run_id,
                workspace_id=WORKSPACE_ID,
                session_id=SESSION_ID,
                bad_case_id=DISCOVERY_CASE_ID,
                order_state="comparable",
                included=True,
                included_reason="after_object",
                created_at=NOW,
                object_trigger_agent_id="agent-m10-03-main",
                object_trigger_event_index=0,
                object_trigger_at=NOW,
                case_trigger_agent_id="agent-m10-03-main",
                case_trigger_event_index=1,
                case_trigger_at=NOW,
                case_anchor_kind="post_process",
                object_type="agent",
                object_name=DISCOVERY_OBJECT,
                evolution_object_id=EVOLUTION_OBJECT_ID,
                member_id=None,
                source_evidence={"name": DISCOVERY_OBJECT, "type": "discovery"},
            ),
            CandidateWrite(
                id=f"candidate-{run_id}-{MEMBER_CASE_ID}",
                run_id=run_id,
                workspace_id=WORKSPACE_ID,
                session_id=SESSION_ID,
                bad_case_id=MEMBER_CASE_ID,
                order_state="comparable",
                included=True,
                included_reason="self_report",
                created_at=NOW,
                object_trigger_agent_id="agent-m10-03-main",
                object_trigger_event_index=0,
                object_trigger_at=NOW,
                case_trigger_agent_id="agent-m10-03-main",
                case_trigger_event_index=1,
                case_trigger_at=NOW,
                object_type="agent",
                object_name=MEMBER_ONE_NAME,
                evolution_object_id=EVOLUTION_OBJECT_ID,
                member_id=MEMBER_ONE_ID,
                source_evidence={"name": MEMBER_ONE_NAME, "type": "self"},
            ),
        ),
    )


async def _seed_run(
    database: Database,
    run_id: str,
    *,
    targets: list[dict[str, object]],
    session_members: list[str] | None = None,
) -> None:
    """Seed the Session, the two cases, the run, and its candidates."""
    main_agent_id = await seed_session(database)
    await seed_knowledge_event(database, main_agent_id)
    await seed_case(
        database,
        DISCOVERY_CASE_ID,
        case_type="discovery",
        object_name=DISCOVERY_OBJECT,
        object_type="agent",
        title="发现型 case 不属于任何成员",
    )
    await seed_case(
        database,
        MEMBER_CASE_ID,
        case_type="self",
        object_name=MEMBER_ONE_NAME,
        object_type="agent",
        title="成员自身 case",
    )
    await _create_run(database, run_id, targets=targets, session_members=session_members)
    await _seed_candidates(database, run_id)


def _runner_cases() -> tuple[PotentialCase, ...]:
    """Build the matcher rows the runner receives for the two-member run."""
    return (
        potential_case(
            DISCOVERY_CASE_ID,
            bad_case_type="discovery",
            hit_reason="after_object",
            object_name=DISCOVERY_OBJECT,
            object_type="agent",
        ),
        potential_case(
            MEMBER_CASE_ID,
            bad_case_type="self",
            member_id=MEMBER_ONE_ID,
            object_name=MEMBER_ONE_NAME,
            object_type="agent",
        ),
    )


async def _open_database(tmp_path: Path, name: str) -> Database:
    """Create and migrate one isolated SQLite database."""
    database = create_database(
        Settings(
            db_dialect=DatabaseDialect.SQLITE,
            db_url=f"sqlite+aiosqlite:///{tmp_path / f'{name}.db'}",
        ),
    )
    await database.start()
    await upgrade_database(database)
    return database


@pytest_asyncio.fixture
async def two_member(tmp_path: Path) -> AsyncIterator[ObjectLevelHarness]:
    """Provide a two-member run after one attribution invocation."""
    database = await _open_database(tmp_path, "object-level-two")
    try:
        await _seed_run(
            database,
            TWO_MEMBER_RUN_ID,
            targets=[
                _member_target(MEMBER_ONE_ID, MEMBER_ONE_NAME, "agents/code-generator"),
                _member_target(MEMBER_TWO_ID, MEMBER_TWO_NAME, "skills/codespec"),
            ],
        )
        run = await _load_run(database, TWO_MEMBER_RUN_ID)
        engine = RecordingEngine()
        summary = await AttributionRunner(
            AttributionRepository(database),
            engine_factory=lambda _: engine,
        ).run(run, _runner_cases(), cache_enabled=True)
        yield ObjectLevelHarness(database, TWO_MEMBER_RUN_ID, engine, summary)
    finally:
        await database.dispose()


@pytest_asyncio.fixture
async def single_member(tmp_path: Path) -> AsyncIterator[ObjectLevelHarness]:
    """Provide a single-member run whose discovery case keeps the sole member."""
    database = await _open_database(tmp_path, "object-level-single")
    try:
        await _seed_run(
            database,
            SINGLE_MEMBER_RUN_ID,
            targets=[_member_target(MEMBER_ONE_ID, MEMBER_ONE_NAME, "agents/code-generator")],
        )
        run = await _load_run(database, SINGLE_MEMBER_RUN_ID)
        engine = RecordingEngine()
        summary = await AttributionRunner(
            AttributionRepository(database),
            engine_factory=lambda _: engine,
        ).run(run, _runner_cases(), cache_enabled=True)
        yield ObjectLevelHarness(database, SINGLE_MEMBER_RUN_ID, engine, summary)
    finally:
        await database.dispose()


async def _load_run(database: Database, run_id: str) -> EvolutionRunRecord:
    """Load one run with its frozen member snapshots."""
    run = await EvolutionRepository(database).get_run(run_id)
    assert run is not None
    return run


async def _candidates(database: Database, run_id: str) -> dict[str, EvolutionRunCandidateRecord]:
    """Return the run's candidate rows keyed by bad case."""
    records = await EvolutionRunCandidateRepository(database).list(run_id)
    return {record.bad_case_id: record for record in records}


async def _probe_count(database: Database, case_id: str) -> int:
    """Count persisted probe rows for one case."""
    async with database.session() as session:
        return int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(bad_case_analysis)
                    .where(bad_case_analysis.c.bad_case_id == case_id),
                )
            ).scalar_one(),
        )


async def _facts_with(
    database: Database,
    run: EvolutionRunRecord,
    *,
    with_reports: bool,
) -> _RunFacts:
    """Build the projection facts with or without attribution reports."""
    candidates = await EvolutionRunCandidateRepository(database).list(run.id)
    attributions = (
        await AttributionRepository(database).list_run_attributions(run.id) if with_reports else ()
    )
    probe_ids = tuple(record.probe_id for record in candidates if record.probe_id is not None)
    return _RunFacts(
        run,
        (),
        candidates,
        attributions,
        (),
        {
            DISCOVERY_CASE_ID: "发现型 case 不属于任何成员",
            MEMBER_CASE_ID: "成员自身 case",
        },
        {"cluster-member": probe_ids},
    )


def _stage_service(database: Database) -> EvolutionStageService:
    """Compose the seven-step projection over one migrated database."""
    return EvolutionStageService(
        EvolutionRepository(database),
        ProbeQueryRepository(database),
        EvolutionRunCandidateRepository(database),
        AttributionRepository(database),
        BadCaseRepository(database),
    )


async def test_two_member_run_attributes_the_discovery_case_jointly(
    two_member: ObjectLevelHarness,
) -> None:
    """Every case of a two-member run runs once jointly and splits per member."""
    harness = two_member
    run = await _load_run(harness.database, harness.run_id)
    candidates = await _candidates(harness.database, harness.run_id)
    discovery = candidates[DISCOVERY_CASE_ID]
    member = candidates[MEMBER_CASE_ID]
    discovery_case = _runner_cases()[0]
    member_case = _runner_cases()[1]

    assert discovery.member_id is None
    assert discovery.probe_id is not None
    assert _candidate_scope(run, discovery_case) == "joint"
    assert _candidate_scope(run, member_case) == "joint"
    assert await _probe_count(harness.database, DISCOVERY_CASE_ID) == 3
    assert await _probe_count(harness.database, MEMBER_CASE_ID) == 3

    assert member.member_id == MEMBER_ONE_ID
    assert member.probe_id is not None
    discovery_items = [
        item for item in harness.engine.items if item.bad_case_id == DISCOVERY_CASE_ID
    ]
    assert len(discovery_items) == 1
    assert discovery_items[0].scope == "joint"
    assert discovery_items[0].member_id is None
    assert {m.member_id for m in discovery_items[0].object_members} == {
        MEMBER_ONE_ID,
        MEMBER_TWO_ID,
    }
    member_item = next(item for item in harness.engine.items if item.bad_case_id == MEMBER_CASE_ID)
    assert member_item.scope == "joint"
    assert member_item.member_id is None
    assert member_item.reported_by == MEMBER_ONE_ID

    summary = harness.summary
    assert summary.processed == 2
    assert summary.created == 6
    assert summary.reused == 0
    assert summary.skipped == 0
    assert summary.object_level_attributed == 0
    # member_reports counts the clusterable member rows: two per joint case.
    assert summary.member_reports == 4
    assert summary.multi_member_cases == 2
    assert summary.joint_cases == 2
    assert summary.multi_object_cases == 2
    assert summary.unattributed_cases == 0

    records = [
        record
        for record in await AttributionRepository(harness.database).list_run_attributions(
            harness.run_id
        )
        if record.bad_case_id == DISCOVERY_CASE_ID
    ]
    assert {record.member_id for record in records} == {
        MEMBER_ONE_ID,
        MEMBER_TWO_ID,
        None,
    }
    assert {record.probe_object for record in records if record.member_id} == {
        MEMBER_ONE_NAME,
        MEMBER_TWO_NAME,
    }

    facts = await _facts_with(harness.database, run, with_reports=True)
    rows = [row for row in _v2_attribution_rows(facts) if row.bad_case_id == DISCOVERY_CASE_ID]
    assert len(rows) == 1
    assert rows[0].joint is True
    assert rows[0].object_level is False
    assert {finding.member_id for finding in rows[0].findings} == {MEMBER_ONE_ID, MEMBER_TWO_ID}


async def test_cases_without_session_hits_run_joint_and_never_object(
    tmp_path: Path,
) -> None:
    """Missing Session hits keep joint routing and never write an object report."""
    database = await _open_database(tmp_path, "object-failure")
    try:
        await _seed_run(
            database,
            "run-object-level-failure",
            targets=[
                _member_target(MEMBER_ONE_ID, MEMBER_ONE_NAME, "agents/code-generator"),
                _member_target(MEMBER_TWO_ID, MEMBER_TWO_NAME, "skills/codespec"),
            ],
            session_members=[],
        )
        run = await _load_run(database, "run-object-level-failure")

        engine = RecordingEngine()
        summary = await AttributionRunner(
            AttributionRepository(database),
            engine_factory=lambda _: engine,
        ).run(run, _runner_cases(), cache_enabled=True)
        assert {item.scope for item in engine.items} == {"joint"}
        assert all(item.hit_members == () for item in engine.items)
        assert summary.joint_cases == 2
        assert summary.evidence_skipped == 0
        assert summary.object_level_attributed == 0
        assert summary.object_level_skipped == 0
        assert await _probe_count(database, DISCOVERY_CASE_ID) == 3
        candidates = await _candidates(database, "run-object-level-failure")
        assert candidates[DISCOVERY_CASE_ID].probe_id is not None
        assert candidates[MEMBER_CASE_ID].probe_id is not None
    finally:
        await database.dispose()


async def test_joint_failure_records_member_set_and_keeps_sibling_step_row(
    tmp_path: Path,
) -> None:
    """One joint failure lists every frozen member and never hides the self report."""
    database = await _open_database(tmp_path, "object-mixed")
    try:
        await _seed_run(
            database,
            "run-object-level-mixed",
            targets=[
                _member_target(MEMBER_ONE_ID, MEMBER_ONE_NAME, "agents/code-generator"),
                _member_target(MEMBER_TWO_ID, MEMBER_TWO_NAME, "skills/codespec"),
            ],
        )
        run = await _load_run(database, "run-object-level-mixed")

        class JointFailureEngine(RecordingEngine):
            async def attribute(self, item: AttributionInput) -> AttributionResult:
                if item.bad_case_id == DISCOVERY_CASE_ID and item.scope == "joint":
                    raise TimeoutError("attribution timed out after 1200 seconds")
                return await super().attribute(item)

        engine = JointFailureEngine()
        summary = await AttributionRunner(
            AttributionRepository(database),
            engine_factory=lambda _: engine,
        ).run(run, _runner_cases(), cache_enabled=True)

        assert summary.created == 3
        assert summary.failed == 1
        assert summary.failure_reasons == {"timeout": 1}
        (failure,) = summary.failures
        assert failure.bad_case_id == DISCOVERY_CASE_ID
        assert failure.member_id is None
        assert set(failure.member_ids) == {MEMBER_ONE_ID, MEMBER_TWO_ID}
        assert failure.reason == "timeout"

        candidate_repo = EvolutionRunCandidateRepository(database)
        await candidate_repo.record_attribution_failures(
            run.id,
            persisted_failure_payloads(summary.failures),
        )
        candidates = await _candidates(database, run.id)
        failed_payload = candidates[DISCOVERY_CASE_ID].attribution_failure
        assert failed_payload is not None
        assert failed_payload["memberId"] is None
        assert set(failed_payload["memberIds"]) == {MEMBER_ONE_ID, MEMBER_TWO_ID}
        assert {item["memberId"] for item in failed_payload["members"]} == {
            MEMBER_ONE_ID,
            MEMBER_TWO_ID,
        }
        assert failed_payload["reason"] == "timeout"
        assert candidates[MEMBER_CASE_ID].attribution_failure is None

        facts = await _facts_with(database, run, with_reports=True)
        rows = _v2_attribution_rows(facts)
        discovery_rows = [row for row in rows if row.bad_case_id == DISCOVERY_CASE_ID]
        (failed_row,) = discovery_rows
        assert failed_row.source == "failed"
        assert failed_row.attribution_id is None
        assert failed_row.conclusion == "failed"
        assert failed_row.member_id is None
        assert failed_row.failure is not None
        assert set(failed_row.failure.member_ids) == {MEMBER_ONE_ID, MEMBER_TWO_ID}
        assert failed_row.failure.reason == "timeout"
        member_rows = [row for row in rows if row.bad_case_id == MEMBER_CASE_ID]
        assert len(member_rows) == 1
        assert member_rows[0].source == "fresh"
        assert member_rows[0].conclusion == "attributed"
    finally:
        await database.dispose()


def test_object_scope_cache_key_is_distinct_per_evolution_object() -> None:
    """Two evolution objects must never share one object-level cache entry."""
    common = (
        WORKSPACE_ID,
        DISCOVERY_CASE_ID,
        "agent",
        "object-identity",
        "digest:object",
        "candidate-policy/v1",
        "rule-v1",
    )
    first = attribution_cache_key(*common, "evolution-object-1", None, scope="object")
    second = attribution_cache_key(*common, "evolution-object-2", None, scope="object")
    legacy = attribution_cache_key(*common)
    assert first != second
    assert first != legacy
    assert legacy == attribution_cache_key(*common)


async def test_object_scope_manifest_keeps_the_evolution_object_identity() -> None:
    """Object-scope manifests must record the object id, not only the member list."""
    manifest = default_execution_manifest(
        workspace_id=WORKSPACE_ID,
        bad_case_id=DISCOVERY_CASE_ID,
        target_type="agent",
        target_name="evolution-object-1",
        target_version="digest:object",
        policy_version="v1",
        engine="rule-v1",
        session_id=SESSION_ID,
        hit_reason="after_object",
        order_state="comparable",
        object_trigger_at=NOW,
        case_trigger_at=NOW,
        evolution_object_id="evolution-object-1",
        scope="object",
        members=(
            AttributionMemberRef(
                object_type="agent",
                object_name=MEMBER_ONE_NAME,
                object_version="v2.0.0",
                member_id=MEMBER_ONE_ID,
            ),
        ),
    )
    snapshot = manifest.snapshot()
    assert snapshot["scope"] == "object"
    assert snapshot["evolutionObjectId"] == "evolution-object-1"
    assert "memberId" not in snapshot
    assert snapshot["members"][0]["objectName"] == MEMBER_ONE_NAME
    assert canonical_json_hash(snapshot) == manifest.content_hash


def test_member_target_only_resolves_single_member_batches() -> None:
    """A multi-member batch never pre-binds a member; a single-member batch does."""
    batch = BindingBatch(
        id="batch-772",
        owner="worker-772",
        workspace_id=WORKSPACE_ID,
        target_type="agent",
        target_name=MEMBER_ONE_NAME,
        target_version="v2.0.0",
        target_revision="tag:v2.0.0",
        repo_url="https://example.invalid/targets.git",
        sub_dir="agents/code-generator",
        attribution_engine="rule-v1",
        attribution_skill_key="attribute-badcases",
        attribution_skill_revision=1,
        attribution_skill_content_hash="a" * 64,
        targets=(
            AttributionTarget(
                "agent",
                MEMBER_ONE_NAME,
                "v2.0.0",
                "tag:v2.0.0",
                "agents/code-generator",
                member_id=MEMBER_ONE_ID,
            ),
            AttributionTarget(
                "agent",
                MEMBER_TWO_NAME,
                "v2.0.0",
                "tag:v2.0.0",
                "skills/codespec",
                member_id=MEMBER_TWO_ID,
            ),
        ),
    )
    discovery = potential_case(
        DISCOVERY_CASE_ID,
        bad_case_type="discovery",
        hit_reason="after_object",
        object_name=DISCOVERY_OBJECT,
        object_type="agent",
    )
    member = potential_case(
        MEMBER_CASE_ID,
        bad_case_type="self",
        member_id=MEMBER_ONE_ID,
        object_name=MEMBER_ONE_NAME,
        object_type="agent",
    )
    # Both cases stay joint regardless of the reporting-member hint.
    assert _candidate_scope(batch, discovery) == "joint"
    assert _candidate_scope(batch, member) == "joint"
    assert resolve_member_target(batch) is None

    single = BindingBatch(
        id="batch-773",
        owner="worker-773",
        workspace_id=WORKSPACE_ID,
        target_type="agent",
        target_name=MEMBER_ONE_NAME,
        target_version="v2.0.0",
        target_revision="tag:v2.0.0",
        repo_url="https://example.invalid/targets.git",
        sub_dir="agents/code-generator",
        attribution_engine="rule-v1",
        attribution_skill_key="attribute-badcases",
        attribution_skill_revision=1,
        attribution_skill_content_hash="a" * 64,
        targets=(batch.targets[0],),
    )
    assert _candidate_scope(single, member) == "member"
    resolved = resolve_member_target(single)
    assert resolved is not None and resolved.member_id == MEMBER_ONE_ID


async def test_legacy_report_without_member_keeps_category(
    two_member: ObjectLevelHarness,
) -> None:
    """A pre-backfill report with member_id=None is not an object-level skip."""
    run = await _load_run(two_member.database, two_member.run_id)
    facts = await _facts_with(two_member.database, run, with_reports=True)
    records = await AttributionRepository(two_member.database).list_run_attributions(run.id)
    member_record = next(record for record in records if record.bad_case_id == MEMBER_CASE_ID)
    legacy = replace(member_record, member_id=None)
    rows = {
        row.bad_case_id: row
        for row in _v2_attribution_rows(facts, reports={MEMBER_CASE_ID: (legacy,)})
    }
    row = rows[MEMBER_CASE_ID]
    assert row.object_level is False
    assert row.member_id is None
    assert row.member_name == legacy.probe_object
    assert row.category is not None
    assert row.attribution_id == legacy.probe_id


async def test_projection_shows_joint_rows_and_no_new_object_reports(
    tmp_path: Path,
) -> None:
    """A no-hit two-member run persists joint rows; object reports stop being written."""
    database = await _open_database(tmp_path, "joint-projection")
    try:
        await _seed_run(
            database,
            TWO_MEMBER_RUN_ID,
            targets=[
                _member_target(MEMBER_ONE_ID, MEMBER_ONE_NAME, "agents/code-generator"),
                _member_target(MEMBER_TWO_ID, MEMBER_TWO_NAME, "skills/codespec"),
            ],
            session_members=[],
        )
        run = await _load_run(database, TWO_MEMBER_RUN_ID)
        engine = RecordingEngine()
        await AttributionRunner(
            AttributionRepository(database),
            engine_factory=lambda _: engine,
        ).run(run, _runner_cases(), cache_enabled=True)
        facts = await _facts_with(database, run, with_reports=True)

        records = await AttributionRepository(database).list_run_attributions(run.id)
        assert {record.member_id for record in records} == {
            MEMBER_ONE_ID,
            MEMBER_TWO_ID,
            None,
        }
        assert not any(
            (record.report_payload or {}).get("targetScope") == "object" for record in records
        )

        attribution_rows = {row.bad_case_id: row for row in _v2_attribution_rows(facts)}
        discovery_row = attribution_rows[DISCOVERY_CASE_ID]
        assert discovery_row.joint is True
        assert discovery_row.object_level is False
        assert discovery_row.attribution_id
        assert discovery_row.source == "fresh"
        assert {finding.member_id for finding in discovery_row.findings} == {
            MEMBER_ONE_ID,
            MEMBER_TWO_ID,
        }
        member_row = attribution_rows[MEMBER_CASE_ID]
        assert member_row.joint is True
        assert member_row.source == "fresh"

        potential_rows = {row.bad_case_id: row for row in _v2_potential_rows(facts)}
        assert potential_rows[DISCOVERY_CASE_ID].member_id is None
        assert potential_rows[DISCOVERY_CASE_ID].object_name == DISCOVERY_OBJECT
        assert potential_rows[DISCOVERY_CASE_ID].hit_members == []
        assert potential_rows[MEMBER_CASE_ID].member_id == MEMBER_ONE_ID
        # ``objectLevel`` is report-driven: without a persisted object-scope
        # report no step-3 row carries the retired flag, whatever its hint is.
        assert potential_rows[DISCOVERY_CASE_ID].object_level is False
        assert potential_rows[MEMBER_CASE_ID].object_level is False

        # Report-less rows read as pending joint attribution: a multi-member run
        # never projects them as object-level, and the member case keeps its
        # candidate hint instead of being silently promoted.
        facts_without_reports = await _facts_with(database, run, with_reports=False)
        unreported = {
            case.bad_case_id: case
            for case in _cluster_cases(facts_without_reports, "cluster-member")
        }
        assert unreported[MEMBER_CASE_ID].member_id == MEMBER_ONE_ID
        assert unreported[MEMBER_CASE_ID].member_name == MEMBER_ONE_NAME
        assert unreported[MEMBER_CASE_ID].object_level is False
        assert unreported[MEMBER_CASE_ID].attribution_id is None
        assert unreported[MEMBER_CASE_ID].report_description is None
        assert unreported[MEMBER_CASE_ID].report_at is None
        assert unreported[DISCOVERY_CASE_ID].object_level is False
        assert unreported[DISCOVERY_CASE_ID].attribution_id is None
        unreported_attr = {
            row.bad_case_id: row for row in _v2_attribution_rows(facts_without_reports)
        }
        assert unreported_attr[MEMBER_CASE_ID].source == "skipped"
        assert unreported_attr[MEMBER_CASE_ID].member_id == MEMBER_ONE_ID
        assert unreported_attr[MEMBER_CASE_ID].member_name == MEMBER_ONE_NAME
        assert unreported_attr[MEMBER_CASE_ID].object_level is False
        assert unreported_attr[DISCOVERY_CASE_ID].object_level is False
        assert unreported_attr[DISCOVERY_CASE_ID].attribution_id == ""

    finally:
        await database.dispose()


async def test_single_member_run_still_attributes_the_discovery_case(
    single_member: ObjectLevelHarness,
) -> None:
    """The sole member keeps the historical attribution path and cache key shape."""
    harness = single_member
    candidates = await _candidates(harness.database, harness.run_id)
    discovery = candidates[DISCOVERY_CASE_ID]
    member = candidates[MEMBER_CASE_ID]

    assert [item.bad_case_id for item in harness.engine.items] == [
        DISCOVERY_CASE_ID,
        MEMBER_CASE_ID,
    ]
    assert {item.member_id for item in harness.engine.items} == {MEMBER_ONE_ID}
    assert {item.probe_object for item in harness.engine.items} == {MEMBER_ONE_NAME}
    assert discovery.probe_id is not None
    assert member.probe_id is not None
    assert harness.summary.created == 2
    assert harness.summary.evidence_skipped == 0
    assert harness.summary.skipped == 0

    run = await _load_run(harness.database, harness.run_id)
    facts = await _facts_with(harness.database, run, with_reports=True)
    attribution_rows = {row.bad_case_id: row for row in _v2_attribution_rows(facts)}
    discovery_row = attribution_rows[DISCOVERY_CASE_ID]
    assert discovery_row.object_level is False
    assert discovery_row.member_id == MEMBER_ONE_ID
    assert discovery_row.member_name == MEMBER_ONE_NAME
    assert discovery_row.source == "fresh"

    potential_rows = {row.bad_case_id: row for row in _v2_potential_rows(facts)}
    assert potential_rows[DISCOVERY_CASE_ID].hit_members == [MEMBER_ONE_NAME]


async def test_historical_object_report_keeps_the_object_level_projection(
    tmp_path: Path,
) -> None:
    """Only a persisted object-scope report revives the retired objectLevel flag."""
    database = await _open_database(tmp_path, "historical-object")
    try:
        await _seed_run(
            database,
            TWO_MEMBER_RUN_ID,
            targets=[
                _member_target(MEMBER_ONE_ID, MEMBER_ONE_NAME, "agents/code-generator"),
                _member_target(MEMBER_TWO_ID, MEMBER_TWO_NAME, "skills/codespec"),
            ],
        )
        run = await _load_run(database, TWO_MEMBER_RUN_ID)
        probe_id = "probe-historical-object"
        await AttributionRepository(database).write_probe_and_link(
            ProbeWrite(
                probe_id=probe_id,
                workspace_id=WORKSPACE_ID,
                session_id=SESSION_ID,
                bad_case_id=MEMBER_CASE_ID,
                probe_type="agent",
                probe_object=TWO_MEMBER_RUN_ID,
                object_version="digest:members",
                attribute_type=None,
                conclusion="non_target",
                confidence=0.5,
                probe_description="历史对象级结论",
                probe_analysis="历史对象级分析",
                policy_version="v1",
                attribution_engine="rule-v1",
                created_run_id=TWO_MEMBER_RUN_ID,
                created_at=NOW,
                updated_at=NOW,
                report_payload={"targetScope": "object", "outcome": "unattributed"},
                execution_manifest={"scope": "object"},
                execution_manifest_hash=canonical_json_hash({"scope": "object"}),
                member_id=None,
            ),
            TWO_MEMBER_RUN_ID,
            NOW,
        )
        facts = await _facts_with(database, run, with_reports=True)

        # Step 3 reads the flag from the report, not from the candidate hint:
        # the case carries MEMBER_ONE_ID yet still shows the historical caliber.
        potential_rows = {row.bad_case_id: row for row in _v2_potential_rows(facts)}
        assert potential_rows[MEMBER_CASE_ID].object_level is True
        assert potential_rows[MEMBER_CASE_ID].member_id == MEMBER_ONE_ID
        assert potential_rows[DISCOVERY_CASE_ID].object_level is False

        attribution_rows = {row.bad_case_id: row for row in _v2_attribution_rows(facts)}
        object_row = attribution_rows[MEMBER_CASE_ID]
        assert object_row.object_level is True
        assert object_row.member_id is None
        assert object_row.member_name is None
        assert object_row.attribution_id == probe_id
        assert attribution_rows[DISCOVERY_CASE_ID].object_level is False

        facts.cluster_links["cluster-object"] = (probe_id,)
        cluster_cases = {case.bad_case_id: case for case in _cluster_cases(facts, "cluster-object")}
        assert cluster_cases[MEMBER_CASE_ID].object_level is True
        assert cluster_cases[MEMBER_CASE_ID].member_id is None

        step = await _stage_service(database).build_step_payload(facts, "attribution")
        summary = cast(StepAttributionPayload, step.payload).summary
        assert summary.object_level == 1
        assert summary.object_level_attributed == 1
        assert summary.object_level_skipped == 0
    finally:
        await database.dispose()


async def test_step4_summary_counts_self_cases_in_the_joint_caliber(
    tmp_path: Path,
) -> None:
    """The stats card folds self cases into the joint and unattributed counts."""
    database = await _open_database(tmp_path, "self-joint-summary")
    try:
        await _seed_run(
            database,
            TWO_MEMBER_RUN_ID,
            targets=[
                _member_target(MEMBER_ONE_ID, MEMBER_ONE_NAME, "agents/code-generator"),
                _member_target(MEMBER_TWO_ID, MEMBER_TWO_NAME, "skills/codespec"),
            ],
        )
        run = await _load_run(database, TWO_MEMBER_RUN_ID)

        class ZeroFindingEngine(RecordingEngine):
            """Return the unattributed verdict for every joint case."""

            async def attribute(self, item: AttributionInput) -> AttributionResult:
                result = await super().attribute(item)
                if item.scope == "joint":
                    return replace(
                        result,
                        findings=(),
                        conclusion="inconclusive",
                        category=None,
                        reason="证据不足",
                        case_summary="无法定位到冻结成员",
                        outcome="unattributed",
                    )
                return result

        engine = ZeroFindingEngine()
        await AttributionRunner(
            AttributionRepository(database),
            engine_factory=lambda _: engine,
        ).run(run, _runner_cases(), cache_enabled=True)
        facts = await _facts_with(database, run, with_reports=True)
        step = await _stage_service(database).build_step_payload(facts, "attribution")
        payload = cast(StepAttributionPayload, step.payload)

        summary = payload.summary
        assert summary.joint_cases == 2
        assert summary.unattributed_cases == 2
        assert summary.multi_object_cases == 0
        assert summary.multi_member_cases == 0
        assert summary.object_level == 0
        rows = {row.bad_case_id: row for row in payload.rows}
        assert set(rows) == {DISCOVERY_CASE_ID, MEMBER_CASE_ID}
        for row in rows.values():
            assert row.joint is True
            assert row.outcome == "unattributed"
            assert row.findings == []
    finally:
        await database.dispose()
