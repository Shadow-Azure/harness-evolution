"""Object-revision attribution: pure rule engine, cache, and runner.

The engine is a pure function of the bad case, its trigger coordinates, and the
knowledge evidence gathered in the same Session; its case-level confidence is a
deterministic evidence-completeness score, never a model call. ``AttributionRunner``
owns the cache reads, dialect upserts, reuse accounting, and run-candidate
pointers.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from time import perf_counter
from typing import Any, Literal, Protocol

from app.db.crud.attributions import (
    BadCaseEvidenceRecord,
    KnowledgeEvidenceRecord,
    ProbeCacheRecord,
    ProbeWrite,
    attribution_cache_key,
)
from app.db.models.evolution import EvolutionRunRecord
from app.service.evolution.attribution_confidence import (
    EvidenceSignals,
    attribution_confidence,
    extract_signals,
)
from app.service.evolution.attribution_context import (
    AttributionCaseContext,
    AttributionContextProvider,
)
from app.service.evolution.attribution_contracts import (
    JOINT_REPORT_SCHEMA_VERSION,
    REPORT_SCHEMA_VERSION,
    AttributionAnalysis,
    AttributionConclusion,
    AttributionEvidence,
    AttributionExecutionManifest,
    AttributionFinding,
    AttributionMemberRef,
    AttributionOutcome,
    AttributionPoint,
    AttributionReportV2,
    AttributionTargetRef,
    AttributionTargetScope,
    canonical_json_hash,
    default_execution_manifest,
)
from app.service.evolution.attribution_executor import (
    AGENT_SKILL_STUB_ENGINE,
    AttributionExecutorBadCase,
    AttributionExecutorContext,
    AttributionExecutorMember,
    AttributionExecutorRequest,
    AttributionExecutorSkill,
    AttributionExecutorTarget,
    resolve_attribution_executor,
)
from app.service.evolution.attribution_failure import (
    FAILURE_CASE_LIMIT,
    AttributionCaseFailure,
    AttributionCaseFailureView,
    AttributionFailureReason,
    bounded_failure_views,
    failure_from_exception,
)
from app.service.evolution.attribution_inputs import disk_id
from app.service.evolution.candidate_policy import CandidatePolicy, policy_version
from app.service.evolution.control import PauseAtCheckpoint
from app.service.evolution.engine.contracts import ConfigError, RunBlocked
from app.service.evolution.potential import (
    HitReason,
    OrderState,
    PotentialCase,
)
from app.service.evolution.target_content import GitDefinitionRef, resolve_legacy_target_version
from app.third_party_api.ai_agent.contracts import AgentProviderError
from app.utils.ids import new_id
from app.utils.redaction import sanitize_message
from app.utils.time import now_shanghai

logger = logging.getLogger(__name__)

AttributionCategory = Literal["model", "prompt", "error", "flow", "context"]
AttributionEngineKey = str

DEFAULT_ATTRIBUTION_ENGINE = "rule-v1"

EVIDENCE_SKIP_LIMIT = 20

ATTRIBUTION_WITHOUT_MEMBER = "ATTRIBUTION_WITHOUT_MEMBER"

EvidenceUnavailableReason = Literal[
    "SESSION_TREE_UNAVAILABLE",
    "PAYLOAD_LOCATOR_UNRESOLVED",
    "UPSTREAM_NOT_AVAILABLE",
    "UPSTREAM_INVALID_RESPONSE",
    "SESSION_QUERY_UNAVAILABLE",
    "SESSION_SOURCE_REQUEST_FAILED",
    "SESSION_SOURCE_TIMEOUT",
    "OBJECT_LEVEL_UNATTRIBUTED",
    "OBJECT_LEVEL_ATTRIBUTION_FAILED",
]

EVIDENCE_UNAVAILABLE_REASONS: tuple[EvidenceUnavailableReason, ...] = (
    "SESSION_TREE_UNAVAILABLE",
    "PAYLOAD_LOCATOR_UNRESOLVED",
    "UPSTREAM_NOT_AVAILABLE",
    "UPSTREAM_INVALID_RESPONSE",
    "SESSION_QUERY_UNAVAILABLE",
    "SESSION_SOURCE_REQUEST_FAILED",
    "SESSION_SOURCE_TIMEOUT",
    "OBJECT_LEVEL_UNATTRIBUTED",
    "OBJECT_LEVEL_ATTRIBUTION_FAILED",
)

# Historical only: runs before the object-scope executor (#783) persisted this
# reason. New runs emit OBJECT_LEVEL_ATTRIBUTION_FAILED, but this member stays so
# persisted job observations and the step-4 banner remain readable.
OBJECT_LEVEL_UNATTRIBUTED: EvidenceUnavailableReason = "OBJECT_LEVEL_UNATTRIBUTED"
OBJECT_LEVEL_ATTRIBUTION_FAILED: EvidenceUnavailableReason = "OBJECT_LEVEL_ATTRIBUTION_FAILED"


@dataclass(frozen=True, slots=True)
class AttributionSkippedCase:
    """One case skipped because the evidence needed to attribute it is unavailable."""

    bad_case_id: str
    reason: EvidenceUnavailableReason
    detail: str


class AttributionEvidenceUnavailable(Exception):
    """The evidence needed to attribute one case cannot be fetched.

    The runner records this as a skip rather than a failure: the case produces
    no probe, cache row, or candidate pointer, and a later retry tries it again.
    """

    def __init__(self, reason: EvidenceUnavailableReason, detail: str = "") -> None:
        """Keep the reason in a closed set and bound the human-readable detail."""
        if reason not in EVIDENCE_UNAVAILABLE_REASONS:
            raise ValueError(f"unknown evidence-unavailable reason: {reason}")
        self.reason = reason
        self.detail = sanitize_message(detail, limit=200) if detail else ""
        super().__init__(f"{self.reason}: {self.detail}" if self.detail else self.reason)


class AttributionReportInvalid(ValueError):
    """One case produced a report that violates the persisted report contract.

    Report construction and validation belong to the case, not the run: a bad
    emission from one executor attempt becomes a ``report_invalid`` failure
    annotation while sibling cases, and the batch itself, keep going.
    """


@dataclass(frozen=True, slots=True)
class _CaseOutcome:
    """One per-case result consumed by the runner's aggregate counters."""

    source: Literal["created", "reused", "evidence_skipped", "failed"]
    non_target: bool = False
    object_level: bool = False
    joint: bool = False
    reports: int = 1
    member_reports: int = 0
    multi_object: bool = False
    unattributed: bool = False
    latency_ms: float = 0.0
    warnings: int = 0
    evidence_covered: bool = False
    token_count: int = 0
    skipped: AttributionSkippedCase | None = None
    failure: AttributionCaseFailure | None = None


class AttributionEngine(Protocol):
    """Pure attribution engine; it never reads or writes the database."""

    key: AttributionEngineKey

    async def attribute(self, item: AttributionInput) -> AttributionResult:
        """Return one revision-scoped conclusion for the supplied evidence."""


@dataclass(frozen=True, slots=True)
class KnowledgeEvidence:
    """One knowledge document trigger visible to the attribution engine."""

    document_id: str | None = None
    document_revision: str | None = None
    source_path: str | None = None
    retrieval_kind: str | None = None


@dataclass(frozen=True, slots=True)
class AttributionInput:
    """Everything one engine may use; constructed by the runner, never by the engine."""

    bad_case_id: str
    workspace_id: str
    session_id: str
    probe_type: str
    probe_object: str
    object_version: str | None
    policy_version: str
    attribution_engine: str
    bad_case_type: str
    title: str
    description: str
    hit_reason: HitReason
    order_state: OrderState
    attribution_skill_key: str | None = None
    attribution_skill_revision: str | None = None
    attribution_skill_content_hash: str | None = None
    attribution_skill_executor_type: str | None = None
    attribution_skill_content: Mapping[str, Any] = field(default_factory=dict)
    metadata: Mapping[str, object] = field(default_factory=dict)
    object_trigger_at: datetime | None = None
    case_trigger_at: datetime | None = None
    knowledge_evidence: tuple[KnowledgeEvidence, ...] = ()
    context: AttributionCaseContext | None = None
    run_id: str = ""
    repo_url: str = ""
    sub_dir: str = ""
    selected_version: str = ""
    source_commit: str | None = None
    report_source: str = ""
    local_input: Mapping[str, str] = field(default_factory=dict)
    definition: GitDefinitionRef | None = None
    local_input_hash: str | None = None
    batch_trigger: Literal["target_binding", "evolution_run"] = "evolution_run"
    candidate_policy: CandidatePolicy | None = None
    source_matches: tuple[dict[str, object], ...] = ()
    legacy_rule: bool = False
    case_object_name: str | None = None
    case_object_version: str | None = None
    evolution_object_id: str | None = None
    member_id: str | None = None
    report_key: str = ""
    scope: AttributionTargetScope = "member"
    object_members: tuple[AttributionMemberRef, ...] = ()
    object_label: str = ""

    def evidence_signals(self) -> EvidenceSignals:
        """Return the three deterministic evidence checks for this input."""
        return extract_signals(
            order_state=self.order_state,
            case_object_name=self.case_object_name,
            case_object_version=self.case_object_version,
            probe_object=self.probe_object,
            target_revision=self.object_version,
        )

    @property
    def definition_key(self) -> str:
        """Address a bound definition or the immutable Git selection of this Run."""
        if self.scope == "object":
            return canonical_json_hash(
                {
                    "objectId": self.evolution_object_id or self.run_id,
                    "members": [member.model_dump(mode="json") for member in self.object_members],
                },
            )
        if self.definition is not None:
            return self.definition.key
        parts = [self.probe_type, self.probe_object, self.object_version]
        if self.source_commit:
            parts.extend((self.repo_url, self.sub_dir, self.source_commit))
        return canonical_json_hash(parts)

    @property
    def cache_key(self) -> str:
        """Return the cache identity frozen for the selected attribution mode."""
        if self.legacy_rule:
            return attribution_cache_key(
                self.workspace_id,
                self.bad_case_id,
                self.probe_type,
                self.probe_object,
                self.object_version,
                self.policy_version,
                self.attribution_engine,
                self.evolution_object_id,
                self.member_id,
                scope=self.scope,
            )
        return self.execution_manifest.content_hash

    @property
    def execution_manifest(self) -> AttributionExecutionManifest:
        """Resolve the current built-in engine into an immutable V2 manifest."""
        return default_execution_manifest(
            workspace_id=self.workspace_id,
            bad_case_id=self.bad_case_id,
            target_type=self.probe_type,  # type: ignore[arg-type]
            target_name=self.probe_object,
            target_version=self.object_version,
            policy_version=self.policy_version,
            engine=self.attribution_engine,
            candidate_policy=self.candidate_policy,
            source_matches=self.source_matches,
            session_id=self.session_id,
            hit_reason=self.hit_reason,
            order_state=self.order_state,
            object_trigger_at=self.object_trigger_at,
            case_trigger_at=self.case_trigger_at,
            evolution_object_id=self.evolution_object_id,
            member_id=self.member_id,
            scope=self.scope,
            members=self.object_members,
            output_schema_version=(
                JOINT_REPORT_SCHEMA_VERSION if self.scope == "joint" else REPORT_SCHEMA_VERSION
            ),
            skill_key=self.attribution_skill_key,
            skill_revision=self.attribution_skill_revision,
            skill_content_hash=self.attribution_skill_content_hash,
            prepared_context_snapshot_hash=self.local_input_hash
            or (self.context.snapshot_hash if self.context is not None else None),
            model_fingerprint=(
                canonical_json_hash(
                    {
                        k: self.attribution_skill_content.get(k)
                        for k in ("agent", "llm", "model", "modelIdentity")
                    }
                )
                if self.attribution_skill_executor_type == "local_agent"
                else "none"
            ),
        )


