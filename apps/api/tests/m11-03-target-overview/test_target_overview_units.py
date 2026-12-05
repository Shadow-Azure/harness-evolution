"""Unit coverage for target-overview parsing, version, and state helpers."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import date, datetime
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.db.crud.evolution_targets import (
    EvolutionTargetMemberRecord,
    EvolutionTargetRecord,
)
from app.db.crud.overview_targets import (
    AttributionLinkRecord,
    ObjectVersionEventRecord,
    ObjectVersionRecord,
    WindowCaseFact,
)
from app.errors import AppError
from app.service.evolution.target_content import (
    ResolvedTargetVersion,
    target_content_unresolved,
)
from app.service.overview.invalidation import TargetOverviewInvalidator
from app.service.overview.target_schemas import TARGET_STATES, TargetState
from app.service.overview.targets import (
    TargetAnalysis,
    TargetCaseEntry,
    TargetOverviewQuery,
    TargetOverviewService,
    _build_version_labels,
    _category,
    _display_version,
    _member_target,
    _newest_link_by_case,
    _record_identity,
    _state,
    parse_state_filter,
    parse_target_filter,
    parse_version_filter,
    parse_version_limit,
)
from app.service.overview.window import Window
from app.utils.time import SHANGHAI

TARGET = EvolutionTargetRecord(
    id="target-unit",
    object_type="skill",
    object_name="deep-research",
    repo_url="https://example.invalid/deep-research.git",
    sub_dir="skills/deep-research",
    default_ref="v2.0.0",
    validation_project_id="validation",
    test_project_id="test",
    enabled=True,
    workspace_id="ws-unit",
)
NOW = datetime(2026, 11, 17, 12, 0, tzinfo=SHANGHAI)


def _link(
    case_id: str,
    *,
    version: str,
    conclusion: str,
    category: str | None,
    minute: int,
) -> AttributionLinkRecord:
    """Build one attribution link with a deterministic time."""
    return AttributionLinkRecord(
        bad_case_id=case_id,
        attribution_id=f"probe-{case_id}-{conclusion}",
        object_version=version,
        conclusion=conclusion,
        category=category,
        created_at=NOW.replace(minute=minute),
        updated_at=NOW.replace(minute=minute),
    )


def _entry(case_id: str, state: TargetState) -> TargetCaseEntry:
    """Build the minimal projected entry the property assertions need."""
    return TargetCaseEntry(
        bad_case_id=case_id,
        target=TARGET,
        version="v2.0.0",
        session_id=f"session-{case_id}",
        source="workflow",
        bad_case_type="discovery",
        title=case_id,
        created_at=NOW,
        state=state,
        attribution_id=None,
        category=None,
        attributed_at=None,
    )


def test_parse_target_state_and_version_filters() -> None:
    """Repeated and comma-separated filters dedupe; empty states mean all."""
    assert parse_target_filter(None) == ()
    assert parse_target_filter([" a ", "b,a", ""]) == ("a", "b")
    assert parse_state_filter(None) == frozenset(TARGET_STATES)
    assert parse_state_filter([""]) == frozenset(TARGET_STATES)
    assert parse_state_filter(["attributed,unanalyzed"]) == frozenset(
        {"attributed", "unanalyzed"},
    )
    assert parse_version_filter(["v2.0.0,v1.0.0"]) == ("v2.0.0", "v1.0.0")
    assert parse_version_limit(0) == 0
    assert parse_version_limit(20) == 20

    with pytest.raises(AppError) as invalid_state:
        parse_state_filter(["bogus"])
    assert invalid_state.value.code == "VALIDATION_INVALID"

    with pytest.raises(AppError) as invalid_limit:
        parse_version_limit(7)
    assert invalid_limit.value.code == "VALIDATION_INVALID"

    with pytest.raises(AppError) as too_many_targets:
        parse_target_filter([",".join(f"t{index}" for index in range(51))])
    assert too_many_targets.value.code == "VALIDATION_INVALID"

    with pytest.raises(AppError) as too_many_versions:
        parse_version_filter([",".join(f"v{index}" for index in range(51))])
    assert too_many_versions.value.code == "VALIDATION_INVALID"


def test_version_normalization_groups_one_record_into_one_version() -> None:
    """A ref and a digest from one trigger record are one display version."""
    assert _display_version(None) is None
    assert _display_version("") is None
    assert _display_version("tag:") is None
    assert _display_version("tag:v2.0.0") == "v2.0.0"
    assert _display_version("digest:abc") == "digest:abc"
    assert _record_identity(
        ObjectVersionRecord(object_version="v2.0.0", object_revision="tag:v2.0.0"),
    ) == ("v2.0.0", frozenset({"v2.0.0"}), "v2.0.0", None)
    assert _record_identity(
        ObjectVersionRecord(object_version=None, object_revision="tag:v1.9.0"),
    ) == ("v1.9.0", frozenset({"v1.9.0"}), "v1.9.0", None)
    assert _record_identity(
        ObjectVersionRecord(object_version="unknown", object_revision="digest:abc"),
    ) == ("digest:abc", frozenset({"digest:abc", "abc"}), None, "digest:abc")
    assert (
        _record_identity(
            ObjectVersionRecord(object_version="unknown", object_revision=None),
        )
        is None
    )
    assert _record_identity(
        ObjectVersionRecord(object_version="provider:alpha", object_revision=None),
    ) == ("provider:alpha", frozenset({"provider:alpha"}), None, None)
    versions, labels = _build_version_labels(
        "v2.0.0",
        (
            ObjectVersionRecord(object_version="tag:v2.0.0", object_revision=None),
            ObjectVersionRecord(object_version=None, object_revision="tag:v1.9.0"),
            ObjectVersionRecord(object_version="v2.10.0", object_revision=None),
            ObjectVersionRecord(object_version="unknown", object_revision=None),
        ),
        (),
    )
    assert versions == ("v2.10.0", "v2.0.0", "v1.9.0")
    assert labels["v2.0.0"].ref == "v2.0.0"
    assert labels["v2.0.0"].commit is None


def test_ref_and_digest_merge_into_one_version_with_run_commit() -> None:
    """Same-record ref+digest is one canonical version labelled by its ref."""
    from app.db.crud.overview_targets import TargetRunVersionRecord

    digest = "digest:" + "8e54" * 16
    versions, labels = _build_version_labels(
        "main",
        (
            ObjectVersionRecord(object_version="main", object_revision=digest),
            ObjectVersionRecord(object_version=None, object_revision="digest:" + "ab" * 32),
        ),
        (
            TargetRunVersionRecord(
                target_version="main",
                target_revision=digest,
                base_commit="580c97cf8ca7901d4dc2f8d0ff8a8f7e0f0f0f0f",
                created_at=NOW,
            ),
        ),
    )
    assert versions == (digest, "digest:" + "ab" * 32)
    assert labels[digest].ref == "main"
    assert labels[digest].display == "main"
    assert labels[digest].commit == "580c97c"
    assert labels[digest].aliases == frozenset({"main", digest, digest[7:]})
    assert labels["digest:" + "ab" * 32].ref is None


def test_digest_only_default_ref_merges_through_run_evidence() -> None:
    """A digest-only event joins the default ref when a run maps the two."""
    from app.db.crud.overview_targets import TargetRunVersionRecord

    main_digest = "digest:" + "8e54" * 16
    old_digest = "digest:" + "580c" * 16
    versions, labels = _build_version_labels(
        "main",
        (
            ObjectVersionRecord(object_version=None, object_revision=main_digest),
            ObjectVersionRecord(object_version=None, object_revision=old_digest),
        ),
        (
            TargetRunVersionRecord(
                target_version="main",
                target_revision=main_digest,
                base_commit="10e97a33f68559e7f6b5d612e8b6a03b15e83465",
                created_at=NOW,
            ),
            TargetRunVersionRecord(
                target_version="v6.4.1",
                target_revision=old_digest,
                base_commit="10e97a33f68559e7f6b5d612e8b6a03b15e83465",
                created_at=NOW,
            ),
        ),
    )
    assert versions == (old_digest, main_digest)
    assert "main" not in versions
    assert labels[main_digest].ref == "main"
    assert labels[main_digest].commit == "10e97a3"
    assert "main" in labels[main_digest].aliases
    assert labels[old_digest].ref == "v6.4.1"


def test_bound_snapshot_merges_a_ref_only_group_and_keeps_other_digests() -> None:
    current = "digest:" + "a" * 64
    historic = "digest:" + "b" * 64
    observed = (
        ObjectVersionRecord("tag:main", None),
        ObjectVersionRecord("main", historic),
        ObjectVersionRecord(None, current),
    )
    versions, labels = _build_version_labels("main", observed, (), bound_revision=current)
    assert set(versions) == {current, historic}
    assert labels[current].digest == current
    assert labels[historic].digest == historic


def test_newest_link_state_and_category_projection() -> None:
    """The newest matching link owns the state and only attributed rows get a category."""
    links = (
        _link(
            "case-a",
            version="tag:v2.0.0",
            conclusion="attributed",
            category="error",
            minute=2,
        ),
        _link(
            "case-a",
            version="v2.0.0",
            conclusion="non_target",
            category=None,
            minute=1,
        ),
        _link(
            "case-b",
            version="v1.9.0",
            conclusion="non_target",
            category=None,
            minute=3,
        ),
    )
    newest = _newest_link_by_case(links, frozenset({"v2.0.0"}))
    assert set(newest) == {"case-a"}
    assert newest["case-a"].conclusion == "attributed"
    assert _state(newest["case-a"]) == "attributed"
    assert _category(newest["case-a"]) == "error"
    assert _state(None) == "unanalyzed"
    assert (
        _state(_link("case-b", version="v2.0.0", conclusion="non_target", category=None, minute=4))
        == "nonTarget"
    )
    assert _category(None) is None
    assert (
        _category(
            _link("case-c", version="v2.0.0", conclusion="attributed", category="other", minute=5),
        )
        is None
    )


def test_target_analysis_properties_count_every_state() -> None:
    """The object counters always partition potential and used the documented sort key."""
    entries = (
        _entry("case-1", "attributed"),
        _entry("case-2", "nonTarget"),
        _entry("case-3", "unanalyzed"),
    )
    analysis = TargetAnalysis(
        target=TARGET,
        versions=("v2.0.0",),
        session_ids=frozenset({"session-a", "session-b"}),
        entries=entries,
        version_sessions={"v2.0.0": frozenset({"session-a", "session-b"})},
    )
    assert analysis.sessions == 2
    assert analysis.potential == 3
    assert analysis.attributed == 1
    assert analysis.non_target == 1
    assert analysis.unanalyzed == 1
    assert analysis.evolvable == 2
    assert analysis.potential == analysis.attributed + analysis.non_target + analysis.unanalyzed


async def test_trend_skips_attribution_created_outside_the_window() -> None:
    """Analyzed rows bucket by attribution createdAt; out-of-window rows are excluded."""
    service = TargetOverviewService(
        cast(Any, None),
        cast(Any, None),
        cast(Any, None),
        cast(Any, None),
    )
    attributed = _entry("case-late-attribution", "attributed")
    attributed = TargetCaseEntry(
        bad_case_id=attributed.bad_case_id,
        target=attributed.target,
        version=attributed.version,
        session_id=attributed.session_id,
        source=attributed.source,
        bad_case_type=attributed.bad_case_type,
        title=attributed.title,
        created_at=attributed.created_at,
        state=attributed.state,
        attribution_id="probe-late",
        category="error",
        attributed_at=datetime(2026, 12, 5, 12, 0, tzinfo=SHANGHAI),
    )
    unanalyzed = _entry("case-unanalyzed", "unanalyzed")
    analysis = TargetAnalysis(
        target=TARGET,
        versions=("v2.0.0",),
        session_ids=frozenset({attributed.session_id, unanalyzed.session_id}),
        entries=(attributed, unanalyzed),
        version_sessions={
            "v2.0.0": frozenset({attributed.session_id, unanalyzed.session_id}),
        },
    )

    async def fake_analyses(
        workspace_id: str,
        window: Window,
        target_ids: tuple[str, ...],
    ) -> tuple[TargetAnalysis, ...]:
        del workspace_id, window, target_ids
        return (analysis,)

    service._analyses = fake_analyses  # type: ignore[method-assign]
    response = await service.trend(
        "ws-unit",
        TargetOverviewQuery(
            window=Window(start=date(2026, 11, 1), end=date(2026, 11, 30), grain="day"),
        ),
    )
    assert sum(bucket.attributed for bucket in response.buckets) == 0
    assert sum(bucket.unanalyzed for bucket in response.buckets) == 1
    assert response.meta.bucket_policy == (
        "attributed and nonTarget rows bucket by attribution createdAt; "
        "unanalyzed rows bucket by badCase createdAt"
    )


class _SlowResolver:
    """Never finish before the overview timeout and count invocations."""

    def __init__(self) -> None:
        """Start with no calls."""
        self.calls = 0

    async def resolve(
        self,
        *,
        object_type: str,
        repo_url: str,
        sub_dir: str,
        version: str,
    ) -> ResolvedTargetVersion:
        """Sleep past the short test timeout."""
        del object_type, repo_url, sub_dir, version
        self.calls += 1
        await asyncio.sleep(10)
        raise AssertionError("slow resolver should have been cancelled")


class _UnresolvedResolver:
    """Raise the stable content-unresolved error for every version."""

    async def resolve(
        self,
        *,
        object_type: str,
        repo_url: str,
        sub_dir: str,
        version: str,
    ) -> ResolvedTargetVersion:
        """Report a missing target content file."""
        del repo_url, sub_dir, version
        raise target_content_unresolved(
            object_type=object_type,
            reason="file_not_found",
        )


async def test_overview_skips_content_unresolved_versions_without_tag_fallback() -> None:
    """An unresolved target version produces no matcher call and no tag guess."""
    service = TargetOverviewService(
        cast(Any, None),
        cast(Any, None),
        cast(Any, None),
        _UnresolvedResolver(),
    )
    target = cast(
        Any,
        SimpleNamespace(
            object_type="skill",
            object_name="deep-research",
            repo_url="https://example.invalid/repo.git",
            sub_dir="skills/deep-research",
        ),
    )

    evaluated = await service._evaluate(
        target,
        "v2.0.0",
        workspace_id="ws-unit",
        window_start=datetime(2026, 11, 1),
        window_end=datetime(2026, 12, 1),
    )

    assert evaluated is None


async def test_overview_times_out_slow_resolution_and_caches_the_failure() -> None:
    """A slow repository is skipped promptly and the failure is cached."""
    resolver = _SlowResolver()
    service = TargetOverviewService(
        cast(Any, None),
        cast(Any, None),
        cast(Any, None),
        resolver,
        resolve_timeout_seconds=0.01,
    )
    target = cast(
        Any,
        SimpleNamespace(
            object_type="skill",
            object_name="deep-research",
            repo_url="https://example.invalid/slow.git",
            sub_dir="skills/deep-research",
        ),
    )

    first = await service._evaluate(
        target,
        "v2.0.0",
        workspace_id="ws-unit",
        window_start=datetime(2026, 11, 1),
        window_end=datetime(2026, 12, 1),
    )
    second = await service._evaluate(
        target,
        "v2.0.0",
        workspace_id="ws-unit",
        window_start=datetime(2026, 11, 1),
        window_end=datetime(2026, 12, 1),
    )

    assert first is None
    assert second is None
    assert resolver.calls == 1


class _NameModeRepository:
    """Return no versions, runs, or links for the service-level name-mode test."""

    async def list_object_versions(self, session_ids: object, **_: object) -> tuple[()]:
        """No observed event versions are needed."""
        del session_ids
        return ()

    async def list_object_version_events(self, session_ids: object, **_: object) -> tuple[()]:
        """No per-event identity is needed."""
        del session_ids
        return ()

    async def list_target_runs(self, **_: object) -> tuple[()]:
        """No run evidence is needed."""
        return ()

    async def list_attributions(self, **_: object) -> tuple[()]:
        """No historical reports are needed."""
        return ()


class _RecordingMatcher:
    """Capture the revision filter the service passes to the shared matcher."""

    def __init__(self) -> None:
        """Start with no calls."""
        self.observed_revisions: list[frozenset[str] | None] = []
        self.conditions: list[object] = []

    async def load_snapshot(self, condition: object) -> object:
        """Return an opaque snapshot; the empty repository has no inputs."""
        del condition
        return SimpleNamespace()

    def associated_sessions_from(
        self,
        condition: object,
        snapshot: object,
        *,
        observed_revisions: frozenset[str] | None = None,
    ) -> object:
        """Record the condition/filter and return an empty association."""
        del snapshot
        self.conditions.append(condition)
        self.observed_revisions.append(observed_revisions)
        return SimpleNamespace(sessions=())

    def potential_cases_from(self, *_: object, **__: object) -> object:
        """Return no included cases."""
        return SimpleNamespace(included=())


class _DigestResolver:
    """Resolve every bare version to its digest identity."""

    async def resolve(self, *, version: str, **_: object) -> ResolvedTargetVersion:
        """Return a stable digest revision."""
        return ResolvedTargetVersion(version, f"digest:{version}")


async def test_name_mode_folds_the_member_row_and_flags_the_match_condition() -> None:
    """A name-matched member owns the single row and passes its switch to the matcher."""
    matcher = _RecordingMatcher()
    service = TargetOverviewService(
        cast(Any, None),
        cast(Any, _NameModeRepository()),
        cast(Any, matcher),
        _DigestResolver(),
    )
    target = replace(
        TARGET,
        id="target-agent-name-unit",
        object_type="agent",
        object_name="Explore",
        default_ref="main",
        match_by_name=True,
    )

    analysis = await service._analyse_target(
        target,
        workspace_id="ws-unit",
        session_ids=(),
        facts_by_id={},
        window_start=datetime(2026, 11, 1),
        window_end=datetime(2026, 12, 1),
    )

    assert analysis.versions == ("main",)
    assert matcher.observed_revisions == [frozenset({"main", "digest:main"})]
    condition = matcher.conditions[0]
    assert condition.targets[0].match_by_name is True  # type: ignore[attr-defined]


def test_member_target_carries_its_own_match_switch() -> None:
    """The aggregate projection narrows the record to the member's switch."""
    member = EvolutionTargetMemberRecord(
        id="member-unit",
        target_id=TARGET.id,
        workspace_id=TARGET.workspace_id,
        seq=0,
        object_type="agent",
        object_name="Explore",
        sub_dir="agents/Explore",
        match_by_name=True,
    )

    narrowed = _member_target(TARGET, member)

    assert narrowed.match_by_name is True
    assert narrowed.members == (member,)
    assert narrowed.object_type == "agent"


