"""Shared matcher aligns fingerprinted events by ordered template blocks (#820)."""

from __future__ import annotations

from datetime import datetime

from app.db.base import Database
from app.db.crud.potential import window_day_boundaries
from app.service.evolution.potential import MatchCondition, MatchTarget
from app.service.evolution.template_blocks import split_template
from app.utils.definition import (
    TemplateBlock,
    body_fingerprints,
    definition_hash,
    normalize_definition_body,
)
from tests.m10_02_potential_support import (
    NOW,
    TARGET_NAME,
    WORKSPACE_A,
    Harness,
    seed_case,
    seed_event,
    seed_session,
)

TEMPLATE = "# 报告\n\n对 $ARGUMENTS 执行以下流程。\n\n## 尾部\n逐项确认后输出结论。"
ALIGNED_ARGS = "多行\n实参"
TEMPLATE_DIGEST = definition_hash(TEMPLATE)
ALIGNED_DIGEST = definition_hash(TEMPLATE.replace("$ARGUMENTS", ALIGNED_ARGS))
DIVERGED_DIGEST = definition_hash(
    TEMPLATE.replace("$ARGUMENTS", "别的实参").replace("输出结论", "输出结果")
)
SESSION_ALIGNED = "sess-820-aligned"
SESSION_DIVERGED = "sess-820-diverged"
SESSION_EXACT = "sess-820-exact"
SESSION_LEGACY = "sess-820-legacy"


def _blocks() -> tuple[TemplateBlock, ...]:
    normalized = normalize_definition_body(TEMPLATE)
    assert normalized is not None
    return split_template(normalized, "$ARGUMENTS").blocks


def _fingerprints(text: str) -> tuple[str, ...]:
    value = body_fingerprints(text)
    assert value is not None
    return value


async def _seed_sessions(database: Database) -> None:
    aligned = await seed_session(database, session_id=SESSION_ALIGNED)
    await seed_event(
        database,
        agent_id=aligned,
        event_index=0,
        kind="skill",
        name=TARGET_NAME,
        object_revision=f"digest:{ALIGNED_DIGEST}",
        definition_hash=ALIGNED_DIGEST,
        body_fingerprints=_fingerprints(TEMPLATE.replace("$ARGUMENTS", ALIGNED_ARGS)),
    )
    await seed_case(
        database, case_id="case-820-aligned", session_id=SESSION_ALIGNED, created_at=NOW
    )

    diverged = await seed_session(database, session_id=SESSION_DIVERGED)
    diverged_body = TEMPLATE.replace("$ARGUMENTS", "别的实参").replace("输出结论", "输出结果")
    await seed_event(
        database,
        agent_id=diverged,
        event_index=0,
        kind="skill",
        name=TARGET_NAME,
        object_revision=f"digest:{DIVERGED_DIGEST}",
        definition_hash=DIVERGED_DIGEST,
        body_fingerprints=_fingerprints(diverged_body),
    )
    await seed_case(
        database, case_id="case-820-diverged", session_id=SESSION_DIVERGED, created_at=NOW
    )

    exact = await seed_session(database, session_id=SESSION_EXACT)
    await seed_event(
        database,
        agent_id=exact,
        event_index=0,
        kind="skill",
        name=TARGET_NAME,
        object_revision=f"digest:{TEMPLATE_DIGEST}",
        definition_hash=TEMPLATE_DIGEST,
        body_fingerprints=_fingerprints(TEMPLATE),
    )
    await seed_case(database, case_id="case-820-exact", session_id=SESSION_EXACT, created_at=NOW)

    legacy = await seed_session(database, session_id=SESSION_LEGACY)
    await seed_event(
        database,
        agent_id=legacy,
        event_index=0,
        kind="skill",
        name=TARGET_NAME,
        object_revision=f"digest:{ALIGNED_DIGEST}",
        definition_hash=ALIGNED_DIGEST,
    )
    await seed_case(database, case_id="case-820-legacy", session_id=SESSION_LEGACY, created_at=NOW)


def _condition(
    harness: Harness,
    *,
    blocks: tuple[TemplateBlock, ...] | None,
    has_separator: bool = True,
    match_by_name: bool = False,
    target_revision: str | None = None,
) -> MatchCondition:
    start, end = window_day_boundaries(datetime(2026, 11, 1).date(), datetime(2026, 11, 30).date())
    return MatchCondition(
        workspace_id=WORKSPACE_A,
        target_type="skill",
        target_name=TARGET_NAME,
        target_version="main",
        target_revision=target_revision or f"digest:{TEMPLATE_DIGEST}",
        window_start=start,
        window_end=end,
        targets=(
            MatchTarget(
                object_type="skill",
                object_name=TARGET_NAME,
                target_version="main",
                target_revision=target_revision or f"digest:{TEMPLATE_DIGEST}",
                match_by_name=match_by_name,
                blocks=blocks,
                has_separator=has_separator,
            ),
        ),
    )


