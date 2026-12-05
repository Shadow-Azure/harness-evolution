"""Evolution-target overview aggregation on top of the shared potential matcher.

The matcher owns association, potential policy, and trigger ordering. This
service only discovers which versions each configured target actually appeared
as, calls the matcher once per ``(target, version)`` pair, and projects the
resulting potential rows into the closed three-state vocabulary from 06 §7.5.
No endpoint here writes; every read is pinned to the path workspace.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections import OrderedDict, defaultdict
from collections.abc import Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Literal, cast

from app.db.crud.evolution_targets import (
    EvolutionObjectType,
    EvolutionTargetMemberRecord,
    EvolutionTargetRecord,
    EvolutionTargetRepository,
)
from app.db.crud.overview_targets import (
    AttributionLinkRecord,
    ObjectVersionEventRecord,
    ObjectVersionRecord,
    TargetOverviewRepository,
    TargetRunVersionRecord,
    WindowCaseFact,
)
from app.db.crud.potential import window_day_boundaries
from app.errors import AppError, ErrorCode
from app.service.evolution.attribution_contracts import REPORT_SCHEMA_VERSION
from app.service.evolution.candidate_policy import CandidatePolicy
from app.service.evolution.potential import (
    MatchCondition,
    MatchTarget,
    PotentialMatch,
    PotentialMatcher,
    ResolvedPolicy,
    SessionAssociation,
    resolve_policy,
)
from app.service.evolution.target_content import (
    DEFAULT_TEMPLATE_SEPARATOR,
    ResolvedTargetVersion,
    TargetVersionResolver,
)
from app.service.evolution.template_blocks import event_matches_template
from app.service.overview.invalidation import TargetOverviewInvalidator
from app.service.overview.schemas import OverviewWindow
from app.service.overview.target_schemas import (
    TARGET_STATES,
    TargetCaseItem,
    TargetCaseListResponse,
    TargetDetailResponse,
    TargetDetailSource,
    TargetDetailStats,
    TargetDetailTarget,
    TargetDetailVersion,
    TargetOverviewDisabledItem,
    TargetOverviewItem,
    TargetOverviewListResponse,
    TargetOverviewMember,
    TargetOverviewSummary,
    TargetState,
    TargetTrendBucket,
    TargetTrendByTarget,
    TargetTrendMeta,
    TargetTrendResponse,
    TargetVersionOption,
)
from app.service.overview.window import Window, bucket_label, bucket_start, bucket_starts
from app.utils.definition import TemplateBlock, parse_fingerprints
from app.utils.time import as_shanghai

MAX_TARGETS = 50
"""Largest accepted target selection; a broader filter is a 422."""

MAX_VERSIONS = 50
"""Largest accepted explicit version selection; detail pages use at most 20."""

DEFAULT_TARGET_PAGE_SIZE = 5
"""Target-list page size from design 05 §4.18."""

DEFAULT_CASE_PAGE_SIZE = 8
"""Potential-case page size from design 05 §4.18."""

DEFAULT_VERSION_LIMIT = 5
"""Detail card's default newest-version window."""

ALLOWED_VERSION_LIMITS: frozenset[int] = frozenset({0, 5, 10, 20})
"""Explicit detail version-window choices; ``0`` means every observed version."""

BUCKET_POLICY = (
    "attributed and nonTarget rows bucket by attribution createdAt; "
    "unanalyzed rows bucket by badCase createdAt"
)
"""The exact bucket-time policy exposed through ``meta.bucketPolicy``."""

CATEGORIES: frozenset[str] = frozenset({"model", "prompt", "error", "flow", "context"})
"""The closed attribution category set; anything else is not projected."""

_VERSION_PART = re.compile(r"(\d+)")

OVERVIEW_RESOLVE_TIMEOUT_SECONDS = 2.0
"""One aggregate resolution budget per target, not one timeout per version."""

OVERVIEW_RESOLVE_CONCURRENCY = 4
"""Bound concurrent content reads so a wide target page cannot spawn unbounded git."""

OVERVIEW_FAILURE_TTL_SECONDS = 60.0
"""Cache a failed version for at least one page stay so it is not retried every 30 s."""

OVERVIEW_FAILURE_CACHE_SIZE = 512
"""Bound the negative-resolution cache."""

RUN_VERSION_LOOKBACK = 200
"""Newest runs read per target to recover ref/commit display evidence."""

OVERVIEW_ANALYSES_TTL_SECONDS = 30.0
"""Short result cache matching the web client stale time."""

OVERVIEW_ANALYSES_CACHE_SIZE = 32
"""Bound the process-local aggregation cache."""


@dataclass(frozen=True, slots=True)
class TargetOverviewQuery:
    """Validated shared window plus the target/case filters of one read."""

    window: Window
    targets: tuple[str, ...] = ()
    objects: tuple[str, ...] = ()
    states: frozenset[TargetState] = field(default_factory=lambda: frozenset(TARGET_STATES))
    versions: tuple[str, ...] = ()
    version_limit: int = DEFAULT_VERSION_LIMIT
    page: int = 1
    page_size: int = DEFAULT_TARGET_PAGE_SIZE


@dataclass(frozen=True, slots=True)
class _VersionScope:
    """Narrow a detail aggregation to the versions its card actually renders."""

    target_id: str
    versions: tuple[str, ...]
    version_limit: int


@dataclass(frozen=True, slots=True)
class TargetCaseEntry:
    """One potential ``(badCaseId, targetVersion)`` row with its attribution state."""

    bad_case_id: str
    target: EvolutionTargetRecord
    version: str
    session_id: str
    source: str
    bad_case_type: str
    title: str
    created_at: datetime
    state: TargetState
    attribution_id: str | None
    category: Literal["model", "prompt", "error", "flow", "context"] | None
    attributed_at: datetime | None
    display_version: str = ""
    """The ref shown to readers; falls back to the canonical key when unknown."""
    object_type: EvolutionObjectType = "skill"
    object_name: str = ""


@dataclass(frozen=True, slots=True)
class TargetVersionLabel:
    """One canonical version key plus the evidence used to display it.

    ``version`` is the digest identity that filtering and statistics use;
    ``ref`` and ``commit`` are display-only. ``aliases`` lets one version key
    accept every persisted identity form in filters and attribution links.
    ``occurrences`` counts the trigger events that fell into this version and
    ``template`` marks a version whose body was resolved as a template bucket.
    """

    version: str
    digest: str | None
    ref: str | None
    commit: str | None
    aliases: frozenset[str]
    occurrences: int = 0
    template: bool = False

    @property
    def display(self) -> str:
        """Return the primary text a reader sees for this version."""
        return self.ref or self.version


@dataclass(frozen=True, slots=True)
class _TemplateStructure:
    """The frozen block list of one resolved template version."""

    blocks: tuple[TemplateBlock, ...]
    has_separator: bool


@dataclass(slots=True)
class _VersionAccumulator:
    """Mutable grouping state while observed trigger records are merged."""

    digest: str | None
    aliases: set[str]
    refs: list[str]


@dataclass(frozen=True, slots=True)
class TargetAnalysis:
    """One target's observed versions, associated Sessions, and potential rows."""

    target: EvolutionTargetRecord
    versions: tuple[str, ...]
    session_ids: frozenset[str]
    entries: tuple[TargetCaseEntry, ...]
    version_sessions: Mapping[str, frozenset[str]] = field(default_factory=dict)
    unresolved_versions: frozenset[str] = frozenset()
    version_labels: Mapping[str, TargetVersionLabel] = field(default_factory=dict)
    members: tuple[EvolutionTargetMemberRecord, ...] = ()
    separator: str | None = None
    templates: frozenset[str] = frozenset()

    @property
    def unmatched_versions(self) -> int:
        """Return the instance-digest versions that failed fingerprint alignment."""
        if self.separator is None:
            return 0
        return sum(
            1
            for label in self.version_labels.values()
            if label.digest is not None and not label.template
        )

    @property
    def sessions(self) -> int:
        """Return the distinct associated Session count across every version."""
        return len(self.session_ids)

    @property
    def potential(self) -> int:
        """Return the number of potential case-version rows."""
        return len(self.entries)

    @property
    def attributed(self) -> int:
        """Return potential rows whose newest attribution is ``attributed``."""
        return sum(1 for entry in self.entries if entry.state == "attributed")

    @property
    def non_target(self) -> int:
        """Return potential rows whose newest attribution is ``non_target``."""
        return sum(1 for entry in self.entries if entry.state == "nonTarget")

    @property
    def unanalyzed(self) -> int:
        """Return potential rows without a readable attribution link."""
        return sum(1 for entry in self.entries if entry.state == "unanalyzed")

    @property
    def evolvable(self) -> int:
        """Return attributed plus unanalyzed rows, the documented sort key."""
        return self.attributed + self.unanalyzed


