"""Shared potential matcher and the read-only three-stage preview service.

The matcher owns every object-entry, trigger-anchor, ordering, and policy rule.
Wizard preview, run prepare, and overview are expected to call this one module
instead of re-deriving counts; preview itself never writes a probe, an
attribution link, or a run candidate.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import cmp_to_key
from typing import TYPE_CHECKING, Literal

from pydantic import Field, field_validator, model_validator

from app.constants import POST_PROCESS_EVENT_INDEX
from app.db.crud.attributions import AttributionRepository, attribution_cache_key
from app.db.crud.evolution_targets import EvolutionTargetRecord
from app.db.crud.potential import (
    AgentNodeRecord,
    AnchorEventRecord,
    ObjectEventRecord,
    ObjectType,
    PotentialRepository,
    SessionMetaRecord,
    WindowCaseRecord,
    window_day_boundaries,
)
from app.errors import AppError, ErrorCode
from app.service.evolution.attribution_contracts import (
    canonical_json_hash,
    default_execution_manifest,
    is_platform_rule,
)
from app.service.evolution.candidate_policy import CandidatePolicy, policy_version
from app.service.evolution.target_content import (
    DEFAULT_TEMPLATE_SEPARATOR,
    ResolvedTargetVersion,
    TargetVersionResolver,
    resolve_legacy_target_version,
    resolve_target_members,
)
from app.service.evolution.targets import EvolutionTargetService
from app.service.evolution.template_blocks import event_matches_template
from app.service.identity.schemas import IdentityModel
from app.utils.definition import TemplateBlock, parse_fingerprints
from app.utils.time import now_shanghai

if TYPE_CHECKING:
    from app.service.evolution.attribution_skills import AttributionSkillService

OrderState = Literal["comparable", "unknown"]
HitReason = Literal[
    "custom_source",
    "self_report",
    "after_object",
    "both",
    "policy_excluded",
    "order_unknown",
]
AnchorSource = Literal["event", "node", "post_process", "unknown"]

POLICY_VERSION = "v1"
"""Attribution policy semantics version inside the cache key."""

ATTRIBUTION_ENGINE = "rule-v1"
"""The only V2 attribution engine; previews read keys it would generate."""

DEFAULT_WINDOW_DAYS = 90
"""Window used when the request carries neither boundary."""

MAX_WINDOW_DAYS = 366
"""Largest inclusive preview window; a longer span is a 422."""

MIN_SUPPORTED_DATE = date(1970, 1, 1)
"""Earliest local boundary accepted; earlier dates are out of contract."""

MAX_SUPPORTED_DATE = date(2999, 12, 31)
"""Latest local boundary; leaves room for the half-open end predicate."""

SESSIONS_PAGE_SIZE = 4
"""Wizard step 2 page size from design 05 §4.20."""

POTENTIAL_PAGE_SIZE = 5
"""Wizard step 3 page size from design 05 §4.20."""

MAX_TARGET_VERSION_LENGTH = 96
"""Longest target version/revision accepted; a digest revision is 71 chars."""

REVISION_PREFIXES: tuple[str, ...] = ("tag:", "digest:", "provider:")
"""Normalized revision prefixes persisted in `agent_events.object_revision`."""

REASONS: tuple[HitReason, ...] = (
    "custom_source",
    "self_report",
    "after_object",
    "both",
    "policy_excluded",
    "order_unknown",
)


def resolve_target_revision(value: str) -> tuple[str, str]:
    """Resolve one stored version input into its legacy revision identity.

    This is the pre-content-resolver contract used by historical rows, the
    overview, and tests. New wizard/launch resolutions must call
    :class:`~app.service.evolution.target_content.TargetContentResolver` so a
    bare skill/agent tag becomes ``digest:<sha256(body)>``.

    Args:
        value: Trimmed ``targetVersion``, ``defaultRef``, or digest revision.

    Returns:
        The raw version and the normalized revision.
    """
    resolved = resolve_legacy_target_version(value)
    return resolved.target_version, resolved.target_revision


class PotentialPolicy(IdentityModel):
    """Raw policy switches accepted by the preview and launch contracts."""

    preset: Literal["default", "custom"] = "default"
    include_self_report: bool | None = None
    include_after_object: bool | None = None
    same_object_only: bool | None = None


@dataclass(frozen=True, slots=True)
class ResolvedPolicy:
    """Validated policy with explicit switches for every preset."""

    preset: str
    include_self_report: bool
    include_after_object: bool
    same_object_only: bool

    def snapshot(self) -> dict[str, object]:
        """Return the camelCase policy snapshot a run should persist."""
        return {
            "preset": self.preset,
            "includeSelfReport": self.include_self_report,
            "includeAfterObject": self.include_after_object,
            "sameObjectOnly": self.same_object_only,
        }


def _policy_invalid(reason: str) -> AppError:
    """Return the stable 422 for an unusable policy combination."""
    return AppError(
        status_code=422,
        code=ErrorCode.POLICY_INVALID,
        message="potential policy is invalid",
        details={"reason": reason},
    )


def resolve_policy(policy: PotentialPolicy | None) -> ResolvedPolicy:
    """Validate a policy preset and expand it into explicit switches.

    Args:
        policy: Request policy, or ``None`` to select the documented default.

    Returns:
        The validated policy with every switch materialized.

    Raises:
        AppError: With ``POLICY_INVALID`` when default carries switches, custom
            omits a switch, or custom enables neither matching rule.
    """
    if policy is None or policy.preset == "default":
        switches = (
            policy.include_self_report if policy is not None else None,
            policy.include_after_object if policy is not None else None,
            policy.same_object_only if policy is not None else None,
        )
        if any(switch is not None for switch in switches):
            raise _policy_invalid("default_preset_carries_switches")
        return ResolvedPolicy(
            preset="default",
            include_self_report=True,
            include_after_object=True,
            same_object_only=False,
        )
    if (
        policy.include_self_report is None
        or policy.include_after_object is None
        or policy.same_object_only is None
    ):
        raise _policy_invalid("custom_preset_requires_all_switches")
    include_self = bool(policy.include_self_report)
    include_after = bool(policy.include_after_object)
    if not (include_self or include_after):
        raise _policy_invalid("custom_preset_requires_enabled_rule")
    return ResolvedPolicy(
        preset="custom",
        include_self_report=include_self,
        include_after_object=include_after,
        same_object_only=bool(policy.same_object_only),
    )


class PreviewCondition(IdentityModel):
    """Target and window condition shared by the three preview stages."""

    evolution_object_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=36,
        description="Evolution object id; the preferred identity input.",
    )
    target_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=36,
        description="Deprecated alias for evolutionObjectId, kept for one release.",
    )
    target_type: ObjectType | None = None
    target_name: str | None = Field(default=None, min_length=1, max_length=128)
    target_version: str | None = Field(default=None, max_length=MAX_TARGET_VERSION_LENGTH)
    window_from: date | None = Field(default=None, alias="from")
    window_to: date | None = Field(default=None, alias="to")

    @property
    def object_id(self) -> str | None:
        """Return the effective evolution object id from either input name."""
        return self.evolution_object_id or self.target_id

    @model_validator(mode="after")
    def _reject_conflicting_object_ids(self) -> PreviewCondition:
        """Reject two disagreeing non-null ids instead of guessing which wins."""
        if (
            self.evolution_object_id is not None
            and self.target_id is not None
            and self.evolution_object_id != self.target_id
        ):
            raise ValueError("evolutionObjectId and targetId must not disagree")
        return self

    @field_validator("target_name", mode="before")
    @classmethod
    def _strip_name(cls, value: object) -> object:
        """Trim a pasted object name before length validation."""
        return value.strip() if isinstance(value, str) else value

    @field_validator("target_version", mode="before")
    @classmethod
    def _strip_version(cls, value: object) -> object:
        """Treat a blank explicit version as omitted so defaultRef applies."""
        if isinstance(value, str):
            return value.strip() or None
        return value


class SessionsPreviewRequest(PreviewCondition):
    """Session stage condition with 4 rows per page."""

    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=SESSIONS_PAGE_SIZE, ge=1, le=50)


class PotentialPreviewRequest(SessionsPreviewRequest):
    """Potential stage condition: pagination plus the optional policy."""

    page_size: int = Field(default=POTENTIAL_PAGE_SIZE, ge=1, le=50)
    policy: PotentialPolicy | None = None


class AttributionPreviewRequest(PreviewCondition):
    """Attribution stage condition; preview never executes an engine."""

    policy: PotentialPolicy | None = None
    cache_enabled: bool = True


class TargetHintMember(IdentityModel):
    """One member's template diagnostics behind the wizard separator callout."""

    object_type: ObjectType
    object_name: str
    resolved: bool
    has_separator: bool
    edge_separator: bool
    empty_blocks: int = Field(default=0, ge=0)
    match_by_name: bool