class _StaticTargetRepository:
    """Return a fixed enabled-target tuple for service-level tests."""

    def __init__(self, targets: tuple[EvolutionTargetRecord, ...]) -> None:
        """Store the targets this repository always reports."""
        self._targets = targets

    async def list(self, **_: object) -> tuple[EvolutionTargetRecord, ...]:
        """Return the fixed target set."""
        return self._targets


class _StaticOverviewRepository:
    """Return fixed window cases, versions, and links and count window loads."""

    def __init__(
        self,
        *,
        facts: tuple[WindowCaseFact, ...] = (),
        versions: tuple[ObjectVersionRecord, ...] = (),
    ) -> None:
        """Store the static facts and start the window-load counter."""
        self._facts = facts
        self._versions = versions
        self.window_calls = 0

    async def list_window_cases(self, **_: object) -> tuple[WindowCaseFact, ...]:
        """Count and return the window facts."""
        self.window_calls += 1
        return self._facts

    async def list_object_versions(
        self, *_: object, **__: object
    ) -> tuple[ObjectVersionRecord, ...]:
        """Return the fixed observed identities."""
        return self._versions

    async def list_object_version_events(
        self, *_: object, **__: object
    ) -> tuple[ObjectVersionEventRecord, ...]:
        """Expand the fixed identities into one event each."""
        return tuple(
            ObjectVersionEventRecord(
                object_version=version.object_version,
                object_revision=version.object_revision,
                definition_hash=None,
                body_fingerprints=None,
            )
            for version in self._versions
        )

    async def list_target_runs(self, **_: object) -> tuple[()]:
        """Return no run evidence."""
        return ()

    async def list_attributions(self, **_: object) -> tuple[()]:
        """Return no attribution links."""
        return ()