def _split_values(values: Sequence[str] | None) -> tuple[str, ...]:
    """Flatten repeated and comma-separated filters into one ordered set."""
    if not values:
        return ()
    selected: list[str] = []
    seen: set[str] = set()
    for raw in values:
        for part in raw.split(","):
            value = part.strip()
            if not value or value in seen:
                continue
            seen.add(value)
            selected.append(value)
    return tuple(selected)


def _filter_invalid(reason: str, **details: object) -> AppError:
    """Return the stable 422 for an unusable target/state/version filter."""
    return AppError(
        status_code=422,
        code=ErrorCode.VALIDATION_INVALID,
        message=f"invalid target overview filter: {reason}",
        details={"reason": reason, **details},
    )


def parse_target_filter(values: Sequence[str] | None) -> tuple[str, ...]:
    """Parse the ``targets[]`` selection and reject a broad unbounded scope."""
    selected = _split_values(values)
    if len(selected) > MAX_TARGETS:
        raise AppError(
            status_code=422,
            code=ErrorCode.VALIDATION_INVALID,
            message=f"at most {MAX_TARGETS} targets can be selected",
            details={"reason": "target_filter_too_large", "count": len(selected)},
        )
    return selected


def parse_state_filter(values: Sequence[str] | None) -> frozenset[TargetState]:
    """Parse ``states[]`` into the closed three-state set; empty means all."""
    if not values:
        return frozenset(TARGET_STATES)
    parsed = _split_values(values)
    if not parsed:
        return frozenset(TARGET_STATES)
    selected: list[TargetState] = []
    invalid: list[str] = []
    for value in parsed:
        if value not in TARGET_STATES:
            invalid.append(value)
            continue
        selected.append(value)
    if invalid:
        raise _filter_invalid(
            "unknown_state",
            states=invalid,
            allowed=list(TARGET_STATES),
        )
    return frozenset(selected)


def parse_version_limit(value: int) -> int:
    """Accept only the documented detail version-window choices."""
    if value not in ALLOWED_VERSION_LIMITS:
        raise _filter_invalid(
            "unsupported_version_limit",
            value=value,
            allowed=sorted(ALLOWED_VERSION_LIMITS),
        )
    return value


def parse_version_filter(values: Sequence[str] | None) -> tuple[str, ...]:
    """Parse ``versions[]`` for one target's detail card and bound the scope."""
    selected = _split_values(values)
    if len(selected) > MAX_VERSIONS:
        raise AppError(
            status_code=422,
            code=ErrorCode.VALIDATION_INVALID,
            message=f"at most {MAX_VERSIONS} versions can be selected",
            details={"reason": "version_filter_too_large", "count": len(selected)},
        )
    return selected


def _display_version(value: str | None) -> str | None:
    """Normalize one persisted identity to the version a reader configured."""
    if value is None:
        return None
    trimmed = value.strip()
    if not trimmed:
        return None
    display = trimmed[4:] if trimmed.startswith("tag:") else trimmed
    return display or None


def _known_version(value: str | None) -> str | None:
    """Normalize one persisted identity, dropping the documented unknown form."""
    display = _display_version(value)
    if display is None or display.lower() == "unknown":
        return None
    return display


def _record_identity(
    record: ObjectVersionRecord,
) -> tuple[str, frozenset[str], str | None, str | None] | None:
    """Collapse one trigger record's version/revision pair into one identity.

    A record that carries both a git ref and a body digest describes *one*
    version: the digest is the canonical identity and the ref is its display
    label. Treating them as two versions is what split the same production
    row into ``main`` and ``digest:…``.

    Returns:
        ``(canonical_key, aliases, ref, digest)`` or ``None`` when the record
        carries no usable identity.
    """
    version = _known_version(record.object_version)
    revision = _known_version(record.object_revision)
    if version is None and revision is None:
        return None
    aliases: set[str] = {value for value in (version, revision) if value is not None}
    digest: str | None = None
    for value in (version, revision):
        if value is not None and value.startswith("digest:"):
            digest = value
            break
    ref: str | None = None
    if version is not None and not version.startswith(("digest:", "provider:")):
        ref = version
    elif revision is not None and not revision.startswith(("digest:", "provider:")):
        ref = revision
    key = digest or version or revision
    if key is None:
        return None
    if digest is not None:
        # ``definition_hash`` and legacy probe rows persist the bare hash.
        aliases.add(digest[7:])
    return key, frozenset(aliases), ref, digest


def _align_events(
    events: Sequence[ObjectVersionEventRecord],
    templates: Mapping[str, _TemplateStructure],
) -> tuple[ObjectVersionRecord, ...]:
    """Collapse aligned instance digests into their template bucket.

    Args:
        events: Every trigger event of the member, one row per event.
        templates: ``target_revision`` mapped to its frozen blocks.

    Returns:
        One identity record per event: an event whose content aligns with a
        template keeps that template digest; any other event keeps its own
        persisted identities (an unmatched instance fingerprint).
    """
    aligned: list[ObjectVersionRecord] = []
    for event in events:
        matched: str | None = None
        if templates and (event.definition_hash is not None or event.body_fingerprints is not None):
            parsed = parse_fingerprints(event.body_fingerprints)
            prefix = (0, *parsed) if parsed is not None else None
            for digest, template in templates.items():
                if event_matches_template(
                    definition_hash=event.definition_hash,
                    body_fingerprints=prefix,
                    blocks=template.blocks,
                    target_revision=digest,
                    whole_body=not template.has_separator,
                ):
                    matched = digest
                    break
        if matched is not None:
            aligned.append(ObjectVersionRecord(None, matched))
        else:
            aligned.append(ObjectVersionRecord(event.object_version, event.object_revision))
    return tuple(aligned)


def _with_version_stats(
    labels: Mapping[str, TargetVersionLabel],
    versions: Sequence[str],
    aligned: Sequence[ObjectVersionRecord],
    templates: Mapping[str, _TemplateStructure],
) -> dict[str, TargetVersionLabel]:
    """Attach event occurrences and the template flag to every version label.

    Args:
        labels: Canonical version key to its display evidence.
        versions: Canonical version keys in display order.
        aligned: One identity record per aligned event.
        templates: ``target_revision`` mapped to its frozen blocks.

    Returns:
        The same labels with ``occurrences`` counted and ``template`` set.
    """
    occurrences: dict[str, int] = {}
    for record in aligned:
        identity = _record_identity(record)
        if identity is None:
            continue
        key, aliases, _ref, digest = identity
        if digest is not None:
            # A digest is the canonical version key: two instance digests may
            # share the same ref without being the same version, so the ref
            # aliases must not merge them for occurrence counting.
            target = next(
                (
                    version
                    for version in versions
                    if version == key or labels[version].digest == digest
                ),
                None,
            )
        else:
            target = next(
                (
                    version
                    for version in versions
                    if version == key or not labels[version].aliases.isdisjoint(aliases)
                ),
                None,
            )
        if target is not None:
            occurrences[target] = occurrences.get(target, 0) + 1
    return {
        version: replace(
            label,
            occurrences=occurrences.get(version, 0),
            template=(label.digest or version) in templates,
        )
        for version, label in labels.items()
    }