async def _associated(harness: Harness, condition: MatchCondition, *, observed: bool) -> set[str]:
    snapshot = await harness.matcher.load_snapshot(condition, include_potential=False)
    association = harness.matcher.associated_sessions_from(
        condition,
        snapshot,
        observed_revisions=condition.revision_candidates if observed else None,
    )
    return {session.session_id for session in association.sessions}


async def test_flagged_member_aligns_instance_digests_by_blocks(harness: Harness) -> None:
    await _seed_sessions(harness.database)
    condition = _condition(harness, blocks=_blocks())

    assert await _associated(harness, condition, observed=True) == {
        SESSION_EXACT,
        SESSION_ALIGNED,
    }
    # The launch path keeps name association for rows that predate the backfill
    # (only missed alignments, never mismatched ones).
    assert await _associated(harness, condition, observed=False) == {
        SESSION_EXACT,
        SESSION_ALIGNED,
        SESSION_LEGACY,
    }


async def test_diverged_instance_is_excluded_unless_name_matched(harness: Harness) -> None:
    await _seed_sessions(harness.database)
    named = _condition(harness, blocks=_blocks(), match_by_name=True)

    assert await _associated(harness, named, observed=True) == {
        SESSION_EXACT,
        SESSION_ALIGNED,
        SESSION_DIVERGED,
        SESSION_LEGACY,
    }
    assert await _associated(harness, named, observed=False) == {
        SESSION_EXACT,
        SESSION_ALIGNED,
        SESSION_DIVERGED,
        SESSION_LEGACY,
    }


async def test_legacy_rows_without_fingerprints_keep_the_identity_intersection(
    harness: Harness,
) -> None:
    await _seed_sessions(harness.database)
    condition = _condition(harness, blocks=_blocks())

    # Overview path: the legacy row carries an instance digest, so the old
    # revision filter excludes it exactly as before the upgrade.
    assert SESSION_LEGACY not in await _associated(harness, condition, observed=True)
    # Launch path: association by name stays in place for unfingerprinted rows.
    assert SESSION_LEGACY in await _associated(harness, condition, observed=False)


async def test_members_without_blocks_keep_the_legacy_digest_path(harness: Harness) -> None:
    await _seed_sessions(harness.database)
    legacy = _condition(harness, blocks=None, has_separator=False)

    assert await _associated(harness, legacy, observed=True) == {SESSION_EXACT}
    assert await _associated(harness, legacy, observed=False) == {
        SESSION_EXACT,
        SESSION_ALIGNED,
        SESSION_DIVERGED,
        SESSION_LEGACY,
    }


async def test_single_block_template_requires_whole_body_match(harness: Harness) -> None:
    body = "无分隔符的正文\n第二行"
    normalized = normalize_definition_body(body)
    assert normalized is not None
    blocks = split_template(normalized, "$ARGUMENTS").blocks
    digest = definition_hash(body)
    extended_digest = definition_hash(body + "\n多出来的一行")
    exact = await seed_session(harness.database, session_id="sess-820-exact-body")
    await seed_event(
        harness.database,
        agent_id=exact,
        event_index=0,
        kind="skill",
        name="report-writer",
        object_revision=f"digest:{digest}",
        definition_hash=digest,
        body_fingerprints=_fingerprints(body),
    )
    extended = await seed_session(harness.database, session_id="sess-820-extended-body")
    await seed_event(
        harness.database,
        agent_id=extended,
        event_index=0,
        kind="skill",
        name="report-writer",
        object_revision=f"digest:{extended_digest}",
        definition_hash=extended_digest,
        body_fingerprints=_fingerprints(body + "\n多出来的一行"),
    )
    for session_id, case_id in (
        ("sess-820-exact-body", "case-820-exact-body"),
        ("sess-820-extended-body", "case-820-extended-body"),
    ):
        await seed_case(
            harness.database,
            case_id=case_id,
            session_id=session_id,
            object_name="report-writer",
            created_at=NOW,
        )
    start, end = window_day_boundaries(datetime(2026, 11, 1).date(), datetime(2026, 11, 30).date())
    condition = MatchCondition(
        workspace_id=WORKSPACE_A,
        target_type="skill",
        target_name="report-writer",
        target_version="main",
        target_revision=f"digest:{digest}",
        window_start=start,
        window_end=end,
        targets=(
            MatchTarget(
                object_type="skill",
                object_name="report-writer",
                target_version="main",
                target_revision=f"digest:{digest}",
                blocks=blocks,
                has_separator=False,
            ),
        ),
    )
    # A separator-less template is the old exact match: a trace that only
    # shares the leading lines is not the template version.
    assert await _associated(harness, condition, observed=True) == {"sess-820-exact-body"}
    assert await _associated(harness, condition, observed=False) == {"sess-820-exact-body"}