class TargetHintResult(IdentityModel):
    """Read-only separator hint for one selected target version."""

    separator: str
    members: list[TargetHintMember]
    suggest_name_match: bool

    @property
    def flagged(self) -> bool:
        """Return whether any member template carries the separator."""
        return any(member.has_separator for member in self.members)


class SessionPreviewItem(IdentityModel):
    """One associated Session row in wizard step 2."""

    session_id: str
    short: str
    title: str
    object_trigger_at: datetime = Field(
        description=(
            "Object entry instant; falls back to the Session startedAt when the "
            "entry event has no triggeredAt. Comparison still uses coordinates "
            "when either side lacks a timestamp."
        ),
    )
    bad_case_count: int = Field(ge=0)


class SessionPreviewSummary(IdentityModel):
    """Non-overlapping Session partition for wizard step 2."""

    reported: int = Field(ge=0)
    associated: int = Field(ge=0)
    skipped: int = Field(ge=0)
    version_unresolved: int = Field(ge=0)
    pending: int = Field(ge=0)


class SessionPreviewResult(IdentityModel):
    """Paged associated Session projection."""

    summary: SessionPreviewSummary
    items: list[SessionPreviewItem]
    total: int = Field(ge=0)
    page: int = Field(ge=1)
    page_size: int = Field(ge=1)
    target_revision: str | None = None


class PotentialPreviewItem(IdentityModel):
    """One included bad case row in wizard step 3."""

    bad_case_id: str
    object_name: str
    bad_case_type: str
    trigger_at: datetime
    session_id: str
    hit_reason: HitReason
    order_state: OrderState
    anchor_source: AnchorSource


class PotentialReasonCounts(IdentityModel):
    """Every closed hit reason, zero-filled for a stable contract."""

    self_report: int = Field(default=0, ge=0)
    custom_source: int = Field(default=0, ge=0)
    after_object: int = Field(default=0, ge=0)
    both: int = Field(default=0, ge=0)
    policy_excluded: int = Field(default=0, ge=0)
    order_unknown: int = Field(default=0, ge=0)


class PotentialPreviewSummary(IdentityModel):
    """Evaluated cases, included potential, and reason distribution."""

    bad_cases: int = Field(ge=0)
    potential: int = Field(ge=0)
    by_reason: PotentialReasonCounts


class PotentialPreviewResult(IdentityModel):
    """Paged potential rows; excluded rows stay in the summary only."""

    summary: PotentialPreviewSummary
    items: list[PotentialPreviewItem]
    total: int = Field(ge=0)
    page: int = Field(ge=1)
    page_size: int = Field(ge=1)
    target_revision: str | None = None


class AttributionPreviewSummary(IdentityModel):
    """Cache reuse preview and the historical non-target reference count."""

    potential: int = Field(ge=0)
    reused: int | None = Field(ge=0)
    fresh: int | None = Field(ge=0)
    by_skill: dict[str, int] = Field(default_factory=dict)
    missing: int = Field(default=0, ge=0)
    non_target_known: int = Field(ge=0)


class AttributionPreviewResult(IdentityModel):
    """Read-only counts and whether this deployment can run workspace Skill packages."""

    can_recompute: bool
    uses_bound_skill: bool

    summary: AttributionPreviewSummary
    target_revision: str | None = None


@dataclass(frozen=True, slots=True)
class MatchTarget:
    """One configured member identity used by the shared matcher."""

    object_type: ObjectType
    object_name: str
    target_version: str
    target_revision: str
    match_by_name: bool = False
    member_id: str | None = None
    blocks: tuple[TemplateBlock, ...] | None = None
    has_separator: bool = False
    sub_dir: str = ""

    @property
    def revision_candidates(self) -> frozenset[str]:
        """Return every persisted identity form accepted for this member."""
        return _revision_candidates(self.target_version, self.target_revision)

    @property
    def key(self) -> tuple[str, str]:
        """Return the object identity key used to select entry points."""
        return (self.object_type, self.object_name)


@dataclass(frozen=True, slots=True)
class MatchCondition:
    """Normalized condition shared by preview and future run prepare."""

    workspace_id: str
    target_type: ObjectType
    target_name: str
    target_version: str
    target_revision: str
    window_start: datetime
    window_end: datetime
    targets: tuple[MatchTarget, ...] = ()
    candidate_policy: CandidatePolicy | None = None
    evolution_object_id: str | None = None

    @property
    def objects(self) -> tuple[MatchTarget, ...]:
        """Return the configured members, or one synthesized legacy member."""
        if self.targets:
            return self.targets
        return (
            MatchTarget(
                object_type=self.target_type,
                object_name=self.target_name,
                target_version=self.target_version,
                target_revision=self.target_revision,
            ),
        )

    @property
    def revision_candidates(self) -> frozenset[str]:
        """Return every persisted identity form accepted for the first target."""
        return _revision_candidates(self.target_version, self.target_revision)


def _revision_candidates(version: str, revision: str) -> frozenset[str]:
    """Return every persisted identity form accepted for one target."""
    candidates = {version, revision}
    for value in (version, revision):
        if value.startswith("tag:"):
            candidates.add(value[4:])
        elif value.startswith("digest:"):
            # Events persist the body hash bare in ``definition_hash`` and
            # with the digest prefix in ``object_revision``/``document_revision``.
            candidates.add(value[7:])
    return frozenset(candidates)


def _event_matches(
    event: ObjectEventRecord,
    target: MatchTarget,
    *,
    observed_revisions: frozenset[str] | None,
) -> bool:
    """Decide whether one trigger event belongs to one configured member.

    A name-matched member accepts every event of its name. A member whose
    template was split into blocks aligns every fingerprinted event by ordered
    block matching (whole-body equality short-circuits it); an event that
    predates the fingerprint backfill cannot be aligned and is excluded unless
    the member opts into name matching, so the upgrade only misses, never
    mismatches. Members without blocks (knowledge, prefixed inputs, legacy
    snapshots) keep the previous candidate-set path unchanged.

    Args:
        event: One trigger event with its persisted identities and fingerprints.
        target: The member identity, template blocks, and name-matching switch.
        observed_revisions: Legacy revision filter; ``None`` accepts by name.

    Returns:
        ``True`` when the event participates in the member's association.
    """
    if target.match_by_name:
        return True
    if target.blocks:
        digest_equal = (
            event.definition_hash is not None
            and f"digest:{event.definition_hash}" == target.target_revision
        )
        if not digest_equal:
            parsed = parse_fingerprints(event.body_fingerprints)
            if parsed is None:
                # No fingerprints: the row predates the backfill and cannot be
                # aligned. Only an explicit name-match member accepts it.
                return False
            if not event_matches_template(
                definition_hash=event.definition_hash,
                body_fingerprints=(0, *parsed),
                blocks=target.blocks,
                target_revision=target.target_revision,
                whole_body=not target.has_separator,
            ):
                return False
        if target.has_separator:
            # A separator-split template is the identity: two refs pointing at
            # the same body are the same version, so do not re-apply the legacy
            # revision scope.
            return True
        # A no-separator whole-body equality proves the content, not the ref;
        # still require the event's version evidence to match this version.
        return _event_in_version_scope(event, observed_revisions)
    return _event_in_revisions(event, observed_revisions)