def _version_accumulators(
    default_ref: str,
    observed: Sequence[ObjectVersionRecord],
) -> dict[str, _VersionAccumulator]:
    """Merge observed trigger records into canonical versions, newest-first later."""
    groups: dict[str, _VersionAccumulator] = {}
    for record in observed:
        identity = _record_identity(record)
        if identity is None:
            continue
        key, aliases, ref, digest = identity
        group = groups.get(key)
        if group is None:
            group = _VersionAccumulator(
                digest=digest,
                aliases=set(),
                refs=[],
            )
            groups[key] = group
        group.aliases.update(aliases)
        if digest is not None and group.digest is None:
            group.digest = digest
        if ref is not None and ref not in group.refs:
            group.refs.append(ref)
    default = _known_version(default_ref)
    if default is not None and not any(default in group.aliases for group in groups.values()):
        digest = default if default.startswith("digest:") else None
        group = _VersionAccumulator(
            digest=digest,
            aliases={default},
            refs=[],
        )
        if digest is not None:
            group.aliases.add(digest[7:])
        elif not default.startswith("provider:"):
            group.refs.append(default)
        groups[default] = group
    return groups


def _merge_version_groups(
    groups: dict[str, _VersionAccumulator],
    ref_revisions: Sequence[tuple[str | None, str | None]],
) -> dict[str, _VersionAccumulator]:
    """Merge a ref-only group using its binding snapshot or newest run evidence.

    A run stores both the selected ref and the revision it resolved to. When the
    trigger events only carry the digest, that run is the evidence that the
    configured ref and the digest are one version; without it the card would
    keep a separate ``main`` row at zero next to ``main`` from the digest.
    """
    latest_by_ref: dict[str, str] = {}
    for version, revision in ref_revisions:
        ref = _known_version(version)
        digest = _known_version(revision)
        if (
            ref is None
            or ref.startswith(("digest:", "provider:"))
            or digest is None
            or not digest.startswith("digest:")
        ):
            continue
        latest_by_ref.setdefault(ref, digest)
    if not latest_by_ref:
        return groups

    merged = True
    while merged:
        merged = False
        for ref, digest in latest_by_ref.items():
            digest_key = next(
                (key for key, group in groups.items() if group.digest == digest),
                None,
            )
            if digest_key is None:
                continue
            ref_keys = [
                key
                for key, group in groups.items()
                if key != digest_key
                and (key == ref or ref in group.refs)
                and (group.digest is None or group.digest == digest)
            ]
            if not ref_keys:
                continue
            base = groups[digest_key]
            for key in ref_keys:
                other = groups.pop(key)
                base.aliases.update(other.aliases)
                base.aliases.add(key)
                for other_ref in other.refs:
                    if other_ref not in base.refs:
                        base.refs.append(other_ref)
                if base.digest is None:
                    base.digest = other.digest
            merged = True

    result: dict[str, _VersionAccumulator] = {}
    for key, group in groups.items():
        final_key = group.digest or key
        existing = result.get(final_key)
        if existing is None:
            result[final_key] = group
            continue
        existing.aliases.update(group.aliases)
        existing.aliases.add(key)
        for ref in group.refs:
            if ref not in existing.refs:
                existing.refs.append(ref)
    return result


def _short_commit(value: str | None) -> str | None:
    """Return the seven-character commit prefix the prototype renders."""
    if value is None:
        return None
    trimmed = value.strip()
    return trimmed[:7] if len(trimmed) >= 7 else None


def _version_sort_key(value: str) -> tuple[tuple[int, int, str], ...]:
    """Return a natural, case-insensitive descending-order key for a version."""
    return tuple(
        (0, int(part), "") if part.isdigit() else (1, 0, part.lower())
        for part in _VERSION_PART.split(value)
        if part
    )


def _preferred_ref(
    refs: Sequence[str],
    run_ref: str | None,
    default_ref: str | None,
) -> str | None:
    """Pick one display ref for a digest that observations tie to several refs."""
    unique = list(dict.fromkeys(refs))
    if run_ref is not None:
        return run_ref
    if default_ref is not None and default_ref in unique:
        return default_ref
    if not unique:
        return None
    return max(unique, key=_version_sort_key)


def _build_version_labels(
    default_ref: str,
    observed: Sequence[ObjectVersionRecord],
    runs: Sequence[TargetRunVersionRecord],
    *,
    bound_revision: str | None = None,
) -> tuple[tuple[str, ...], dict[str, TargetVersionLabel]]:
    """Build canonical versions and their ref/commit display evidence.

    Runs are newest-first. A run is evidence for a digest when its
    ``target_revision`` matches; ref-only versions fall back to
    ``target_version``. No git lookup happens for digest-only history: it keeps
    the digest instead of guessing a moving ref.
    """
    ref_revisions = [(run.target_version, run.target_revision) for run in runs]
    if bound_revision:
        observed = (*observed, ObjectVersionRecord(default_ref, bound_revision))
        ref_revisions.insert(0, (default_ref, bound_revision))
    groups = _merge_version_groups(_version_accumulators(default_ref, observed), ref_revisions)
    by_revision: dict[str, TargetRunVersionRecord] = {}
    by_ref: dict[str, TargetRunVersionRecord] = {}
    for run in runs:
        revision = _known_version(run.target_revision)
        if revision is not None:
            by_revision.setdefault(revision, run)
        ref = _known_version(run.target_version)
        if ref is not None:
            by_ref.setdefault(ref, run)
    default = _known_version(default_ref)
    labels: dict[str, TargetVersionLabel] = {}
    for key, group in groups.items():
        latest_run = by_revision.get(key) if group.digest is not None else by_ref.get(key)
        run_ref = _known_version(latest_run.target_version) if latest_run is not None else None
        if run_ref is not None and run_ref.startswith(("digest:", "provider:")):
            run_ref = None
        ref = _preferred_ref(group.refs, run_ref, default)
        if ref is None and group.digest is None:
            candidate = _known_version(key)
            ref = (
                candidate
                if candidate is not None and not candidate.startswith(("digest:", "provider:"))
                else None
            )
        labels[key] = TargetVersionLabel(
            version=key,
            digest=group.digest,
            ref=ref,
            commit=_short_commit(latest_run.base_commit) if latest_run is not None else None,
            aliases=frozenset(group.aliases),
        )
    ordered = tuple(
        sorted(
            labels,
            key=lambda key: (_version_sort_key(labels[key].display), key),
            reverse=True,
        ),
    )
    return ordered, labels


def _name_match_aliases(
    default_ref: str,
    resolved: ResolvedTargetVersion | None,
    links: Sequence[AttributionLinkRecord],
) -> frozenset[str]:
    """Accept every persisted identity that belongs to one member's name row.

    Name mode folds a member's digests into a single configured-ref row. The
    aliases keep historical report versions readable under that row so folding
    never zeroes the attributed/nonTarget counts.
    """
    aliases: set[str] = set()

    def add(value: str | None) -> None:
        display = _display_version(value)
        if display is None or display.lower() == "unknown":
            return
        aliases.add(display)
        if value is not None and value.strip():
            aliases.add(value.strip())
        if display.startswith("digest:"):
            aliases.add(display[7:])

    add(default_ref)
    if resolved is not None:
        add(resolved.target_version)
        add(resolved.target_revision)
    for link in links:
        add(link.object_version)
    return frozenset(aliases)


def _name_match_commit(
    runs: Sequence[TargetRunVersionRecord],
    default_ref: str,
    revision: str | None,
) -> str | None:
    """Return the newest run commit tied to the configured ref or resolved revision."""
    ref = _known_version(default_ref)
    for run in runs:
        if _known_version(run.target_version) == ref or (
            revision is not None and _known_version(run.target_revision) == revision
        ):
            commit = _short_commit(run.base_commit)
            if commit is not None:
                return commit
    return None


def _newest_link_by_case(
    links: Sequence[AttributionLinkRecord],
    aliases: frozenset[str],
) -> dict[str, AttributionLinkRecord]:
    """Keep the newest readable link per case for one version's every alias."""
    found: dict[str, AttributionLinkRecord] = {}
    for link in links:
        version = _display_version(link.object_version)
        if version is None or version not in aliases:
            continue
        found.setdefault(link.bad_case_id, link)
    return found