@dataclass(frozen=True, slots=True)
class AttributionResult:
    """One pure conclusion ready for the runner to persist."""

    conclusion: AttributionConclusion
    category: AttributionCategory | None
    confidence: float
    reason: str
    reasoning: str
    evidence_references: tuple[str, ...] = ()
    suggestion_clues: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    token_count: int = 0
    canonical_report: dict[str, Any] | None = None
    probe_type: str | None = None
    probe_object: str | None = None
    object_version: str | None = None
    member_id: str | None = None
    scope: AttributionTargetScope | None = None
    findings: tuple[AttributionFinding, ...] = ()
    case_summary: str | None = None
    outcome: AttributionOutcome | None = None

    def __post_init__(self) -> None:
        """Reject conclusions that cannot satisfy the table's closed sets."""
        if self.conclusion not in {"attributed", "non_target", "inconclusive"}:
            raise ValueError(f"unknown attribution conclusion: {self.conclusion}")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError(f"confidence must be within [0, 1]: {self.confidence}")
        if self.token_count < 0:
            raise ValueError("token_count must be non-negative")
        if self.probe_type is not None and self.probe_type not in {
            "skill",
            "agent",
            "knowledge",
        }:
            raise ValueError(f"unknown probe_type: {self.probe_type}")
        if self.conclusion in {"non_target", "inconclusive"}:
            if self.category is not None:
                raise ValueError(f"{self.conclusion} attributions must not carry a category")
            return
        if self.category not in {"model", "prompt", "error", "flow", "context"}:
            raise ValueError("attributed conclusions require category model, prompt, or error")


class RuleBasedEngine:
    """First V2 attribution engine; deterministic, template-based, and cacheable."""

    key: AttributionEngineKey = DEFAULT_ATTRIBUTION_ENGINE

    async def attribute(self, item: AttributionInput) -> AttributionResult:
        """Classify one case using the policy hit reason and persisted evidence."""
        signals = item.evidence_signals()
        self_match = item.hit_reason in {"self_report", "both"}
        if self_match:
            if not (item.title.strip() or item.description.strip()):
                return self._insufficient(item, "证据不足", signals)
            error = _error_evidence(item.metadata)
            category: AttributionCategory = "error" if error is not None else "prompt"
            evidence = (
                f"错误证据：{error}"  # noqa: RUF001
                if error is not None
                else "未发现错误证据，按 prompt 归类"  # noqa: RUF001
            )
            return self._attributed(
                item,
                category=category,
                signals=signals,
                reason=f"对象自身上报：{_headline(item)}；{evidence}",  # noqa: RUF001
                lead="对象自身上报",
            )
        if (
            item.hit_reason == "after_object"
            and item.bad_case_type == "discovery"
            and item.order_state == "comparable"
        ):
            return self._attributed(
                item,
                category="error",
                signals=signals,
                reason=f"对象进入点之后发现：{_headline(item)}；按 error 归类",  # noqa: RUF001
                lead="bad case 触发点严格晚于对象进入点",
            )
        return self._insufficient(item, "顺序不可比或证据不足", signals)

    def _attributed(
        self,
        item: AttributionInput,
        *,
        category: AttributionCategory,
        signals: EvidenceSignals,
        reason: str,
        lead: str,
    ) -> AttributionResult:
        """Build one attributed conclusion with a stable template."""
        lines = [
            f"1. 命中原因：{lead}（hitReason={item.hit_reason}，badCaseType={item.bad_case_type}）。",  # noqa: E501, RUF001
            (
                "2. 触发顺序："  # noqa: RUF001
                f"orderState={item.order_state}，"  # noqa: RUF001
                f"bad case 触发点={_instant(item.case_trigger_at)}，"  # noqa: RUF001
                f"对象进入点={_instant(item.object_trigger_at)}。"
            ),
            f"3. 分类依据：{reason}",  # noqa: RUF001
        ]
        lines.extend(_knowledge_lines(item.knowledge_evidence))
        lines.append(
            "4. 结论只作用于 "
            f"{item.probe_object}@{item.object_version}（{item.policy_version}/{item.attribution_engine}）。",  # noqa: RUF001
        )
        return AttributionResult(
            conclusion="attributed",
            category=category,
            confidence=attribution_confidence("attributed", signals),
            reason=reason,
            reasoning="\n".join(lines),
        )

    def _non_target(
        self,
        item: AttributionInput,
        why: str,
        signals: EvidenceSignals,
    ) -> AttributionResult:
        """Build one visible non-target conclusion that never enters a cluster."""
        lines = [
            f"1. 命中原因：{item.hit_reason}；orderState={item.order_state}。",  # noqa: RUF001
            f"2. 未归到 {item.probe_object}@{item.object_version}：{why}。",  # noqa: RUF001
            "3. non_target 保留明细与 case 关联，但 attribute_type 为空，不进簇。",  # noqa: RUF001
        ]
        lines.extend(_knowledge_lines(item.knowledge_evidence))
        return AttributionResult(
            conclusion="non_target",
            category=None,
            confidence=attribution_confidence("non_target", signals),
            reason=f"非该对象问题：{_headline(item)}；{why}",  # noqa: RUF001
            reasoning="\n".join(lines),
        )

    def _insufficient(
        self, item: AttributionInput, why: str, signals: EvidenceSignals
    ) -> AttributionResult:
        """Retain historical rule outcomes for unbound production targets."""
        if item.legacy_rule:
            return self._non_target(item, why, signals)
        return AttributionResult(
            conclusion="inconclusive",
            category=None,
            confidence=0.0,
            reason=f"归因证据不足：{_headline(item)}；{why}",  # noqa: RUF001
            reasoning=(
                f"1. 命中原因：{item.hit_reason}；orderState={item.order_state}。\n"  # noqa: RUF001
                f"2. 当前证据不足以判断是否归属于 {item.probe_object}@{item.object_version}。\n"
                "3. inconclusive 保留明细但不进入聚类。"
            ),
        )


class AgentSkillStubEngine:
    """Adapt the versioned executor contract to the existing pure engine boundary."""

    key: AttributionEngineKey = AGENT_SKILL_STUB_ENGINE

    async def attribute(self, item: AttributionInput) -> AttributionResult:
        """Execute the offline Agent Skill stub and validate its structured output."""
        if item.attribution_skill_executor_type != "agent_stub":
            raise ValueError(
                "agent-skill-stub-v1 requires an agent_stub Skill revision",
            )
        if not (
            item.attribution_skill_key
            and item.attribution_skill_revision
            and item.attribution_skill_content_hash
        ):
            raise ValueError("agent attribution requires a frozen Skill revision")
        context = item.context
        bundle_payload = dict(context.bundle.to_payload()) if context is not None else None
        evidence_refs = [
            *(
                [context.report_ref]
                if context is not None and context.report_ref is not None
                else []
            ),
            *(context.path_agent_refs if context is not None else ()),
        ]
        introduction_ref = None
        if context is not None and context.bundle.object_occurrences:
            introduction_ref = context.bundle.object_occurrences[0].ref
            evidence_refs.insert(0, introduction_ref)
        output = await resolve_attribution_executor(self.key).execute(
            AttributionExecutorRequest(
                workspace_id=item.workspace_id,
                run_id=item.run_id,
                target=AttributionExecutorTarget(
                    object_type=item.probe_type,  # type: ignore[arg-type]
                    object_name=item.probe_object,
                    object_version=item.object_version,
                    introduction_ref=introduction_ref,
                    introduction_at=_instant_or_none(item.object_trigger_at),
                    scope=item.scope,
                    members=[
                        AttributionExecutorMember(
                            object_type=member.object_type,
                            object_name=member.object_name,
                            object_version=member.object_version,
                            object_revision=member.object_revision,
                            sub_dir=member.sub_dir,
                        )
                        for member in item.object_members
                    ],
                ),
                bad_case=AttributionExecutorBadCase(
                    bad_case_id=item.bad_case_id,
                    bad_case_type=item.bad_case_type,
                    title=item.title,
                    description=item.description,
                    report_ref=context.report_ref if context is not None else None,
                    detection_at=_instant_or_none(item.case_trigger_at),
                    hit_reason=item.hit_reason,
                    order_state=item.order_state,
                    error_signal=_error_evidence(item.metadata),
                ),
                skill=AttributionExecutorSkill(
                    key=item.attribution_skill_key,
                    revision=item.attribution_skill_revision,
                    content_hash=item.attribution_skill_content_hash,
                    content=dict(item.attribution_skill_content),
                ),
                context=AttributionExecutorContext(
                    session_id=item.session_id,
                    snapshot_hash=item.execution_manifest.context_snapshot_hash,
                    payload=bundle_payload,
                    evidence_refs=evidence_refs,
                    warnings=(list(context.bundle.warnings) if context is not None else []),
                ),
            ),
        )
        return AttributionResult(
            conclusion=output.conclusion,
            category=output.category,
            confidence=output.confidence,
            reason=output.summary,
            reasoning=output.reasoning,
            evidence_references=tuple(output.evidence_references),
            suggestion_clues=tuple(output.suggestion_clues),
            warnings=tuple(output.warnings),
            token_count=output.token_count,
            scope=item.scope,
        )


def _headline(item: AttributionInput) -> str:
    """Pick a bounded one-line human summary from the reported evidence."""
    headline = item.title.strip() or item.description.strip()
    return headline[:200] if headline else "(无标题)"


def _instant(value: datetime | None) -> str:
    """Render one optional trigger instant deterministically."""
    return value.isoformat() if value is not None else "未知"


def _instant_or_none(value: datetime | None) -> str | None:
    """Render one optional coordinate for the executor JSON contract."""
    return value.isoformat() if value is not None else None


def _error_evidence(metadata: Mapping[str, object]) -> str | None:
    """Return the first concrete error signal in bad-case metadata, if any."""
    for key in ("error", "stderr", "stack"):
        value = metadata.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:300]
    exit_code = metadata.get("exitCode")
    if isinstance(exit_code, int) and not isinstance(exit_code, bool) and exit_code != 0:
        return f"exitCode={exit_code}"
    if metadata.get("status") == "failed":
        return "status=failed"
    return None