def _event_in_version_scope(
    event: ObjectEventRecord,
    observed_revisions: frozenset[str] | None,
) -> bool:
    """Return whether a no-separator event belongs to the requested version.

    The content hash proves the body, not the ref: two refs can point at the
    same body. When the event carries version/revision evidence, that evidence
    alone decides the version scope, so the overview cannot count the same
    session under both refs. A hash-only event falls back to the content
    identity.

    Args:
        event: The trigger event with its persisted identities.
        observed_revisions: The version's candidate identities; ``None`` means
            no scope.

    Returns:
        ``True`` when the event is inside the version scope.
    """
    if observed_revisions is None:
        return True
    identities = (event.object_version, event.object_revision, event.document_revision)
    if any(value is not None and value in observed_revisions for value in identities):
        return True
    if any(value is not None for value in identities):
        return False
    return event.definition_hash is not None and event.definition_hash in observed_revisions


def _event_in_revisions(
    event: ObjectEventRecord,
    observed_revisions: frozenset[str] | None,
) -> bool:
    """Return whether one event falls inside the legacy revision scope.

    Args:
        event: The trigger event with its persisted identities.
        observed_revisions: The version's candidate identities; ``None`` means
            no scope (launch/preview paths).

    Returns:
        ``True`` when the scope is absent or one persisted identity matches.
    """
    if observed_revisions is None:
        return True
    return not observed_revisions.isdisjoint(
        (
            event.object_version,
            event.object_revision,
            event.definition_hash,
            event.document_revision,
        )
    )


@dataclass(frozen=True, slots=True)
class TriggerPoint:
    """One comparable trigger instant plus its tree/event coordinates."""

    agent_id: str | None
    event_index: int | None
    triggered_at: datetime | None
    tree_index: int | None


@dataclass(frozen=True, slots=True)
class OrderComparison:
    """Whether a case trigger is strictly after the object entry point."""

    state: OrderState
    after: bool


@dataclass(frozen=True, slots=True)
class CaseVerdict:
    """One case's closed hit reason and whether the policy includes it."""

    hit_reason: HitReason
    included: bool


@dataclass(frozen=True, slots=True)
class SessionObjectEntry:
    """One member's entry point inside an associated Session."""

    object_type: str
    object_name: str
    entry: TriggerPoint


@dataclass(frozen=True, slots=True)
class AssociatedSession:
    """One Session whose trace contains the requested object."""

    session_id: str
    short: str
    title: str
    started_at: datetime
    object_trigger_at: datetime
    object_entry: TriggerPoint
    bad_case_count: int
    object_entries: tuple[SessionObjectEntry, ...] = ()

    def entry_for(self, object_type: str, object_name: str) -> TriggerPoint:
        """Return the member-specific entry, falling back to the earliest entry."""
        for item in self.object_entries:
            if item.object_type == object_type and item.object_name == object_name:
                return item.entry
        return self.object_entry


@dataclass(frozen=True, slots=True)
class SessionAssociation:
    """Complete session-association output plus the window case snapshot."""

    reported: int
    associated: int
    skipped: int
    version_unresolved: int
    pending: int
    sessions: tuple[AssociatedSession, ...]
    cases: tuple[WindowCaseRecord, ...]


@dataclass(frozen=True, slots=True)
class PotentialCase:
    """One evaluated window case with both trigger points and its verdict."""

    bad_case_id: str
    session_id: str
    object_name: str
    bad_case_type: str
    trigger_at: datetime
    hit_reason: HitReason
    order_state: OrderState
    included: bool
    object_trigger: TriggerPoint
    case_trigger: TriggerPoint | None
    anchor_source: AnchorSource = "unknown"
    object_type: str = "skill"
    object_revision: str | None = None
    matched_sources: tuple[dict[str, object], ...] = ()
    source_kind: str | None = None
    source_name: str | None = None
    member_id: str | None = None


@dataclass(frozen=True, slots=True)
class PotentialMatch:
    """All evaluated cases, the included subset, and the reason counts."""

    cases: tuple[PotentialCase, ...]
    included: tuple[PotentialCase, ...]
    by_reason: Mapping[HitReason, int]

    @property
    def potential(self) -> int:
        """Return the number of cases selected by the policy."""
        return len(self.included)


@dataclass(frozen=True, slots=True)
class AttributionPreviewCounts:
    """The four numbers wizard step 4 displays."""

    potential: int
    reused: int
    fresh: int
    non_target_known: int


def compare_triggers(
    case: TriggerPoint | None,
    target: TriggerPoint,
    *,
    post_process: bool = False,
) -> OrderComparison:
    """Compare a case anchor against the object entry point.

    A post-process anchor is defined as "after the object" regardless of its
    audit ``created_at`` (which can precede the entry in imported data). For
    every other anchor, wall-clock timestamps win when both sides carry one;
    otherwise the ``(tree_index, event_index)`` lexicographic order is used. A
    missing anchor or incomplete coordinates stay ``unknown`` and never satisfy
    "after".

    Args:
        case: Resolved bad-case anchor, or ``None`` when it cannot be resolved.
        target: Object entry point from a matching event or node in the Session tree.
        post_process: Whether the case anchor is the explicit post-process kind.

    Returns:
        The comparable/unknown state and the strict ``after`` verdict.
    """
    if case is None:
        return OrderComparison(state="unknown", after=False)
    if post_process:
        return OrderComparison(state="comparable", after=True)
    if case.triggered_at is not None and target.triggered_at is not None:
        return OrderComparison(
            state="comparable",
            after=case.triggered_at > target.triggered_at,
        )
    if (
        case.tree_index is not None
        and case.event_index is not None
        and target.tree_index is not None
        and target.event_index is not None
    ):
        return OrderComparison(
            state="comparable",
            after=(case.tree_index, case.event_index) > (target.tree_index, target.event_index),
        )
    return OrderComparison(state="unknown", after=False)


def evaluate_hit(
    *,
    self_match: bool,
    after_match: bool,
    order_state: OrderState,
    same_object: bool,
    policy: ResolvedPolicy,
) -> CaseVerdict:
    """Apply one resolved policy to one case's raw rule matches.

    Args:
        self_match: The case reports the target name with ``bad_case_type=self``.
        after_match: The case trigger is strictly after the object entry point.
        order_state: Whether the two trigger points were comparable.
        same_object: The case's reported object name equals the target name.
        policy: Validated policy switches.

    Returns:
        The closed reason (``both`` > ``self_report`` > ``after_object`` priority)
        and whether the case belongs to the potential set.
    """
    if policy.same_object_only and not same_object:
        return CaseVerdict(hit_reason="policy_excluded", included=False)
    self_hit = self_match and policy.include_self_report
    after_hit = after_match and order_state == "comparable" and policy.include_after_object
    if self_hit and after_hit:
        return CaseVerdict(hit_reason="both", included=True)
    if self_hit:
        return CaseVerdict(hit_reason="self_report", included=True)
    if after_hit:
        return CaseVerdict(hit_reason="after_object", included=True)
    if policy.include_after_object and order_state == "unknown":
        return CaseVerdict(hit_reason="order_unknown", included=False)
    return CaseVerdict(hit_reason="policy_excluded", included=False)