def _category(
    link: AttributionLinkRecord | None,
) -> Literal["model", "prompt", "error", "flow", "context"] | None:
    """Project only the closed attribution category set."""
    if link is None or link.category not in CATEGORIES:
        return None
    return cast(Literal["model", "prompt", "error", "flow", "context"], link.category)


def _state(link: AttributionLinkRecord | None) -> TargetState:
    """Map one newest link to the three-state vocabulary."""
    if link is None:
        return "unanalyzed"
    if link.conclusion == "attributed":
        return "attributed"
    return "nonTarget"


class TargetOverviewService:
    """Aggregate enabled targets through the matcher into the overview contracts."""

    def __init__(
        self,
        targets: EvolutionTargetRepository,
        repository: TargetOverviewRepository,
        matcher: PotentialMatcher,
        resolver: TargetVersionResolver,
        *,
        resolve_timeout_seconds: float = OVERVIEW_RESOLVE_TIMEOUT_SECONDS,
        failure_ttl_seconds: float = OVERVIEW_FAILURE_TTL_SECONDS,
        invalidator: TargetOverviewInvalidator | None = None,
        analyses_ttl_seconds: float = OVERVIEW_ANALYSES_TTL_SECONDS,
        separator: str = DEFAULT_TEMPLATE_SEPARATOR,
    ) -> None:
        """Bind target configuration, read facts, the matcher, and content resolution."""
        self._targets = targets
        self._repository = repository
        self._matcher = matcher
        self._resolver = resolver
        self._policy: ResolvedPolicy = resolve_policy(None)
        self._separator = separator
        self._resolve_timeout = resolve_timeout_seconds
        self._failure_ttl = failure_ttl_seconds
        self._resolve_slots = asyncio.Semaphore(OVERVIEW_RESOLVE_CONCURRENCY)
        self._failed_versions: OrderedDict[tuple[str, str, str, str], float] = OrderedDict()
        self._invalidator = invalidator or TargetOverviewInvalidator()
        self._cache_generation = self._invalidator.generation
        self._analyses_ttl = analyses_ttl_seconds
        self._analyses_cache: OrderedDict[
            tuple[object, ...], tuple[float, tuple[TargetAnalysis, ...]]
        ] = OrderedDict()
        self._inflight: dict[tuple[object, ...], asyncio.Task[tuple[TargetAnalysis, ...]]] = {}
        self._pending_full: set[tuple[str, date, date]] = set()
        self._inflight_resolutions: dict[
            tuple[str, str, str, str],
            asyncio.Task[ResolvedTargetVersion | None],
        ] = {}

    async def list_targets(
        self,
        workspace_id: str,
        query: TargetOverviewQuery,
    ) -> TargetOverviewListResponse:
        """Return summary totals, one evolvable-sorted page, and disabled identities."""
        analyses = await self._analyses(workspace_id, query.window, ())
        disabled = await self._disabled_targets(workspace_id)
        ordered = sorted(
            analyses,
            key=lambda analysis: (
                -analysis.evolvable,
                -analysis.potential,
                analysis.target.object_name.casefold(),
                analysis.target.object_type,
                analysis.target.id,
            ),
        )
        page_start = (query.page - 1) * query.page_size
        page = ordered[page_start : page_start + query.page_size]
        return TargetOverviewListResponse(
            summary=TargetOverviewSummary(
                targets=len(analyses),
                sessions=sum(analysis.sessions for analysis in analyses),
                potential=sum(analysis.potential for analysis in analyses),
                attributed=sum(analysis.attributed for analysis in analyses),
                non_target=sum(analysis.non_target for analysis in analyses),
                unanalyzed=sum(analysis.unanalyzed for analysis in analyses),
            ),
            items=[_overview_item(analysis) for analysis in page],
            disabled=[
                TargetOverviewDisabledItem(
                    target_id=target.id,
                    object_type=target.object_type,
                    object_name=target.object_name,
                    attribution_skill_name=target.attribution_skill_name,
                    default_ref=target.default_ref,
                )
                for target in disabled
            ],
            total=len(ordered),
            page=query.page,
            page_size=query.page_size,
        )

    async def _cached_analyses(
        self,
        key: tuple[object, ...],
        compute: Callable[[], Coroutine[object, object, tuple[TargetAnalysis, ...]]],
    ) -> tuple[TargetAnalysis, ...]:
        """Return one cached aggregation or single-flight a new computation."""
        self._expire_cache()
        entry = self._analyses_cache.get(key)
        if entry is not None and entry[0] > time.monotonic():
            self._analyses_cache.move_to_end(key)
            return entry[1]
        task = self._inflight.get(key)
        if task is None:
            generation = self._cache_generation

            def finish(completed: asyncio.Task[tuple[TargetAnalysis, ...]]) -> None:
                if self._inflight.get(key) is completed:
                    self._inflight.pop(key, None)
                if completed.cancelled():
                    return
                error = completed.exception()
                if error is not None:
                    return
                if (
                    generation == self._cache_generation
                    and self._invalidator.generation == generation
                ):
                    self._analyses_cache[key] = (
                        time.monotonic() + self._analyses_ttl,
                        completed.result(),
                    )
                    while len(self._analyses_cache) > OVERVIEW_ANALYSES_CACHE_SIZE:
                        self._analyses_cache.popitem(last=False)

            task = asyncio.create_task(compute())
            self._inflight[key] = task
            task.add_done_callback(finish)
        return await asyncio.shield(task)

    def _expire_cache(self) -> None:
        """Drop entries after a writer bump or once their short TTL elapsed."""
        if self._invalidator.generation != self._cache_generation:
            self._analyses_cache.clear()
            self._cache_generation = self._invalidator.generation
        now = time.monotonic()
        for key in tuple(self._analyses_cache):
            if self._analyses_cache[key][0] <= now:
                del self._analyses_cache[key]

    def _cache_valid(self, key: tuple[object, ...]) -> bool:
        """Return whether one full-aggregation key is currently reusable."""
        self._expire_cache()
        entry = self._analyses_cache.get(key)
        return entry is not None and entry[0] > time.monotonic()

    def invalidate(self) -> None:
        """Drop cached aggregations after a writer changed an input."""
        self._invalidator.bump()
        self._analyses_cache.clear()
        self._cache_generation = self._invalidator.generation

    async def _disabled_targets(
        self,
        workspace_id: str,
    ) -> tuple[EvolutionTargetRecord, ...]:
        """Return this workspace's disabled targets ordered by object name."""
        targets = await self._targets.list(workspace_ids=(workspace_id,))
        return tuple(
            sorted(
                (target for target in targets if not target.enabled),
                key=lambda target: (
                    target.object_name.casefold(),
                    target.object_type,
                    target.id,
                ),
            ),
        )

    async def trend(
        self,
        workspace_id: str,
        query: TargetOverviewQuery,
    ) -> TargetTrendResponse:
        """Return a zero-filled target trend using the documented per-state times."""
        analyses = await self._analyses(workspace_id, query.window, query.targets)
        starts = bucket_starts(query.window)
        totals: dict[date, dict[TargetState, int]] = {
            start: {state: 0 for state in TARGET_STATES} for start in starts
        }
        by_target: dict[date, dict[str, dict[TargetState, int]]] = {
            start: {
                analysis.target.id: {state: 0 for state in TARGET_STATES} for analysis in analyses
            }
            for start in starts
        }
        for analysis in analyses:
            for entry in analysis.entries:
                if entry.state not in query.states:
                    continue
                moment = entry.attributed_at if entry.state != "unanalyzed" else entry.created_at
                if moment is None:
                    continue
                local_day = as_shanghai(moment).date()
                if not query.window.start <= local_day <= query.window.end:
                    continue
                start = bucket_start(local_day, query.window.grain)
                if start not in totals:
                    continue
                totals[start][entry.state] += 1
                by_target[start][analysis.target.id][entry.state] += 1
        return TargetTrendResponse(
            window=_window_dto(query.window),
            grain=query.window.grain,
            buckets=[
                TargetTrendBucket(
                    bucket=start,
                    label=bucket_label(start, query.window.grain),
                    attributed=totals[start]["attributed"],
                    non_target=totals[start]["nonTarget"],
                    unanalyzed=totals[start]["unanalyzed"],
                    by_target=[
                        TargetTrendByTarget(
                            target_id=analysis.target.id,
                            object_type=analysis.target.object_type,
                            object_name=analysis.target.object_name,
                            attributed=by_target[start][analysis.target.id]["attributed"],
                            non_target=by_target[start][analysis.target.id]["nonTarget"],
                            unanalyzed=by_target[start][analysis.target.id]["unanalyzed"],
                        )
                        for analysis in analyses
                    ],
                )
                for start in starts
            ],
            meta=TargetTrendMeta(bucket_policy=BUCKET_POLICY),
        )

    async def cases(
        self,
        workspace_id: str,
        query: TargetOverviewQuery,
    ) -> TargetCaseListResponse:
        """Return one filtered, newest-first page of potential case rows."""
        analyses = await self._analyses(workspace_id, query.window, query.targets)
        object_filter = frozenset(query.objects)
        rows = [
            entry
            for analysis in analyses
            for entry in analysis.entries
            if entry.state in query.states and (not object_filter or entry.source in object_filter)
        ]
        rows.sort(
            key=lambda entry: (
                -entry.created_at.timestamp(),
                entry.bad_case_id,
                entry.target.object_name.casefold(),
                entry.version,
                entry.target.id,
            ),
        )
        page_start = (query.page - 1) * query.page_size
        page = rows[page_start : page_start + query.page_size]
        return TargetCaseListResponse(
            items=[_case_item(entry) for entry in page],
            total=len(rows),
            page=query.page,
            page_size=query.page_size,
        )

    async def detail(
        self,
        workspace_id: str,
        target_id: str,
        query: TargetOverviewQuery,
    ) -> TargetDetailResponse:
        """Return one target's selected-version analysis; unknown targets are 404."""
        scope = _VersionScope(
            target_id=target_id,
            versions=query.versions,
            version_limit=query.version_limit,
        )
        analyses = await self._detail_analyses(workspace_id, query.window, target_id, scope)
        analysis = next(
            (item for item in analyses if item.target.id == target_id),
            None,
        )
        if analysis is None:
            raise AppError(
                status_code=404,
                code=ErrorCode.TARGET_NOT_FOUND,
                message="evolution target does not exist",
            )
        selected = _selected_versions(analysis, query.versions, query.version_limit)
        selected_set = frozenset(selected)
        entries = [entry for entry in analysis.entries if entry.version in selected_set]
        by_version = [
            _version_row(
                version,
                [entry for entry in entries if entry.version == version],
                analysis.version_labels.get(version),
            )
            for version in selected
        ]
        sources: dict[str, list[TargetCaseEntry]] = defaultdict(list)
        for entry in entries:
            sources[entry.source].append(entry)
        by_source = sorted(
            (
                TargetDetailSource(
                    source=source,
                    total=len(source_entries),
                    distinct_cases=len({entry.bad_case_id for entry in source_entries}),
                )
                for source, source_entries in sources.items()
            ),
            key=lambda row: (-row.total, row.source.casefold(), row.source),
        )
        return TargetDetailResponse(
            target=TargetDetailTarget(
                target_id=analysis.target.id,
                object_type=analysis.target.object_type,
                object_name=analysis.target.object_name,
                default_ref=analysis.target.default_ref,
                versions=list(analysis.versions),
                version_options=_version_options(analysis),
                members=_overview_members(analysis),
                separator=analysis.separator,
            ),
            stats=TargetDetailStats(
                sessions=len(
                    {
                        session_id
                        for version in selected
                        for session_id in analysis.version_sessions.get(version, frozenset())
                    },
                ),
                potential=len(entries),
                distinct_cases=len({entry.bad_case_id for entry in entries}),
                versions=len(selected),
                unmatched_versions=analysis.unmatched_versions,
            ),
            by_version=by_version,
            by_source=by_source,
        )

    async def _detail_analyses(
        self,
        workspace_id: str,
        window: Window,
        target_id: str,
        scope: _VersionScope,
    ) -> tuple[TargetAnalysis, ...]:
        """Share the list aggregation when present, otherwise evaluate only selected versions."""
        pending_key = (workspace_id, window.start, window.end)
        if pending_key in self._pending_full:
            return await self._analyses(workspace_id, window, (target_id,))
        targets = tuple(await self._targets.list(enabled_only=True, workspace_ids=(workspace_id,)))
        narrow = tuple(target for target in targets if target.id == target_id)
        if not narrow:
            return ()
        if pending_key in self._pending_full:
            return await self._analyses(workspace_id, window, (target_id,))
        full_key = _analyses_key(workspace_id, window, targets)
        if self._cache_valid(full_key) or full_key in self._inflight:
            return await self._analyses(workspace_id, window, (target_id,))
        key = _analyses_key(workspace_id, window, narrow, scope)
        return await self._cached_analyses(
            key,
            lambda: self._compute_analyses(workspace_id, window, narrow, version_scope=scope),
        )

    async def _analyses(
        self,
        workspace_id: str,
        window: Window,
        target_ids: tuple[str, ...],
    ) -> tuple[TargetAnalysis, ...]:
        """Evaluate every enabled in-scope target against the shared matcher."""
        pending_key = (workspace_id, window.start, window.end)
        self._pending_full.add(pending_key)
        try:
            targets = tuple(
                await self._targets.list(enabled_only=True, workspace_ids=(workspace_id,))
            )
            if not targets:
                return ()
            key = _analyses_key(workspace_id, window, targets)
            analyses = await self._cached_analyses(
                key,
                lambda: self._compute_analyses(workspace_id, window, targets),
            )
        finally:
            self._pending_full.discard(pending_key)
        if not target_ids:
            return analyses
        wanted = frozenset(target_ids)
        return tuple(analysis for analysis in analyses if analysis.target.id in wanted)

    async def _compute_analyses(
        self,
        workspace_id: str,
        window: Window,
        targets: tuple[EvolutionTargetRecord, ...],
        *,
        version_scope: _VersionScope | None = None,
    ) -> tuple[TargetAnalysis, ...]:
        """Load the window facts once and fold every member into one analysis."""
        window_start, window_end = window_day_boundaries(window.start, window.end)
        facts = await self._repository.list_window_cases(
            workspace_id=workspace_id,
            window_start=window_start,
            window_end=window_end,
        )
        default_labels = {
            target.id: _build_version_labels(target.default_ref, (), ()) for target in targets
        }
        if not facts:
            return tuple(
                TargetAnalysis(
                    target=target,
                    versions=default_labels[target.id][0],
                    session_ids=frozenset(),
                    entries=(),
                    version_sessions={
                        version: frozenset() for version in default_labels[target.id][0]
                    },
                    version_labels=default_labels[target.id][1],
                    members=target.member_objects,
                )
                for target in targets
            )
        facts_by_id = {fact.bad_case_id: fact for fact in facts}
        session_ids = tuple(sorted({fact.session_id for fact in facts}))
        analyses = await asyncio.gather(
            *(
                self._analyse_config(
                    target,
                    workspace_id=workspace_id,
                    session_ids=session_ids,
                    facts_by_id=facts_by_id,
                    window_start=window_start,
                    window_end=window_end,
                    version_scope=version_scope,
                )
                for target in targets
            ),
        )
        return tuple(analyses)

    async def _analyse_config(
        self,
        target: EvolutionTargetRecord,
        *,
        workspace_id: str,
        session_ids: tuple[str, ...],
        facts_by_id: dict[str, WindowCaseFact],
        window_start: datetime,
        window_end: datetime,
        version_scope: _VersionScope | None = None,
    ) -> TargetAnalysis:
        """Evaluate every member of one configuration and merge their rows.

        A configuration is one overview row: sessions, versions, and potential
        case-version pairs are the union across members. A case that belongs to
        two members is counted once per version.
        """
        members = target.member_objects
        analyses = await asyncio.gather(
            *(
                self._analyse_target(
                    _member_target(target, member),
                    workspace_id=workspace_id,
                    session_ids=session_ids,
                    facts_by_id=facts_by_id,
                    window_start=window_start,
                    window_end=window_end,
                    version_scope=version_scope,
                )
                for member in members
            ),
        )
        return _merge_analyses(target, members, analyses)

    async def _analyse_target(
        self,
        target: EvolutionTargetRecord,
        *,
        workspace_id: str,
        session_ids: tuple[str, ...],
        facts_by_id: dict[str, WindowCaseFact],
        window_start: datetime,
        window_end: datetime,
        version_scope: _VersionScope | None = None,
    ) -> TargetAnalysis:
        """Load one member's matcher inputs once, then evaluate its selected versions."""
        observed = await self._repository.list_object_versions(
            session_ids,
            object_type=target.object_type,
            object_name=target.object_name,
        )
        events = await self._repository.list_object_version_events(
            session_ids,
            object_type=target.object_type,
            object_name=target.object_name,
        )
        runs = await self._repository.list_target_runs(
            workspace_id=workspace_id,
            object_type=target.object_type,
            object_name=target.object_name,
            evolution_object_id=target.id,
            limit=RUN_VERSION_LOOKBACK,
        )
        links = await self._repository.list_attributions(
            workspace_id=workspace_id,
            object_type=target.object_type,
            object_name=target.object_name,
            case_ids=tuple(facts_by_id),
            evolution_object_id=target.id,
        )
        # A V2 report records the source that was actually analyzed, even when
        # the trace has no version or the selected Git ref has since moved.
        analyzed_versions = {
            link.object_version
            for link in links
            if link.report_schema_version == REPORT_SCHEMA_VERSION and link.object_version
        }
        name_matched = target.match_by_name
        deadline = asyncio.get_running_loop().time() + self._resolve_timeout
        templates: dict[str, _TemplateStructure] = {}
        separator: str | None = None
        if name_matched:
            versions, labels, name_resolved = await self._name_matched_version(
                target,
                runs=runs,
                links=links,
                deadline=deadline,
            )
            selected = _select_versions(versions, labels, version_scope)
            resolved: list[ResolvedTargetVersion | None] = [name_resolved[0]] if selected else []
        else:
            analyzed = tuple(ObjectVersionRecord(None, v) for v in sorted(analyzed_versions))
            # Discover versions first, resolve every ref-bearing one into its
            # block structure, then re-discover with the aligned identities so
            # an instance digest that matches a template collapses into it.
            baseline_versions, baseline_labels = _build_version_labels(
                target.default_ref,
                (*observed, *analyzed),
                runs,
                bound_revision=target.definition["revision"] if target.definition else None,
            )
            templates = await self._template_blocks(
                target,
                baseline_versions,
                baseline_labels,
                deadline=deadline,
            )
            flagged = any(template.has_separator for template in templates.values())
            if flagged:
                # Only a separator-split template needs the aligned digest
                # bucket; a no-separator member keeps its pre-#820 version
                # discovery, where the whole-body sha256 match is one version.
                aligned = _align_events(events, templates) if events else tuple(observed)
                versions, labels = _build_version_labels(
                    target.default_ref,
                    (*aligned, *analyzed),
                    runs,
                    bound_revision=target.definition["revision"] if target.definition else None,
                )
                labels = _with_version_stats(labels, versions, aligned, templates)
                separator = self._separator
            else:
                versions, labels = _build_version_labels(
                    target.default_ref,
                    (*observed, *analyzed),
                    runs,
                    bound_revision=target.definition["revision"] if target.definition else None,
                )
                # Count occurrences per event for every version row; without a
                # separator there is no template bucket, so leave ``template``
                # false and keep each event's own identity.
                per_event = _align_events(events, {}) if events else tuple(observed)
                labels = _with_version_stats(labels, versions, per_event, {})
            selected = _select_versions(versions, labels, version_scope)
            resolved = list(
                await asyncio.gather(
                    *(
                        self._resolve_label(
                            target,
                            labels[version],
                            deadline=deadline,
                            templates=templates,
                        )
                        for version in selected
                    ),
                ),
            )
        if not selected:
            return TargetAnalysis(
                target=target,
                versions=versions,
                session_ids=frozenset(),
                entries=(),
                version_sessions={},
                unresolved_versions=frozenset(),
                version_labels=labels,
                separator=separator,
                templates=frozenset(templates),
            )
        basis = next((item for item in resolved if item is not None), None)
        snapshot = await self._matcher.load_snapshot(
            _match_condition(
                target,
                basis or ResolvedTargetVersion(target.default_ref, target.default_ref),
                workspace_id=workspace_id,
                window_start=window_start,
                window_end=window_end,
            ),
        )
        associated_sessions: set[str] = set()
        version_sessions: dict[str, frozenset[str]] = {}
        entries: list[TargetCaseEntry] = []
        unresolved_versions: set[str] = set()
        for version, resolution in zip(selected, resolved, strict=True):
            label = labels[version]
            newest = _newest_link_by_case(links, label.aliases)
            case_ids = {
                case_id
                for case_id, link in newest.items()
                if link.report_schema_version == REPORT_SCHEMA_VERSION
            }
            sessions = {facts_by_id[case_id].session_id for case_id in case_ids}
            if resolution is None and not name_matched:
                unresolved_versions.add(version)
            else:
                effective = resolution
                if effective is None:
                    # Name mode still associates by name when the content file
                    # cannot be resolved; launch keeps its own explicit error.
                    effective = ResolvedTargetVersion(
                        target_version=target.default_ref,
                        target_revision=target.default_ref,
                    )
                condition = _match_condition(
                    target,
                    effective,
                    workspace_id=workspace_id,
                    window_start=window_start,
                    window_end=window_end,
                )
                association = self._matcher.associated_sessions_from(
                    condition,
                    snapshot,
                    observed_revisions=condition.revision_candidates,
                )
                match = self._matcher.potential_cases_from(
                    condition,
                    association,
                    self._policy,
                    snapshot,
                )
                sessions.update(item.session_id for item in association.sessions)
                case_ids.update(item.bad_case_id for item in match.included)
            associated_sessions.update(sessions)
            version_sessions[version] = frozenset(sessions)
            for case_id in sorted(case_ids):
                entries.append(
                    _entry(
                        target=target,
                        version=version,
                        display_version=label.display,
                        fact=facts_by_id[case_id],
                        link=newest.get(case_id),
                    )
                )
        return TargetAnalysis(
            target=target,
            versions=versions,
            session_ids=frozenset(associated_sessions),
            entries=tuple(entries),
            version_sessions=version_sessions,
            unresolved_versions=frozenset(unresolved_versions),
            version_labels=labels,
            separator=separator,
            templates=frozenset(templates),
        )

    async def _template_blocks(
        self,
        target: EvolutionTargetRecord,
        versions: Sequence[str],
        labels: Mapping[str, TargetVersionLabel],
        *,
        deadline: float | None,
    ) -> dict[str, _TemplateStructure]:
        """Resolve every ref-bearing version into its frozen block structure.

        Args:
            target: The member configuration.
            versions: Canonical version keys discovered from the events.
            labels: Their display evidence (a ``ref`` is the content source).
            deadline: Shared monotonic deadline for the bounded content reads.

        Returns:
            ``target_revision`` mapped to its blocks; digest-only versions and
            unreadable refs are skipped (their events stay unaligned).
        """
        templates: dict[str, _TemplateStructure] = {}
        for version in versions:
            label = labels.get(version)
            if label is None or label.ref is None:
                continue
            resolved = await self._resolve_version(target, label.ref, deadline=deadline)
            if resolved is None or resolved.blocks is None:
                continue
            key = label.digest or resolved.target_revision
            if label.digest is not None and resolved.target_revision != label.digest:
                continue
            templates[key] = _TemplateStructure(
                blocks=resolved.blocks,
                has_separator=resolved.has_separator,
            )
        return templates

    async def _resolve_label(
        self,
        target: EvolutionTargetRecord,
        label: TargetVersionLabel,
        *,
        deadline: float | None = None,
        templates: Mapping[str, _TemplateStructure] | None = None,
    ) -> ResolvedTargetVersion | None:
        """Resolve one label, trusting a merged run's ref/revision pair.

        A merged group already has the exact ref and digest the run recorded;
        re-reading the ref would let a moved branch relabel a historical digest.
        The frozen template structure of that digest is attached when known so
        the matcher can align instance events instead of guessing digests.
        """
        known = templates or {}
        if label.digest is not None and label.ref is not None:
            template = known.get(label.digest)
            if template is not None:
                return ResolvedTargetVersion(
                    target_version=label.ref,
                    target_revision=label.digest,
                    blocks=template.blocks,
                    has_separator=template.has_separator,
                )
            # An unmatched instance digest has to stay pinned to that digest:
            # passing the shared ref would let the legacy revision filter accept
            # every event recorded on the ref instead of this one instance.
            return ResolvedTargetVersion(
                target_version=label.version,
                target_revision=label.digest,
            )
        resolved = await self._resolve_version(target, label.version, deadline=deadline)
        template = known.get(resolved.target_revision) if resolved is not None else None
        if resolved is not None and template is not None:
            resolved = replace(
                resolved,
                blocks=template.blocks,
                has_separator=template.has_separator,
            )
        return resolved

    async def _name_matched_version(
        self,
        target: EvolutionTargetRecord,
        *,
        runs: Sequence[TargetRunVersionRecord],
        links: Sequence[AttributionLinkRecord],
        deadline: float | None = None,
    ) -> tuple[tuple[str, ...], dict[str, TargetVersionLabel], list[ResolvedTargetVersion | None]]:
        """Build the single configured-ref row used for a name-matched member."""
        version = _known_version(target.default_ref) or target.default_ref
        resolved = await self._resolve_version(target, version, deadline=deadline)
        revision = resolved.target_revision if resolved is not None else None
        digest = revision if revision is not None and revision.startswith("digest:") else None
        label = TargetVersionLabel(
            version=version,
            digest=digest,
            ref=version,
            commit=_name_match_commit(runs, target.default_ref, revision),
            aliases=_name_match_aliases(target.default_ref, resolved, links),
        )
        return (version,), {version: label}, [resolved]

    async def _resolve_version(
        self,
        target: EvolutionTargetRecord,
        version: str,
        *,
        deadline: float | None = None,
    ) -> ResolvedTargetVersion | None:
        """Resolve one version once per key under an optional shared object deadline."""
        if version.startswith(("digest:", "tag:", "provider:")):
            # The content resolver returns a prefixed identity unchanged; skip
            # the git seam entirely so hash identity costs no network read.
            return ResolvedTargetVersion(version, version)
        key = (target.object_type, target.repo_url, target.sub_dir, version)
        now = time.monotonic()
        failed_at = self._failed_versions.get(key)
        if failed_at is not None:
            if now - failed_at < self._failure_ttl:
                return None
            self._failed_versions.pop(key, None)
        task = self._inflight_resolutions.get(key)
        if task is None:
            task = asyncio.create_task(self._read_version(target, version))
            self._inflight_resolutions[key] = task

            def finish(completed: asyncio.Task[ResolvedTargetVersion | None]) -> None:
                if self._inflight_resolutions.get(key) is completed:
                    self._inflight_resolutions.pop(key, None)
                if not completed.cancelled() and completed.exception() is None:
                    # A slow read that succeeds after the page budget expired
                    # must clear the negative entry it could not prevent.
                    self._failed_versions.pop(key, None)

            task.add_done_callback(finish)
        try:
            if deadline is None:
                return await asyncio.shield(task)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            return await asyncio.wait_for(asyncio.shield(task), timeout=remaining)
        except TimeoutError:
            self._remember_failure(key, now)
            return None
        except AppError as error:
            if error.code is not ErrorCode.TARGET_CONTENT_UNRESOLVED:
                raise
            self._remember_failure(key, now)
            return None

    async def _read_version(
        self,
        target: EvolutionTargetRecord,
        version: str,
    ) -> ResolvedTargetVersion:
        """Read one version through the bounded resolver seam."""
        async with self._resolve_slots:
            return await self._resolver.resolve(
                object_type=target.object_type,
                repo_url=target.repo_url,
                sub_dir=target.sub_dir,
                version=version,
            )

    def _remember_failure(self, key: tuple[str, str, str, str], now: float) -> None:
        """Keep one failed resolution for a bounded TTL so retries fail fast."""
        self._failed_versions[key] = now
        self._failed_versions.move_to_end(key)
        while len(self._failed_versions) > OVERVIEW_FAILURE_CACHE_SIZE:
            self._failed_versions.popitem(last=False)

    async def _evaluate(
        self,
        target: EvolutionTargetRecord,
        version: str,
        *,
        workspace_id: str,
        window_start: datetime,
        window_end: datetime,
    ) -> tuple[SessionAssociation, PotentialMatch] | None:
        """Resolve one version then run the shared matcher, or skip it."""
        deadline = asyncio.get_running_loop().time() + self._resolve_timeout
        resolved = await self._resolve_version(target, version, deadline=deadline)
        if resolved is None:
            return None
        return await self._evaluate_resolved(
            target,
            version,
            resolved,
            workspace_id=workspace_id,
            window_start=window_start,
            window_end=window_end,
        )

    async def _evaluate_resolved(
        self,
        target: EvolutionTargetRecord,
        version: str,
        resolved: ResolvedTargetVersion,
        *,
        workspace_id: str,
        window_start: datetime,
        window_end: datetime,
    ) -> tuple[SessionAssociation, PotentialMatch]:
        """Run the shared matcher for one already-resolved target version.

        The condition carries the member's own name-matching switch so the
        shared matcher, not this call site, owns the revision-filter decision.
        """
        condition = MatchCondition(
            workspace_id=workspace_id,
            candidate_policy=CandidatePolicy.model_validate(target.candidate_policy or {}),
            target_type=target.object_type,
            target_name=target.object_name,
            target_version=resolved.target_version,
            target_revision=resolved.target_revision,
            window_start=window_start,
            window_end=window_end,
            targets=(
                MatchTarget(
                    object_type=target.object_type,
                    object_name=target.object_name,
                    target_version=resolved.target_version,
                    target_revision=resolved.target_revision,
                    match_by_name=target.match_by_name,
                    blocks=resolved.blocks,
                    has_separator=resolved.has_separator,
                ),
            ),
        )
        association = await self._matcher.associated_sessions(
            condition,
            observed_revisions=condition.revision_candidates,
        )
        match = await self._matcher.potential_cases(condition, association, self._policy)
        return association, match


