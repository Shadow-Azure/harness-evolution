"""Label-scoped source rules: policy contract, version identity, and matching."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any

import pytest
from pydantic import ValidationError

from app.db.crud.candidate_sources import normalize_sources
from app.service.evolution.candidate_policy import (
    CandidatePolicy,
    SourceRule,
    policy_version,
)
from app.service.evolution.potential import resolve_policy
from app.utils.time import SHANGHAI
from tests.m10_02_potential_support import (
    TARGET_NAME,
    Harness,
    PreviewApi,
    seed_case,
    seed_event,
    seed_session,
)

EARLY = datetime(2026, 11, 17, 8, 30, tzinfo=SHANGHAI)
CASE_AFTER = datetime(2026, 11, 17, 10, 30, tzinfo=SHANGHAI)


def source_rule(**overrides: object) -> SourceRule:
    """Build one discovery rule for ``other-skill`` with optional overrides."""
    values: dict[str, object] = {
        "kind": "skill",
        "name": "other-skill",
        "types": ["discovery"],
        "relation": "any",
    }
    values.update(overrides)
    return SourceRule.model_validate(values)


async def seed_object_session(harness: Harness, session_id: str) -> str:
    """Seed one associated target session plus a later ``other-skill`` event."""
    main_id = await seed_session(
        harness.database,
        session_id=session_id,
        started_at=EARLY,
        title=session_id,
    )
    await seed_event(
        harness.database,
        agent_id=main_id,
        event_index=0,
        kind="skill",
        name=TARGET_NAME,
        triggered_at=EARLY,
    )
    await seed_event(
        harness.database,
        agent_id=main_id,
        event_index=1,
        kind="skill",
        name="other-skill",
        triggered_at=CASE_AFTER,
    )
    return main_id


def hits_of(match: Any) -> dict[str, str]:
    """Map every evaluated case id to its closed hit reason."""
    return {item.bad_case_id: item.hit_reason for item in match.cases}


def test_empty_labels_are_rejected_and_unset_means_all() -> None:
    """The contract forbids an empty selection while keeping ``None`` backward compatible."""
    with pytest.raises(ValidationError):
        source_rule(labels=[])

    unset = CandidatePolicy(mode="custom", rules=[source_rule()])
    explicit = CandidatePolicy(mode="custom", rules=[source_rule(labels=["review", None])])
    assert unset.rules[0].labels is None
    assert explicit.rules[0].labels == ["review", None]


def test_policy_version_ignores_unset_labels_but_tracks_explicit_ones() -> None:
    """Old policy hashes stay stable; an explicit label scope changes the version."""
    legacy = CandidatePolicy(mode="custom", rules=[source_rule()])
    without_field = {
        "mode": "custom",
        "rules": [
            {
                "kind": "skill",
                "name": "other-skill",
                "types": ["discovery"],
                "relation": "any",
            },
        ],
    }
    expected = hashlib.sha256(
        json.dumps(without_field, separators=(",", ":")).encode()
    ).hexdigest()[:16]
    assert policy_version(legacy) == expected

    scoped = CandidatePolicy(mode="custom", rules=[source_rule(labels=["review"])])
    assert policy_version(scoped) != expected


def test_normalize_sources_keeps_rules_that_differ_only_by_labels() -> None:
    """Label scopes are part of a rule identity and must not collapse."""
    unscoped = {
        "kind": "skill",
        "name": "other-skill",
        "types": ["discovery"],
        "relation": "any",
    }
    policy = {
        "mode": "custom",
        "rules": [unscoped, {**unscoped, "labels": ["review"]}, {**unscoped, "labels": [None]}],
    }
    normalized = normalize_sources(policy)
    assert len(normalized["rules"]) == 3


async def test_custom_rule_filters_cases_by_label_and_unlabelled(harness: Harness) -> None:
    """A label subset narrows custom candidates to exactly the selected labels."""
    session_id = "session-label-subset"
    await seed_object_session(harness, session_id=session_id)
    await seed_case(
        harness.database,
        case_id="case-review",
        session_id=session_id,
        object_name="other-skill",
        created_at=CASE_AFTER,
        label="review",
    )
    await seed_case(
        harness.database,
        case_id="case-tool",
        session_id=session_id,
        object_name="other-skill",
        created_at=CASE_AFTER,
        label="tool-use",
    )
    await seed_case(
        harness.database,
        case_id="case-unlabelled",
        session_id=session_id,
        object_name="other-skill",
        created_at=CASE_AFTER,
        label=None,
    )
    condition = harness.condition(
        candidate_policy=CandidatePolicy(
            mode="custom",
            rules=[source_rule(labels=["review", None])],
        )
    )
    association = await harness.matcher.associated_sessions(condition)
    match = await harness.matcher.potential_cases(
        condition, association, resolve_policy(None)
    )

    assert hits_of(match) == {
        "case-review": "custom_source",
        "case-tool": "policy_excluded",
        "case-unlabelled": "custom_source",
    }
    assert match.potential == 2


async def test_unset_labels_match_every_label(harness: Harness) -> None:
    """``labels=None`` keeps the pre-existing behavior of accepting every report."""
    session_id = "session-label-all"
    await seed_object_session(harness, session_id=session_id)
    for label in ("review", "tool-use", None):
        await seed_case(
            harness.database,
            case_id=f"case-{label or 'none'}",
            session_id=session_id,
            object_name="other-skill",
            created_at=CASE_AFTER,
            label=label,
        )
    condition = harness.condition(
        candidate_policy=CandidatePolicy(mode="custom", rules=[source_rule()])
    )
    association = await harness.matcher.associated_sessions(condition)
    match = await harness.matcher.potential_cases(
        condition, association, resolve_policy(None)
    )

    assert hits_of(match) == {
        "case-review": "custom_source",
        "case-tool-use": "custom_source",
        "case-none": "custom_source",
    }
    assert match.potential == 3


async def test_combined_mode_keeps_default_hits_but_filters_custom_sources(
    harness: Harness,
) -> None:
    """Combined mode keeps the default union and adds only label-matched sources."""
    session_id = "session-label-combined"
    main_id = await seed_session(
        harness.database,
        session_id=session_id,
        started_at=EARLY,
        title=session_id,
    )
    await seed_event(
        harness.database,
        agent_id=main_id,
        event_index=0,
        kind="skill",
        name="other-skill",
        triggered_at=EARLY,
    )
    await seed_event(
        harness.database,
        agent_id=main_id,
        event_index=1,
        kind="skill",
        name=TARGET_NAME,
        triggered_at=CASE_AFTER,
    )
    await seed_case(
        harness.database,
        case_id="case-self-default",
        session_id=session_id,
        case_type="self",
        object_name=TARGET_NAME,
        created_at=CASE_AFTER,
        label="tool-use",
    )
    await seed_case(
        harness.database,
        case_id="case-source-review",
        session_id=session_id,
        object_name="other-skill",
        created_at=CASE_AFTER,
        label="review",
    )
    await seed_case(
        harness.database,
        case_id="case-source-tool",
        session_id=session_id,
        object_name="other-skill",
        created_at=CASE_AFTER,
        label="tool-use",
    )
    condition = harness.condition(
        candidate_policy=CandidatePolicy(
            mode="combined",
            rules=[source_rule(labels=["review"])],
        )
    )
    association = await harness.matcher.associated_sessions(condition)
    match = await harness.matcher.potential_cases(
        condition, association, resolve_policy(None)
    )

    assert hits_of(match) == {
        "case-self-default": "self_report",
        "case-source-review": "custom_source",
        "case-source-tool": "policy_excluded",
    }
    assert match.potential == 2


async def test_policy_api_round_trips_labels_and_reports_label_counts(
    preview_api: PreviewApi,
) -> None:
    """The dedicated policy endpoint persists labels and the preview exposes counts."""
    api = preview_api
    base = f"/api/workspaces/{api.workspace_id}/evolution"
    session_id = "source-label-api"
    await seed_session(api.database, session_id=session_id, started_at=CASE_AFTER)
    for case_id, label in (
        ("case-api-review", "review"),
        ("case-api-unlabelled", None),
    ):
        await seed_case(
            api.database,
            case_id=case_id,
            session_id=session_id,
            object_name="other-skill",
            created_at=CASE_AFTER,
            label=label,
        )
    url = base + "/targets/target-m10-02/candidate-policy"
    rule = {
        "kind": "skill",
        "name": "other-skill",
        "types": ["discovery"],
        "relation": "any",
        "labels": ["review", None],
    }
    saved = await api.client.put(
        url,
        json={"mode": "custom", "rules": [rule]},
        headers=api.admin,
    )
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"mode": "custom", "rules": [rule]}

    empty = await api.client.put(
        url,
        json={"mode": "custom", "rules": [{**rule, "labels": []}]},
        headers=api.admin,
    )
    assert empty.status_code == 422

    reports = await api.client.get(
        base + "/candidate-source-reports",
        params={
            "name": "other-skill",
            "kind": "skill",
            "types": "discovery",
            "from": "2026-11-01",
            "to": "2026-11-30",
            "labels": "review",
            "unlabelled": "true",
        },
        headers=api.reader,
    )
    assert reports.status_code == 200, reports.text
    body = reports.json()
    assert body["labelCounts"] == [
        {"label": "review", "count": 1},
        {"label": None, "count": 1},
    ]
    assert body["labels"] == ["review", None]
    assert body["total"] == 2
    assert {item["id"] for item in body["items"]} == {
        "case-api-review",
        "case-api-unlabelled",
    }