def _knowledge_lines(evidence: Sequence[KnowledgeEvidence]) -> list[str]:
    """Render knowledge evidence without importing document bodies."""
    if not evidence:
        return ["- 知识库证据：未发现"]  # noqa: RUF001
    lines = ["- 知识库证据："]  # noqa: RUF001
    for item in evidence[:5]:
        parts = [item.source_path or "(无路径)"]
        if item.document_id is not None:
            parts.append(f"doc={item.document_id}")
        if item.document_revision is not None:
            parts.append(item.document_revision)
        if item.retrieval_kind is not None:
            parts.append(item.retrieval_kind)
        lines.append(f"  - {'；'.join(parts)}")  # noqa: RUF001
    return lines


@dataclass(frozen=True, slots=True)
class _ProbeIdentity:
    """The persisted probe identity one result resolves to."""

    probe_type: str
    probe_object: str
    object_version: str | None
    member_id: str | None
    scope: AttributionTargetScope


def _probe_identity(
    run: EvolutionRunRecord | BindingBatch,
    item: AttributionInput,
    result: AttributionResult,
) -> _ProbeIdentity:
    """Resolve member-directed object results, otherwise keep object identity."""
    member_id = result.member_id or item.member_id
    if member_id is not None and item.scope == "object":
        target = next(
            (target for target in _batch_targets(run) if target.member_id == member_id),
            None,
        )
        if target is not None:
            return _ProbeIdentity(
                target.object_type,
                target.object_name,
                target.target_revision or item.object_version,
                target.member_id,
                "member",
            )
    if result.probe_type is not None and result.probe_object is not None:
        return _ProbeIdentity(
            result.probe_type,
            result.probe_object,
            result.object_version or item.object_version,
            member_id,
            "member" if member_id is not None else item.scope,
        )
    return _ProbeIdentity(
        item.probe_type,
        item.probe_object,
        item.object_version,
        member_id,
        "member" if member_id is not None else item.scope,
    )


def build_attribution_report(
    item: AttributionInput,
    result: AttributionResult,
    *,
    probe_type: str | None = None,
    probe_object: str | None = None,
    object_version: str | None = None,
    scope: AttributionTargetScope | None = None,
    findings: Sequence[AttributionFinding] | None = None,
    case_summary: str | None = None,
    outcome: AttributionOutcome | None = None,
    joint_probe_id: str | None = None,
) -> AttributionReportV2:
    """Project one engine result into the stable V2/V3 report payload."""
    evidence = [
        AttributionEvidence(
            kind="bad_case",
            summary=_headline(item),
            reference=item.bad_case_id,
        ),
    ]
    evidence.extend(
        AttributionEvidence(
            kind="knowledge",
            summary=knowledge.source_path or "Knowledge document evidence",
            reference=knowledge.document_id,
        )
        for knowledge in item.knowledge_evidence
    )
    evidence.extend(
        AttributionEvidence(
            kind="trace",
            summary="Executor-referenced Session trace coordinate",
            reference=reference,
        )
        for reference in result.evidence_references
    )
    warnings = list(result.warnings)
    if result.conclusion == "inconclusive" and "ATTRIBUTION_EVIDENCE_INSUFFICIENT" not in warnings:
        warnings.append("ATTRIBUTION_EVIDENCE_INSUFFICIENT")
    resolved_scope = scope or result.scope or item.scope
    resolved_findings = list(
        findings if findings is not None else result.findings,
    )
    joint = resolved_scope == "joint" or bool(resolved_findings)
    return AttributionReportV2(
        schema_version=JOINT_REPORT_SCHEMA_VERSION if joint else REPORT_SCHEMA_VERSION,
        source_report=result.canonical_report,
        target=AttributionTargetRef(
            object_type=(probe_type or result.probe_type or item.probe_type),  # type: ignore[arg-type]
            object_name=probe_object or result.probe_object or item.probe_object,
            object_version=(
                object_version
                if object_version is not None
                else result.object_version
                if result.object_version is not None
                else item.object_version
            ),
        ),
        target_scope=resolved_scope,
        conclusion=result.conclusion,
        category=result.category,
        introduction_point=AttributionPoint(
            occurred_at=item.object_trigger_at,
            label="object_entry",
        ),
        detection_point=AttributionPoint(
            occurred_at=item.case_trigger_at,
            label="bad_case_report",
        ),
        evidence=evidence,
        analysis=AttributionAnalysis(summary=result.reason, reasoning=result.reasoning),
        suggestion_clues=list(result.suggestion_clues),
        warnings=warnings,
        findings=resolved_findings,
        case_summary=case_summary or result.case_summary,
        outcome=(
            outcome or result.outcome or (_joint_outcome(resolved_findings) if joint else None)
        ),
        joint_probe_id=joint_probe_id,
    )


_ENGINE_FACTORIES: dict[str, Callable[[], AttributionEngine]] = {
    DEFAULT_ATTRIBUTION_ENGINE: RuleBasedEngine,
    AGENT_SKILL_STUB_ENGINE: AgentSkillStubEngine,
}


def registered_engine_keys() -> tuple[str, ...]:
    """Return the explicitly registered engine identities."""
    return tuple(_ENGINE_FACTORIES)


def resolve_attribution_engine(key: AttributionEngineKey) -> AttributionEngine:
    """Resolve one registered engine or fail fast before any probe write."""
    factory = _ENGINE_FACTORIES.get(key)
    if factory is None:
        raise ConfigError(f"unknown attribution engine: {key}")
    return factory()


@dataclass(frozen=True, slots=True)
class AttributionRunSummary:
    """Counts the attribution step can publish without replaying its inputs."""

    processed: int
    created: int
    reused: int
    non_target: int
    skipped: int
    failed: int = 0
    average_latency_ms: float = 0.0
    p95_latency_ms: float = 0.0
    token_count: int = 0
    warning_count: int = 0
    evidence_coverage_rate: float = 0.0
    context_hash: str | None = None
    evidence_skipped: int = 0
    evidence_skip_reasons: Mapping[str, int] = field(default_factory=dict)
    evidence_skips: tuple[AttributionSkippedCase, ...] = ()
    evidence_skips_truncated: int = 0
    object_level_attributed: int = 0
    object_level_skipped: int = 0
    reports: int = 0
    member_reports: int = 0
    multi_member_cases: int = 0
    joint_cases: int = 0
    multi_object_cases: int = 0
    unattributed_cases: int = 0
    failures: tuple[AttributionCaseFailure, ...] = ()
    failure_reasons: Mapping[str, int] = field(default_factory=dict)
    failures_truncated: int = 0


@dataclass(frozen=True, slots=True)
class AttributionRunProgress:
    """Sanitized observations at batch start and after each case finishes."""

    total: int
    completed: int = 0
    created: int = 0
    reused: int = 0
    failed: int = 0
    non_target: int = 0
    average_latency_ms: float = 0.0
    p95_latency_ms: float = 0.0
    token_count: int = 0
    warning_count: int = 0
    evidence_coverage_rate: float = 0.0
    context_hash: str | None = None
    evidence_skipped: int = 0
    evidence_skip_reasons: Mapping[str, int] = field(default_factory=dict)
    evidence_skips: tuple[AttributionSkippedCase, ...] = ()
    evidence_skips_truncated: int = 0
    object_level_attributed: int = 0
    object_level_skipped: int = 0
    failed_cases: tuple[AttributionCaseFailureView, ...] = ()
    failure_reasons: Mapping[str, int] = field(default_factory=dict)
    failed_cases_truncated: int = 0


AttributionProgressCallback = Callable[[AttributionRunProgress], Awaitable[None]]


EngineFactory = Callable[[AttributionEngineKey], AttributionEngine]


@dataclass(frozen=True, slots=True)
class AttributionSkillSnapshot:
    """Exact immutable Skill facts consumed by an executor-backed run."""

    executor_type: str
    content: Mapping[str, Any]


class AttributionSkillSnapshotResolver(Protocol):
    """Load a frozen Skill revision without consulting current bindings."""

    async def resolve_snapshot(
        self,
        workspace_id: str,
        skill_key: str,
        revision: int,
        content_hash: str,
    ) -> AttributionSkillSnapshot:
        """Return the exact revision selected when the run was launched."""


@dataclass(frozen=True)
class AttributionTarget:
    """One member identity available to an attribution run or binding batch."""

    object_type: str
    object_name: str
    target_version: str
    target_revision: str
    sub_dir: str = ""
    definition: GitDefinitionRef | None = None
    member_id: str | None = None


@dataclass(frozen=True)
class BindingBatch:
    id: str
    owner: str
    workspace_id: str
    target_type: str
    target_name: str
    target_version: str
    target_revision: str
    repo_url: str
    sub_dir: str
    attribution_engine: str
    attribution_skill_key: str
    attribution_skill_revision: int
    attribution_skill_content_hash: str
    definition: GitDefinitionRef | None = None
    targets: tuple[AttributionTarget, ...] = ()
    candidate_policy: CandidatePolicy | None = None
    evolution_object_id: str | None = None


def _batch_targets(run: EvolutionRunRecord | BindingBatch) -> tuple[AttributionTarget, ...]:
    """Return the member identities frozen by a run or binding batch."""
    if isinstance(run, BindingBatch):
        if run.targets:
            return run.targets
        return (
            AttributionTarget(
                run.target_type,
                run.target_name,
                run.target_version,
                run.target_revision,
                run.sub_dir,
                run.definition,
            ),
        )
    if run.targets:
        return tuple(
            AttributionTarget(
                item.object_type,
                item.object_name,
                item.target_version,
                item.target_revision or "",
                item.sub_dir,
                member_id=item.member_id,
            )
            for item in run.targets
        )
    return (
        AttributionTarget(
            run.target_type,
            run.target_name,
            run.target_version,
            run.target_revision or "",
            run.sub_dir,
        ),
    )


def _target_for(
    run: EvolutionRunRecord | BindingBatch,
    candidate: PotentialCase,
) -> AttributionTarget | None:
    """Return the one member owning the case, or ``None`` when none matches.

    There is deliberately no first-member fallback: a case is either bound to an
    exact member or it stays object-level. Falling back to ``targets[0]`` is the
    multi-member attribution bug this function must not reintroduce.
    """
    return _resolve_target(_batch_targets(run), candidate)


def _resolve_target(
    targets: Sequence[AttributionTarget],
    candidate: PotentialCase,
) -> AttributionTarget | None:
    """Match a member id first, then the case's own object identity."""
    if candidate.member_id is not None:
        for target in targets:
            if target.member_id == candidate.member_id:
                return target
    for target in targets:
        if (
            target.object_type == candidate.object_type
            and target.object_name == candidate.object_name
        ):
            return target
    return None


