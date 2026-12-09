"""Versioned attribution report and immutable execution-manifest contracts."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from app.service.evolution.candidate_policy import CandidatePolicy
from app.service.identity.schemas import IdentityModel

REPORT_SCHEMA_VERSION: Literal["probe-report/v2"] = "probe-report/v2"
JOINT_REPORT_SCHEMA_VERSION: Literal["probe-report/v3"] = "probe-report/v3"
ReportSchemaVersion = Literal["probe-report/v2", "probe-report/v3"]
EXECUTION_MANIFEST_VERSION: Literal["attribution-execution/v1"] = "attribution-execution/v1"
DEFAULT_SKILL_KEY = "platform-default"
DEFAULT_SKILL_REVISION = "builtin-v1"
NO_MODEL_FINGERPRINT = "none"


def is_platform_rule(skill_key: str, executor_type: str) -> bool:
    """Identify the built-in rule compatible with the original production cache."""
    return skill_key == DEFAULT_SKILL_KEY and executor_type == "builtin_rule"


AttributionConclusion = Literal["attributed", "non_target", "inconclusive"]
AttributionCategory = Literal["model", "prompt", "error", "flow", "context"]


class AttributionTargetRef(IdentityModel):
    """The exact evolution object revision evaluated by one report."""

    object_type: Literal["skill", "agent", "knowledge"]
    object_name: str = Field(min_length=1, max_length=128)
    object_version: str | None = Field(default=None, max_length=96)


AttributionTargetScope = Literal["member", "object", "joint"]
AttributionFindingRole = Literal["primary", "contributing", "non_target"]
AttributionOutcome = Literal["attributed", "unattributed", "partial"]


class AttributionMemberRef(IdentityModel):
    """One frozen member identity supplied to an object-scope attribution."""

    object_type: Literal["skill", "agent", "knowledge"]
    object_name: str = Field(min_length=1, max_length=128)
    object_version: str | None = Field(default=None, max_length=96)
    object_revision: str | None = Field(default=None, max_length=128)
    sub_dir: str | None = Field(default=None, max_length=512)
    member_id: str | None = Field(default=None, max_length=36)


class AttributionPoint(IdentityModel):
    """A bounded introduction or detection point in the selected Session."""

    occurred_at: datetime | None = None
    label: str = Field(min_length=1, max_length=64)


class AttributionEvidence(IdentityModel):
    """One structured, non-raw evidence reference used by the analysis."""

    kind: Literal["bad_case", "knowledge", "trace", "warning"]
    summary: str = Field(min_length=1, max_length=500)
    reference: str | None = Field(default=None, max_length=512)


class AttributionAnalysis(IdentityModel):
    """Human-readable summary and detailed reasoning produced by the engine."""

    summary: str
    reasoning: str


class AttributionFinding(IdentityModel):
    """One object-level member conclusion inside a joint case attribution.

    A joint analysis may name zero, one, or several members. Each finding is the
    per-object slice the runner persists as its own clusterable report row; the
    case-level joint report keeps the whole list.
    """

    member_id: str | None = Field(default=None, max_length=36)
    object_type: Literal["skill", "agent", "knowledge"]
    object_name: str = Field(min_length=1, max_length=128)
    object_version: str | None = Field(default=None, max_length=96)
    role: AttributionFindingRole = "primary"
    conclusion: AttributionConclusion
    category: AttributionCategory | None = None
    problem: str = Field(min_length=1, max_length=2000)
    analysis: str = Field(min_length=1, max_length=8000)
    evidence: list[AttributionEvidence] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    suggestion_clues: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @field_validator("evidence", mode="before")
    @classmethod
    def coerce_evidence(cls, value: object) -> object:
        """Accept a bare trace reference as one structured evidence item."""
        if isinstance(value, list):
            return [
                (
                    {"kind": "trace", "summary": item, "reference": item}
                    if isinstance(item, str)
                    else item
                )
                for item in value
            ]
        return value

    @model_validator(mode="after")
    def validate_verdict(self) -> AttributionFinding:
        """Keep role, conclusion, and category inside the closed semantics."""
        if self.conclusion == "attributed":
            if self.category not in {"model", "prompt", "error", "flow", "context"}:
                raise ValueError("attributed findings require a known category")
            if self.role == "non_target":
                raise ValueError("non_target role cannot carry an attributed conclusion")
        else:
            if self.category is not None:
                raise ValueError("non-attributed findings must not carry a category")
            if self.role != "non_target":
                raise ValueError("non-attributed findings must use the non_target role")
        return self


class AttributionReportV2(IdentityModel):
    """Structured V2/V3 payload stored beside legacy report text columns."""

    output_id: str | None = None
    source_report: dict[str, object] | None = None
    schema_version: ReportSchemaVersion = REPORT_SCHEMA_VERSION
    target: AttributionTargetRef
    target_scope: AttributionTargetScope = "member"
    conclusion: AttributionConclusion
    category: AttributionCategory | None = None
    introduction_point: AttributionPoint | None = None
    detection_point: AttributionPoint | None = None
    evidence: list[AttributionEvidence] = Field(default_factory=list)
    analysis: AttributionAnalysis
    suggestion_clues: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    findings: list[AttributionFinding] = Field(default_factory=list)
    case_summary: str | None = None
    outcome: AttributionOutcome | None = None
    joint_probe_id: str | None = Field(default=None, max_length=64)


class AttributionSkillRevision(IdentityModel):
    """Resolved Skill identity that can invalidate cached attribution output."""

    key: str = Field(min_length=1, max_length=128)
    revision: str = Field(min_length=1, max_length=128)
    content_hash: str = Field(min_length=1, max_length=128)


class AttributionExecutionManifest(IdentityModel):
    """Immutable inputs that determine one attribution report and cache identity."""

    manifest_version: Literal["attribution-execution/v1"] = EXECUTION_MANIFEST_VERSION
    workspace_id: str = Field(min_length=1, max_length=36)
    bad_case_id: str = Field(min_length=1, max_length=64)
    target: AttributionTargetRef
    candidate_policy: CandidatePolicy | None = None
    source_matches: list[dict[str, object]] | None = None
    policy_version: str = Field(min_length=1, max_length=16)
    engine: str = Field(min_length=1, max_length=64)
    skill: AttributionSkillRevision
    model_config_fingerprint: str = Field(min_length=1, max_length=128)
    context_snapshot_hash: str = Field(min_length=1, max_length=128)
    output_schema_version: ReportSchemaVersion = REPORT_SCHEMA_VERSION
    evolution_object_id: str | None = Field(default=None, max_length=36)
    member_id: str | None = Field(default=None, max_length=36)
    scope: AttributionTargetScope = "member"
    members: list[AttributionMemberRef] | None = None
    reported_by: str | None = Field(default=None, max_length=36)
    hit_members: list[str] | None = None

    @property
    def content_hash(self) -> str:
        """Return the canonical cache identity for this exact manifest."""
        return canonical_json_hash(self.snapshot())

    def snapshot(self) -> dict[str, Any]:
        """Keep the historical manifest shape and hash for the default policy.

        The reporter and Session-hit hints never take part in cache identity:
        they are omitted when empty and unconditionally omitted for member
        scope, so a single-member manifest keeps its exact historical bytes.
        """
        omitted = {
            key
            for key in (
                "candidate_policy",
                "source_matches",
                "members",
                "reported_by",
                "hit_members",
            )
            if not getattr(self, key)
        }
        if self.scope in {"object", "joint"}:
            if self.evolution_object_id is None:
                omitted.add("evolution_object_id")
            if self.member_id is None:
                omitted.add("member_id")
        elif self.evolution_object_id is None or self.member_id is None:
            omitted.update(("evolution_object_id", "member_id"))
        if self.scope == "member":
            omitted.add("scope")
            omitted.update(("reported_by", "hit_members"))
        return self.model_dump(mode="json", by_alias=True, exclude=omitted)


def canonical_json_hash(value: object) -> str:
    """Hash one JSON-compatible value with stable keys and compact separators."""
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def context_snapshot_hash(
    *,
    session_id: str,
    bad_case_id: str,
    hit_reason: str,
    order_state: str,
    object_trigger_at: datetime | None,
    case_trigger_at: datetime | None,
    evidence_fingerprint: Mapping[str, object] | Sequence[object] | None = None,
) -> str:
    """Fingerprint the bounded candidate context without storing a raw trace."""
    return canonical_json_hash(
        {
            "sessionId": session_id,
            "badCaseId": bad_case_id,
            "hitReason": hit_reason,
            "orderState": order_state,
            "objectTriggerAt": (
                object_trigger_at.isoformat() if object_trigger_at is not None else None
            ),
            "caseTriggerAt": case_trigger_at.isoformat() if case_trigger_at is not None else None,
            "evidence": evidence_fingerprint,
        },
    )


def default_skill_revision(engine: str) -> AttributionSkillRevision:
    """Describe the built-in engine as the platform default pluggable Skill."""
    content_hash = canonical_json_hash({"engine": engine, "revision": DEFAULT_SKILL_REVISION})
    return AttributionSkillRevision(
        key=DEFAULT_SKILL_KEY,
        revision=DEFAULT_SKILL_REVISION,
        content_hash=content_hash,
    )


def default_execution_manifest(
    *,
    workspace_id: str,
    bad_case_id: str,
    target_type: Literal["skill", "agent", "knowledge"],
    target_name: str,
    target_version: str | None,
    policy_version: str,
    engine: str,
    session_id: str,
    hit_reason: str,
    order_state: str,
    object_trigger_at: datetime | None,
    case_trigger_at: datetime | None,
    skill_key: str | None = None,
    skill_revision: str | None = None,
    skill_content_hash: str | None = None,
    prepared_context_snapshot_hash: str | None = None,
    model_fingerprint: str = NO_MODEL_FINGERPRINT,
    candidate_policy: CandidatePolicy | None = None,
    source_matches: Sequence[dict[str, object]] = (),
    evolution_object_id: str | None = None,
    member_id: str | None = None,
    scope: AttributionTargetScope = "member",
    members: Sequence[AttributionMemberRef] = (),
    reported_by: str | None = None,
    hit_members: Sequence[str] = (),
    output_schema_version: ReportSchemaVersion = REPORT_SCHEMA_VERSION,
) -> AttributionExecutionManifest:
    """Build a manifest from candidate coordinates and a frozen Skill snapshot."""
    skill = (
        AttributionSkillRevision(
            key=skill_key,
            revision=skill_revision,
            content_hash=skill_content_hash,
        )
        if skill_key and skill_revision and skill_content_hash
        else default_skill_revision(engine)
    )
    return AttributionExecutionManifest(
        workspace_id=workspace_id,
        bad_case_id=bad_case_id,
        target=AttributionTargetRef(
            object_type=target_type,
            object_name=target_name,
            object_version=target_version,
        ),
        policy_version=policy_version,
        candidate_policy=candidate_policy if candidate_policy and candidate_policy.rules else None,
        source_matches=list(source_matches) or None,
        engine=engine,
        skill=skill,
        model_config_fingerprint=model_fingerprint,
        evolution_object_id=evolution_object_id,
        member_id=member_id,
        scope=scope,
        members=list(members) or None,
        reported_by=reported_by,
        hit_members=list(hit_members) or None,
        output_schema_version=output_schema_version,
        context_snapshot_hash=(
            prepared_context_snapshot_hash
            or context_snapshot_hash(
                session_id=session_id,
                bad_case_id=bad_case_id,
                hit_reason=hit_reason,
                order_state=order_state,
                object_trigger_at=object_trigger_at,
                case_trigger_at=case_trigger_at,
            )
        ),
    )


__all__ = [
    "DEFAULT_SKILL_KEY",
    "DEFAULT_SKILL_REVISION",
    "EXECUTION_MANIFEST_VERSION",
    "JOINT_REPORT_SCHEMA_VERSION",
    "NO_MODEL_FINGERPRINT",
    "REPORT_SCHEMA_VERSION",
    "AttributionAnalysis",
    "AttributionCategory",
    "AttributionConclusion",
    "AttributionEvidence",
    "AttributionExecutionManifest",
    "AttributionFinding",
    "AttributionFindingRole",
    "AttributionMemberRef",
    "AttributionOutcome",
    "AttributionPoint",
    "AttributionReportV2",
    "AttributionSkillRevision",
    "AttributionTargetRef",
    "AttributionTargetScope",
    "ReportSchemaVersion",
    "canonical_json_hash",
    "context_snapshot_hash",
    "default_execution_manifest",
    "default_skill_revision",
]