def resolve_window(
    window_from: date | None,
    window_to: date | None,
    *,
    today: date | None = None,
) -> tuple[date, date]:
    """Resolve the inclusive local-date window used by every preview stage.

    Args:
        window_from: Optional inclusive start date.
        window_to: Optional inclusive end date.
        today: Injectable current local date; defaults to Asia/Shanghai today.

    Returns:
        The inclusive start and end dates (never more than 366 days apart).

    Raises:
        AppError: With ``WINDOW_INVALID`` for an inverted or oversized window.
    """
    anchor = today or now_shanghai().date()
    start = (
        window_from if window_from is not None else anchor - timedelta(days=DEFAULT_WINDOW_DAYS - 1)
    )
    end = window_to if window_to is not None else anchor
    if window_from is None and window_to is not None:
        start = end - timedelta(days=DEFAULT_WINDOW_DAYS - 1)
    if start > end:
        raise _window_invalid("from is after to", start, end)
    if (end - start).days + 1 > MAX_WINDOW_DAYS:
        raise _window_invalid("window is longer than 366 days", start, end)
    if start < MIN_SUPPORTED_DATE or end > MAX_SUPPORTED_DATE:
        raise _window_invalid("window is outside the supported date range", start, end)
    return start, end


def _window_invalid(reason: str, start: date, end: date) -> AppError:
    """Return the stable 422 for an unusable preview window."""
    return AppError(
        status_code=422,
        code=ErrorCode.WINDOW_INVALID,
        message="invalid preview time window",
        details={
            "reason": reason,
            "from": start.isoformat(),
            "to": end.isoformat(),
        },
    )


def object_scope_version(targets: Sequence[MatchTarget]) -> str:
    """Hash the frozen member manifest into the joint report's object version.

    Joint attribution files every case under the evolution-object identity with
    this hash as the report's object version, so cache lookups and completion
    checks must derive the value from the same member manifest.
    """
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


def target_for_case(condition: MatchCondition, item: PotentialCase) -> MatchTarget:
    """Return the member identity that owns one evaluated case."""
    for target in condition.objects:
        if target.object_type == item.object_type and target.object_name == item.object_name:
            return target
    return condition.objects[0]


async def latest_candidate_reports(
    reports: AttributionRepository,
    condition: MatchCondition,
    candidates: Sequence[PotentialCase],
    *,
    generation: str | None = None,
) -> dict[str, tuple[str, str, str]]:
    """Look up each included case's completed report for its attribution identity.

    A multi-member condition attributes every case jointly under the
    evolution-object identity (object name = object id, ``member_id`` null, and
    the member-manifest hash as object version). The object-scoped joint row is
    the case's completion marker because the runner writes it last: a crash
    between writes leaves member rows only, and the case re-runs as a whole with
    the runner's generation-scoped cache-key upserts converging the rows. A
    single-member condition keeps the historical per-member lookup.
    """
    objects = condition.objects
    if len(objects) >= 2:
        return await reports.latest_reports(
            condition.workspace_id,
            condition.target_type,
            condition.evolution_object_id or condition.target_name,
            object_scope_version(objects),
            tuple(candidate.bad_case_id for candidate in candidates),
            generation=generation,
            evolution_object_id=condition.evolution_object_id,
            member_id=None,
        )
    grouped: dict[MatchTarget, list[str]] = {}
    for candidate in candidates:
        grouped.setdefault(target_for_case(condition, candidate), []).append(candidate.bad_case_id)
    found: dict[str, tuple[str, str, str]] = {}
    for owner, ids in grouped.items():
        found.update(
            await reports.latest_reports(
                condition.workspace_id,
                owner.object_type,
                owner.object_name,
                owner.target_revision,
                ids,
                generation=generation,
                evolution_object_id=condition.evolution_object_id,
                member_id=owner.member_id,
            )
        )
    return found


def _preview_cache_key(
    condition: MatchCondition,
    item: PotentialCase,
    legacy_rule: bool,
) -> str:
    """Build the cache identity of one case under its owning member."""
    target = target_for_case(condition, item)
    evolution_object_id = condition.evolution_object_id
    member_id = target.member_id
    if legacy_rule:
        return attribution_cache_key(
            condition.workspace_id,
            item.bad_case_id,
            target.object_type,
            target.object_name,
            target.target_revision,
            policy_version(condition.candidate_policy),
            ATTRIBUTION_ENGINE,
            evolution_object_id,
            member_id,
        )
    return default_execution_manifest(
        workspace_id=condition.workspace_id,
        bad_case_id=item.bad_case_id,
        target_type=target.object_type,
        target_name=target.object_name,
        target_version=target.target_revision,
        policy_version=policy_version(condition.candidate_policy),
        candidate_policy=condition.candidate_policy,
        source_matches=item.matched_sources,
        engine=ATTRIBUTION_ENGINE,
        session_id=item.session_id,
        hit_reason=item.hit_reason,
        order_state=item.order_state,
        object_trigger_at=item.object_trigger.triggered_at,
        case_trigger_at=(item.case_trigger.triggered_at if item.case_trigger is not None else None),
        evolution_object_id=evolution_object_id,
        member_id=member_id,
    ).content_hash


@dataclass(frozen=True, slots=True)
class MatcherSnapshot:
    """Matcher inputs loaded once for one object identity and window.

    The window cases, Session metadata, object events, Agent nodes, and anchor
    events do not depend on the observed revision. Version filtering therefore
    happens in memory against one snapshot instead of reloading these inputs
    once per version row.
    """

    cases: tuple[WindowCaseRecord, ...]
    sessions: Mapping[str, SessionMetaRecord]
    events: tuple[ObjectEventRecord, ...]
    agents: tuple[AgentNodeRecord, ...] = ()
    anchor_events: tuple[AnchorEventRecord, ...] = ()