def _member_target(
    run: EvolutionRunRecord | BindingBatch,
    candidate: PotentialCase,
) -> AttributionTarget | None:
    """Resolve the single member a member-bound candidate must use.

    A multi-member run requires an exact member or object match so an
    object-level case cannot silently borrow the first member. A single-member
    run keeps its historical path: the sole member is the unambiguous owner of
    every included case, so its cache key and probe identity stay byte-for-byte
    compatible.
    """
    targets = _batch_targets(run)
    target = _target_for(run, candidate)
    if target is not None:
        return target
    return targets[0] if len(targets) == 1 else None


def _session_hit_targets(
    run: EvolutionRunRecord | BindingBatch,
    candidate: PotentialCase,
) -> tuple[AttributionTarget, ...]:
    """Return the frozen members whose names appear in the case's Session row."""
    if not isinstance(run, EvolutionRunRecord):
        return ()
    rows = (run.stats or {}).get("sessionRows") or []
    names: tuple[str, ...] = ()
    for row in rows:
        if isinstance(row, dict) and row.get("sessionId") == candidate.session_id:
            raw = row.get("members")
            if isinstance(raw, list):
                names = tuple(str(name) for name in raw if isinstance(name, str) and name)
            break
    if not names:
        return ()
    by_name = {target.object_name: target for target in _batch_targets(run)}
    return tuple(
        target for name in dict.fromkeys(names) if (target := by_name.get(name)) is not None
    )


def _candidate_scope(
    run: EvolutionRunRecord | BindingBatch,
    candidate: PotentialCase,
) -> AttributionTargetScope:
    """Return how one candidate is attributed: member, joint, or object.

    A case whose own object is a member belongs to that member. A discovery case
    of a multi-member evolution run with Session member hits is analyzed jointly
    across every frozen member; the hit list selects joint analysis but never
    shrinks the member input. A discovery case without any hit keeps the
    historical object-level fallback, a single-member run keeps the sole-member
    path, and a binding batch keeps the object fallback because it has no run
    Session snapshot.
    """
    if _target_for(run, candidate) is not None:
        return "member"
    if len(_batch_targets(run)) <= 1:
        return "member"
    if (
        isinstance(run, EvolutionRunRecord)
        and candidate.bad_case_type == "discovery"
        and _session_hit_targets(run, candidate)
    ):
        return "joint"
    return "object"


def _candidate_targets(
    run: EvolutionRunRecord | BindingBatch,
    candidate: PotentialCase,
) -> tuple[AttributionTarget, ...]:
    """Return the frozen members one candidate may attribute to.

    A member-bound case resolves to exactly its owning member. A joint case
    receives every frozen member so the Skill can judge 0/1/N from evidence
    instead of a Session-hit whitelist. An object-level case has no member.
    """
    targets = _batch_targets(run)
    owner = _target_for(run, candidate)
    if owner is not None:
        return (owner,)
    if len(targets) == 1:
        return targets
    if (
        isinstance(run, EvolutionRunRecord)
        and candidate.bad_case_type == "discovery"
        and _session_hit_targets(run, candidate)
    ):
        return targets
    return ()


def _object_scope_id(run: EvolutionRunRecord | BindingBatch) -> str:
    """Return the stable identity an object-scope report is filed under."""
    return run.evolution_object_id or run.id


def _object_scope_version(targets: Sequence[AttributionTarget]) -> str:
    """Hash the frozen member manifest so object scope never borrows one member."""
    return canonical_json_hash(
        {
            "members": [
                {
                    "objectType": target.object_type,
                    "objectName": target.object_name,
                    "version": target.target_version,
                    "revision": target.target_revision,
                    "subDir": target.sub_dir,
                }
                for target in targets
            ],
        },
    )


def _object_scope_label(run: EvolutionRunRecord | BindingBatch) -> str:
    """Return a bounded human label for the evolution object, never one member."""
    if isinstance(run, BindingBatch):
        return ", ".join(target.object_name for target in _batch_targets(run)) or run.target_name
    return run.title or run.target_name


def _object_scope_members(
    targets: Sequence[AttributionTarget],
) -> tuple[AttributionMemberRef, ...]:
    """Project every frozen member into the executor input contract."""
    return tuple(
        AttributionMemberRef(
            object_type=target.object_type,  # type: ignore[arg-type]
            object_name=target.object_name,
            object_version=target.target_version or None,
            object_revision=target.target_revision or None,
            sub_dir=target.sub_dir or None,
            member_id=target.member_id,
        )
        for target in targets
    )


def joint_member_cache_key(joint_cache_key: str, member_key: str) -> str:
    """Derive the unique cache key of one split report row inside a joint case."""
    return canonical_json_hash({"joint": joint_cache_key, "member": member_key})


def _finding_target(
    targets: Sequence[AttributionTarget],
    finding: AttributionFinding,
) -> AttributionTarget:
    """Resolve one finding to a frozen member, rejecting anything outside the set."""
    if finding.member_id is not None:
        for target in targets:
            if target.member_id == finding.member_id:
                return target
    for target in targets:
        if target.object_type == finding.object_type and target.object_name == finding.object_name:
            return target
    raise ValueError(
        f"joint finding targets a member outside the frozen set: {finding.object_name}",
    )


def _joint_outcome(findings: Sequence[AttributionFinding]) -> AttributionOutcome:
    """Map the finding list to the durable case-level outcome."""
    if not findings:
        return "unattributed"
    attributed = sum(finding.conclusion == "attributed" for finding in findings)
    if attributed == 0:
        return "unattributed"
    return "attributed" if attributed == len(findings) else "partial"


def _joint_conclusion(findings: Sequence[AttributionFinding]) -> AttributionConclusion:
    """Return the closed conclusion stored on the case-level joint row."""
    if not findings:
        return "inconclusive"
    if any(finding.conclusion == "attributed" for finding in findings):
        return "attributed"
    return "non_target"


def _normalize_joint_result(
    result: AttributionResult,
    findings: Sequence[AttributionFinding],
) -> AttributionResult:
    """Return the durable case-level result for one joint emission.

    A Skill may legally emit zero member findings. Preserve a ``non_target`` or
    ``inconclusive`` verdict; downgrade a legacy ``attributed`` emission without
    a member target to ``non_target`` with an explicit warning instead of
    failing report construction. Any zero-finding result is unattributed for
    clustering purposes.
    """
    if findings:
        return result
    if result.conclusion == "attributed":
        warnings = result.warnings
        if ATTRIBUTION_WITHOUT_MEMBER not in warnings:
            warnings = (*warnings, ATTRIBUTION_WITHOUT_MEMBER)
        return replace(
            result,
            conclusion="non_target",
            category=None,
            outcome="unattributed",
            warnings=warnings,
        )
    if result.outcome == "unattributed":
        return result
    return replace(result, outcome="unattributed")


def _attach_attribution_failures(
    exc: BaseException,
    failures: Sequence[AttributionCaseFailure],
) -> None:
    """Carry classified failures on the error that aborts the batch."""
    exc.__dict__["attribution_failures"] = tuple(failures)


def attached_attribution_failures(
    exc: BaseException,
) -> tuple[AttributionCaseFailure, ...]:
    """Return the classified case failures carried by a batch error.

    Args:
        exc: Exception raised by ``AttributionRunner.run``.

    Returns:
        The durable failures already classified before the batch aborted.
    """
    value = getattr(exc, "attribution_failures", ())
    return value if isinstance(value, tuple) else tuple(value)


def _cached_findings(cached: ProbeCacheRecord) -> tuple[AttributionFinding, ...]:
    """Read the finding list back from a cached joint report payload."""
    payload = cached.report_payload or {}
    raw = payload.get("findings")
    if not isinstance(raw, list):
        return ()
    return tuple(AttributionFinding.model_validate(item) for item in raw if isinstance(item, dict))


class AttributionStore(Protocol):
    """Persistence operations consumed by the runner."""

    async def linked_probe_ids(self, run_id: str) -> dict[str, str]:
        """Return candidates that already have a persisted probe pointer."""

    async def linked_probe_reports(self, run_id: str) -> dict[tuple[str, str | None], str]:
        """Return every persisted report keyed by case and member."""

    async def load_bad_case_evidence(
        self,
        case_ids: Sequence[str],
    ) -> dict[str, BadCaseEvidenceRecord]:
        """Batch-load bad-case identity, titles, descriptions, and metadata."""

    async def load_knowledge_evidence(
        self,
        session_ids: Sequence[str],
    ) -> dict[str, tuple[KnowledgeEvidenceRecord, ...]]:
        """Batch-load knowledge document triggers per root session."""

    async def load_historical_probe_ids(
        self,
        session_ids: Sequence[str],
    ) -> dict[str, tuple[str, ...]]:
        """Batch-load historical report references per root session."""

    async def latest_reports(
        self,
        workspace: str,
        kind: str,
        name: str,
        version: str,
        cases: Sequence[str],
        *,
        generation: str | None = None,
        evolution_object_id: str | None = None,
        member_id: str | None = None,
    ) -> dict[str, tuple[str, str, str]]:
        """Find latest completed reports for cache-only runs."""

    async def get_probe_by_cache_key(self, cache_key: str) -> ProbeCacheRecord | None:
        """Return the cached probe for one seven-part identity."""

    async def reuse_probe_and_link(
        self,
        probe_id: str,
        run_id: str,
        bad_case_id: str,
        now: datetime,
        *,
        member_id: str | None = None,
    ) -> bool:
        """Count one cache hit and link the candidate."""

    async def write_probe_and_link(
        self,
        write: ProbeWrite,
        run_id: str | None,
        now: datetime,
    ) -> str:
        """Persist a fresh probe, its link, and its candidate pointer."""


InputPreparer = Callable[[AttributionInput], Awaitable[AttributionInput]]


