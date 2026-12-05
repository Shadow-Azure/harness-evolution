"""Persist reviewer judgments and serialize changes to one run's clustering inputs."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict
from datetime import datetime
from typing import Any

from sqlalchemy import insert, select, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import Database
from app.db.crud.attributions import AttributionRecord, AttributionRepository, ClusterableProbe
from app.db.crud.evolution_lock import lock_run_row
from app.db.crud.jobs import queued_job_values
from app.db.crud.read_scope import WorkspaceReadScope
from app.db.crud.report_snapshots import archive_report, revision_of
from app.db.models.domain import bad_cases, probe_reports
from app.db.models.evolution import (
    evolution_run_candidates,
    evolution_runs,
    probe_cluster_probes,
    probe_clusters,
)
from app.db.models.feedback import events, members, snapshots, votes
from app.db.models.jobs import job_runs
from app.errors import AppError, ErrorCode
from app.service.bad_cases.feedback_schemas import (
    AttributionReview,
    FeedbackNotes,
    FeedbackReceipt,
    FeedbackWrite,
    ReportFeedback,
    ReviewWrite,
)
from app.service.evolution.state import total_units
from app.utils.ids import new_id
from app.utils.time import now_shanghai


def _conflict(message: str) -> AppError:
    return AppError(status_code=409, code=ErrorCode.RUN_CONTROL_CONFLICT, message=message)


def _missing() -> AppError:
    return AppError(status_code=404, code=ErrorCode.ATTRIBUTION_NOT_FOUND, message="归因报告不可见")


def _feedback(row: RowMapping | None) -> ReportFeedback:
    return (
        ReportFeedback(**row["notes"], vote=row["vote"], version=row["version"])
        if row
        else ReportFeedback()
    )


def archived_record(data: Mapping[str, Any]) -> AttributionRecord:
    values = dict(data)
    for field in ("analyzed_at", "created_at", "updated_at"):
        if values.get(field):
            values[field] = datetime.fromisoformat(values[field])
    return AttributionRecord(**values)


async def _locked_run(session: AsyncSession, wid: str, run_id: str) -> RowMapping:
    await lock_run_row(session, run_id, wid)
    row = (
        (
            await session.execute(
                select(evolution_runs).where(
                    evolution_runs.c.workspace_id == wid, evolution_runs.c.id == run_id
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise AppError(status_code=404, code=ErrorCode.RUN_NOT_FOUND, message="运行不存在")
    return row


async def _audit(
    session: AsyncSession,
    wid: str,
    user: str,
    run_id: str | None,
    revision: str | None,
    action: str,
    detail: dict[str, Any],
) -> None:
    await session.execute(
        insert(events).values(
            id=new_id(),
            workspace_id=wid,
            user_id=user,
            run_id=run_id,
            revision=revision,
            action=action,
            detail=detail,
            created_at=now_shanghai(),
        )
    )


async def _store_review(
    session: AsyncSession,
    run: RowMapping,
    review: AttributionReview,
    *,
    attribution_stats: Mapping[str, Any] | None = None,
    **changes: Any,
) -> None:
    stats = {
        **(run["stats"] or {}),
        **(attribution_stats or {}),
        "attributionReview": review.model_dump(),
    }
    await session.execute(
        update(evolution_runs)
        .where(evolution_runs.c.id == run["id"])
        .values(stats=stats, **changes)
    )


def _pending(run: RowMapping) -> AttributionReview:
    review = (run["stats"] or {}).get("attributionReview") or {}
    if (
        review.get("phase") != "review"
        or run["progress_unit"] != 3
        or run["control_state"] != "running"
        or run["status"] not in ("preparing", "running")
    ):
        raise _conflict("本次聚类名单已锁定或运行已暂停")
    return AttributionReview.model_validate(review)


class AttributionReviewRepository:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.reports = AttributionRepository(db)

    async def lookup(self, wid: str, case_id: str, probe: str, revision: str) -> RowMapping | None:
        async with self.db.session() as session:
            return (
                (
                    await session.execute(
                        select(snapshots).where(
                            snapshots.c.workspace_id == wid,
                            snapshots.c.bad_case_id == case_id,
                            snapshots.c.probe_id == probe,
                            snapshots.c.revision == revision,
                        )
                    )
                )
                .mappings()
                .one_or_none()
            )

    async def personal(self, user: str, revisions: Sequence[str]) -> dict[str, ReportFeedback]:
        result = {}
        async with self.db.session() as session:
            for start in range(0, len(revisions), 400):
                query = select(votes).where(
                    votes.c.user_id == user, votes.c.revision.in_(revisions[start : start + 400])
                )
                for row in (await session.execute(query)).mappings():
                    result[row["revision"]] = _feedback(row)
        return result

    @staticmethod
    def _inputs(run_id: str) -> Any:
        return (
            select(
                members.c.bad_case_id,
                members.c.excluded,
                snapshots.c.revision,
                snapshots.c.probe_id,
                snapshots.c.record,
            )
            .select_from(members.join(snapshots, members.c.revision == snapshots.c.revision))
            .where(members.c.run_id == run_id)
            .order_by(members.c.bad_case_id)
        )

    async def inputs(self, run_id: str) -> list[RowMapping]:
        async with self.db.session() as session:
            return list((await session.execute(self._inputs(run_id))).mappings())

    async def cluster_inputs(self, run_id: str) -> tuple[ClusterableProbe, ...]:
        return tuple(
            ClusterableProbe(
                row["probe_id"],
                row["record"]["attribute_type"] or "error",
                row["bad_case_id"],
                row["record"]["probe_description"],
                row["record"].get("member_id"),
            )
            for row in await self.inputs(run_id)
            if not row["excluded"] and row["record"]["conclusion"] == "attributed"
        )

    async def open_review(
        self, wid: str, run_id: str, *, stats: Mapping[str, Any] | None = None
    ) -> None:
        async with self.db.transaction() as session:
            run = await _locked_run(session, wid, run_id)
            phase = (run["stats"] or {}).get("attributionReview", {}).get("phase")
            if phase != "preparing" or run["progress_unit"] != 3:
                return
            rows = (await session.execute(self._inputs(run_id))).mappings()
            included = sum(r["record"]["conclusion"] == "attributed" for r in rows)
            await _store_review(
                session,
                run,
                AttributionReview(phase="review", included=included),
                attribution_stats=stats,
            )

    async def _change_input(
        self,
        session: AsyncSession,
        run: RowMapping,
        user: str,
        revision: str,
        exclude: bool,
        expected: int | None,
    ) -> AttributionReview:
        state = _pending(run)
        row = (
            (await session.execute(self._inputs(run["id"]).where(members.c.revision == revision)))
            .mappings()
            .one_or_none()
        )
        if not row or row["record"]["conclusion"] != "attributed":
            raise _conflict("这条归因不属于本次可调整的聚类输入")
        if bool(row["excluded"]) == exclude:
            return state
        if state.version != expected:
            raise _conflict("名单已更新。请核对后重试")
        await session.execute(
            update(members)
            .where(members.c.run_id == run["id"], members.c.revision == revision)
            .values(excluded=exclude)
        )
        state.version += 1
        delta = 1 if exclude else -1
        state.included -= delta
        state.excluded += delta
        await _store_review(session, run, state)
        await _audit(
            session,
            run["workspace_id"],
            user,
            run["id"],
            revision,
            "exclude" if exclude else "restore",
            {"version": state.version},
        )
        return state

    async def review(
        self, wid: str, run_id: str, user: str, body: ReviewWrite
    ) -> tuple[AttributionReview, str | None]:
        async with self.db.transaction() as session:
            run = await _locked_run(session, wid, run_id)
            if body.action == "restore":
                return await self._change_input(
                    session, run, user, str(body.report_revision), False, body.version
                ), None
            previous = (run["stats"] or {}).get("attributionReview") or {}
            if previous.get("phase") in ("frozen", "empty"):
                return AttributionReview.model_validate(previous), None
            state = _pending(run)
            if state.version != body.version:
                raise _conflict("名单已更新。请核对后重试")
            rows = (await session.execute(self._inputs(run_id))).mappings()
            selected = [
                r["revision"]
                for r in rows
                if not r["excluded"] and r["record"]["conclusion"] == "attributed"
            ]
            state.version += 1
            state.included = len(selected)
            state.phase = "frozen" if selected else "empty"
            job_id = None
            if selected:
                job_id = new_id()
                await session.execute(
                    insert(job_runs).values(
                        **queued_job_values(
                            job_id=job_id,
                            kind="evolution_prepare",
                            payload={"runId": run_id},
                            ref_id=run_id,
                            created_by=user,
                        )
                    )
                )
                await _store_review(session, run, state, progress_unit=4)
            else:
                await _store_review(
                    session,
                    run,
                    state,
                    progress_unit=total_units(0),
                    status="completed",
                    finished_at=now_shanghai(),
                )
            await _audit(
                session,
                wid,
                user,
                run_id,
                None,
                "confirm",
                {"version": state.version, "members": selected, "jobId": job_id},
            )
            return state, job_id

    async def write(self, wid: str, user: str, body: FeedbackWrite) -> FeedbackReceipt:
        case_id, probe, revision = body.bad_case_id, body.attribution_id, body.report_revision
        async with self.db.transaction() as session:
            run = await _locked_run(session, wid, body.run_id) if body.run_id else None
            # Two reviewers can be the first to open the same imported report. On InnoDB,
            # lock its existing row before inserting the previously absent snapshot.
            if self.db.dialect == "mysql":
                await session.execute(
                    select(probe_reports.c.probe_id)
                    .where(probe_reports.c.probe_id == probe, probe_reports.c.workspace_id == wid)
                    .with_for_update()
                )
            # SQLite needs a write before reading personal state; InnoDB locks the snapshot.
            await session.execute(
                update(snapshots)
                .where(snapshots.c.revision == revision, snapshots.c.workspace_id == wid)
                .values(revision=snapshots.c.revision)
            )
            visible = await session.scalar(
                select(bad_cases.c.bad_case_id).where(
                    bad_cases.c.bad_case_id == case_id,
                    WorkspaceReadScope.for_workspace(wid).case_condition(),
                )
            )
            if not visible:
                raise _missing()
            known = await session.scalar(
                select(snapshots.c.revision).where(
                    snapshots.c.workspace_id == wid,
                    snapshots.c.bad_case_id == case_id,
                    snapshots.c.probe_id == probe,
                    snapshots.c.revision == revision,
                )
            )
            if not known:
                live = await self.reports.record_in(session, case_id, probe)
                if live is None or live.workspace_id != wid:
                    raise _missing()
                if revision_of(asdict(live)) != revision:
                    raise _conflict("报告已重算。请重新打开后评价")
                await archive_report(session, asdict(live))
            cached = None
            if run:
                member = (
                    await session.execute(
                        select(members.c.revision, evolution_run_candidates.c.is_cached)
                        .select_from(
                            evolution_run_candidates.outerjoin(
                                members,
                                (members.c.run_id == evolution_run_candidates.c.run_id)
                                & (members.c.bad_case_id == evolution_run_candidates.c.bad_case_id),
                            )
                        )
                        .where(
                            evolution_run_candidates.c.run_id == run["id"],
                            evolution_run_candidates.c.bad_case_id == case_id,
                            evolution_run_candidates.c.probe_id == probe,
                            evolution_run_candidates.c.included.is_(True),
                        )
                    )
                ).first()
                if member and member.revision in (None, revision):
                    cached = bool(member.is_cached)
                elif run["attribution_engine"] == "legacy-probe-import" and await session.scalar(
                    select(probe_cluster_probes.c.probe_id)
                    .select_from(
                        probe_cluster_probes.join(
                            probe_clusters,
                            probe_cluster_probes.c.probe_cluster_id
                            == probe_clusters.c.probe_cluster_id,
                        )
                    )
                    .where(
                        probe_clusters.c.run_id == run["id"],
                        probe_cluster_probes.c.probe_id == probe,
                    )
                    .limit(1)
                ):
                    cached = False
                else:
                    raise _conflict("该报告版本不属于本次运行")
            identity = (votes.c.revision == revision) & (votes.c.user_id == user)
            row = (
                (await session.execute(select(votes).where(identity).with_for_update()))
                .mappings()
                .one_or_none()
            )
            before = _feedback(row)
            if (
                body.action != "vote"
                and before.vote != body.vote
                and not (body.action == "withdraw" and before.vote is None)
            ):
                raise _conflict("评价已变化。请刷新后重试")
            direction = None if body.action == "withdraw" else body.vote
            notes = body.notes or (
                FeedbackNotes(**before.model_dump(include=set(FeedbackNotes.model_fields)))
                if direction == before.vote
                else FeedbackNotes()
            )
            after = ReportFeedback(**notes.model_dump(), vote=direction, version=before.version)
            if after != before:
                if body.version != before.version:
                    raise _conflict("评价已在其他页面更新")
                after.version += 1
                now = now_shanghai()
                values = dict(
                    vote=direction, version=after.version, notes=notes.model_dump(), updated_at=now
                )
                await session.execute(
                    update(votes).where(identity).values(**values)
                    if row
                    else insert(votes).values(
                        **values, revision=revision, user_id=user, created_at=now
                    )
                )
                await _audit(
                    session,
                    wid,
                    user,
                    body.run_id,
                    revision,
                    body.action,
                    {
                        "entry": "evolution_step_4" if run else "session_attribution",
                        "cached": cached,
                        "before": before.model_dump(),
                        "after": after.model_dump(),
                    },
                )
            receipt = FeedbackReceipt(**after.model_dump())
            if body.exclude and run:
                phase = (run["stats"] or {}).get("attributionReview", {}).get("phase")
                if phase in ("frozen", "empty"):
                    receipt.input_change = "locked"
                else:
                    await self._change_input(
                        session, run, user, revision, True, body.review_version
                    )
                    receipt.input_change = "excluded"
            return receipt