def _selected_versions(
    analysis: TargetAnalysis,
    requested: tuple[str, ...],
    version_limit: int,
) -> tuple[str, ...]:
    """Resolve the detail card's explicit or newest-N version scope.

    A requested value matches the canonical key or any persisted alias, so old
    URLs that still carry a ref (``main``) keep filtering after the display
    identity moves to the digest.
    """
    if requested:
        matches: list[str] = []
        for value in requested:
            for version in analysis.versions:
                if version in matches:
                    continue
                label = analysis.version_labels.get(version)
                aliases = label.aliases if label is not None else frozenset()
                if value == version or value in aliases:
                    matches.append(version)
        return tuple(matches)
    if version_limit == 0:
        return analysis.versions
    return analysis.versions[:version_limit]


def _match_condition(
    target: EvolutionTargetRecord,
    resolved: ResolvedTargetVersion,
    *,
    workspace_id: str,
    window_start: datetime,
    window_end: datetime,
) -> MatchCondition:
    """Return the shared matcher condition for one already-resolved member version."""
    return MatchCondition(
        workspace_id=workspace_id,
        candidate_policy=CandidatePolicy.model_validate(target.candidate_policy or {}),
        target_type=target.object_type,
        target_name=target.object_name,
        target_version=resolved.target_version,
        target_revision=resolved.target_revision,
        window_start=window_start,
        window_end=window_end,
        targets=(
            MatchTarget(
                object_type=target.object_type,
                object_name=target.object_name,
                target_version=resolved.target_version,
                target_revision=resolved.target_revision,
                match_by_name=target.match_by_name,
                member_id=(target.members[0].id or None) if target.members else None,
                blocks=resolved.blocks,
                has_separator=resolved.has_separator,
            ),
        ),
        evolution_object_id=target.id,
    )