class AttributionRunner:
    """Apply the configured engine to included candidates with cache semantics."""

    def __init__(
        self,
        store: AttributionStore,
        *,
        engine_factory: EngineFactory = resolve_attribution_engine,
        now: Callable[[], datetime] = now_shanghai,
        context_provider: AttributionContextProvider | None = None,
        skill_resolver: AttributionSkillSnapshotResolver | None = None,
        max_concurrency: int = 1,
        prepare_input: InputPreparer | None = None,
        prepare_inputs: Callable[[Sequence[str]], InputPreparer] | None = None,
    ) -> None:
        """Bind persistence, engine resolution, and the injectable clock."""
        self._store = store
        self._prepare_input = prepare_input
        self._prepare_inputs = prepare_inputs
        self._engine_factory = engine_factory
        self._now = now
        self._context_provider = context_provider
        self._skill_resolver = skill_resolver
        self._max_concurrency = max(1, max_concurrency)

    async def run(
        self,
        run: EvolutionRunRecord | BindingBatch,
        candidates: Sequence[PotentialCase],
        cache_enabled: bool,
        *,
        on_progress: AttributionProgressCallback | None = None,
        before_case: Callable[[], Awaitable[None]] | None = None,
        target_revision: str | None = None,
    ) -> AttributionRunSummary:
        """Attribute included candidates and return exact reuse/creation counts.

        Already-linked candidates are skipped so a retried step only fills the
        missing tail. A cache hit reuses the existing probe id, advances the
        reuse counter at most once per run, and never calls the engine. A
        candidate with no single owning member runs in object scope; if that
        object-scope report fails it is recorded as an
        ``OBJECT_LEVEL_ATTRIBUTION_FAILED`` skip and writes no probe.

        Args:
            run: Run snapshot providing workspace, target, and engine identity.
            candidates: Matcher output; excluded candidates are ignored.
            cache_enabled: Whether existing cache keys may be reused.
            target_revision: Revision resolved by prepare for a historical NULL run.

        Returns:
            Created, reused, non-target, and skipped counts for this invocation.

        Raises:
            RunBlocked: With ``stage="attribution"`` when the engine or a write
                fails; rows written before the failure remain durable.
        """
        engine = self._engine_factory(run.attribution_engine)
        if engine.key != run.attribution_engine:
            raise ConfigError(
                f"attribution engine {engine.key} does not match run {run.attribution_engine}",
            )
        included = tuple(candidate for candidate in candidates if candidate.included)
        if not included:
            return AttributionRunSummary(processed=0, created=0, reused=0, non_target=0, skipped=0)

        try:
            linked_reports = (
                {}
                if isinstance(run, BindingBatch)
                else await self._store.linked_probe_reports(run.id)
            )
            linked = (
                {} if isinstance(run, BindingBatch) else await self._store.linked_probe_ids(run.id)
            )
        except Exception as exc:
            raise self._blocked(run.id, None, exc) from exc

        def required_keys(candidate: PotentialCase) -> tuple[tuple[str, str | None], ...]:
            """Return every run-report key this candidate needs."""
            scope = _candidate_scope(run, candidate)
            if scope != "member":
                return ((candidate.bad_case_id, None),)
            target = _member_target(run, candidate)
            return () if target is None else ((candidate.bad_case_id, target.member_id),)

        def missing(candidate: PotentialCase) -> tuple[tuple[str, str | None], ...]:
            keys = required_keys(candidate)
            if linked_reports:
                present = tuple(key for key in keys if key in linked_reports)
                if present:
                    return tuple(key for key in keys if key not in linked_reports)
                # A mixed run may have a pre-0044 candidate pointer without any
                # junction row. Treat that case as historical/complete instead
                # of re-running the executor over the whole run.
                return () if candidate.bad_case_id in linked else keys
            # Historical runs only have the single candidate pointer.
            return () if candidate.bad_case_id in linked else keys

        pending_all = tuple(candidate for candidate in included if missing(candidate))
        skipped = len(included) - len(pending_all)
        if not pending_all:
            return AttributionRunSummary(
                processed=0,
                created=0,
                reused=0,
                non_target=0,
                skipped=skipped,
            )

        # One work item per pending case: member-bound cases execute once for
        # their owner, while a discovery case of a multi-member run executes once
        # jointly across every frozen member.
        pending = list(pending_all)
        work: list[tuple[PotentialCase, AttributionTargetScope, AttributionTarget | None]] = []
        for candidate in pending:
            scope = _candidate_scope(run, candidate)
            target = _member_target(run, candidate) if scope == "member" else None
            if scope == "member" and target is None:
                continue
            key = (candidate.bad_case_id, target.member_id if target is not None else None)
            if linked_reports and key in linked_reports:
                continue
            work.append((candidate, scope, target))
        if not work:
            return AttributionRunSummary(
                processed=0,
                created=0,
                reused=0,
                non_target=0,
                skipped=skipped,
            )
        pending_cases = tuple(candidate for candidate, _scope, _target in work)
        object_cases = tuple(candidate for candidate, scope, _target in work if scope == "object")
        joint_cases = tuple(candidate for candidate, scope, _target in work if scope == "joint")
        joint_case_ids = {candidate.bad_case_id for candidate in joint_cases}
        multi_member_case_ids = set(joint_case_ids)
        non_member = any(scope != "member" for _candidate, scope, _target in work)
        evidence_skipped = 0
        object_level_attributed = 0
        object_level_skipped = 0
        evidence_skip_reasons: dict[str, int] = {}
        evidence_skips: list[AttributionSkippedCase] = []

        if on_progress is not None:
            await on_progress(AttributionRunProgress(total=len(work)))
        case_ids = tuple(candidate.bad_case_id for candidate in pending)
        if (
            cache_enabled
            and not non_member
            and isinstance(run, EvolutionRunRecord)
            and (run.potential_policy or {}).get("latestReportsOnly")
        ):
            reports: dict[str, tuple[str, str, str]] = {}
            for batch_target in _batch_targets(run):
                target_cases = tuple(
                    candidate.bad_case_id
                    for candidate, _scope, owner in work
                    if owner == batch_target
                )
                if not target_cases:
                    continue
                reports.update(
                    await self._store.latest_reports(
                        run.workspace_id,
                        batch_target.object_type,
                        batch_target.object_name,
                        batch_target.target_revision
                        or target_revision
                        or batch_target.target_version,
                        target_cases,
                        evolution_object_id=run.evolution_object_id,
                        member_id=batch_target.member_id,
                    ),
                )
            member_by_case = {
                candidate.bad_case_id: owner.member_id if owner is not None else None
                for candidate, _scope, owner in work
            }
            for case_id, (probe_id, _, _) in reports.items():
                await self._store.reuse_probe_and_link(
                    probe_id,
                    run.id,
                    case_id,
                    self._now(),
                    member_id=member_by_case.get(case_id),
                )
            return AttributionRunSummary(
                processed=len(pending_all),
                created=0,
                reused=len(reports),
                non_target=sum(row[2] == "non_target" for row in reports.values()),
                skipped=skipped + len(pending) - len(reports),
                evidence_skipped=0,
            )
        session_ids = tuple(dict.fromkeys(candidate.session_id for candidate in pending_cases))
        try:
            bad_cases = await self._store.load_bad_case_evidence(case_ids)
            knowledge = await self._store.load_knowledge_evidence(session_ids)
            historical_probe_ids = (
                await self._store.load_historical_probe_ids(session_ids)
                if self._context_provider is not None
                else {}
            )
            contexts: dict[str, AttributionCaseContext] = {}
            if self._context_provider is not None:
                member_work = [
                    (candidate, owner)
                    for candidate, scope, owner in work
                    if scope == "member" and owner is not None
                ]
                for batch_target in _batch_targets(run):
                    group = tuple(
                        candidate for candidate, owner in member_work if owner == batch_target
                    )
                    if not group:
                        continue
                    contexts.update(
                        await self._context_provider.prepare(
                            target_type=batch_target.object_type,  # type: ignore[arg-type]
                            target_name=batch_target.object_name,
                            target_version=batch_target.target_version,
                            target_revision=(target_revision or batch_target.target_revision),
                            candidates=group,
                            bad_cases=bad_cases,
                            knowledge=knowledge,
                            historical_probe_ids=historical_probe_ids,
                        ),
                    )
                object_level_cases = (*object_cases, *joint_cases)
                if object_level_cases:
                    contexts.update(
                        await self._context_provider.prepare(
                            target_type=run.target_type,  # type: ignore[arg-type]
                            target_name=_object_scope_id(run),
                            target_version=_object_scope_version(_batch_targets(run)),
                            target_revision=target_revision,
                            candidates=tuple(object_level_cases),
                            bad_cases=bad_cases,
                            knowledge=knowledge,
                            historical_probe_ids=historical_probe_ids,
                        ),
                    )
        except Exception as exc:
            raise self._blocked(run.id, None, exc) from exc

        skill_snapshot = await self._resolve_skill_snapshot(run, engine)
        semaphore = asyncio.Semaphore(self._max_concurrency)

        prepared = tuple(
            (
                candidate,
                scope,
                owner,
                self._build_input(
                    run,
                    candidate,
                    bad_cases,
                    knowledge,
                    target_revision,
                    contexts,
                    skill_snapshot,
                    owner=owner,
                    scope=scope,
                ),
            )
            for candidate, scope, owner in work
        )
        batch_context_hash = canonical_json_hash(
            [
                {
                    "badCaseId": candidate.bad_case_id,
                    "scope": scope,
                    "memberId": item.member_id,
                    "contextSnapshotHash": item.execution_manifest.context_snapshot_hash,
                }
                for candidate, scope, _owner, item in prepared
            ],
        )

        prepare_input = (
            self._prepare_inputs([case.session_id for case in pending_cases])
            if self._prepare_inputs
            else self._prepare_input
        )

        def case_failure(
            candidate: PotentialCase,
            item: AttributionInput,
            exc: BaseException,
            *,
            reason: AttributionFailureReason,
            started: float,
            started_at: datetime,
        ) -> _CaseOutcome:
            """Record one case-level failure, or the legacy object-level skip.

            A run-level error never reaches this helper: ``ConfigError``,
            ``RunBlocked``, pause/cancel, and database writes stay fatal. A joint
            case records one failure whose member set is the frozen member input,
            never a set of fabricated findings.
            """
            finished_at = self._now()
            latency_ms = (perf_counter() - started) * 1000
            detail = sanitize_message(f"{type(exc).__name__}: {exc}", limit=200)
            if item.scope == "object":
                logger.warning(
                    "object-level attribution failed; recording an explicit skip",
                    extra={
                        "event": "attribution.object_level_failed",
                        "run_id": run.id,
                        "bad_case_id": candidate.bad_case_id,
                        "reason": reason,
                    },
                )
                return _CaseOutcome(
                    source="evidence_skipped",
                    object_level=True,
                    latency_ms=latency_ms,
                    skipped=AttributionSkippedCase(
                        candidate.bad_case_id,
                        OBJECT_LEVEL_ATTRIBUTION_FAILED,
                        detail,
                    ),
                )
            if item.scope == "joint":
                member_ids = tuple(
                    member.member_id for member in item.object_members if member.member_id
                )
                if not member_ids:
                    member_ids = tuple(
                        target.member_id
                        for target in _batch_targets(run)
                        if target.member_id is not None
                    )
                logger.warning(
                    "joint attribution failed; recording a durable case failure",
                    extra={
                        "event": "attribution.case_failed",
                        "run_id": run.id,
                        "bad_case_id": candidate.bad_case_id,
                        "reason": reason,
                        "member_ids": list(member_ids),
                    },
                )
                return _CaseOutcome(
                    source="failed",
                    joint=True,
                    latency_ms=latency_ms,
                    failure=replace(
                        failure_from_exception(
                            bad_case_id=candidate.bad_case_id,
                            exc=exc,
                            reason=reason,
                            started_at=started_at,
                            finished_at=finished_at,
                            duration_ms=int(latency_ms),
                            object_name=item.probe_object or None,
                        ),
                        member_ids=member_ids,
                    ),
                )
            logger.warning(
                "member-level attribution failed; recording a durable case failure",
                extra={
                    "event": "attribution.case_failed",
                    "run_id": run.id,
                    "bad_case_id": candidate.bad_case_id,
                    "member_id": item.member_id,
                    "reason": reason,
                },
            )
            return _CaseOutcome(
                source="failed",
                latency_ms=latency_ms,
                failure=failure_from_exception(
                    bad_case_id=candidate.bad_case_id,
                    exc=exc,
                    reason=reason,
                    started_at=started_at,
                    finished_at=finished_at,
                    duration_ms=int(latency_ms),
                    member_id=item.member_id,
                    object_name=item.probe_object or None,
                ),
            )

        def provenance(item: AttributionInput) -> dict[str, object]:
            """Return the bounded provenance shared by every report row."""
            return {
                "trigger": item.batch_trigger,
                "batchId": item.run_id,
                "inputHash": item.local_input_hash,
                "inputArchive": (
                    f"attribute_input/batches/{disk_id(item.run_id)}/"
                    f"{disk_id(item.bad_case_id)}"
                    + (f"/reports/{disk_id(item.report_key)}" if item.report_key else "")
                    + "/manifest.json"
                )
                if item.local_input_hash
                else None,
                "promptHash": (item.attribution_skill_content.get("files") or {}).get("SKILL.md"),
                "skillArchive": (
                    "attribute_skill/snapshots/"
                    f"{item.attribution_skill_content_hash}/skill/SKILL.md"
                )
                if item.attribution_skill_executor_type == "local_agent"
                else None,
                "objectTriggerAt": item.object_trigger_at.isoformat()
                if item.object_trigger_at
                else None,
                "caseTriggerAt": item.case_trigger_at.isoformat() if item.case_trigger_at else None,
                "orderState": item.order_state,
            }

        def candidate_session(item: AttributionInput) -> str:
            """Return the source Session id for one candidate input."""
            return next(
                candidate.session_id
                for candidate in pending_cases
                if candidate.bad_case_id == item.bad_case_id
            )

        def make_write(
            *,
            item: AttributionInput,
            probe_id: str,
            probe_type: str,
            probe_object: str,
            object_version: str | None,
            attribute_type: AttributionCategory | None,
            conclusion: AttributionConclusion,
            confidence: float,
            probe_description: str,
            probe_analysis: str,
            report_schema_version: str,
            report_payload: Mapping[str, object],
            execution_manifest_hash: str,
            member_id: str | None,
            now: datetime,
        ) -> ProbeWrite:
            """Build one persisted report row with the shared run identity."""
            manifest = item.execution_manifest
            return ProbeWrite(
                probe_id=probe_id,
                feedback_provenance=provenance(item),
                workspace_id=run.workspace_id,
                session_id=candidate_session(item),
                bad_case_id=item.bad_case_id,
                probe_type=probe_type,
                probe_object=probe_object,
                object_version=object_version,
                attribute_type=attribute_type,
                conclusion=conclusion,
                confidence=confidence,
                probe_description=probe_description,
                probe_analysis=probe_analysis,
                policy_version=item.policy_version,
                attribution_engine=engine.key,
                report_schema_version=report_schema_version,
                report_payload=report_payload,
                execution_manifest=manifest.snapshot(),
                execution_manifest_hash=execution_manifest_hash,
                legacy_rule=item.legacy_rule,
                attribution_skill_name=manifest.skill.key,
                binding_generation=run.id if isinstance(run, BindingBatch) else None,
                binding_owner=run.owner if isinstance(run, BindingBatch) else None,
                analysis_id=run.id
                if isinstance(run, BindingBatch)
                or (not cache_enabled and item.attribution_skill_executor_type == "local_agent")
                else None,
                created_run_id=None if isinstance(run, BindingBatch) else run.id,
                created_at=now,
                updated_at=now,
                evolution_object_id=item.evolution_object_id,
                member_id=member_id,
            )

        def resolve_joint(
            item: AttributionInput,
            result: AttributionResult,
        ) -> tuple[list[tuple[AttributionFinding, AttributionTarget]], AttributionOutcome]:
            """Validate every finding against the frozen member set.

            This is report validation, not storage: a finding outside the frozen
            members or a duplicate member target raises ``ValueError`` so the
            caller can annotate the case as ``report_invalid`` without writing a
            single report row.
            """
            findings = list(result.findings)
            targets = _batch_targets(run)
            resolved: list[tuple[AttributionFinding, AttributionTarget]] = []
            seen_members: set[str] = set()
            for finding in findings:
                target = _finding_target(targets, finding)
                member_key = target.member_id or f"{target.object_type}:{target.object_name}"
                if member_key in seen_members:
                    raise ValueError(f"duplicate joint finding for member: {member_key}")
                seen_members.add(member_key)
                resolved.append((finding, target))
            return resolved, _joint_outcome(findings)

        async def persist_joint(
            candidate: PotentialCase,
            item: AttributionInput,
            result: AttributionResult,
            resolved: Sequence[tuple[AttributionFinding, AttributionTarget]],
            outcome: AttributionOutcome,
            now: datetime,
        ) -> _CaseOutcome:
            """Persist one joint row plus one clusterable row per resolved finding.

            Findings are already validated against the frozen member set. The
            joint projection and row are materialized before writes, so an
            invalid projection is a case-level report failure. Database
            reads/writes stay run-level infrastructure errors.
            """
            findings = list(result.findings)
            normalized = _normalize_joint_result(result, findings)
            if not findings and result.conclusion == "attributed":
                logger.warning(
                    "joint attribution produced no member finding; recording non_target",
                    extra={
                        "event": "attribution.without_member",
                        "run_id": run.id,
                        "bad_case_id": candidate.bad_case_id,
                    },
                )
            joint_conclusion = _joint_conclusion(findings) if findings else normalized.conclusion
            joint_probe_id = new_id()
            manifest = item.execution_manifest
            # Build the joint projection before any write: a report-construction
            # failure belongs to this case and must not leave linked member rows
            # behind.
            try:
                joint_report = build_attribution_report(
                    item,
                    normalized,
                    probe_type=run.target_type,
                    probe_object=_object_scope_id(run),
                    object_version=_object_scope_version(_batch_targets(run)),
                    scope="joint",
                    findings=findings,
                    case_summary=result.case_summary,
                    outcome=outcome,
                ).model_copy(update={"output_id": joint_probe_id})
            except ValueError as exc:
                raise AttributionReportInvalid(str(exc)) from exc
            joint_write = make_write(
                item=item,
                probe_id=joint_probe_id,
                probe_type=run.target_type,
                probe_object=_object_scope_id(run),
                object_version=_object_scope_version(_batch_targets(run)),
                attribute_type=None,
                conclusion=joint_conclusion,
                confidence=normalized.confidence,
                probe_description=normalized.reason,
                probe_analysis=normalized.reasoning,
                report_schema_version=JOINT_REPORT_SCHEMA_VERSION,
                report_payload=joint_report.model_dump(
                    mode="json",
                    by_alias=True,
                    exclude_none=False,
                    exclude={"source_report"} if normalized.canonical_report is None else set(),
                ),
                execution_manifest_hash=manifest.content_hash,
                member_id=None,
                now=now,
            )
            for finding, target in resolved:
                member_key = finding.member_id or f"{target.object_type}:{target.object_name}"
                member_cache_key = joint_member_cache_key(item.cache_key, member_key)
                member_now = self._now()
                if cache_enabled:
                    existing = await self._store.get_probe_by_cache_key(member_cache_key)
                    if existing is not None:
                        await self._store.reuse_probe_and_link(
                            existing.probe_id,
                            run.id,
                            candidate.bad_case_id,
                            member_now,
                            member_id=target.member_id,
                        )
                        continue
                member_probe_id = new_id()
                member_report = build_attribution_report(
                    item,
                    replace(
                        result,
                        category=finding.category,
                        reason=finding.problem,
                        reasoning=finding.analysis,
                    ),
                    probe_type=target.object_type,
                    probe_object=target.object_name,
                    object_version=(
                        target.target_revision or finding.object_version or target.target_version
                    ),
                    scope="member",
                    findings=(finding,),
                    case_summary=result.case_summary,
                    outcome=outcome,
                    joint_probe_id=joint_probe_id,
                ).model_copy(update={"output_id": member_probe_id})
                await self._store.write_probe_and_link(
                    make_write(
                        item=item,
                        probe_id=member_probe_id,
                        probe_type=target.object_type,
                        probe_object=target.object_name,
                        object_version=(
                            target.target_revision
                            or finding.object_version
                            or target.target_version
                        ),
                        attribute_type=finding.category,
                        conclusion=finding.conclusion,
                        confidence=finding.confidence,
                        probe_description=finding.problem,
                        probe_analysis=finding.analysis,
                        report_schema_version=JOINT_REPORT_SCHEMA_VERSION,
                        report_payload=member_report.model_dump(
                            mode="json",
                            by_alias=True,
                            exclude_none=False,
                            exclude={"source_report"} if result.canonical_report is None else set(),
                        ),
                        execution_manifest_hash=member_cache_key,
                        member_id=target.member_id,
                        now=member_now,
                    ),
                    None if isinstance(run, BindingBatch) else run.id,
                    member_now,
                )
            await self._store.write_probe_and_link(
                joint_write,
                None if isinstance(run, BindingBatch) else run.id,
                now,
            )
            return _CaseOutcome(
                source="created",
                joint=True,
                reports=1 + len(resolved),
                member_reports=len(resolved),
                multi_object=len(resolved) > 1,
                unattributed=not resolved,
                non_target=joint_conclusion == "non_target",
                latency_ms=0.0,
                warnings=len(normalized.warnings)
                + sum(len(finding.warnings) for finding in findings),
                evidence_covered=bool(normalized.evidence_references)
                or any(finding.evidence for finding in findings),
                token_count=normalized.token_count,
            )

        async def attribute_one(
            candidate: PotentialCase,
            scope: AttributionTargetScope,
            item: AttributionInput,
        ) -> _CaseOutcome:
            object_level = item.scope == "object"
            joint = item.scope == "joint"
            async with semaphore:
                if before_case is not None:
                    await before_case()
                started = perf_counter()
                started_at = self._now()
                now = self._now()
                if (
                    prepare_input is not None
                    and item.attribution_skill_executor_type == "local_agent"
                ):
                    try:
                        item = await prepare_input(item)
                    except AttributionEvidenceUnavailable as exc:
                        logger.warning(
                            "skipping attribution case whose evidence is unavailable",
                            extra={
                                "event": "attribution.evidence_skip",
                                "run_id": run.id,
                                "bad_case_id": candidate.bad_case_id,
                                "reason": exc.reason,
                            },
                        )
                        return _CaseOutcome(
                            source="evidence_skipped",
                            object_level=joint or object_level,
                            joint=joint,
                            latency_ms=(perf_counter() - started) * 1000,
                            skipped=AttributionSkippedCase(
                                candidate.bad_case_id,
                                exc.reason,
                                exc.detail,
                            ),
                        )
                    except PauseAtCheckpoint:
                        raise
                    except (ConfigError, RunBlocked):
                        # Frozen Skill/target-definition and engine identity checks
                        # are run-level fatal; they must never become case failures.
                        raise
                    except Exception as exc:
                        # An unexpected per-case evidence read is durable but local:
                        # sibling reports and the batch continue.
                        return case_failure(
                            candidate,
                            item,
                            exc,
                            reason="evidence_unavailable",
                            started=started,
                            started_at=started_at,
                        )
                # Cache reads and report writes are run-level infrastructure. A
                # failure there propagates to the batch loop and blocks the run.
                if cache_enabled:
                    cached = await self._store.get_probe_by_cache_key(item.cache_key)
                    if cached is not None and not joint:
                        await self._store.reuse_probe_and_link(
                            cached.probe_id,
                            run.id,
                            candidate.bad_case_id,
                            now,
                            member_id=item.member_id,
                        )
                        return _CaseOutcome(
                            source="reused",
                            object_level=object_level,
                            non_target=cached.conclusion == "non_target",
                            latency_ms=(perf_counter() - started) * 1000,
                            evidence_covered=True,
                        )
                    if cached is not None and joint:
                        findings = _cached_findings(cached)
                        reused_members = 0
                        for finding in findings:
                            member_key = finding.member_id or (
                                f"{finding.object_type}:{finding.object_name}"
                            )
                            member_cache_key = joint_member_cache_key(item.cache_key, member_key)
                            member_cached = await self._store.get_probe_by_cache_key(
                                member_cache_key
                            )
                            if member_cached is None:
                                reused_members = -1
                                break
                            await self._store.reuse_probe_and_link(
                                member_cached.probe_id,
                                run.id,
                                candidate.bad_case_id,
                                now,
                                member_id=finding.member_id,
                            )
                            reused_members += 1
                        if reused_members >= 0:
                            await self._store.reuse_probe_and_link(
                                cached.probe_id,
                                run.id,
                                candidate.bad_case_id,
                                now,
                                member_id=None,
                            )
                            return _CaseOutcome(
                                source="reused",
                                joint=True,
                                reports=1 + reused_members,
                                member_reports=reused_members,
                                multi_object=len(findings) > 1,
                                unattributed=not findings,
                                non_target=cached.conclusion == "non_target",
                                latency_ms=(perf_counter() - started) * 1000,
                                evidence_covered=True,
                            )
                try:
                    result = await engine.attribute(item)
                    now = self._now()
                    if joint:
                        resolved, outcome = resolve_joint(item, result)
                    else:
                        manifest = item.execution_manifest
                        output_id = new_id()
                        probe = _probe_identity(run, item, result)
                        report = build_attribution_report(
                            item,
                            result,
                            probe_type=probe.probe_type,
                            probe_object=probe.probe_object,
                            object_version=probe.object_version,
                            scope=probe.scope,
                        ).model_copy(update={"output_id": output_id})
                except PauseAtCheckpoint:
                    raise
                except (ConfigError, RunBlocked):
                    raise
                except TimeoutError as exc:
                    return case_failure(
                        candidate,
                        item,
                        exc,
                        reason="timeout",
                        started=started,
                        started_at=started_at,
                    )
                except AgentProviderError as exc:
                    return case_failure(
                        candidate,
                        item,
                        exc,
                        reason="provider_error",
                        started=started,
                        started_at=started_at,
                    )
                except AttributionReportInvalid as exc:
                    return case_failure(
                        candidate,
                        item,
                        exc,
                        reason="report_invalid",
                        started=started,
                        started_at=started_at,
                    )
                except ValueError as exc:
                    # Pydantic validation and report construction are case-level:
                    # a malformed result belongs to this one attempt.
                    return case_failure(
                        candidate,
                        item,
                        exc,
                        reason="report_invalid",
                        started=started,
                        started_at=started_at,
                    )
                except Exception as exc:
                    return case_failure(
                        candidate,
                        item,
                        exc,
                        reason="unknown",
                        started=started,
                        started_at=started_at,
                    )
                if joint:
                    try:
                        persisted = await persist_joint(
                            candidate,
                            item,
                            result,
                            resolved,
                            outcome,
                            now,
                        )
                    except PauseAtCheckpoint:
                        raise
                    except (ConfigError, RunBlocked):
                        raise
                    except AttributionReportInvalid as exc:
                        # The joint projection is validated and materialized
                        # before any write; an invalid projection belongs to
                        # this case, not to the whole batch.
                        return case_failure(
                            candidate,
                            item,
                            exc,
                            reason="report_invalid",
                            started=started,
                            started_at=started_at,
                        )
                    return replace(
                        persisted,
                        latency_ms=(perf_counter() - started) * 1000,
                    )
                await self._store.write_probe_and_link(
                    ProbeWrite(
                        probe_id=output_id,
                        feedback_provenance=provenance(item),
                        workspace_id=run.workspace_id,
                        session_id=candidate.session_id,
                        bad_case_id=candidate.bad_case_id,
                        probe_type=probe.probe_type,
                        probe_object=probe.probe_object,
                        object_version=probe.object_version,
                        attribute_type=result.category,
                        conclusion=result.conclusion,
                        confidence=result.confidence,
                        probe_description=result.reason,
                        probe_analysis=result.reasoning,
                        policy_version=item.policy_version,
                        attribution_engine=engine.key,
                        report_schema_version=REPORT_SCHEMA_VERSION,
                        report_payload=report.model_dump(
                            mode="json",
                            by_alias=True,
                            exclude_none=False,
                            exclude={"source_report"} if result.canonical_report is None else set(),
                        ),
                        execution_manifest=manifest.snapshot(),
                        execution_manifest_hash=manifest.content_hash,
                        legacy_rule=item.legacy_rule,
                        attribution_skill_name=manifest.skill.key,
                        binding_generation=run.id if isinstance(run, BindingBatch) else None,
                        binding_owner=run.owner if isinstance(run, BindingBatch) else None,
                        analysis_id=run.id
                        if isinstance(run, BindingBatch)
                        or (
                            not cache_enabled
                            and item.attribution_skill_executor_type == "local_agent"
                        )
                        else None,
                        created_run_id=None if isinstance(run, BindingBatch) else run.id,
                        created_at=now,
                        updated_at=now,
                        evolution_object_id=item.evolution_object_id,
                        member_id=probe.member_id,
                    ),
                    None if isinstance(run, BindingBatch) else run.id,
                    now,
                )
                return _CaseOutcome(
                    source="created",
                    object_level=object_level,
                    reports=1,
                    member_reports=0 if object_level else 1,
                    non_target=result.conclusion == "non_target",
                    latency_ms=(perf_counter() - started) * 1000,
                    warnings=len(result.warnings),
                    evidence_covered=bool(result.evidence_references),
                    token_count=result.token_count,
                )

        tasks = [
            asyncio.create_task(attribute_one(candidate, scope, item))
            for candidate, scope, _owner, item in prepared
        ]
        created = 0
        reused = 0
        failed = 0
        non_target = 0
        object_level_attributed = 0
        object_level_skipped = 0
        member_reports = 0
        joint_case_count = 0
        multi_object_cases = 0
        unattributed_cases = 0
        warning_count = 0
        evidence_covered = 0
        token_count = 0
        latencies: list[float] = []
        errors: list[Exception] = []
        failures: list[AttributionCaseFailure] = []
        failure_reasons: dict[str, int] = {}
        paused = False
        try:
            for future in asyncio.as_completed(tasks):
                try:
                    outcome = await future
                    if outcome.source == "failed":
                        failed += 1
                        if outcome.failure is not None:
                            failures.append(outcome.failure)
                            failure_reasons[outcome.failure.reason] = (
                                failure_reasons.get(outcome.failure.reason, 0) + 1
                            )
                        latencies.append(outcome.latency_ms)
                    elif outcome.source == "evidence_skipped":
                        evidence_skipped += 1
                        if outcome.object_level:
                            object_level_skipped += 1
                            skipped += 1
                        if outcome.skipped is not None:
                            evidence_skip_reasons[outcome.skipped.reason] = (
                                evidence_skip_reasons.get(outcome.skipped.reason, 0) + 1
                            )
                            if len(evidence_skips) < EVIDENCE_SKIP_LIMIT:
                                evidence_skips.append(outcome.skipped)
                    else:
                        created += outcome.reports if outcome.source == "created" else 0
                        reused += outcome.reports if outcome.source == "reused" else 0
                        member_reports += outcome.member_reports
                        joint_case_count += int(outcome.joint)
                        multi_object_cases += int(outcome.multi_object)
                        unattributed_cases += int(outcome.unattributed)
                        object_level_attributed += int(outcome.object_level)
                        non_target += int(outcome.non_target)
                        warning_count += outcome.warnings
                        evidence_covered += int(outcome.evidence_covered)
                        token_count += outcome.token_count
                        latencies.append(outcome.latency_ms)
                except PauseAtCheckpoint:
                    paused = True
                    continue
                except Exception as exc:  # keep sibling cases durable before surfacing failure
                    errors.append(exc)
                if on_progress is not None:
                    await on_progress(
                        _progress(
                            total=len(work),
                            created=created,
                            reused=reused,
                            failed=failed,
                            non_target=non_target,
                            latencies=latencies,
                            token_count=token_count,
                            warning_count=warning_count,
                            evidence_covered=evidence_covered,
                            context_hash=batch_context_hash,
                            evidence_skipped=evidence_skipped,
                            evidence_skip_reasons=evidence_skip_reasons,
                            evidence_skips=tuple(evidence_skips),
                            evidence_skips_truncated=max(0, evidence_skipped - len(evidence_skips)),
                            object_level_attributed=object_level_attributed,
                            object_level_skipped=object_level_skipped,
                            failures=tuple(failures),
                            failure_reasons=failure_reasons,
                        ),
                    )
        except BaseException:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        if errors:
            first = errors[0]
            if failures:
                # Cases classified before the batch aborted still need their
                # durable annotations; the job handler persists them while the
                # failing exception is on its way out.
                _attach_attribution_failures(first, failures)
            if isinstance(first, (ConfigError, ValueError, RunBlocked)):
                raise first
            blocked = self._blocked(run.id, None, first)
            if failures:
                _attach_attribution_failures(blocked, failures)
            raise blocked from first

        if paused:
            raise PauseAtCheckpoint

        progress = _progress(
            total=len(work),
            created=created,
            reused=reused,
            failed=failed,
            non_target=non_target,
            latencies=latencies,
            token_count=token_count,
            warning_count=warning_count,
            evidence_covered=evidence_covered,
            context_hash=batch_context_hash,
            evidence_skipped=evidence_skipped,
            evidence_skip_reasons=evidence_skip_reasons,
            evidence_skips=tuple(evidence_skips),
            evidence_skips_truncated=max(0, evidence_skipped - len(evidence_skips)),
            object_level_attributed=object_level_attributed,
            object_level_skipped=object_level_skipped,
            failures=tuple(failures),
            failure_reasons=failure_reasons,
        )

        ordered_failures = tuple(
            sorted(
                failures,
                key=lambda item: (item.bad_case_id, item.member_id or "", item.started_at),
            ),
        )
        return AttributionRunSummary(
            processed=len(pending_all),
            created=created,
            reused=reused,
            non_target=non_target,
            skipped=skipped,
            failed=failed,
            average_latency_ms=progress.average_latency_ms,
            p95_latency_ms=progress.p95_latency_ms,
            token_count=progress.token_count,
            warning_count=warning_count,
            evidence_coverage_rate=progress.evidence_coverage_rate,
            context_hash=batch_context_hash,
            evidence_skipped=evidence_skipped,
            evidence_skip_reasons=dict(evidence_skip_reasons),
            evidence_skips=tuple(evidence_skips),
            evidence_skips_truncated=progress.evidence_skips_truncated,
            object_level_attributed=object_level_attributed,
            object_level_skipped=object_level_skipped,
            reports=created + reused,
            member_reports=member_reports,
            multi_member_cases=len(multi_member_case_ids),
            joint_cases=joint_case_count,
            multi_object_cases=multi_object_cases,
            unattributed_cases=unattributed_cases,
            failures=ordered_failures,
            failure_reasons=dict(failure_reasons),
            failures_truncated=progress.failed_cases_truncated,
        )

    def _build_input(
        self,
        run: EvolutionRunRecord | BindingBatch,
        candidate: PotentialCase,
        bad_cases: Mapping[str, BadCaseEvidenceRecord],
        knowledge: Mapping[str, tuple[KnowledgeEvidenceRecord, ...]],
        target_revision_override: str | None,
        contexts: Mapping[str, AttributionCaseContext],
        skill_snapshot: AttributionSkillSnapshot | None,
        owner: AttributionTarget | None = None,
        scope: AttributionTargetScope | None = None,
    ) -> AttributionInput:
        """Join one matcher row with its persisted bad-case and knowledge evidence.

        A joint case receives every frozen member and the evolution-object
        identity; a multi-member case with no exact member that cannot be joint
        stays object-level; a single-member run keeps its historical member path
        and cache identity.
        """
        evidence = bad_cases.get(candidate.bad_case_id)
        if evidence is None:
            raise LookupError(f"bad case evidence not found: {candidate.bad_case_id}")
        targets = _batch_targets(run)
        resolved_scope = scope or _candidate_scope(run, candidate)
        target = owner
        if resolved_scope in {"object", "joint"}:
            if len(targets) <= 1:
                raise LookupError(f"no attribution member for case: {candidate.bad_case_id}")
            scope = resolved_scope
            probe_type = run.target_type
            probe_object = _object_scope_id(run)
            object_version = _object_scope_version(targets)
            sub_dir = ""
            selected_version = run.target_version
            object_members = _object_scope_members(targets)
            object_label = _object_scope_label(run)
            member_id = None
        else:
            if target is None:
                raise LookupError(f"no attribution member for case: {candidate.bad_case_id}")
            scope = "member"
            probe_type = target.object_type
            probe_object = target.object_name
            object_version = (
                target.target_revision
                or target_revision_override
                or run.target_revision
                or resolve_legacy_target_version(run.target_version).target_revision
            )
            sub_dir = target.sub_dir or run.sub_dir
            selected_version = target.target_version
            object_members = ()
            object_label = target.object_name
            member_id = target.member_id
        legacy_rule = False
        if (
            isinstance(run, EvolutionRunRecord)
            and run.attribution_engine == DEFAULT_ATTRIBUTION_ENGINE
        ):
            # Main's queued/interrupted rule runs predate Skill snapshots and the mode marker.
            legacy_rule = bool(
                (run.potential_policy or {}).get("legacyRule", run.attribution_skill_key is None)
            )
        policy = (
            run.candidate_policy
            if isinstance(run, BindingBatch)
            else CandidatePolicy.model_validate(
                (run.potential_policy or {}).get("candidatePolicy", {})
            )
        )
        return AttributionInput(
            source_matches=candidate.matched_sources,
            candidate_policy=policy,
            bad_case_id=candidate.bad_case_id,
            run_id=run.id,
            definition=(
                target.definition if target is not None and isinstance(run, BindingBatch) else None
            ),
            batch_trigger="target_binding" if isinstance(run, BindingBatch) else "evolution_run",
            workspace_id=run.workspace_id,
            session_id=candidate.session_id,
            probe_type=probe_type,
            probe_object=probe_object,
            object_version=object_version,
            policy_version=policy_version(policy),
            attribution_engine=run.attribution_engine,
            attribution_skill_key=run.attribution_skill_key,
            attribution_skill_revision=(
                str(run.attribution_skill_revision)
                if run.attribution_skill_revision is not None
                else None
            ),
            attribution_skill_content_hash=run.attribution_skill_content_hash,
            attribution_skill_executor_type=(
                skill_snapshot.executor_type if skill_snapshot is not None else None
            ),
            attribution_skill_content=(
                skill_snapshot.content if skill_snapshot is not None else {}
            ),
            bad_case_type=candidate.bad_case_type,
            title=evidence.title,
            description=evidence.description,
            metadata=evidence.metadata,
            repo_url=run.repo_url,
            sub_dir=sub_dir,
            selected_version=selected_version,
            source_commit=run.base_commit if isinstance(run, EvolutionRunRecord) else None,
            report_source=evidence.source or "",
            hit_reason=candidate.hit_reason,
            order_state=candidate.order_state,
            object_trigger_at=candidate.object_trigger.triggered_at,
            case_trigger_at=(
                candidate.case_trigger.triggered_at if candidate.case_trigger is not None else None
            ),
            knowledge_evidence=tuple(
                KnowledgeEvidence(
                    document_id=item.document_id,
                    document_revision=item.document_revision,
                    source_path=item.source_path,
                    retrieval_kind=item.retrieval_kind,
                )
                for item in knowledge.get(candidate.session_id, ())
            ),
            context=contexts.get(candidate.bad_case_id),
            legacy_rule=legacy_rule,
            case_object_name=evidence.object_name,
            case_object_version=evidence.object_version,
            evolution_object_id=run.evolution_object_id,
            member_id=member_id,
            report_key=member_id if len(targets) > 1 and member_id else "",
            scope=scope,
            object_members=object_members,
            object_label=object_label,
        )

    async def _resolve_skill_snapshot(
        self,
        run: EvolutionRunRecord | BindingBatch,
        engine: AttributionEngine,
    ) -> AttributionSkillSnapshot | None:
        """Load executor content by the immutable identity frozen into the run."""
        if engine.key == DEFAULT_ATTRIBUTION_ENGINE:
            return None
        if self._skill_resolver is None:
            raise ConfigError("attribution Skill snapshot resolver is not configured")
        if not (
            run.attribution_skill_key
            and run.attribution_skill_revision is not None
            and run.attribution_skill_content_hash
        ):
            raise ConfigError("run does not contain a frozen attribution Skill revision")
        try:
            return await self._skill_resolver.resolve_snapshot(
                run.workspace_id,
                run.attribution_skill_key,
                run.attribution_skill_revision,
                run.attribution_skill_content_hash,
            )
        except Exception as exc:
            raise ConfigError("frozen attribution Skill revision cannot be resolved") from exc

    def _blocked(
        self,
        run_id: str,
        bad_case_id: str | None,
        exc: BaseException,
    ) -> RunBlocked:
        """Convert an engine or storage failure into a retryable blocked stage."""
        logger.exception(
            "attribution step failed",
            extra={"run_id": run_id, "bad_case_id": bad_case_id},
        )
        return RunBlocked(
            "attribution failed",
            stage="attribution",
            error_stage="prepare",
            retryable=True,
        )


