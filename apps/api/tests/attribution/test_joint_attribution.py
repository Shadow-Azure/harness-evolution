"""Joint attribution: 0/1/N findings, persistence, projection, and cache reuse."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import pytest
import pytest_asyncio

from app.db.base import Database
from app.db.crud.attributions import (
    AttributionRecord,
    AttributionRepository,
    EvolutionRunCandidateRepository,
)
from app.db.models.evolution import EvolutionRunRecord
from app.service.evolution.attribution import (
    AttributionEngine,
    AttributionInput,
    AttributionResult,
    AttributionRunner,
    AttributionRunSummary,
    attached_attribution_failures,
)
from app.service.evolution.attribution_contracts import AttributionFinding
from app.service.evolution.engine.contracts import RunBlocked
from app.service.evolution.stages import _v2_attribution_rows
from tests.attribution.support import potential_case
from tests.attribution.test_object_level_attribution import (
    DISCOVERY_CASE_ID,
    MEMBER_CASE_ID,
    MEMBER_ONE_ID,
    MEMBER_ONE_NAME,
    MEMBER_TWO_ID,
    MEMBER_TWO_NAME,
    TWO_MEMBER_RUN_ID,
    _facts_with,
    _load_run,
    _member_target,
    _open_database,
    _runner_cases,
    _seed_run,
)

pytestmark = pytest.mark.asyncio


class FindingEngine:
    """Engine that returns a caller-chosen number of joint findings."""

    key = "rule-v1"

    def __init__(self, findings: int) -> None:
        """Store the requested finding count and the observed inputs."""
        self.findings = findings
        self.items: list[AttributionInput] = []

    async def attribute(self, item: AttributionInput) -> AttributionResult:
        """Return one result with ``findings`` member conclusions."""
        self.items.append(item)
        members: tuple[tuple[str, str, Literal["agent"]], ...] = (
            (MEMBER_ONE_ID, MEMBER_ONE_NAME, "agent"),
            (MEMBER_TWO_ID, MEMBER_TWO_NAME, "agent"),
        )
        resolved = tuple(
            AttributionFinding(
                member_id=member_id,
                object_type=object_type,
                object_name=object_name,
                object_version="tag:v2.0.0",
                role="primary" if index == 0 else "contributing",
                conclusion="attributed",
                category="prompt",
                problem=f"{object_name} 的问题",
                analysis=f"{object_name} 的分析",
                confidence=0.8,
            )
            for index, (member_id, object_name, object_type) in enumerate(
                members[: self.findings],
            )
        )
        return AttributionResult(
            conclusion="attributed" if resolved else "inconclusive",
            category="prompt" if resolved else None,
            confidence=0.8,
            reason="联合结论",
            reasoning="联合分析",
            findings=resolved,
            case_summary="case 级结论" if resolved else "证据不足: 无法定位成员",
            outcome="attributed" if resolved else "unattributed",
        )


def _engine(findings: int) -> FindingEngine:
    return FindingEngine(findings)


class ZeroFindingEngine:
    """Engine that emits a configured zero-finding verdict for the joint case."""

    key = "rule-v1"

    def __init__(
        self,
        conclusion: Literal["attributed", "non_target", "inconclusive"],
        category: Literal["model", "prompt", "error", "flow", "context"] | None,
    ) -> None:
        """Store the case-level verdict the joint emission should carry."""
        self.conclusion = conclusion
        self.category = category
        self.items: list[AttributionInput] = []

    async def attribute(self, item: AttributionInput) -> AttributionResult:
        """Return the configured zero-finding joint result and a member result."""
        self.items.append(item)
        if item.scope == "joint":
            return AttributionResult(
                conclusion=self.conclusion,
                category=self.category,
                confidence=0.8,
                reason="case 级结论未指向成员",
                reasoning="没有成员 finding",
                findings=(),
                case_summary="归因对象在冻结成员之外",
                # Deliberately inconsistent: zero findings must always persist
                # as unattributed regardless of the engine's outcome field.
                outcome="attributed",
            )
        return AttributionResult(
            conclusion="attributed",
            category="prompt",
            confidence=0.8,
            reason="成员结论",
            reasoning="成员分析",
            findings=(),
            case_summary="成员 case",
            outcome="attributed",
        )


class TimeoutMemberJointWriteEngine:
    """Engine that times out the self case and emits a zero-finding joint case."""

    key = "rule-v1"

    async def attribute(self, item: AttributionInput) -> AttributionResult:
        """Timeout the self case; let the sibling joint case reach persistence."""
        if item.bad_case_id == MEMBER_CASE_ID:
            raise TimeoutError("self attribution timed out")
        return AttributionResult(
            conclusion="inconclusive",
            category=None,
            confidence=0.5,
            reason="证据不足",
            reasoning="没有成员 finding",
            findings=(),
            case_summary="证据不足",
            outcome="unattributed",
        )


@dataclass
class JointHarness:
    """One migrated database and run seeded with two members."""

    database: Database
    run_id: str


@pytest_asyncio.fixture
async def joint_run(
    tmp_path: Path,
) -> AsyncIterator[tuple[JointHarness, EvolutionRunRecord]]:
    """Provide one two-member run with a discovery and a self case."""
    database = await _open_database(tmp_path, "joint")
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
        yield JointHarness(database, run.id), run
    finally:
        await database.dispose()


async def _records(database: Database, run_id: str, case_id: str) -> list[AttributionRecord]:
    """Return every persisted report row of one case."""
    return [
        record
        for record in await AttributionRepository(database).list_run_attributions(run_id)
        if record.bad_case_id == case_id
    ]


async def _run(
    database: Database,
    run: EvolutionRunRecord,
    engine: AttributionEngine,
) -> AttributionRunSummary:
    """Execute the runner with one deterministic engine."""
    return await AttributionRunner(
        AttributionRepository(database),
        engine_factory=lambda _: engine,
    ).run(run, _runner_cases(), cache_enabled=True)


@pytest.mark.parametrize(
    ("count", "expected_rows", "member_rows", "unattributed"),
    [
        (0, 1, 0, 1),
        (1, 2, 1, 0),
        (2, 3, 2, 0),
    ],
)
async def test_joint_attribution_persists_zero_one_and_two_findings(
    joint_run: tuple[JointHarness, EvolutionRunRecord],
    count: int,
    expected_rows: int,
    member_rows: int,
    unattributed: int,
) -> None:
    """0/1/N findings produce one joint row plus one row per member."""
    harness, run = joint_run
    engine = _engine(count)
    summary = await _run(harness.database, run, engine)

    discovery_items = [item for item in engine.items if item.bad_case_id == DISCOVERY_CASE_ID]
    assert len(discovery_items) == 1
    assert discovery_items[0].scope == "joint"
    assert {member.member_id for member in discovery_items[0].object_members} == {
        MEMBER_ONE_ID,
        MEMBER_TWO_ID,
    }

    records = await _records(harness.database, harness.run_id, DISCOVERY_CASE_ID)
    assert len(records) == expected_rows
    assert summary.joint_cases == 2
    assert summary.unattributed_cases == 2 * unattributed
    assert summary.multi_object_cases == (2 if count > 1 else 0)
    assert summary.member_reports == 2 * member_rows
    joint = next(record for record in records if record.member_id is None)
    payload = joint.report_payload or {}
    assert payload.get("targetScope") == "joint"
    assert payload.get("outcome") == ("unattributed" if count == 0 else "attributed")
    findings = payload.get("findings")
    assert isinstance(findings, list)
    assert len(findings) == count
    if count == 0:
        assert joint.conclusion == "inconclusive"
        warnings = payload.get("warnings")
        assert isinstance(warnings, list)
        assert "ATTRIBUTION_WITHOUT_MEMBER" not in warnings

    facts = await _facts_with(harness.database, run, with_reports=True)
    rows = [row for row in _v2_attribution_rows(facts) if row.bad_case_id == DISCOVERY_CASE_ID]
    assert len(rows) == 1
    if count == 1:
        assert rows[0].joint is False
        assert rows[0].member_id == MEMBER_ONE_ID
        assert rows[0].findings == []
    else:
        assert rows[0].joint is True
        assert len(rows[0].findings) == count


@pytest.mark.parametrize(
    ("count", "expected_rows", "joint_outcome", "member_rows"),
    [
        (0, 1, "unattributed", 0),
        (1, 2, "attributed", 1),
        (2, 3, "attributed", 2),
    ],
)
async def test_self_case_persists_zero_one_and_two_findings(
    joint_run: tuple[JointHarness, EvolutionRunRecord],
    count: int,
    expected_rows: int,
    joint_outcome: str,
    member_rows: int,
) -> None:
    """A self case runs once jointly and persists 0/1/N findings like discovery."""
    harness, run = joint_run
    engine = _engine(count)
    self_case = potential_case(
        MEMBER_CASE_ID,
        bad_case_type="self",
        member_id=MEMBER_ONE_ID,
        object_name=MEMBER_ONE_NAME,
        object_type="agent",
    )
    summary = await AttributionRunner(
        AttributionRepository(harness.database),
        engine_factory=lambda _: engine,
    ).run(run, (self_case,), cache_enabled=True)

    items = [item for item in engine.items if item.bad_case_id == MEMBER_CASE_ID]
    assert len(items) == 1
    assert items[0].scope == "joint"
    assert items[0].member_id is None
    assert items[0].reported_by == MEMBER_ONE_ID
    assert {member.member_id for member in items[0].object_members} == {
        MEMBER_ONE_ID,
        MEMBER_TWO_ID,
    }

    records = await _records(harness.database, harness.run_id, MEMBER_CASE_ID)
    assert len(records) == expected_rows
    assert summary.joint_cases == 1
    assert summary.unattributed_cases == int(count == 0)
    assert summary.member_reports == member_rows
    joint = next(record for record in records if record.member_id is None)
    payload = joint.report_payload or {}
    assert payload.get("targetScope") == "joint"
    assert payload.get("outcome") == joint_outcome
    findings = payload.get("findings")
    assert isinstance(findings, list)
    assert len(findings) == count

    facts = await _facts_with(harness.database, run, with_reports=True)
    rows = [row for row in _v2_attribution_rows(facts) if row.bad_case_id == MEMBER_CASE_ID]
    assert len(rows) == 1
    if count == 1:
        assert rows[0].joint is False
        assert rows[0].member_id == MEMBER_ONE_ID
        assert rows[0].findings == []
    else:
        assert rows[0].joint is True
        assert len(rows[0].findings) == count


async def test_joint_second_invocation_skips_linked_cases(
    joint_run: tuple[JointHarness, EvolutionRunRecord],
) -> None:
    """A retried step fills only missing cases and never re-calls the Skill."""
    harness, run = joint_run
    first = _engine(2)
    await _run(harness.database, run, first)
    await EvolutionRunCandidateRepository(harness.database).clear_probe_links(
        harness.run_id,
        [DISCOVERY_CASE_ID, MEMBER_CASE_ID],
    )
    second = _engine(2)
    summary = await _run(harness.database, run, second)
    assert second.items == []
    assert summary.processed == 0
    assert summary.skipped == 2
    assert summary.joint_cases == 0


async def test_unattributed_case_does_not_enter_member_clusters(
    joint_run: tuple[JointHarness, EvolutionRunRecord],
) -> None:
    """An unattributed joint row stays visible and produces no clusterable probe."""
    harness, run = joint_run
    engine = _engine(0)
    await _run(harness.database, run, engine)
    clusterable = await AttributionRepository(harness.database).list_clusterable_probes(
        harness.run_id,
    )
    discovery_probes = {
        probe.probe_id for probe in clusterable if probe.bad_case_id == DISCOVERY_CASE_ID
    }
    assert discovery_probes == set()
    # The self case shares the same caliber: its unattributed row never seeds
    # a clusterable member probe either.
    self_probes = {probe.probe_id for probe in clusterable if probe.bad_case_id == MEMBER_CASE_ID}
    assert self_probes == set()
    records = await _records(harness.database, harness.run_id, DISCOVERY_CASE_ID)
    assert len(records) == 1
    assert records[0].member_id is None
    self_records = await _records(harness.database, harness.run_id, MEMBER_CASE_ID)
    assert len(self_records) == 1
    assert self_records[0].member_id is None

    facts = await _facts_with(harness.database, run, with_reports=True)
    rows = {row.bad_case_id: row for row in _v2_attribution_rows(facts)}
    self_row = rows[MEMBER_CASE_ID]
    assert self_row.joint is True
    assert self_row.outcome == "unattributed"
    assert self_row.findings == []
    assert rows[DISCOVERY_CASE_ID].outcome == "unattributed"


@pytest.mark.parametrize(
    ("conclusion", "category", "expected", "warns"),
    [
        ("attributed", "context", "non_target", True),
        ("non_target", None, "non_target", False),
        ("inconclusive", None, "inconclusive", False),
    ],
)
async def test_zero_finding_joint_verdict_is_preserved(
    joint_run: tuple[JointHarness, EvolutionRunRecord],
    conclusion: Literal["attributed", "non_target", "inconclusive"],
    category: Literal["model", "prompt", "error", "flow", "context"] | None,
    expected: Literal["non_target", "inconclusive"],
    warns: bool,
) -> None:
    """A zero-finding joint row keeps the case verdict and never clusters."""
    harness, run = joint_run
    engine = ZeroFindingEngine(conclusion, category)
    summary = await _run(harness.database, run, engine)

    records = await _records(harness.database, harness.run_id, DISCOVERY_CASE_ID)
    assert len(records) == 1
    joint = records[0]
    assert joint.member_id is None
    assert joint.conclusion == expected
    payload = joint.report_payload or {}
    assert payload.get("conclusion") == expected
    assert payload.get("outcome") == "unattributed"
    warnings = payload.get("warnings")
    assert isinstance(warnings, list)
    assert ("ATTRIBUTION_WITHOUT_MEMBER" in warnings) is warns
    assert summary.non_target == 2 * int(expected == "non_target")
    assert summary.unattributed_cases == 2
    assert summary.failed == 0

    clusterable = await AttributionRepository(harness.database).list_clusterable_probes(
        harness.run_id,
    )
    assert all(probe.bad_case_id != DISCOVERY_CASE_ID for probe in clusterable)


async def test_joint_report_construction_failure_is_case_scoped(
    joint_run: tuple[JointHarness, EvolutionRunRecord],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An invalid joint projection fails only that case and writes no partial row."""
    from app.service.evolution import attribution as attribution_module

    harness, run = joint_run
    original = attribution_module.build_attribution_report

    def fail_joint(*args: object, **kwargs: object) -> object:
        item = args[0] if args else None
        if (
            kwargs.get("scope") == "joint"
            and getattr(item, "bad_case_id", None) == DISCOVERY_CASE_ID
        ):
            raise ValueError("joint projection invalid")
        return original(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(attribution_module, "build_attribution_report", fail_joint)
    summary = await _run(harness.database, run, _engine(1))

    assert summary.failed == 1
    assert summary.failures[0].bad_case_id == DISCOVERY_CASE_ID
    assert summary.failures[0].reason == "report_invalid"
    assert await _records(harness.database, harness.run_id, DISCOVERY_CASE_ID) == []
    # The sibling self case still persists its joint rows.
    sibling = await _records(harness.database, harness.run_id, MEMBER_CASE_ID)
    assert len(sibling) == 2


async def test_batch_error_carries_classified_failures(
    joint_run: tuple[JointHarness, EvolutionRunRecord],
) -> None:
    """A run-level abort still exposes the timeout failure it already classified."""
    harness, run = joint_run
    repository = AttributionRepository(harness.database)
    original_write = repository.write_probe_and_link

    async def fail_joint_write(write: object, *args: object, **kwargs: object) -> object:
        if getattr(write, "member_id", None) is None:
            raise RuntimeError("joint write failed")
        return await original_write(write, *args, **kwargs)  # type: ignore[arg-type]

    repository.__dict__["write_probe_and_link"] = fail_joint_write
    runner = AttributionRunner(
        repository,
        engine_factory=lambda _: TimeoutMemberJointWriteEngine(),
    )
    with pytest.raises(RunBlocked) as raised:
        await runner.run(run, _runner_cases(), cache_enabled=True)

    failures = attached_attribution_failures(raised.value)
    assert [failure.reason for failure in failures] == ["timeout"]
    assert failures[0].bad_case_id == MEMBER_CASE_ID