def _target_fingerprint(target: EvolutionTargetRecord) -> tuple[object, ...]:
    """Return the analysis-relevant identity of one target configuration."""
    return (
        target.id,
        target.object_type,
        target.object_name,
        target.repo_url,
        target.sub_dir,
        target.default_ref,
        target.enabled,
        target.match_by_name,
        json.dumps(target.candidate_policy or {}, sort_keys=True, default=str),
        json.dumps(target.attribution_snapshot or {}, sort_keys=True, default=str),
        tuple(
            (
                member.object_type,
                member.object_name,
                member.sub_dir,
                member.match_by_name,
                json.dumps(member.definition or {}, sort_keys=True, default=str),
            )
            for member in target.members
        ),
    )


def _analyses_key(
    workspace_id: str,
    window: Window,
    targets: Sequence[EvolutionTargetRecord],
    scope: _VersionScope | None = None,
) -> tuple[object, ...]:
    """Return the cache key of one aggregation input set."""
    return (
        workspace_id,
        window.start,
        window.end,
        tuple(sorted(_target_fingerprint(target) for target in targets)),
        None if scope is None else (scope.target_id, scope.versions, scope.version_limit),
    )


def _select_versions(
    versions: tuple[str, ...],
    labels: Mapping[str, TargetVersionLabel],
    scope: _VersionScope | None,
) -> tuple[str, ...]:
    """Resolve a detail scope against canonical versions and their aliases."""
    if scope is None:
        return versions
    if scope.versions:
        matches: list[str] = []
        for value in scope.versions:
            for version in versions:
                if version in matches:
                    continue
                label = labels.get(version)
                aliases = label.aliases if label is not None else frozenset()
                if value == version or value in aliases:
                    matches.append(version)
        return tuple(matches)
    if scope.version_limit == 0:
        return versions
    return versions[: scope.version_limit]