class PotentialMatcher:
    """Single implementation of session association, potential, and cache preview."""

    def __init__(
        self,
        repository: PotentialRepository,
    ) -> None:
        """Bind the matcher to its read-only repository."""
        self._repository = repository

    async def associated_sessions(
        self, condition: MatchCondition, *, observed_revisions: frozenset[str] | None = None
    ) -> SessionAssociation:
        """Return Sessions whose trace contains the requested object type and name.

        Args:
            condition: Normalized workspace, object, version, revision, and window.
            observed_revisions: Restrict historical overview statistics to one observed version.

        Returns:
            The non-overlapping Session partition plus the window case snapshot.
        """
        snapshot = await self.load_snapshot(condition, include_potential=False)
        return self.associated_sessions_from(
            condition,
            snapshot,
            observed_revisions=observed_revisions,
        )

    def associated_sessions_from(
        self,
        condition: MatchCondition,
        snapshot: MatcherSnapshot,
        *,
        observed_revisions: frozenset[str] | None = None,
    ) -> SessionAssociation:
        """Return the Session partition for one already-loaded snapshot.

        Args:
            condition: Normalized workspace, object, version, revision, and window.
            snapshot: Window cases, Session metadata, and object events loaded once.
            observed_revisions: Restrict historical overview statistics to one observed version.

        Returns:
            The non-overlapping Session partition plus the window case snapshot.
        """
        cases = snapshot.cases
        session_ids = tuple(sorted({case.session_id for case in cases}))
        if not session_ids:
            return SessionAssociation(
                reported=0,
                associated=0,
                skipped=0,
                version_unresolved=0,
                pending=0,
                sessions=(),
                cases=(),
            )
        metas = snapshot.sessions
        traced = tuple(session_id for session_id in session_ids if session_id in metas)
        objects = condition.objects
        targets_by_key = {item.key: item for item in objects}
        events_by_session: dict[str, list[ObjectEventRecord]] = {}
        for event in snapshot.events:
            object_key = (
                event.object_type or condition.target_type,
                event.object_name or condition.target_name,
            )
            target = targets_by_key.get(object_key)
            if target is None:
                continue
            if _event_matches(event, target, observed_revisions=observed_revisions):
                events_by_session.setdefault(event.session_id, []).append(event)
        case_counts = Counter(case.session_id for case in cases)

        associated: list[AssociatedSession] = []
        skipped: list[str] = []
        for session_id in traced:
            session_events = events_by_session.get(session_id, [])
            if session_events:
                ordered = sorted(session_events, key=cmp_to_key(_compare_entry_order))
                entries = tuple(
                    SessionObjectEntry(
                        object_type=e.object_type or condition.target_type,
                        object_name=e.object_name or condition.target_name,
                        entry=TriggerPoint(e.agent_id, e.event_index, e.triggered_at, e.tree_index),
                    )
                    for e in ordered
                )
                entry = ordered[0]
                associated.append(
                    AssociatedSession(
                        session_id=session_id,
                        short=metas[session_id].short_title,
                        title=metas[session_id].title,
                        started_at=metas[session_id].started_at,
                        object_trigger_at=(
                            entry.triggered_at
                            if entry.triggered_at is not None
                            else metas[session_id].started_at
                        ),
                        object_entry=entries[0].entry,
                        bad_case_count=case_counts.get(session_id, 0),
                        object_entries=entries,
                    ),
                )
            else:
                skipped.append(session_id)

        pending = tuple(session_id for session_id in session_ids if session_id not in metas)
        associated.sort(key=_associated_order_key)
        return SessionAssociation(
            reported=len(session_ids),
            associated=len(associated),
            skipped=len(skipped),
            version_unresolved=0,
            pending=len(pending),
            sessions=tuple(associated),
            cases=cases,
        )

    async def load_snapshot(
        self,
        condition: MatchCondition,
        *,
        include_potential: bool = True,
    ) -> MatcherSnapshot:
        """Load the matcher inputs once for every version of one object scope.

        Args:
            condition: Normalized workspace, window, and object identities.
            include_potential: Also load Agent nodes and anchor events used by
                :meth:`potential_cases_from`; association-only callers skip them.

        Returns:
            The immutable input snapshot. Version filtering happens afterwards
            in memory, so one load serves every observed revision of a member.
        """
        cases = await self._repository.list_window_cases(
            workspace_id=condition.workspace_id,
            window_start=condition.window_start,
            window_end=condition.window_end,
        )
        session_ids = tuple(sorted({case.session_id for case in cases}))
        metas = await self._repository.list_sessions(session_ids) if session_ids else {}
        traced = tuple(session_id for session_id in session_ids if session_id in metas)
        objects = condition.objects
        events = (
            await self._repository.list_object_events(
                traced,
                targets=tuple((item.object_type, item.object_name) for item in objects),
            )
            if traced
            else ()
        )
        if not include_potential:
            return MatcherSnapshot(cases=cases, sessions=metas, events=events)
        # Only sessions with an object event can be associated, so their Agent
        # trees are the only ones an evaluation can read.
        agent_sessions = tuple(sorted({event.session_id for event in events}))
        agents = await self._repository.list_agents(agent_sessions) if agent_sessions else ()
        involved, skill_names, lines = _anchor_query_inputs(condition, cases, agents)
        anchors = await self._repository.list_anchor_events(
            tuple(sorted(involved)),
            tuple(sorted(skill_names)),
            **({"trigger_lines": lines} if lines else {}),
        )
        return MatcherSnapshot(
            cases=cases,
            sessions=metas,
            events=events,
            agents=agents,
            anchor_events=anchors,
        )

    async def potential_cases(
        self,
        condition: MatchCondition,
        association: SessionAssociation,
        policy: ResolvedPolicy,
    ) -> PotentialMatch:
        """Evaluate the policy against every window case of associated Sessions.

        Args:
            condition: Normalized workspace, object, version, and window.
            association: Output of :meth:`associated_sessions` for the same input.
            policy: Validated policy switches.

        Returns:
            Every evaluated case, the included subset, and closed reason counts.
        """
        associated_ids = {session.session_id for session in association.sessions}
        cases = tuple(case for case in association.cases if case.session_id in associated_ids)
        session_ids = tuple(sorted(associated_ids))
        agents = await self._repository.list_agents(session_ids) if session_ids else ()
        involved, skill_names, lines = _anchor_query_inputs(condition, cases, agents)
        anchors = await self._repository.list_anchor_events(
            tuple(sorted(involved)),
            tuple(sorted(skill_names)),
            **({"trigger_lines": lines} if lines else {}),
        )
        snapshot = MatcherSnapshot(
            cases=association.cases,
            sessions={},
            events=(),
            agents=agents,
            anchor_events=anchors,
        )
        return self.potential_cases_from(condition, association, policy, snapshot)

    def potential_cases_from(
        self,
        condition: MatchCondition,
        association: SessionAssociation,
        policy: ResolvedPolicy,
        snapshot: MatcherSnapshot,
    ) -> PotentialMatch:
        """Evaluate one association using preloaded Agent and anchor inputs.

        Args:
            condition: Normalized workspace, object, version, and window.
            association: Output of :meth:`associated_sessions_from`.
            policy: Validated policy switches.
            snapshot: Snapshot that supplied the association's Session inputs.

        Returns:
            Every evaluated case, the included subset, and closed reason counts.
        """
        associated_ids = {session.session_id for session in association.sessions}
        cases = tuple(case for case in association.cases if case.session_id in associated_ids)
        if not cases:
            return PotentialMatch(cases=(), included=(), by_reason=_empty_reasons())

        agents_by_id = {agent.id: agent for agent in snapshot.agents}
        mains: dict[str, AgentNodeRecord] = {}
        for agent in snapshot.agents:
            if agent.kind == "main":
                mains.setdefault(agent.root_session_id, agent)

        reporters: dict[str, AgentNodeRecord | None] = {}
        for case in cases:
            reporters[case.bad_case_id] = _reporter_for(case, agents_by_id, mains)

        source_policy = condition.candidate_policy
        if source_policy is not None:
            policy = resolve_policy(None)
        events_by_agent: dict[str, list[AnchorEventRecord]] = {}
        for event in snapshot.anchor_events:
            events_by_agent.setdefault(event.agent_id, []).append(event)
        entries = {session.session_id: session for session in association.sessions}
        objects = condition.objects
        targets_by_key = {target.key: target for target in objects}
        target_names = {item.object_name for item in objects}

        evaluated: list[PotentialCase] = []
        for case in cases:
            session = entries.get(case.session_id)
            if session is None:
                continue
            case_trigger, anchor_source = _resolve_case_trigger(
                case,
                reporters[case.bad_case_id],
                agents_by_id,
                events_by_agent,
                session.started_at,
            )
            object_entry = session.entry_for(case.object_type, case.object_name)
            comparison = compare_triggers(
                case_trigger,
                object_entry,
                post_process=anchor_source == "post_process",
            )
            same_object = case.object_name in target_names
            verdict = evaluate_hit(
                self_match=same_object and case.bad_case_type == "self",
                after_match=comparison.after,
                order_state=comparison.state,
                same_object=same_object,
                policy=policy,
            )
            target = targets_by_key.get((case.object_type, case.object_name))
            witness = object_entry
            evidence: list[dict[str, object]] = []
            if source_policy and source_policy.rules:
                anchor, kind = _source_anchor(
                    case, reporters[case.bad_case_id], events_by_agent, case_trigger, anchor_source
                )
                unknown = False
                keep_default = source_policy.mode == "combined" and verdict.included
                for index, rule in enumerate(source_policy.rules):
                    if (rule.kind, rule.name) != (
                        case.object_type,
                        case.object_name,
                    ) or case.bad_case_type not in rule.types:
                        continue
                    # ``labels=None`` means every label, including unlabelled.
                    if rule.labels is not None and case.label not in rule.labels:
                        continue
                    for occurrence in session.object_entries:
                        entry = occurrence.entry
                        order = _source_order(anchor, entry)
                        if rule.relation != "any" and (anchor is None or order.state == "unknown"):
                            unknown = True
                            continue
                        if rule.relation == "before" and not order.after:
                            continue
                        if rule.relation == "after" and not (
                            anchor and _source_order(entry, anchor).after
                        ):
                            continue
                        if not evidence and not keep_default:
                            target = targets_by_key[
                                (occurrence.object_type, occurrence.object_name)
                            ]
                            witness, case_trigger, anchor_source, comparison = (
                                entry,
                                anchor,
                                kind,
                                order,
                            )
                        evidence.append(
                            {
                                "rule": index + 1,
                                "targetType": occurrence.object_type,
                                "targetName": occurrence.object_name,
                                "relation": rule.relation,
                                "agentId": entry.agent_id,
                                "eventIndex": entry.event_index,
                                "anchorAgentId": anchor.agent_id if anchor else None,
                                "anchorEventIndex": anchor.event_index if anchor else None,
                            }
                        )
                        break
                if evidence and not keep_default:
                    verdict = CaseVerdict("custom_source", True)
                elif not evidence and source_policy.mode == "custom":
                    verdict = CaseVerdict("order_unknown" if unknown else "policy_excluded", False)
            evaluated.append(
                PotentialCase(
                    bad_case_id=case.bad_case_id,
                    session_id=case.session_id,
                    object_name=target.object_name if target else case.object_name,
                    bad_case_type=case.bad_case_type,
                    trigger_at=(
                        case_trigger.triggered_at
                        if case_trigger is not None and case_trigger.triggered_at is not None
                        else case.created_at
                    ),
                    hit_reason=verdict.hit_reason,
                    order_state=comparison.state,
                    included=verdict.included,
                    object_trigger=witness,
                    matched_sources=tuple(evidence),
                    source_kind=case.object_type,
                    source_name=case.object_name,
                    case_trigger=case_trigger,
                    anchor_source=anchor_source,
                    object_type=target.object_type if target else case.object_type,
                    object_revision=(
                        target.target_revision if target is not None else condition.target_revision
                    ),
                    member_id=target.member_id if target is not None else None,
                ),
            )

        by_reason = _empty_reasons()
        for item in evaluated:
            by_reason[item.hit_reason] += 1
        included = tuple(item for item in evaluated if item.included)
        return PotentialMatch(
            cases=tuple(evaluated),
            included=included,
            by_reason=by_reason,
        )

    async def attribution_preview(
        self,
        condition: MatchCondition,
        match: PotentialMatch,
        *,
        cache_enabled: bool,
        legacy_rule: bool = False,
    ) -> AttributionPreviewCounts:
        """Count existing cache keys and the historical non-target reference.

        Args:
            condition: Normalized workspace, object, version, and window.
            match: Potential output whose included subset owns the cache keys.
            cache_enabled: When false the run would ignore cache, so ``reused`` is 0.

        Returns:
            The four numbers wizard step 4 displays; nothing is written.
        """
        reused = 0
        if cache_enabled and match.included:
            keys = tuple(
                _preview_cache_key(condition, item, legacy_rule) for item in match.included
            )
            reused = len(await self._repository.existing_cache_keys(keys))
        non_target_known = 0
        for target in {item.key: item for item in condition.objects}.values():
            non_target_known += await self._repository.count_non_target_cases(
                workspace_id=condition.workspace_id,
                probe_type=target.object_type,
                probe_object=target.object_name,
                object_versions=tuple(sorted(target.revision_candidates)),
            )
        return AttributionPreviewCounts(
            potential=match.potential,
            reused=reused,
            fresh=match.potential - reused,
            non_target_known=non_target_known,
        )