def _progress(
    *,
    total: int,
    created: int,
    reused: int,
    failed: int,
    non_target: int,
    latencies: Sequence[float],
    token_count: int,
    warning_count: int,
    evidence_covered: int,
    context_hash: str,
    evidence_skipped: int = 0,
    evidence_skip_reasons: Mapping[str, int] | None = None,
    evidence_skips: tuple[AttributionSkippedCase, ...] = (),
    evidence_skips_truncated: int = 0,
    object_level_attributed: int = 0,
    object_level_skipped: int = 0,
    failures: tuple[AttributionCaseFailure, ...] = (),
    failure_reasons: Mapping[str, int] | None = None,
) -> AttributionRunProgress:
    """Build one bounded observation without trace or Skill content."""
    ordered = sorted(latencies)
    p95_index = max(0, math.ceil(len(ordered) * 0.95) - 1)
    completed = created + reused + failed + evidence_skipped
    bounded_failures, failures_truncated = bounded_failure_views(
        failures,
        limit=FAILURE_CASE_LIMIT,
    )
    return AttributionRunProgress(
        total=total,
        completed=completed,
        created=created,
        reused=reused,
        failed=failed,
        non_target=non_target,
        average_latency_ms=(sum(ordered) / len(ordered) if ordered else 0.0),
        p95_latency_ms=(ordered[p95_index] if ordered else 0.0),
        token_count=token_count,
        warning_count=warning_count,
        evidence_coverage_rate=(evidence_covered / completed if completed else 0.0),
        context_hash=context_hash,
        evidence_skipped=evidence_skipped,
        evidence_skip_reasons=dict(evidence_skip_reasons or {}),
        evidence_skips=evidence_skips,
        evidence_skips_truncated=evidence_skips_truncated,
        object_level_attributed=object_level_attributed,
        object_level_skipped=object_level_skipped,
        failed_cases=tuple(bounded_failures),
        failure_reasons=dict(failure_reasons or {}),
        failed_cases_truncated=failures_truncated,
    )


__all__ = [
    "DEFAULT_ATTRIBUTION_ENGINE",
    "EVIDENCE_SKIP_LIMIT",
    "EVIDENCE_UNAVAILABLE_REASONS",
    "AgentSkillStubEngine",
    "AttributionCaseFailure",
    "AttributionEngine",
    "AttributionEvidenceUnavailable",
    "AttributionInput",
    "AttributionReportInvalid",
    "AttributionResult",
    "AttributionRunProgress",
    "AttributionRunSummary",
    "AttributionRunner",
    "AttributionSkippedCase",
    "EvidenceUnavailableReason",
    "KnowledgeEvidence",
    "RuleBasedEngine",
    "attached_attribution_failures",
    "build_attribution_report",
    "registered_engine_keys",
    "resolve_attribution_engine",
]