class _SnapshotMatcher:
    """Count snapshot loads and record every per-version evaluation."""

    def __init__(self, *, delay: float = 0.0) -> None:
        """Start with no loads and an optional yield before returning."""
        self.loads = 0
        self.associations: list[frozenset[str] | None] = []
        self.conditions: list[object] = []
        self._delay = delay

    async def load_snapshot(self, condition: object) -> object:
        """Count one matcher-input load."""
        del condition
        self.loads += 1
        if self._delay:
            await asyncio.sleep(self._delay)
        return SimpleNamespace()

    def associated_sessions_from(
        self,
        condition: object,
        snapshot: object,
        *,
        observed_revisions: frozenset[str] | None = None,
    ) -> object:
        """Record the evaluation condition and revision filter."""
        del snapshot
        self.conditions.append(condition)
        self.associations.append(observed_revisions)
        return SimpleNamespace(sessions=())

    def potential_cases_from(self, *_: object, **__: object) -> object:
        """Return no included cases."""
        return SimpleNamespace(included=())


class _PrefixedResolver:
    """Fail the test if a prefixed identity reaches the content resolver."""

    def __init__(self) -> None:
        """Start with no calls."""
        self.calls = 0

    async def resolve(self, *, version: str, **_: object) -> ResolvedTargetVersion:
        """Return a digest revision and count the call."""
        self.calls += 1
        return ResolvedTargetVersion(version, f"digest:{version}")