class PotentialPreviewService:
    """Resolve the three preview stages through the shared matcher."""

    def __init__(
        self,
        targets: EvolutionTargetService,
        matcher: PotentialMatcher,
        resolver: TargetVersionResolver,
        *,
        local_agent: bool = False,
        reports: AttributionRepository | None = None,
        rule_skills: AttributionSkillService | None = None,
        separator: str = DEFAULT_TEMPLATE_SEPARATOR,
    ) -> None:
        """Bind target configuration validation, the matcher, and content resolution."""
        self._targets = targets
        self._matcher = matcher
        self._resolver = resolver
        self._reports = reports
        self._rule_skills = rule_skills
        self._local_agent = local_agent
        self._separator = separator

    async def target_hint(self, body: PreviewCondition, *, workspace_id: str) -> TargetHintResult:
        """Return the separator diagnostics of the selected target version.

        Args:
            body: Wizard condition; the version defaults to the configured ref.
            workspace_id: Space the target must be enabled in.

        Returns:
            Per-member template diagnostics; nothing is written and no member
            switch is changed.
        """
        condition, config, resolved_members = await self._resolve_condition(
            body, workspace_id=workspace_id
        )
        return target_hint(condition, config, resolved_members, separator=self._separator)

    async def sessions(
        self,
        body: SessionsPreviewRequest,
        *,
        workspace_id: str,
    ) -> SessionPreviewResult:
        """Return paged associated Sessions plus the non-overlapping partition."""
        condition, _, _ = await self._resolve_condition(body, workspace_id=workspace_id)
        association = await self._matcher.associated_sessions(condition)
        if not association.sessions:
            raise _no_associated_sessions(association)
        items = [
            SessionPreviewItem(
                session_id=session.session_id,
                short=session.short,
                title=session.title,
                object_trigger_at=session.object_trigger_at,
                bad_case_count=session.bad_case_count,
            )
            for session in association.sessions
        ]
        start = (body.page - 1) * body.page_size
        return SessionPreviewResult(
            summary=SessionPreviewSummary(
                reported=association.reported,
                associated=association.associated,
                skipped=association.skipped,
                version_unresolved=association.version_unresolved,
                pending=association.pending,
            ),
            items=items[start : start + body.page_size],
            total=len(items),
            page=body.page,
            page_size=body.page_size,
            target_revision=condition.target_revision,
        )

    async def potential(
        self,
        body: PotentialPreviewRequest,
        *,
        workspace_id: str,
    ) -> PotentialPreviewResult:
        """Return paged included cases plus the closed reason distribution."""
        condition, _, _ = await self._resolve_condition(body, workspace_id=workspace_id)
        policy = resolve_policy(body.policy)
        association = await self._matcher.associated_sessions(condition)
        if not association.sessions:
            raise _no_associated_sessions(association)
        match = await self._matcher.potential_cases(condition, association, policy)
        if not match.included:
            raise _no_potential_matched()
        ordered = sorted(
            match.included,
            key=lambda item: (-item.trigger_at.timestamp(), item.bad_case_id),
        )
        start = (body.page - 1) * body.page_size
        page_items = ordered[start : start + body.page_size]
        return PotentialPreviewResult(
            summary=PotentialPreviewSummary(
                bad_cases=len(match.cases),
                potential=match.potential,
                by_reason=PotentialReasonCounts(
                    self_report=match.by_reason.get("self_report", 0),
                    custom_source=match.by_reason.get("custom_source", 0),
                    after_object=match.by_reason.get("after_object", 0),
                    both=match.by_reason.get("both", 0),
                    policy_excluded=match.by_reason.get("policy_excluded", 0),
                    order_unknown=match.by_reason.get("order_unknown", 0),
                ),
            ),
            items=[_potential_item(item) for item in page_items],
            total=len(ordered),
            page=body.page,
            page_size=body.page_size,
            target_revision=condition.target_revision,
        )

    async def attribution(
        self,
        body: AttributionPreviewRequest,
        *,
        workspace_id: str,
    ) -> AttributionPreviewResult:
        """Return cache reuse counts without executing or writing attribution."""
        condition, config, _ = await self._resolve_condition(body, workspace_id=workspace_id)
        policy = resolve_policy(body.policy)
        association = await self._matcher.associated_sessions(condition)
        if not association.sessions:
            raise _no_associated_sessions(association)
        match = await self._matcher.potential_cases(condition, association, policy)
        if not match.included:
            raise _no_potential_matched()
        if self._reports and config.attribution_package_id:
            rows = await latest_candidate_reports(self._reports, condition, match.included)
            groups: dict[str, int] = {}
            for _, skill, _ in rows.values():
                groups[skill] = groups.get(skill, 0) + 1
            return AttributionPreviewResult(
                can_recompute=self._local_agent,
                uses_bound_skill=True,
                summary=AttributionPreviewSummary(
                    potential=match.potential,
                    reused=len(rows) if body.cache_enabled else 0,
                    fresh=0 if body.cache_enabled else match.potential,
                    missing=match.potential - len(rows),
                    by_skill=groups,
                    non_target_known=sum(row[2] == "non_target" for row in rows.values()),
                ),
                target_revision=condition.target_revision,
            )
        legacy_rule = False
        if not self._local_agent and self._rule_skills is not None:
            resolved_skill = await self._rule_skills.resolve(workspace_id, config.id)
            legacy_rule = is_platform_rule(resolved_skill.skill_key, resolved_skill.executor_type)
        deferred = self._local_agent and body.cache_enabled
        counts = await self._matcher.attribution_preview(
            condition,
            match,
            cache_enabled=body.cache_enabled and not deferred,
            legacy_rule=legacy_rule,
        )
        return AttributionPreviewResult(
            can_recompute=self._local_agent,
            uses_bound_skill=False,
            summary=AttributionPreviewSummary(
                potential=counts.potential,
                reused=None if deferred else counts.reused,
                fresh=None if deferred else counts.fresh,
                non_target_known=counts.non_target_known,
            ),
            target_revision=condition.target_revision,
        )

    async def _condition(
        self,
        body: PreviewCondition,
        *,
        workspace_id: str,
    ) -> tuple[MatchCondition, EvolutionTargetRecord]:
        """Validate the target/window and resolve the version and day bounds."""
        condition, config, _ = await self._resolve_condition(body, workspace_id=workspace_id)
        return condition, config

    async def _resolve_condition(
        self,
        body: PreviewCondition,
        *,
        workspace_id: str,
    ) -> tuple[MatchCondition, EvolutionTargetRecord, tuple[ResolvedTargetVersion, ...]]:
        """Validate the target/window and resolve every member of the version.

        Args:
            body: Wizard condition with the optional version and window.
            workspace_id: Space the target must be enabled in.

        Returns:
            The matcher condition, the enabled configuration, and every
            member's resolved identity (blocks included).
        """
        if body.object_id is not None:
            config = await self._targets.enabled_object_by_id(
                body.object_id,
                workspace_ids=(workspace_id,),
            )
        elif body.target_type is not None and body.target_name is not None:
            config = await self._targets.enabled_object(
                body.target_type,
                body.target_name,
                workspace_ids=(workspace_id,),
            )
        else:
            raise AppError(
                status_code=422,
                code=ErrorCode.VALIDATION_INVALID,
                message="target identity is required",
            )
        version = (body.target_version or config.default_ref or "").strip()
        if not version:
            raise AppError(
                status_code=422,
                code=ErrorCode.VALIDATION_INVALID,
                message="target version is required",
            )
        if len(version) > MAX_TARGET_VERSION_LENGTH:
            raise AppError(
                status_code=422,
                code=ErrorCode.VALIDATION_INVALID,
                message="target version is too long",
                details={
                    "field": "targetVersion",
                    "maxLength": MAX_TARGET_VERSION_LENGTH,
                },
            )
        resolved_members = await resolve_target_members(self._resolver, version, config)
        condition = target_match_condition(
            body.window_from, body.window_to, config, resolved_members
        )
        return condition, config, resolved_members


