"""Unconditional joint attribution: self, discovery, and binding batches share one rule.

Multi-member runs and binding batches attribute every included case jointly
under the evolution-object identity; the reporting member and the Session hits
are hints only. A single-member run or batch keeps the historical member path
so its cache identity stays byte-for-byte compatible.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

import pytest
from sqlalchemy import delete, insert, select, update

from app.db.base import Database
from app.db.crud.attributions import (
    AttributionRepository,
    CandidateWrite,
    EvolutionRunCandidateRepository,
    ProbeWrite,
)
from app.db.crud.potential import ObjectType
from app.db.models.domain import (
    bad_case_analysis,
    evolution_target_members,
    evolution_targets,
    probe_reports,
)
from app.db.models.evolution import (
    EvolutionRunRecord,
    evolution_run_candidate_probes,
    evolution_runs,
)
from app.service.evolution.attribution import (
    AttributionEngine,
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
    canonical_json_hash,
    default_execution_manifest,
)
from app.service.evolution.potential import (
    MatchCondition,
    MatchTarget,
    PotentialCase,
    latest_candidate_reports,
)
from tests.attribution.support import (
    LATER,
    NOW,
    SESSION_ID,
    WORKSPACE_ID,
    potential_case,
    seed_case,
)
from tests.attribution.test_object_level_attribution import (
    DISCOVERY_CASE_ID,
    DISCOVERY_OBJECT,
    MEMBER_CASE_ID,
    MEMBER_ONE_ID,
    MEMBER_ONE_NAME,
    MEMBER_TWO_ID,
    MEMBER_TWO_NAME,
    RecordingEngine,
    _load_run,
    _member_target,
    _open_database,
    _runner_cases,
    _seed_run,
)

pytestmark = pytest.mark.asyncio

TWO_MEMBER_RUN_ID = "run-unconditional-two"
SINGLE_MEMBER_RUN_ID = "run-unconditional-single"
DECLARED_MEMBER_CASE_ID = "bc-declared-member-name"
BATCH_TARGET_ID = "target-unconditional-batch"
BATCH_ID = "batch-unconditional-772"
BATCH_OWNER = "worker-772"

TWO_MEMBERS: list[dict[str, str]] = [
    {
        "member_id": MEMBER_ONE_ID,
        "object_type": "agent",
        "object_name": MEMBER_ONE_NAME,
        "sub_dir": "agents/code-generator",
    },
    {
        "member_id": MEMBER_TWO_ID,
        "object_type": "agent",
        "object_name": MEMBER_TWO_NAME,
        "sub_dir": "skills/codespec",
    },
]
ONE_MEMBER: list[dict[str, str]] = [TWO_MEMBERS[0]]

REPO_URL = "https://example.invalid/targets.git"


def _batch(members: list[dict[str, str]]) -> BindingBatch:
    """Build one binding batch whose frozen members match the seeded target."""
    targets = tuple(
        AttributionTarget(
            member["object_type"],
            member["object_name"],
            "v2.0.0",
            f"tag:{member['object_name']}",
            member["sub_dir"],
            member_id=member["member_id"],
        )
        for member in members
    )
    return BindingBatch(
        BATCH_ID,
        BATCH_OWNER,
        WORKSPACE_ID,
        "agent",
        members[0]["object_name"],
        "v2.0.0",
        f"tag:{members[0]['object_name']}",
        REPO_URL,
        members[0]["sub_dir"],
        "rule-v1",
        "attribute-badcases",
        1,
        "a" * 64,
        targets=targets,
        evolution_object_id=BATCH_TARGET_ID,
    )


def _condition(members: list[dict[str, str]]) -> MatchCondition:
    """Build the matcher condition the binding worker derives from its target."""
    return MatchCondition(
        workspace_id=WORKSPACE_ID,
        target_type="agent",
        target_name=members[0]["object_name"],
        target_version="v2.0.0",
        target_revision=f"tag:{members[0]['object_name']}",
        window_start=NOW,
        window_end=LATER,
        targets=tuple(
            MatchTarget(
                object_type=cast(ObjectType, member["object_type"]),
                object_name=member["object_name"],
                target_version="v2.0.0",
                target_revision=f"tag:{member['object_name']}",
                member_id=member["member_id"],
                sub_dir=member["sub_dir"],
            )
            for member in members
        ),
        evolution_object_id=BATCH_TARGET_ID,
    )


async def _seed_batch_target(
    database: Database,
    *,
    generation: str,
    owner: str,
    members: list[dict[str, str]],
) -> None:
    """Insert one enabled evolution target whose generation matches the batch."""
    async with database.transaction() as session:
        await session.execute(
            insert(evolution_targets).values(
                id=BATCH_TARGET_ID,
                workspace_id=WORKSPACE_ID,
                object_type=members[0]["object_type"],
                object_name=members[0]["object_name"],
                repo_url=REPO_URL,
                sub_dir=members[0]["sub_dir"],
                default_ref="v2.0.0",
                validation_project_id="validate",
                test_project_id="test",
                enabled=True,
                attribution_generation=generation,
                attribution_owner=owner,
                created_at=NOW,
                updated_at=NOW,
            ),
        )
        await session.execute(
            insert(evolution_target_members).values(
                [
                    {
                        "id": member["member_id"],
                        "workspace_id": WORKSPACE_ID,
                        "target_id": BATCH_TARGET_ID,
                        "seq": seq,
                        "object_type": member["object_type"],
                        "object_name": member["object_name"],
                        "sub_dir": member["sub_dir"],
                        "created_at": NOW,
                    }
                    for seq, member in enumerate(members)
                ]
            ),
        )


async def _seed_batch_cases(database: Database) -> None:
    """Seed the two reported bad cases a binding batch attributes."""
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


async def _seed_declared_member_case(database: Database, run_id: str) -> None:
    """Seed a discovery case whose declared object is a member name."""
    await seed_case(
        database,
        DECLARED_MEMBER_CASE_ID,
        case_type="discovery",
        object_name=MEMBER_ONE_NAME,
        object_type="agent",
        title="声明对象恰好是成员名",
    )
    await EvolutionRunCandidateRepository(database).upsert_many(
        (
            CandidateWrite(
                id=f"candidate-{run_id}-{DECLARED_MEMBER_CASE_ID}",
                run_id=run_id,
                workspace_id=WORKSPACE_ID,
                session_id=SESSION_ID,
                bad_case_id=DECLARED_MEMBER_CASE_ID,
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
                object_name=MEMBER_ONE_NAME,
                evolution_object_id=None,
                member_id=MEMBER_ONE_ID,
                source_evidence={"name": MEMBER_ONE_NAME, "type": "discovery"},
            ),
        ),
    )


async def _enable_latest_reports_only(database: Database, run_id: str) -> None:
    """Flip one seeded run onto the latestReportsOnly prefetch policy."""
    statement = (
        update(evolution_runs)
        .where(evolution_runs.c.id == run_id)
        .values(
            potential_policy={
                "preset": "default",
                "legacyRule": False,
                "latestReportsOnly": True,
            }
        )
    )
    async with database.transaction() as session:
        await session.execute(statement)


async def _clear_run_links(database: Database, run_id: str, case_ids: Sequence[str]) -> None:
    """Detach run junction rows and candidate pointers for a cache round trip."""
    await EvolutionRunCandidateRepository(database).clear_probe_links(run_id, case_ids)
    statement = delete(evolution_run_candidate_probes).where(
        evolution_run_candidate_probes.c.run_id == run_id,
        evolution_run_candidate_probes.c.bad_case_id.in_(tuple(case_ids)),
    )
    async with database.transaction() as session:
        await session.execute(statement)


async def _run_cases(
    database: Database,
    run: EvolutionRunRecord | BindingBatch,
    engine: AttributionEngine,
    cases: Sequence[PotentialCase],
    *,
    cache_enabled: bool,
) -> AttributionRunSummary:
    """Execute the runner with one deterministic engine."""
    return await AttributionRunner(
        AttributionRepository(database),
        engine_factory=lambda _: engine,
    ).run(run, cases, cache_enabled=cache_enabled)


async def _probe_rows(database: Database, case_id: str) -> list[dict[str, Any]]:
    """Return every persisted probe row of one case across runs and batches."""
    statement = (
        select(
            probe_reports.c.probe_id,
            probe_reports.c.member_id,
            probe_reports.c.binding_generation,
            probe_reports.c.report_payload,
            probe_reports.c.execution_manifest,
        )
        .select_from(
            probe_reports.join(
                bad_case_analysis,
                bad_case_analysis.c.probe_id == probe_reports.c.probe_id,
            )
        )
        .where(bad_case_analysis.c.bad_case_id == case_id)
    )
    async with database.session() as session:
        rows = (await session.execute(statement)).mappings().all()
    return [dict(row) for row in rows]


async def _delete_joint_row(database: Database, case_id: str) -> None:
    """Remove the object-identity joint row to simulate crash residue."""
    statement = (
        select(probe_reports.c.probe_id)
        .select_from(
            probe_reports.join(
                bad_case_analysis,
                bad_case_analysis.c.probe_id == probe_reports.c.probe_id,
            )
        )
        .where(
            bad_case_analysis.c.bad_case_id == case_id,
            probe_reports.c.member_id.is_(None),
        )
    )
    async with database.transaction() as session:
        probe_ids: tuple[str, ...] = tuple((await session.execute(statement)).scalars())
        await session.execute(
            delete(bad_case_analysis).where(bad_case_analysis.c.probe_id.in_(probe_ids))
        )
        await session.execute(delete(probe_reports).where(probe_reports.c.probe_id.in_(probe_ids)))


def test_scope_and_member_target_follow_the_member_count() -> None:
    """Multi-member runs and batches are joint; only one member keeps member scope."""
    two = _batch(TWO_MEMBERS)
    single = _batch(ONE_MEMBER)
    for case in _runner_cases():
        assert _candidate_scope(two, case) == "joint"
        assert _candidate_scope(single, case) == "member"
    assert resolve_member_target(two) is None
    resolved = resolve_member_target(single)
    assert resolved is not None and resolved.member_id == MEMBER_ONE_ID


@pytest.mark.parametrize(
    "session_members",
    [
        pytest.param(None, id="session-hits-present"),
        pytest.param([], id="session-rows-without-hits"),
        pytest.param(["ghost-member"], id="drifted-member-names"),
    ],
)
async def test_every_case_runs_jointly_regardless_of_session_hits(
    tmp_path: Path, session_members: list[str] | None
) -> None:
    """Missing Session rows or drifted member names never shrink to object scope."""
    database = await _open_database(tmp_path, f"unconditional-{session_members is None}")
    try:
        await _seed_run(
            database,
            TWO_MEMBER_RUN_ID,
            targets=[
                _member_target(MEMBER_ONE_ID, MEMBER_ONE_NAME, "agents/code-generator"),
                _member_target(MEMBER_TWO_ID, MEMBER_TWO_NAME, "skills/codespec"),
            ],
            session_members=session_members,
        )
        run = await _load_run(database, TWO_MEMBER_RUN_ID)
        engine = RecordingEngine()
        summary = await _run_cases(database, run, engine, _runner_cases(), cache_enabled=True)

        assert {item.scope for item in engine.items} == {"joint"}
        assert {item.member_id for item in engine.items} == {None}
        assert summary.joint_cases == 2
        assert summary.evidence_skipped == 0
        assert summary.failed == 0
        for case_id in (DISCOVERY_CASE_ID, MEMBER_CASE_ID):
            rows = await _probe_rows(database, case_id)
            assert {row["member_id"] for row in rows} == {None, MEMBER_ONE_ID, MEMBER_TWO_ID}
            scopes = {(row["report_payload"] or {}).get("targetScope") for row in rows}
            assert scopes == {"joint", "member"}
    finally:
        await database.dispose()


async def test_self_case_input_carries_reporter_and_hit_hints(tmp_path: Path) -> None:
    """The reporting member and the Session hits travel as hints on joint input."""
    database = await _open_database(tmp_path, "unconditional-hints")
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
        await _run_cases(database, run, engine, _runner_cases(), cache_enabled=True)

        self_item = next(item for item in engine.items if item.bad_case_id == MEMBER_CASE_ID)
        assert self_item.scope == "joint"
        assert self_item.member_id is None
        assert self_item.reported_by == MEMBER_ONE_ID
        assert self_item.hit_members == (MEMBER_ONE_NAME, MEMBER_TWO_NAME)
        discovery_item = next(
            item for item in engine.items if item.bad_case_id == DISCOVERY_CASE_ID
        )
        assert discovery_item.reported_by is None
        assert discovery_item.hit_members == (MEMBER_ONE_NAME, MEMBER_TWO_NAME)
    finally:
        await database.dispose()


async def test_declared_member_object_discovery_stays_joint(tmp_path: Path) -> None:
    """A discovery case declaring a member name is not pre-bound to that member."""
    database = await _open_database(tmp_path, "unconditional-declared")
    try:
        await _seed_run(
            database,
            TWO_MEMBER_RUN_ID,
            targets=[
                _member_target(MEMBER_ONE_ID, MEMBER_ONE_NAME, "agents/code-generator"),
                _member_target(MEMBER_TWO_ID, MEMBER_TWO_NAME, "skills/codespec"),
            ],
        )
        await _seed_declared_member_case(database, TWO_MEMBER_RUN_ID)
        run = await _load_run(database, TWO_MEMBER_RUN_ID)
        engine = RecordingEngine()
        cases = (
            *_runner_cases(),
            potential_case(
                DECLARED_MEMBER_CASE_ID,
                bad_case_type="discovery",
                hit_reason="after_object",
                object_name=MEMBER_ONE_NAME,
                object_type="agent",
                member_id=MEMBER_ONE_ID,
            ),
        )
        await _run_cases(database, run, engine, cases, cache_enabled=True)

        item = next(i for i in engine.items if i.bad_case_id == DECLARED_MEMBER_CASE_ID)
        assert item.scope == "joint"
        assert item.member_id is None
        assert item.reported_by == MEMBER_ONE_ID
        assert {member.member_id for member in item.object_members} == {
            MEMBER_ONE_ID,
            MEMBER_TWO_ID,
        }
        rows = await _probe_rows(database, DECLARED_MEMBER_CASE_ID)
        assert {row["member_id"] for row in rows} == {None, MEMBER_ONE_ID, MEMBER_TWO_ID}
        # Completion is owned by the object-identity key; the member keys only
        # link the joint case's split finding rows.
        linked = await AttributionRepository(database).linked_probe_reports(TWO_MEMBER_RUN_ID)
        assert (DECLARED_MEMBER_CASE_ID, None) in linked
    finally:
        await database.dispose()


async def test_two_member_binding_batch_runs_jointly_once(tmp_path: Path) -> None:
    """A multi-member batch attributes every case jointly in a single execution."""
    database = await _open_database(tmp_path, "unconditional-batch-joint")
    try:
        await _seed_batch_target(
            database, generation=BATCH_ID, owner=BATCH_OWNER, members=TWO_MEMBERS
        )
        await _seed_batch_cases(database)
        batch = _batch(TWO_MEMBERS)
        engine = RecordingEngine()
        summary = await _run_cases(database, batch, engine, _runner_cases(), cache_enabled=False)

        assert len(engine.items) == 2
        for item in engine.items:
            assert item.scope == "joint"
            assert {member.member_id for member in item.object_members} == {
                MEMBER_ONE_ID,
                MEMBER_TWO_ID,
            }
        for case_id in (DISCOVERY_CASE_ID, MEMBER_CASE_ID):
            rows = await _probe_rows(database, case_id)
            assert {row["member_id"] for row in rows} == {None, MEMBER_ONE_ID, MEMBER_TWO_ID}
            assert all(row["binding_generation"] == BATCH_ID for row in rows)
        assert summary.joint_cases == 2
        assert summary.failed == 0
        assert summary.evidence_skipped == 0
    finally:
        await database.dispose()


async def test_single_member_binding_batch_keeps_member_scope(tmp_path: Path) -> None:
    """A single-member batch keeps the member path and its member completion key."""
    database = await _open_database(tmp_path, "unconditional-batch-single")
    try:
        await _seed_batch_target(
            database, generation=BATCH_ID, owner=BATCH_OWNER, members=ONE_MEMBER
        )
        await _seed_batch_cases(database)
        batch = _batch(ONE_MEMBER)
        engine = RecordingEngine()
        summary = await _run_cases(database, batch, engine, _runner_cases(), cache_enabled=False)

        assert {item.scope for item in engine.items} == {"member"}
        assert {item.member_id for item in engine.items} == {MEMBER_ONE_ID}
        assert summary.joint_cases == 0
        completed = await latest_candidate_reports(
            AttributionRepository(database),
            _condition(ONE_MEMBER),
            _runner_cases(),
            generation=BATCH_ID,
        )
        assert {DISCOVERY_CASE_ID, MEMBER_CASE_ID} <= set(completed)
    finally:
        await database.dispose()


async def test_batch_completion_is_judged_by_the_object_identity_row(tmp_path: Path) -> None:
    """The joint row owns completion; deleting it re-queues exactly that case."""
    database = await _open_database(tmp_path, "unconditional-batch-retry")
    try:
        await _seed_batch_target(
            database, generation=BATCH_ID, owner=BATCH_OWNER, members=TWO_MEMBERS
        )
        await _seed_batch_cases(database)
        batch = _batch(TWO_MEMBERS)
        condition = _condition(TWO_MEMBERS)
        repository = AttributionRepository(database)
        cases = _runner_cases()
        first = RecordingEngine()
        await _run_cases(database, batch, first, cases, cache_enabled=False)
        completed = await latest_candidate_reports(
            repository, condition, cases, generation=BATCH_ID
        )
        assert {DISCOVERY_CASE_ID, MEMBER_CASE_ID} <= set(completed)

        await _delete_joint_row(database, DISCOVERY_CASE_ID)
        pending_after_loss = await latest_candidate_reports(
            repository, condition, cases, generation=BATCH_ID
        )
        assert DISCOVERY_CASE_ID not in pending_after_loss
        assert MEMBER_CASE_ID in pending_after_loss

        before = {
            row["probe_id"]
            for row in await _probe_rows(database, DISCOVERY_CASE_ID)
            if row["member_id"] is not None
        }
        # The worker judges completion; the runner re-runs exactly the pending case.
        pending = tuple(c for c in cases if c.bad_case_id not in pending_after_loss)
        second = RecordingEngine()
        summary = await _run_cases(database, batch, second, pending, cache_enabled=False)
        assert [item.bad_case_id for item in second.items] == [DISCOVERY_CASE_ID]
        assert summary.joint_cases == 1
        member_rows = [
            row
            for row in await _probe_rows(database, DISCOVERY_CASE_ID)
            if row["member_id"] is not None
        ]
        assert len(member_rows) == 2
        # The idempotent upsert converges on the surviving member rows.
        assert {row["probe_id"] for row in member_rows} == before
        joint = [
            row
            for row in await _probe_rows(database, DISCOVERY_CASE_ID)
            if row["member_id"] is None
        ]
        assert len(joint) == 1
        completed_again = await latest_candidate_reports(
            repository, condition, cases, generation=BATCH_ID
        )
        assert {DISCOVERY_CASE_ID, MEMBER_CASE_ID} <= set(completed_again)
    finally:
        await database.dispose()


def test_member_manifest_snapshot_stays_byte_identical() -> None:
    """A member-scope manifest ignores the hint fields, even when callers set them."""
    common: dict[str, object] = {
        "workspace_id": WORKSPACE_ID,
        "bad_case_id": MEMBER_CASE_ID,
        "target_type": "agent",
        "target_name": MEMBER_ONE_NAME,
        "target_version": "tag:v2.0.0",
        "policy_version": "v1",
        "engine": "rule-v1",
        "session_id": SESSION_ID,
        "hit_reason": "self_report",
        "order_state": "comparable",
        "object_trigger_at": NOW,
        "case_trigger_at": NOW,
        "evolution_object_id": BATCH_TARGET_ID,
        "member_id": MEMBER_ONE_ID,
    }
    baseline = default_execution_manifest(**common)  # type: ignore[arg-type]
    hinted = default_execution_manifest(
        reported_by=MEMBER_ONE_ID,
        hit_members=(MEMBER_ONE_NAME, MEMBER_TWO_NAME),
        **common,  # type: ignore[arg-type]
    )
    assert "reportedBy" not in baseline.snapshot()
    assert "hitMembers" not in hinted.snapshot()
    assert hinted.snapshot() == baseline.snapshot()
    assert hinted.content_hash == baseline.content_hash
    assert canonical_json_hash(hinted.snapshot()) == hinted.content_hash


async def test_single_member_run_cache_key_survives_a_cache_round_trip(
    tmp_path: Path,
) -> None:
    """A retried single-member run reuses both reports without re-execution."""
    database = await _open_database(tmp_path, "unconditional-single-reuse")
    try:
        await _seed_run(
            database,
            SINGLE_MEMBER_RUN_ID,
            targets=[_member_target(MEMBER_ONE_ID, MEMBER_ONE_NAME, "agents/code-generator")],
        )
        run = await _load_run(database, SINGLE_MEMBER_RUN_ID)
        first = RecordingEngine()
        await _run_cases(database, run, first, _runner_cases(), cache_enabled=True)
        await _clear_run_links(
            database,
            SINGLE_MEMBER_RUN_ID,
            [DISCOVERY_CASE_ID, MEMBER_CASE_ID],
        )
        second = RecordingEngine()
        summary = await _run_cases(database, run, second, _runner_cases(), cache_enabled=True)
        assert second.items == []
        assert summary.reused == 2
        assert summary.skipped == 0
    finally:
        await database.dispose()


async def test_single_member_manifest_holds_no_hint_fields(tmp_path: Path) -> None:
    """Persisted single-member manifests never carry the hint keys."""
    database = await _open_database(tmp_path, "unconditional-single-manifest")
    try:
        await _seed_run(
            database,
            SINGLE_MEMBER_RUN_ID,
            targets=[_member_target(MEMBER_ONE_ID, MEMBER_ONE_NAME, "agents/code-generator")],
        )
        run = await _load_run(database, SINGLE_MEMBER_RUN_ID)
        engine = RecordingEngine()
        await _run_cases(database, run, engine, _runner_cases(), cache_enabled=True)
        assert {item.scope for item in engine.items} == {"member"}
        for case_id in (DISCOVERY_CASE_ID, MEMBER_CASE_ID):
            for row in await _probe_rows(database, case_id):
                manifest = row["execution_manifest"] or {}
                assert "reportedBy" not in manifest
                assert "hitMembers" not in manifest
    finally:
        await database.dispose()


async def test_single_member_prefetch_path_reuses_reports(tmp_path: Path) -> None:
    """The latestReportsOnly prefetch keeps serving sole-member runs."""
    database = await _open_database(tmp_path, "unconditional-prefetch")
    try:
        await _seed_run(
            database,
            SINGLE_MEMBER_RUN_ID,
            targets=[_member_target(MEMBER_ONE_ID, MEMBER_ONE_NAME, "agents/code-generator")],
        )
        await _enable_latest_reports_only(database, SINGLE_MEMBER_RUN_ID)
        repository = AttributionRepository(database)
        for index, case_id in enumerate((DISCOVERY_CASE_ID, MEMBER_CASE_ID)):
            await repository.write_probe_and_link(
                ProbeWrite(
                    probe_id=f"probe-prefetch-{index}",
                    workspace_id=WORKSPACE_ID,
                    session_id=SESSION_ID,
                    bad_case_id=case_id,
                    probe_type="agent",
                    probe_object=MEMBER_ONE_NAME,
                    object_version="tag:code-generator",
                    attribute_type="prompt",
                    conclusion="attributed",
                    confidence=0.8,
                    probe_description="历史报告",
                    probe_analysis="历史分析",
                    policy_version="v1",
                    attribution_engine="rule-v1",
                    created_run_id=SINGLE_MEMBER_RUN_ID,
                    created_at=NOW,
                    updated_at=NOW,
                    execution_manifest_hash=canonical_json_hash({"case": case_id}),
                    member_id=MEMBER_ONE_ID,
                ),
                None,
                NOW,
            )
        run = await _load_run(database, SINGLE_MEMBER_RUN_ID)
        engine = RecordingEngine()
        summary = await _run_cases(database, run, engine, _runner_cases(), cache_enabled=True)
        assert engine.items == []
        assert summary.reused == 2
        assert summary.skipped == 0
    finally:
        await database.dispose()