def _fact(case_id: str = "case-unit") -> WindowCaseFact:
    """Build one minimal window fact for the service tests."""
    return WindowCaseFact(
        bad_case_id=case_id,
        session_id="session-unit",
        bad_case_type="discovery",
        source="workflow",
        title=case_id,
        created_at=NOW,
    )


def _digest_versions(count: int) -> tuple[ObjectVersionRecord, ...]:
    """Return ``count`` distinct digest-only observed identities."""
    return tuple(ObjectVersionRecord(None, f"digest:{index:064x}") for index in range(count))


async def test_overview_loads_one_snapshot_per_member_regardless_of_versions() -> None:
    """A member with many versions still loads the matcher inputs exactly once."""
    versions = _digest_versions(17)
    target = replace(TARGET, default_ref=versions[0].object_revision or "")
    repo = _StaticOverviewRepository(facts=(_fact(),), versions=versions)
    matcher = _SnapshotMatcher()
    service = TargetOverviewService(
        cast(Any, _StaticTargetRepository((target,))),
        cast(Any, repo),
        cast(Any, matcher),
        _PrefixedResolver(),
    )

    analysis = await service._analyse_target(
        target,
        workspace_id="ws-unit",
        session_ids=("session-unit",),
        facts_by_id={"case-unit": _fact()},
        window_start=datetime(2026, 11, 1),
        window_end=datetime(2026, 12, 1),
    )

    assert matcher.loads == 1
    assert len(matcher.associations) == 17
    assert len(analysis.versions) == 17