def target_match_condition(
    window_from: date | None,
    window_to: date | None,
    config: EvolutionTargetRecord,
    resolved_members: Sequence[ResolvedTargetVersion],
) -> MatchCondition:
    """Build the shared matcher condition from the validated launch request."""
    start, end = resolve_window(window_from, window_to)
    window_start, window_end = window_day_boundaries(start, end)
    members = config.member_objects
    first = resolved_members[0]
    return MatchCondition(
        workspace_id=config.workspace_id,
        target_type=members[0].object_type,
        target_name=members[0].object_name,
        target_version=first.target_version,
        target_revision=first.target_revision,
        window_start=window_start,
        window_end=window_end,
        targets=tuple(
            MatchTarget(
                object_type=member.object_type,
                object_name=member.object_name,
                target_version=item.target_version,
                target_revision=item.target_revision,
                match_by_name=member.match_by_name,
                member_id=member.id or None,
                blocks=item.blocks,
                has_separator=item.has_separator,
                sub_dir=member.sub_dir,
            )
            for member, item in zip(members, resolved_members, strict=True)
        ),
        candidate_policy=CandidatePolicy.model_validate(config.candidate_policy)
        if config.candidate_policy
        else None,
        evolution_object_id=config.id,
    )


def target_hint(
    condition: MatchCondition,
    config: EvolutionTargetRecord,
    resolved_members: Sequence[ResolvedTargetVersion],
    *,
    separator: str,
) -> TargetHintResult:
    """Project every member's template diagnostics into the wizard hint.

    Args:
        condition: Matcher condition carrying each member's blocks and switches.
        config: The enabled configuration the members belong to.
        resolved_members: Resolved identity of every member, in member order.
        separator: The configured template separator.

    Returns:
        The hint; ``suggestNameMatch`` is advisory only and never changes a
        member switch.
    """
    targets = {target.key: target for target in condition.targets}
    members = list(config.member_objects)
    rows: list[TargetHintMember] = []
    for index, member in enumerate(members):
        target = targets.get((member.object_type, member.object_name))
        resolved = resolved_members[index] if index < len(resolved_members) else None
        rows.append(
            TargetHintMember(
                object_type=member.object_type,
                object_name=member.object_name,
                resolved=target is not None and target.blocks is not None,
                has_separator=bool(target and target.has_separator),
                edge_separator=bool(resolved and resolved.separator_edge),
                empty_blocks=resolved.empty_blocks if resolved is not None else 0,
                match_by_name=member.match_by_name,
            )
        )
    suggest = any(
        row.has_separator and (row.edge_separator or row.empty_blocks > 0) and not row.match_by_name
        for row in rows
    )
    return TargetHintResult(separator=separator, members=rows, suggest_name_match=suggest)


def _potential_item(item: PotentialCase) -> PotentialPreviewItem:
    """Map one included matcher result to the wizard row DTO."""
    return PotentialPreviewItem(
        bad_case_id=item.bad_case_id,
        object_name=item.source_name or item.object_name,
        bad_case_type=item.bad_case_type,
        trigger_at=item.trigger_at,
        session_id=item.session_id,
        hit_reason=item.hit_reason,
        order_state=item.order_state,
        anchor_source=item.anchor_source,
    )


def _anchor_query_inputs(
    condition: MatchCondition,
    cases: Sequence[WindowCaseRecord],
    agents: Sequence[AgentNodeRecord],
) -> tuple[set[str], set[str], list[int]]:
    """Return the Agent ids, skill names, and trigger lines one anchor query needs."""
    agents_by_id = {agent.id: agent for agent in agents}
    mains: dict[str, AgentNodeRecord] = {}
    for agent in agents:
        if agent.kind == "main":
            mains.setdefault(agent.root_session_id, agent)
    involved: set[str] = set()
    skill_names: set[str] = set()
    for case in cases:
        reporter = _reporter_for(case, agents_by_id, mains)
        if reporter is None:
            continue
        involved.add(reporter.id)
        if case.object_type == "skill":
            skill_names.add(case.object_name)
        if reporter.parent_agent_id is not None:
            involved.add(reporter.parent_agent_id)
    source_policy = condition.candidate_policy
    lines = sorted(
        {
            case.trigger_line
            for case in cases
            if case.trigger_line and source_policy and source_policy.rules
        }
    )
    return involved, skill_names, lines