def _member_target(
    target: EvolutionTargetRecord,
    member: EvolutionTargetMemberRecord,
) -> EvolutionTargetRecord:
    """Return the configuration record narrowed to one member identity."""
    snapshot = dict(target.attribution_snapshot or {})
    if member.definition is not None:
        snapshot["definition"] = member.definition
    else:
        snapshot.pop("definition", None)
    return replace(
        target,
        object_type=member.object_type,
        object_name=member.object_name,
        sub_dir=member.sub_dir,
        attribution_snapshot=snapshot or None,
        members=(member,),
        match_by_name=member.match_by_name,
    )


def _merge_analyses(
    target: EvolutionTargetRecord,
    members: tuple[EvolutionTargetMemberRecord, ...],
    analyses: Sequence[TargetAnalysis],
) -> TargetAnalysis:
    """Merge member analyses into one configuration-level overview row."""
    versions: list[str] = []
    labels: dict[str, TargetVersionLabel] = {}
    entries: dict[tuple[str, str], TargetCaseEntry] = {}
    sessions: set[str] = set()
    unresolved: set[str] = set()
    templates: set[str] = set()
    version_sessions: dict[str, set[str]] = {}
    separator: str | None = None
    for analysis in analyses:
        for version in analysis.versions:
            if version not in labels:
                versions.append(version)
            label = analysis.version_labels.get(version)
            if label is not None:
                labels[version] = label
        sessions.update(analysis.session_ids)
        unresolved.update(analysis.unresolved_versions)
        templates.update(analysis.templates)
        if separator is None and analysis.separator is not None:
            separator = analysis.separator
        for version, ids in analysis.version_sessions.items():
            version_sessions.setdefault(version, set()).update(ids)
        for entry in analysis.entries:
            entries.setdefault((entry.bad_case_id, entry.version), entry)
    return TargetAnalysis(
        target=target,
        versions=tuple(versions),
        session_ids=frozenset(sessions),
        entries=tuple(entries.values()),
        version_sessions={key: frozenset(value) for key, value in version_sessions.items()},
        unresolved_versions=frozenset(unresolved),
        version_labels=labels,
        members=members,
        separator=separator,
        templates=frozenset(templates),
    )


