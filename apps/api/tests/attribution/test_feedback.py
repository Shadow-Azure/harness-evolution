"""Feedback samples survive cache-key overwrites and retain their generation context."""

import asyncio
from dataclasses import replace

import pytest
from sqlalchemy import select, update

from app.db.crud.attribution_reviews import AttributionReviewRepository
from app.db.crud.attributions import AttributionRepository
from app.db.models.evolution import evolution_runs
from app.db.models.feedback import events, snapshots, votes
from app.errors import AppError
from app.service.bad_cases.feedback_schemas import FeedbackNotes, FeedbackWrite

from .support import (
    CASE_ID,
    LATER,
    NOW,
    OTHER_RUN_ID,
    RUN_ID,
    TARGET_NAME,
    WORKSPACE_ID,
    Harness,
    probe_write,
)


async def test_shared_member_feedback_and_exclusion_are_isolated_by_object_and_run(
    attribution_harness: Harness,
    attribution_repository: AttributionRepository,
) -> None:
    """The same bad case and member name can be reviewed independently in two objects."""
    db = attribution_harness.database
    reviews = AttributionReviewRepository(db)
    revisions = []
    for run, object_id, member_id in [
        (RUN_ID, "object-a", "member-a"),
        (OTHER_RUN_ID, "object-b", "member-b"),
    ]:
        write = replace(
            probe_write(probe_id=f"report-{object_id}", created_run_id=run),
            evolution_object_id=object_id,
            member_id=member_id,
        )
        await attribution_repository.write_probe_and_link(write, run, NOW)
        async with db.transaction() as session:
            await session.execute(
                update(evolution_runs)
                .where(evolution_runs.c.id == run)
                .values(progress_unit=3, stats={"attributionReview": {"phase": "preparing"}})
            )
        await reviews.open_review(WORKSPACE_ID, run)
        row = (await reviews.inputs(run))[0]
        revisions.append(row["revision"])
        assert row["record"]["evolution_object_id"] == object_id
        assert row["record"]["member_id"] == member_id
    assert revisions[0] != revisions[1]
    bad = FeedbackWrite(
        bad_case_id=CASE_ID,
        attribution_id="report-object-a",
        run_id=RUN_ID,
        report_revision=revisions[0],
        vote="down",
        action="vote",
        version=0,
    )
    await reviews.write(WORKSPACE_ID, "viewer", bad)
    await reviews.write(
        WORKSPACE_ID,
        "viewer",
        bad.model_copy(
            update={
                "action": "annotate",
                "version": 1,
                "exclude": True,
                "review_version": 0,
                "notes": FeedbackNotes(),
            }
        ),
    )
    assert await reviews.cluster_inputs(RUN_ID) == ()
    assert [p.probe_id for p in await reviews.cluster_inputs(OTHER_RUN_ID)] == ["report-object-b"]
    assert set(await reviews.personal("viewer", revisions)) == {revisions[0]}


async def test_cache_reuse_recalculation_and_searchable_negative_sample(
    attribution_harness: Harness,
    attribution_repository: AttributionRepository,
) -> None:
    db = attribution_harness.database
    feedback = AttributionReviewRepository(db)
    prompt = "a" * 64
    write = replace(
        probe_write(),
        attribution_skill_name="attribute-badcases",
        feedback_provenance={
            "trigger": "target_binding",
            "batchId": "batch-7",
            "promptHash": prompt,
            "skillArchive": "attribute_skill/snapshots/abc/skill/SKILL.md",
        },
        execution_manifest={"skill": {"key": "attribute-badcases", "revision": "git-7"}},
    )
    probe = await attribution_repository.write_probe_and_link(write, RUN_ID, NOW)
    first = (await feedback.inputs(RUN_ID))[0]["revision"]
    await attribution_repository.reuse_probe_and_link(probe, OTHER_RUN_ID, CASE_ID, LATER)
    assert (await feedback.inputs(OTHER_RUN_ID))[0]["revision"] == first
    vote = FeedbackWrite(
        bad_case_id=CASE_ID,
        attribution_id=probe,
        report_revision=first,
        version=0,
        action="vote",
        vote="down",
        run_id=OTHER_RUN_ID,
    )
    results = await asyncio.gather(
        *(feedback.write(WORKSPACE_ID, "reviewer-a", vote) for _ in range(2))
    )
    assert [r.version for r in results] == [1, 1]
    other = await feedback.write(WORKSPACE_ID, "reviewer-b", vote.model_copy(update={"vote": "up"}))
    assert other.vote == "up"
    annotation = vote.model_copy(
        update={
            "action": "annotate",
            "version": 1,
            "notes": FeedbackNotes(
                reasons=["unsupported_evidence"], expected="inconclusive", comment="trace 14"
            ),
        }
    )
    await feedback.write(WORKSPACE_ID, "reviewer-a", annotation)
    await attribution_repository.write_probe_and_link(
        replace(write, probe_analysis="new reasoning", updated_at=LATER), RUN_ID, LATER
    )
    second = (await feedback.inputs(RUN_ID))[0]["revision"]
    assert first != second
    assert await feedback.personal("reviewer-a", [second]) == {}
    assert (await feedback.inputs(OTHER_RUN_ID))[0]["record"]["probe_analysis"] == "analysis"
    with pytest.raises(AppError) as denied:
        await feedback.write(
            "invisible-workspace", "reviewer-a", vote.model_copy(update={"run_id": None})
        )
    assert denied.value.status_code == 404
    async with db.session() as session:
        sample = (
            await session.execute(
                select(snapshots.c.record, snapshots.c.context, votes.c.notes)
                .select_from(snapshots.join(votes))
                .where(
                    snapshots.c.workspace_id == WORKSPACE_ID,
                    snapshots.c.reporter == TARGET_NAME,
                    snapshots.c.report_type == "self",
                    snapshots.c.target == TARGET_NAME,
                    snapshots.c.skill_key == "attribute-badcases",
                    snapshots.c.skill_revision == "git-7",
                    snapshots.c.prompt_hash == prompt,
                    votes.c.vote == "down",
                    votes.c.notes["reasons"][0].as_string() == "unsupported_evidence",
                )
            )
        ).one()
        assert sample.record["probe_analysis"] == "analysis"
        assert sample.context["origin"]["batchId"] == "batch-7"
        assert sample.notes["comment"] == "trace 14"
        audit: dict[str, object] = (
            (
                await session.execute(
                    select(events.c.detail).where(
                        events.c.action == "vote", events.c.user_id == "reviewer-a"
                    )
                )
            )
            .scalars()
            .one()
        )
        assert audit["entry"] == "evolution_step_4" and audit["cached"] is True
    withdrawn = await feedback.write(
        WORKSPACE_ID,
        "reviewer-a",
        vote.model_copy(update={"action": "withdraw", "version": 2, "run_id": None}),
    )
    assert withdrawn.vote is None and withdrawn.version == 3
    assert (await feedback.personal("reviewer-b", [first]))[first].vote == "up"