async def test_overview_loads_one_snapshot_per_multi_member_config() -> None:
    """Each configured member loads its own snapshot, never one per version."""
    first = EvolutionTargetMemberRecord(
        id="member-first",
        target_id=TARGET.id,
        workspace_id=TARGET.workspace_id,
        seq=0,
        object_type="skill",
        object_name=TARGET.object_name,
        sub_dir=TARGET.sub_dir,
    )
    second = EvolutionTargetMemberRecord(
        id="member-second",
        target_id=TARGET.id,
        workspace_id=TARGET.workspace_id,
        seq=1,
        object_type="agent",
        object_name="Explore",
        sub_dir="agents/Explore",
    )
    target = replace(
        TARGET,
        default_ref="digest:" + "0" * 64,
        members=(first, second),
    )
    repo = _StaticOverviewRepository(facts=(_fact(),), versions=_digest_versions(17))
    matcher = _SnapshotMatcher()
    service = TargetOverviewService(
        cast(Any, _StaticTargetRepository((target,))),
        cast(Any, repo),
        cast(Any, matcher),
        _PrefixedResolver(),
    )

    analysis = await service._analyse_config(
        target,
        workspace_id="ws-unit",
        session_ids=("session-unit",),
        facts_by_id={"case-unit": _fact()},
        window_start=datetime(2026, 11, 1),
        window_end=datetime(2026, 12, 1),
    )

    assert matcher.loads == 2
    assert len(matcher.associations) == 34
    assert len(analysis.versions) == 17