def _entry(
    *,
    target: EvolutionTargetRecord,
    version: str,
    display_version: str,
    fact: WindowCaseFact,
    link: AttributionLinkRecord | None,
) -> TargetCaseEntry:
    """Combine one matcher row with the case facts and its newest attribution."""
    state = _state(link)
    return TargetCaseEntry(
        bad_case_id=fact.bad_case_id,
        target=target,
        version=version,
        object_type=target.object_type,
        object_name=target.object_name,
        session_id=fact.session_id,
        source=fact.source,
        bad_case_type=fact.bad_case_type,
        title=fact.title,
        created_at=fact.created_at,
        state=state,
        attribution_id=link.attribution_id if link is not None else None,
        category=_category(link) if state == "attributed" else None,
        attributed_at=link.created_at if link is not None else None,
        display_version=display_version,
    )


def _version_options(analysis: TargetAnalysis) -> list[TargetVersionOption]:
    """Project one analysis's version labels into the wire contract."""
    options: list[TargetVersionOption] = []
    for version in analysis.versions:
        label = analysis.version_labels.get(version)
        options.append(
            TargetVersionOption(
                version=version,
                ref=label.ref if label is not None else None,
                commit=label.commit if label is not None else None,
                occurrences=label.occurrences if label is not None else 0,
                template=label.template if label is not None else False,
            ),
        )
    return options


def _overview_item(analysis: TargetAnalysis) -> TargetOverviewItem:
    """Map one target analysis to its list contract."""
    return TargetOverviewItem(
        attribution_skill_name=analysis.target.attribution_skill_name,
        target_id=analysis.target.id,
        object_type=analysis.target.object_type,
        object_name=analysis.target.object_name,
        versions=list(analysis.versions),
        version_options=_version_options(analysis),
        sessions=analysis.sessions,
        potential=analysis.potential,
        attributed=analysis.attributed,
        non_target=analysis.non_target,
        unanalyzed=analysis.unanalyzed,
        members=_overview_members(analysis),
        evolvable=analysis.evolvable,
    )


def _overview_members(analysis: TargetAnalysis) -> list[TargetOverviewMember]:
    """Project every member of one configuration into chip data."""
    return [
        TargetOverviewMember(
            object_type=member.object_type,
            object_name=member.object_name,
            sub_dir=member.sub_dir,
        )
        for member in analysis.members
    ]


def _case_item(entry: TargetCaseEntry) -> TargetCaseItem:
    """Map one projected potential row to the case-list contract."""
    return TargetCaseItem(
        bad_case_id=entry.bad_case_id,
        object_type=entry.object_type,
        object_name=entry.object_name,
        object_version=entry.display_version or entry.version,
        source=entry.source,
        state=entry.state,
        bad_case_type=cast(Literal["self", "discovery"], entry.bad_case_type),
        title=entry.title,
        created_at=entry.created_at,
        session_id=entry.session_id,
        attribution_id=entry.attribution_id,
        category=entry.category,
        target_id=entry.target.id,
        member_id=((entry.target.members[0].id or None) if entry.target.members else None),
    )


def _version_row(
    version: str,
    entries: Sequence[TargetCaseEntry],
    label: TargetVersionLabel | None = None,
) -> TargetDetailVersion:
    """Aggregate one selected version's potential rows into three counts."""
    return TargetDetailVersion(
        version=version,
        ref=label.ref if label is not None else None,
        commit=label.commit if label is not None else None,
        potential=len(entries),
        attributed=sum(1 for entry in entries if entry.state == "attributed"),
        non_target=sum(1 for entry in entries if entry.state == "nonTarget"),
        unanalyzed=sum(1 for entry in entries if entry.state == "unanalyzed"),
        occurrences=label.occurrences if label is not None else 1,
        template=label.template if label is not None else False,
    )


def _window_dto(window: Window) -> OverviewWindow:
    """Map the resolved inclusive window into its wire contract."""
    return OverviewWindow(date_from=window.start, date_to=window.end)