def _reporter_for(
    case: WindowCaseRecord,
    agents_by_id: Mapping[str, AgentNodeRecord],
    mains: Mapping[str, AgentNodeRecord],
) -> AgentNodeRecord | None:
    """Resolve the reporting Agent, defaulting an absent id to the main Agent.

    A blank id counts as absent. A non-empty id that resolves to another Session
    is invalid evidence, so it stays unresolved instead of being reassigned.
    """
    if case.bad_case_agent_id:
        reporter = agents_by_id.get(case.bad_case_agent_id)
        if reporter is None or reporter.root_session_id != case.session_id:
            return None
        return reporter
    return mains.get(case.session_id)


def _resolve_case_trigger(
    case: WindowCaseRecord,
    reporter: AgentNodeRecord | None,
    agents_by_id: Mapping[str, AgentNodeRecord],
    events_by_agent: Mapping[str, Sequence[AnchorEventRecord]],
    session_started_at: datetime,
) -> tuple[TriggerPoint | None, AnchorSource]:
    """Resolve the 06 §7.4 anchor and its audited ``anchorSource``.

    A resolved reporter with a missing skill/agent trigger becomes an explicit
    post-process anchor instead of silently degrading to the reporter's birth
    point. Only an unresolvable reporter remains ``unknown``/``-1``.
    """
    if reporter is None:
        return None, "unknown"
    if case.object_type == "skill":
        skill_events = [
            event
            for event in events_by_agent.get(reporter.id, ())
            if event.kind == "skill" and event.name == case.object_name
        ]
        if skill_events:
            last = max(skill_events, key=lambda event: event.event_index)
            return (
                TriggerPoint(
                    agent_id=reporter.id,
                    event_index=last.event_index,
                    triggered_at=last.triggered_at,
                    tree_index=reporter.tree_index,
                ),
                "event",
            )
        return _post_process_anchor(case, reporter), "post_process"
    if case.bad_case_type == "discovery" and case.object_type == "agent":
        parent = (
            agents_by_id.get(reporter.parent_agent_id)
            if reporter.parent_agent_id is not None
            else None
        )
        call = _parent_call_event(parent, reporter, events_by_agent)
        if parent is not None and call is not None:
            return (
                TriggerPoint(
                    agent_id=parent.id,
                    event_index=call.event_index,
                    triggered_at=call.triggered_at,
                    tree_index=parent.tree_index,
                ),
                "event",
            )
        return _post_process_anchor(case, reporter), "post_process"
    return (
        _node_anchor(
            reporter,
            agents_by_id,
            events_by_agent,
            session_started_at,
        ),
        "node",
    )


def _source_order(case: TriggerPoint | None, target: TriggerPoint) -> OrderComparison:
    """Within one agent, ordered events disambiguate invocations sharing a timestamp."""
    if (
        case
        and case.agent_id == target.agent_id
        and case.event_index is not None
        and target.event_index is not None
    ):
        return OrderComparison("comparable", case.event_index > target.event_index)
    return compare_triggers(case, target)


def _source_anchor(
    case: WindowCaseRecord,
    reporter: AgentNodeRecord | None,
    events: Mapping[str, Sequence[AnchorEventRecord]],
    fallback: TriggerPoint | None,
    source: AnchorSource,
) -> tuple[TriggerPoint | None, AnchorSource]:
    """Use a real, unambiguous invocation for a directional source rule."""
    if reporter is None:
        return None, "unknown"
    rows = events.get(reporter.id, ())
    if case.trigger_line is not None:
        matches = [e for e in rows if e.line_no == case.trigger_line]
        if len(matches) == 1:
            event = matches[0]
            return TriggerPoint(
                reporter.id, event.event_index, event.triggered_at, reporter.tree_index
            ), "event"
        return None, "unknown"
    if source == "post_process" or (
        case.object_type == "skill"
        and sum(e.kind == "skill" and e.name == case.object_name for e in rows) > 1
    ):
        return None, "unknown"
    return fallback, source


def _post_process_anchor(
    case: WindowCaseRecord,
    reporter: AgentNodeRecord,
) -> TriggerPoint:
    """Build the explicit after-everything anchor for an unmatched report."""
    return TriggerPoint(
        agent_id=reporter.id,
        event_index=POST_PROCESS_EVENT_INDEX,
        triggered_at=case.created_at,
        # The coordinate fallback shares the same INT_MAX sentinel.
        tree_index=POST_PROCESS_EVENT_INDEX,
    )


def _node_anchor(
    reporter: AgentNodeRecord,
    agents_by_id: Mapping[str, AgentNodeRecord],
    events_by_agent: Mapping[str, Sequence[AnchorEventRecord]],
    session_started_at: datetime,
) -> TriggerPoint:
    """Return the reporter node anchor used by ``self + agent`` reports."""
    triggered_at: datetime | None
    if reporter.kind == "main":
        triggered_at = session_started_at
    elif reporter.parent_agent_id is None:
        triggered_at = None
    else:
        parent = agents_by_id.get(reporter.parent_agent_id)
        call = _parent_call_event(parent, reporter, events_by_agent)
        triggered_at = call.triggered_at if call is not None else None
    return TriggerPoint(
        agent_id=reporter.id,
        event_index=-1,
        triggered_at=triggered_at,
        tree_index=reporter.tree_index,
    )


def _parent_call_event(
    parent: AgentNodeRecord | None,
    reporter: AgentNodeRecord,
    events_by_agent: Mapping[str, Sequence[AnchorEventRecord]],
) -> AnchorEventRecord | None:
    """Find the parent's Agent event whose tool_use_id created the reporter."""
    if parent is None or reporter.tool_use_id is None:
        return None
    matches = [
        event
        for event in events_by_agent.get(parent.id, ())
        if event.kind == "agent" and event.tool_use_id == reporter.tool_use_id
    ]
    return min(matches, key=lambda event: event.event_index) if matches else None


def _compare_entry_order(left: ObjectEventRecord, right: ObjectEventRecord) -> int:
    """Order entry events with the same time-vs-coordinate rule as comparisons."""
    if (
        left.triggered_at is not None
        and right.triggered_at is not None
        and left.triggered_at != right.triggered_at
    ):
        return -1 if left.triggered_at < right.triggered_at else 1
    left_key = (left.tree_index, left.event_index)
    right_key = (right.tree_index, right.event_index)
    return (left_key > right_key) - (left_key < right_key)


def _associated_order_key(
    session: AssociatedSession,
) -> tuple[int, float, str]:
    """Sort associated Sessions newest object entry first."""
    return (0, -session.object_trigger_at.timestamp(), session.session_id)


def _empty_reasons() -> dict[HitReason, int]:
    """Return the zero-filled closed reason distribution."""
    return {reason: 0 for reason in REASONS}


def _no_associated_sessions(association: SessionAssociation) -> AppError:
    """Return the stable 409 plus the Session partition that explains the empty page."""
    return AppError(
        status_code=409,
        code=ErrorCode.NO_ASSOCIATED_SESSIONS,
        message="no session is associated with the target in this window",
        details={
            "summary": {
                "reported": association.reported,
                "associated": association.associated,
                "skipped": association.skipped,
                "versionUnresolved": association.version_unresolved,
                "pending": association.pending,
            },
        },
    )


def _no_potential_matched() -> AppError:
    """Return the stable 409 for associated Sessions with no potential case."""
    return AppError(
        status_code=409,
        code=ErrorCode.NO_POTENTIAL_MATCHED,
        message="no bad case matches the potential policy",
    )