async def test_overview_single_flights_analyses_and_invalidates() -> None:
    """Concurrent reads share one window load; a writer bump forces a reload."""
    target = replace(TARGET, default_ref="digest:" + "0" * 64)
    repo = _StaticOverviewRepository(facts=(_fact(),), versions=_digest_versions(2))
    matcher = _SnapshotMatcher(delay=0.02)
    invalidator = TargetOverviewInvalidator()
    service = TargetOverviewService(
        cast(Any, _StaticTargetRepository((target,))),
        cast(Any, repo),
        cast(Any, matcher),
        _PrefixedResolver(),
        invalidator=invalidator,
    )
    window = Window(start=date(2026, 11, 1), end=date(2026, 11, 30), grain="week")

    results = await asyncio.gather(
        service._analyses("ws-unit", window, ()),
        service._analyses("ws-unit", window, ()),
        service._analyses("ws-unit", window, ()),
    )

    assert all(len(result) == 1 for result in results)
    assert repo.window_calls == 1
    assert matcher.loads == 1

    invalidator.bump()
    await service._analyses("ws-unit", window, ())
    assert repo.window_calls == 2


async def test_overview_detail_evaluates_only_selected_versions() -> None:
    """Detail builds labels for every version but runs the matcher only on its window."""
    versions = _digest_versions(17)
    target = replace(TARGET, default_ref=versions[0].object_revision or "")
    repo = _StaticOverviewRepository(facts=(_fact(),), versions=versions)
    matcher = _SnapshotMatcher()
    service = TargetOverviewService(
        cast(Any, _StaticTargetRepository((target,))),
        cast(Any, repo),
        cast(Any, matcher),
        _PrefixedResolver(),
    )
    window = Window(start=date(2026, 11, 1), end=date(2026, 11, 30), grain="week")

    default = await service.detail(
        "ws-unit",
        target.id,
        TargetOverviewQuery(window=window),
    )
    assert len(matcher.associations) == 5
    assert default.stats.versions == 5
    assert len(default.target.versions) == 17

    matcher.associations.clear()
    everything = await service.detail(
        "ws-unit",
        target.id,
        TargetOverviewQuery(window=window, version_limit=0),
    )
    assert len(matcher.associations) == 17
    assert everything.stats.versions == 17

    matcher.associations.clear()
    one = versions[3].object_revision or ""
    explicit = await service.detail(
        "ws-unit",
        target.id,
        TargetOverviewQuery(window=window, versions=(one,)),
    )
    assert len(matcher.associations) == 1
    assert explicit.stats.versions == 1


async def test_resolution_skips_prefixed_identities() -> None:
    """A digest identity never reaches the content resolver."""
    resolver = _PrefixedResolver()
    service = TargetOverviewService(
        cast(Any, None),
        cast(Any, None),
        cast(Any, None),
        resolver,
    )

    prefixed = await service._resolve_version(TARGET, "digest:abc")

    assert prefixed == ResolvedTargetVersion("digest:abc", "digest:abc")
    assert resolver.calls == 0


async def test_resolution_deduplicates_a_bare_ref() -> None:
    """Two concurrent reads of the same bare ref share one resolver call."""
    resolver = _PrefixedResolver()
    service = TargetOverviewService(
        cast(Any, None),
        cast(Any, None),
        cast(Any, None),
        resolver,
    )

    first, second = await asyncio.gather(
        service._resolve_version(TARGET, "main"),
        service._resolve_version(TARGET, "main"),
    )

    assert first == second
    assert resolver.calls == 1
