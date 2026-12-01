"""Storage primitives for idempotent root-level acquisition replay."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast

from sqlalchemy import and_, delete, exists, false, func, inspect, or_, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import Join

from app.db.base import Database
from app.db.models.domain import (
    agent_events,
    agents,
    bad_cases,
    parser_version_state,
    session_families,
    source_records,
    sync_runs,
    trajectory_payloads,
    user_turns,
    workspace_bad_cases,
)
from app.db.models.jobs import JobRunRecord, job_runs, record_from_row
from app.db.models.workspace import workspaces
from app.service.acquisition.agent_tree import AssembledSessionTree
from app.utils.knowledge_paths import decode_knowledge_roots, merge_knowledge_roots
from app.utils.time import as_shanghai, now_shanghai


@dataclass(frozen=True, slots=True)
class PendingPayload:
    """One raw payload whose processing cursor needs attention."""

    runtime_key: str
    root_session_id: str
    agent_id: str
    agent_kind: str
    payload: str
    agent_meta: dict[str, object] | None
    content_hash: str
    line_count: int
    source_type: str
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class RootPayload:
    """One current payload plus its durable processing cursor metadata."""

    runtime_key: str
    root_session_id: str
    agent_id: str
    agent_kind: str
    payload: str
    agent_meta: dict[str, object] | None
    content_hash: str
    line_count: int
    source_type: str
    updated_at: datetime
    source_id: int | None
    received_at: datetime | None


@dataclass(frozen=True, slots=True)
class MissingPayloadSource:
    """One source identity whose raw payload no longer exists."""

    runtime_key: str
    root_session_id: str
    agent_id: str


@dataclass(frozen=True, slots=True)
class SyncBatchSnapshot:
    """Latest durable replay batch summary used by the status endpoint."""

    sync_run_id: str
    status: str
    started_at: datetime
    finished_at: datetime | None
    imported: int
    skipped: int
    errors: tuple[dict[str, object], ...]


@dataclass(frozen=True, slots=True)
class SyncStatusSnapshot:
    """Consistent acquisition counters, active job, and relevant replay batch."""

    pending: int
    processed: int
    waived: int
    active_job: JobRunRecord | None
    batch: SyncBatchSnapshot | None


@dataclass(frozen=True, slots=True)
class WorkspaceBadCaseRoot:
    """One root reported by a workspace, with its family start time."""

    workspace_id: str
    root_session_id: str
    started_at: datetime


def _payload_values(row: object) -> PendingPayload:
    """Project one joined payload row into a typed immutable value."""
    values = cast(dict[str, object], row)
    metadata = values["agent_meta"]
    return PendingPayload(
        runtime_key=str(values["runtime_key"]),
        root_session_id=str(values["root_session_id"]),
        agent_id=str(values["agent_id"]),
        agent_kind=str(values["agent_kind"]),
        payload=str(values["payload"]),
        agent_meta=cast(dict[str, object] | None, metadata),
        content_hash=str(values["content_hash"]),
        line_count=int(str(values["line_count"])),
        source_type=str(values["source_type"]),
        updated_at=as_shanghai(cast(datetime, values["updated_at"])),
    )


def _root_payload_values(row: object) -> RootPayload:
    """Project one payload and its optional source cursor."""
    values = cast(dict[str, object], row)
    payload = _payload_values(values)
    source_id = values.get("source_id")
    received_at = values.get("received_at")
    return RootPayload(
        runtime_key=payload.runtime_key,
        root_session_id=payload.root_session_id,
        agent_id=payload.agent_id,
        agent_kind=payload.agent_kind,
        payload=payload.payload,
        agent_meta=payload.agent_meta,
        content_hash=payload.content_hash,
        line_count=payload.line_count,
        source_type=payload.source_type,
        updated_at=payload.updated_at,
        source_id=int(str(source_id)) if source_id is not None else None,
        received_at=(as_shanghai(cast(datetime, received_at)) if received_at is not None else None),
    )


def _joined_payload_query() -> Select[tuple[object, ...]]:
    """Select raw payload columns with optional processing cursor columns."""
    return select(
        trajectory_payloads.c.runtime_key,
        trajectory_payloads.c.root_session_id,
        trajectory_payloads.c.agent_id,
        trajectory_payloads.c.agent_kind,
        trajectory_payloads.c.payload,
        trajectory_payloads.c.agent_meta,
        trajectory_payloads.c.content_hash,
        trajectory_payloads.c.line_count,
        trajectory_payloads.c.source_type,
        trajectory_payloads.c.updated_at,
        source_records.c.id.label("source_id"),
        source_records.c.received_at,
    ).select_from(
        trajectory_payloads.outerjoin(
            source_records,
            (source_records.c.runtime_key == trajectory_payloads.c.runtime_key)
            & (source_records.c.root_session_id == trajectory_payloads.c.root_session_id)
            & (source_records.c.agent_id == trajectory_payloads.c.agent_id),
        ),
    )


def _cursor_join() -> Join:
    """Join payload identity to its per-runtime processing cursor."""
    return trajectory_payloads.outerjoin(
        source_records,
        (source_records.c.runtime_key == trajectory_payloads.c.runtime_key)
        & (source_records.c.root_session_id == trajectory_payloads.c.root_session_id)
        & (source_records.c.agent_id == trajectory_payloads.c.agent_id),
    )


def _pending_condition(parser_versions: Mapping[str, int]) -> ColumnElement[bool]:
    """Require a missing cursor, changed hash, or stale runtime parser version.

    A stale version only counts until the runtime version bump waives that row;
    the waiver keeps ``parser_version`` at its old value so a later touch (bad
    case, attribution, or explicit replay) can still recompute it.
    """
    stale = [
        and_(
            trajectory_payloads.c.runtime_key == runtime_key,
            source_records.c.parser_version < parser_version,
            func.coalesce(source_records.c.version_waived, 0) < parser_version,
        )
        for runtime_key, parser_version in parser_versions.items()
    ]
    return or_(
        source_records.c.id.is_(None),
        source_records.c.processed_hash.is_(None),
        source_records.c.processed_hash != trajectory_payloads.c.content_hash,
        source_records.c.parser_version.is_(None),
        *(stale or [false()]),
    )


def _waived_condition(parser_versions: Mapping[str, int]) -> ColumnElement[bool]:
    """Count rows whose stale parser version was waived by a bounded bump."""
    waived = [
        and_(
            trajectory_payloads.c.runtime_key == runtime_key,
            source_records.c.parser_version < parser_version,
            func.coalesce(source_records.c.version_waived, 0) >= parser_version,
        )
        for runtime_key, parser_version in parser_versions.items()
    ]
    return or_(*(waived or [false()]))


def _processed_condition(parser_versions: Mapping[str, int]) -> ColumnElement[bool]:
    """Require a current hash and the matching runtime's current parser version."""
    current = [
        and_(
            trajectory_payloads.c.runtime_key == runtime_key,
            source_records.c.parser_version >= parser_version,
        )
        for runtime_key, parser_version in parser_versions.items()
    ]
    return and_(
        source_records.c.processed_hash == trajectory_payloads.c.content_hash,
        or_(*(current or [false()])),
    )


async def list_pending_payloads(
    database: Database,
    parser_versions: Mapping[str, int],
    *,
    root_ids: Sequence[str] | None = None,
) -> tuple[PendingPayload, ...]:
    """Return payloads without a current hash or runtime parser cursor."""
    statement = (
        _joined_payload_query()
        .where(_pending_condition(parser_versions))
        .order_by(
            trajectory_payloads.c.runtime_key,
            trajectory_payloads.c.root_session_id,
            trajectory_payloads.c.agent_id,
        )
    )
    if root_ids is not None:
        distinct = list(dict.fromkeys(root_ids))
        if not distinct:
            return ()
        statement = statement.where(
            trajectory_payloads.c.root_session_id.in_(distinct),
        )
    async with database.session() as session:
        rows = (await session.execute(statement)).mappings().all()
    return tuple(_payload_values(dict(row)) for row in rows)


async def list_root_payloads(
    database: Database,
    runtime_key: str,
    root_session_id: str,
    *,
    exclude_agent_ids: frozenset[str] = frozenset(),
) -> tuple[RootPayload, ...]:
    """Return every persisted payload for one runtime root, regardless of cursor.

    ``exclude_agent_ids`` skips caller-known agent identities so replay can
    reuse in-memory pending payloads instead of re-reading their raw bytes.
    """
    conditions: list[ColumnElement[bool]] = [
        trajectory_payloads.c.runtime_key == runtime_key,
        trajectory_payloads.c.root_session_id == root_session_id,
    ]
    if exclude_agent_ids:
        conditions.append(trajectory_payloads.c.agent_id.not_in(list(exclude_agent_ids)))
    async with database.session() as session:
        rows = (
            (
                await session.execute(
                    _joined_payload_query()
                    .where(*conditions)
                    .order_by(trajectory_payloads.c.agent_id),
                )
            )
            .mappings()
            .all()
        )
    return tuple(_root_payload_values(dict(row)) for row in rows)


async def list_root_payload_cursors(
    database: Database,
    runtime_key: str,
    root_session_id: str,
    agent_ids: Sequence[str],
) -> dict[str, tuple[int | None, datetime | None]]:
    """Return optional source cursor facts for the requested agents.

    Replay uses this to attach durable cursor identity to in-memory pending
    payloads without re-reading any raw payload bytes.
    """
    ids = list(dict.fromkeys(agent_ids))
    if not ids:
        return {}
    statement = select(
        source_records.c.agent_id,
        source_records.c.id,
        source_records.c.received_at,
    ).where(
        source_records.c.runtime_key == runtime_key,
        source_records.c.root_session_id == root_session_id,
        source_records.c.agent_id.in_(ids),
    )
    async with database.session() as session:
        rows = (await session.execute(statement)).all()
    return {
        str(agent_id): (
            int(str(source_id)) if source_id is not None else None,
            as_shanghai(cast(datetime, received_at)) if received_at is not None else None,
        )
        for agent_id, source_id, received_at in rows
    }


async def list_missing_payload_sources(
    database: Database,
    *,
    root_ids: Sequence[str] | None = None,
) -> tuple[MissingPayloadSource, ...]:
    """Return source identities that have no current raw payload."""
    statement = (
        select(
            source_records.c.runtime_key,
            source_records.c.root_session_id,
            source_records.c.agent_id,
        )
        .select_from(
            source_records.outerjoin(
                trajectory_payloads,
                (source_records.c.runtime_key == trajectory_payloads.c.runtime_key)
                & (source_records.c.root_session_id == trajectory_payloads.c.root_session_id)
                & (source_records.c.agent_id == trajectory_payloads.c.agent_id),
            ),
        )
        .where(trajectory_payloads.c.root_session_id.is_(None))
        .order_by(
            source_records.c.runtime_key,
            source_records.c.root_session_id,
            source_records.c.agent_id,
        )
    )
    if root_ids is not None:
        distinct = list(dict.fromkeys(root_ids))
        if not distinct:
            return ()
        statement = statement.where(
            source_records.c.root_session_id.in_(distinct),
        )
    async with database.session() as session:
        rows = (await session.execute(statement)).all()
    return tuple(
        MissingPayloadSource(
            runtime_key=str(runtime_key),
            root_session_id=str(root_session_id),
            agent_id=str(agent_id),
        )
        for runtime_key, root_session_id, agent_id in rows
    )


async def bad_cases_table_present(database: Database) -> bool:
    """Return whether the externally owned problem-side table exists."""
    async with database.engine.connect() as connection:
        return bool(
            await connection.run_sync(
                lambda sync_connection: inspect(sync_connection).has_table("bad_cases"),
            ),
        )


async def list_workspace_knowledge_roots(
    database: Database,
    root_session_id: str,
    *,
    bad_cases_present: bool = True,
) -> tuple[str, ...]:
    """Return the union of knowledge roots from every workspace reporting one root.

    This is the evidence scope for replay: a root session may be reported by more
    than one workspace, and each report's space owns its own configured roots.
    A local root with no bad case has no workspace roots and therefore no
    knowledge events. Workspace-scoped query filtering is deferred to M10.

    The union is normalized without the write-side per-workspace count limit, and
    an absent problem-side schema degrades to an empty root set so internal-only
    environments can still replay trajectory evidence.
    """
    if not bad_cases_present:
        return ()
    statement = (
        select(workspaces.c.id, workspaces.c.knowledge_roots)
        .select_from(
            bad_cases.join(
                workspace_bad_cases,
                workspace_bad_cases.c.bad_case_id == bad_cases.c.bad_case_id,
            ).join(
                workspaces,
                workspaces.c.id == workspace_bad_cases.c.workspace_id,
            ),
        )
        .where(bad_cases.c.bad_case_session_id == root_session_id)
        .order_by(workspaces.c.id)
    )
    async with database.session() as session:
        rows = (await session.execute(statement)).all()
    by_workspace: dict[str, object] = {}
    for workspace_id, roots in rows:
        by_workspace.setdefault(str(workspace_id), roots)
    values: list[object] = []
    for roots in by_workspace.values():
        values.extend(decode_knowledge_roots(roots))
    return merge_knowledge_roots(values)


async def count_payloads(
    database: Database,
    *,
    root_ids: Sequence[str] | None = None,
) -> int:
    """Return the number of current raw payload identities."""
    statement = select(func.count()).select_from(trajectory_payloads)
    if root_ids is not None:
        distinct = list(dict.fromkeys(root_ids))
        if not distinct:
            return 0
        statement = statement.where(trajectory_payloads.c.root_session_id.in_(distinct))
    async with database.session() as session:
        value = (await session.execute(statement)).scalar_one()
    return int(value)


async def count_pending_payloads(
    database: Database,
    parser_versions: Mapping[str, int],
) -> int:
    """Count raw identities whose processing cursor is absent or stale."""
    async with database.session() as session:
        value = (
            await session.execute(
                select(func.count())
                .select_from(_cursor_join())
                .where(_pending_condition(parser_versions)),
            )
        ).scalar_one()
    return int(value)


async def count_waived_payloads(
    database: Database,
    parser_versions: Mapping[str, int],
) -> int:
    """Count stale rows explicitly exempted from a bounded version replay."""
    async with database.session() as session:
        value = (
            await session.execute(
                select(func.count())
                .select_from(_cursor_join())
                .where(_waived_condition(parser_versions)),
            )
        ).scalar_one()
    return int(value)


async def count_processed_payloads(
    database: Database,
    parser_versions: Mapping[str, int],
) -> int:
    """Count raw identities with a current hash and runtime parser cursor."""
    async with database.session() as session:
        value = (
            await session.execute(
                select(func.count())
                .select_from(_cursor_join())
                .where(_processed_condition(parser_versions)),
            )
        ).scalar_one()
    return int(value)


async def read_parser_version_state(database: Database) -> dict[str, int]:
    """Return the last runtime parser version each workspace pipeline saw."""
    async with database.session() as session:
        rows = (
            await session.execute(
                select(
                    parser_version_state.c.runtime_key,
                    parser_version_state.c.last_version,
                ),
            )
        ).all()
    return {str(runtime_key): int(cast(int, version)) for runtime_key, version in rows}


async def write_parser_version_state(
    database: Database,
    versions: Mapping[str, int],
) -> None:
    """Record the runtime parser versions observed by the scheduler."""
    if not versions:
        return
    updated_at = now_shanghai()
    async with database.transaction() as session:
        for runtime_key, version in versions.items():
            result = await session.execute(
                update(parser_version_state)
                .where(parser_version_state.c.runtime_key == runtime_key)
                .values(last_version=version, updated_at=updated_at),
            )
            if int(cast(CursorResult[Any], result).rowcount or 0) == 0:
                await session.execute(
                    parser_version_state.insert().values(
                        runtime_key=runtime_key,
                        last_version=version,
                        updated_at=updated_at,
                    ),
                )


async def list_workspace_bad_case_roots(
    database: Database,
    *,
    runtime_key: str | None = None,
    workspace_id: str | None = None,
) -> tuple[WorkspaceBadCaseRoot, ...]:
    """Return reported roots with family start times for the replay frontier.

    A root may be reported by several workspaces; callers deduplicate while
    keeping the newest start time. Rows are newest-first within each workspace.
    """
    statement = (
        select(
            workspace_bad_cases.c.workspace_id,
            session_families.c.id,
            session_families.c.started_at,
        )
        .select_from(
            session_families.join(
                bad_cases,
                bad_cases.c.bad_case_session_id == session_families.c.id,
            ).join(
                workspace_bad_cases,
                workspace_bad_cases.c.bad_case_id == bad_cases.c.bad_case_id,
            ),
        )
        .distinct()
        .order_by(
            workspace_bad_cases.c.workspace_id,
            session_families.c.started_at.desc(),
            session_families.c.id,
        )
    )
    if runtime_key is not None:
        statement = statement.where(session_families.c.runtime_key == runtime_key)
    if workspace_id is not None:
        statement = statement.where(workspace_bad_cases.c.workspace_id == workspace_id)
    async with database.session() as session:
        rows = (await session.execute(statement)).all()
    return tuple(
        WorkspaceBadCaseRoot(
            workspace_id=str(row[0]),
            root_session_id=str(row[1]),
            started_at=as_shanghai(cast(datetime, row[2])),
        )
        for row in rows
    )


async def list_unnormalized_workspace_bad_case_roots(
    database: Database,
    workspace_id: str,
) -> tuple[str, ...]:
    """Return reported roots with no normalized family row.

    These roots have no ``started_at`` to order, but they also have no derived
    tree to preserve. A knowledge-root change clears their cursor so they are
    replayed when they normalize, instead of being ranked into the waiver set.
    """
    statement = (
        select(bad_cases.c.bad_case_session_id)
        .select_from(
            bad_cases.join(
                workspace_bad_cases,
                workspace_bad_cases.c.bad_case_id == bad_cases.c.bad_case_id,
            ),
        )
        .where(
            workspace_bad_cases.c.workspace_id == workspace_id,
            bad_cases.c.bad_case_session_id.is_not(None),
            ~exists().where(
                session_families.c.id == bad_cases.c.bad_case_session_id,
            ),
        )
        .distinct()
    )
    async with database.session() as session:
        rows: list[str] = list((await session.execute(statement)).scalars().all())
    return tuple(str(root_id) for root_id in rows if root_id)


async def waive_stale_source_records(
    database: Database,
    *,
    runtime_key: str,
    version: int,
    eligible_roots: Sequence[str],
    restrict_roots: Sequence[str] | None = None,
) -> int:
    """Mark stale cursors as waived without advancing their parser version."""
    if restrict_roots is not None and not restrict_roots:
        return 0
    statement = (
        update(source_records)
        .where(
            source_records.c.runtime_key == runtime_key,
            source_records.c.parser_version < version,
            func.coalesce(source_records.c.version_waived, 0) < version,
        )
        .values(version_waived=version)
    )
    if restrict_roots is not None:
        statement = statement.where(
            source_records.c.root_session_id.in_(list(restrict_roots)),
        )
    eligible = list(dict.fromkeys(eligible_roots))
    if eligible:
        statement = statement.where(
            source_records.c.root_session_id.not_in(eligible),
        )
    async with database.transaction() as session:
        result = await session.execute(statement)
    return int(cast(CursorResult[Any], result).rowcount or 0)


async def unwaive_roots(database: Database, root_ids: Sequence[str]) -> int:
    """Clear the waiver marker for the requested roots, if any is set."""
    distinct = list(dict.fromkeys(root_ids))
    if not distinct:
        return 0
    async with database.transaction() as session:
        result = await session.execute(
            update(source_records)
            .where(
                source_records.c.root_session_id.in_(distinct),
                source_records.c.version_waived.is_not(None),
            )
            .values(version_waived=None),
        )
    return int(cast(CursorResult[Any], result).rowcount or 0)


async def root_requires_unwaive(
    database: Database,
    root_id: str,
    parser_versions: Mapping[str, int],
) -> bool:
    """Return whether one root still carries a waiver for its current runtime."""
    conditions = [
        and_(
            source_records.c.runtime_key == runtime_key,
            source_records.c.parser_version < version,
            func.coalesce(source_records.c.version_waived, 0) >= version,
        )
        for runtime_key, version in parser_versions.items()
    ]
    if not conditions:
        return False
    async with database.session() as session:
        value = (
            await session.execute(
                select(func.count())
                .select_from(source_records)
                .where(
                    source_records.c.root_session_id == root_id,
                    or_(*conditions),
                ),
            )
        ).scalar_one()
    return int(value) > 0


async def clear_source_parser_versions(
    database: Database,
    root_ids: Sequence[str],
) -> int:
    """Clear parser cursors for the roots admitted to a workspace D3 replay."""
    distinct = list(dict.fromkeys(root_ids))
    if not distinct:
        return 0
    async with database.transaction() as session:
        result = await session.execute(
            update(source_records)
            .where(source_records.c.root_session_id.in_(distinct))
            .values(parser_version=None),
        )
    return int(cast(CursorResult[Any], result).rowcount or 0)


async def latest_sync_batch(database: Database) -> SyncBatchSnapshot | None:
    """Return the latest durable replay batch without exposing payload data."""
    async with database.session() as session:
        row = (
            (
                await session.execute(
                    select(sync_runs).order_by(sync_runs.c.started_at.desc()).limit(1),
                )
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        return None
    return _batch_snapshot(dict(row))


def _batch_snapshot(row: Mapping[str, object]) -> SyncBatchSnapshot:
    """Project one sync audit row without exposing arbitrary payload fields."""
    errors = tuple(
        dict(item)
        for item in cast(list[dict[str, object]], row["errors"])
        if isinstance(item, Mapping)
    )
    finished_at = row["finished_at"]
    return SyncBatchSnapshot(
        sync_run_id=str(row["id"]),
        status=str(row["status"]),
        started_at=as_shanghai(cast(datetime, row["started_at"])),
        finished_at=(as_shanghai(cast(datetime, finished_at)) if finished_at is not None else None),
        imported=int(cast(int, row["imported"])),
        skipped=int(cast(int, row["skipped"])),
        errors=errors,
    )


async def read_sync_status_snapshot(
    database: Database,
    parser_versions: Mapping[str, int],
) -> SyncStatusSnapshot:
    """Read all acquisition status facts through one consistent DB transaction."""
    async with database.session() as session:
        pending = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(_cursor_join())
                    .where(_pending_condition(parser_versions)),
                )
            ).scalar_one(),
        )
        processed = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(_cursor_join())
                    .where(_processed_condition(parser_versions)),
                )
            ).scalar_one(),
        )
        waived = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(_cursor_join())
                    .where(_waived_condition(parser_versions)),
                )
            ).scalar_one(),
        )
        active_row = (
            (
                await session.execute(
                    select(job_runs)
                    .where(
                        job_runs.c.kind == "sync",
                        job_runs.c.status.in_(("queued", "running")),
                    )
                    .order_by(job_runs.c.created_at.desc())
                    .limit(1),
                )
            )
            .mappings()
            .one_or_none()
        )
        active = record_from_row(active_row) if active_row else None
        if active is not None and active.ref_id:
            batch_row = (
                (
                    await session.execute(
                        select(sync_runs).where(sync_runs.c.id == active.ref_id),
                    )
                )
                .mappings()
                .one_or_none()
            )
        else:
            batch_row = (
                (
                    await session.execute(
                        select(sync_runs).order_by(sync_runs.c.started_at.desc()).limit(1),
                    )
                )
                .mappings()
                .one_or_none()
            )
    return SyncStatusSnapshot(
        pending=pending,
        processed=processed,
        waived=waived,
        active_job=active,
        batch=_batch_snapshot(dict(batch_row)) if batch_row else None,
    )


async def create_sync_run(
    database: Database,
    *,
    sync_run_id: str,
    source_type: str,
    started_at: datetime,
    records_total: int,
) -> None:
    """Create one running replay audit row."""
    async with database.transaction() as session:
        await session.execute(
            sync_runs.insert().values(
                id=sync_run_id,
                source_type=source_type,
                started_at=as_shanghai(started_at),
                finished_at=None,
                status="running",
                records_total=records_total,
                records_done=0,
                imported=0,
                skipped=0,
                errors=[],
            ),
        )


async def finish_sync_run(
    database: Database,
    *,
    sync_run_id: str,
    finished_at: datetime,
    records_done: int,
    imported: int,
    skipped: int,
    errors: list[dict[str, object]],
) -> None:
    """Finalize one replay audit row without hiding recoverable errors."""
    async with database.transaction() as session:
        await session.execute(
            sync_runs.update()
            .where(sync_runs.c.id == sync_run_id)
            .values(
                finished_at=as_shanghai(finished_at),
                status="completed",
                records_done=records_done,
                imported=imported,
                skipped=skipped,
                errors=errors,
            ),
        )


async def terminalize_sync_run(
    database: Database,
    *,
    sync_run_id: str,
    status: str,
    finished_at: datetime,
    code: str,
    message: str,
) -> None:
    """Finalize a running replay audit after its owning job terminates abnormally."""
    if status not in {"failed", "interrupted"}:
        return
    async with database.transaction() as session:
        row = (
            (
                await session.execute(
                    select(sync_runs.c.status, sync_runs.c.errors).where(
                        sync_runs.c.id == sync_run_id,
                    ),
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None or row["status"] != "running":
            return
        errors = list(row["errors"]) if isinstance(row["errors"], list) else []
        issue = {
            "sessionId": "sync",
            "agentId": "sync",
            "lineNo": 0,
            "code": code,
            "message": message,
        }
        if not any(item.get("code") == code for item in errors if isinstance(item, dict)):
            errors.append(issue)
        await session.execute(
            sync_runs.update()
            .where(sync_runs.c.id == sync_run_id, sync_runs.c.status == "running")
            .values(
                finished_at=as_shanghai(finished_at),
                status=status,
                errors=errors,
            ),
        )


def _turn_id(root_session_id: str, seq: int) -> str:
    """Derive a stable public user-turn id from its root-local sequence."""
    digest = hashlib.sha256(f"{root_session_id}\0{seq}".encode()).hexdigest()[:31]
    return f"turn_{digest}"


def _json_value(value: object) -> object:
    """Thaw immutable provider metadata into a JSON-serializable value."""
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    return value


async def _ensure_sources(
    session: AsyncSession,
    payloads: tuple[RootPayload, ...],
    *,
    discovered_at: datetime,
) -> dict[tuple[str, str, str], int]:
    """Create missing source cursors and return the complete identity map."""
    for payload in payloads:
        if payload.source_id is not None:
            continue
        await session.execute(
            source_records.insert().values(
                runtime_key=payload.runtime_key,
                root_session_id=payload.root_session_id,
                agent_id=payload.agent_id,
                kind=payload.agent_kind,
                source_type=payload.source_type,
                line_count=payload.line_count,
                received_at=as_shanghai(discovered_at),
                processed_at=None,
                processed_hash=None,
                parser_version=None,
                last_sync_run_id=None,
            ),
        )
    rows = (
        await session.execute(
            select(
                source_records.c.id,
                source_records.c.runtime_key,
                source_records.c.root_session_id,
                source_records.c.agent_id,
            ).where(
                source_records.c.runtime_key == payloads[0].runtime_key,
                source_records.c.root_session_id == payloads[0].root_session_id,
            ),
        )
    ).all()
    return {
        (str(runtime_key), str(root), str(agent)): int(str(source_id))
        for source_id, runtime_key, root, agent in rows
    }


async def _delete_root_tree(session: AsyncSession, root_session_id: str) -> None:
    """Delete one root in foreign-key-safe order."""
    root_agent_ids = select(agents.c.id).where(
        agents.c.root_session_id == root_session_id,
    )
    await session.execute(
        delete(agent_events).where(agent_events.c.agent_id.in_(root_agent_ids)),
    )
    await session.execute(delete(agents).where(agents.c.root_session_id == root_session_id))
    await session.execute(
        delete(user_turns).where(user_turns.c.root_session_id == root_session_id),
    )
    await session.execute(
        delete(session_families).where(session_families.c.id == root_session_id),
    )


async def replace_normalized_root(
    database: Database,
    *,
    tree: AssembledSessionTree,
    payloads: tuple[RootPayload, ...],
    pending_agent_ids: frozenset[str],
    parser_version: int,
    sync_run_id: str,
    completed_at: datetime,
) -> None:
    """Replace one root's canonical rows and advance all current source cursors."""
    if not payloads:
        raise ValueError("root payloads must not be empty")
    if tree.started_at is None or tree.ended_at is None:
        raise ValueError("assembled root must have session timestamps")
    started_at = tree.started_at
    ended_at = tree.ended_at
    async with database.transaction() as session:
        source_ids = await _ensure_sources(
            session,
            payloads,
            discovered_at=completed_at,
        )
        await _delete_root_tree(session, tree.id)
        source_rows = (
            (
                await session.execute(
                    select(source_records).where(
                        source_records.c.runtime_key == tree.runtime_key,
                        source_records.c.root_session_id == tree.id,
                    ),
                )
            )
            .mappings()
            .all()
        )
        imported_at = min(as_shanghai(cast(datetime, row["received_at"])) for row in source_rows)
        main_node = next(node for node in tree.nodes if node.kind == "main")
        source_type = next(
            payload.source_type for payload in payloads if payload.agent_id == main_node.id
        )
        await session.execute(
            session_families.insert().values(
                id=tree.id,
                runtime_key=tree.runtime_key,
                short_title=tree.short_title,
                title=tree.title,
                search_text=tree.search_text,
                repo_name=tree.repo_name[:255],
                project_path=tree.root_metadata.cwd or "",
                git_branch=tree.root_metadata.git_branch,
                cli_version=tree.root_metadata.cli_version,
                entrypoint=tree.root_metadata.entrypoint,
                model=tree.model,
                models=list(tree.models),
                started_at=started_at,
                ended_at=ended_at,
                duration_seconds=max(
                    0,
                    int((ended_at - started_at).total_seconds()),
                ),
                status=tree.status,
                execution_outcome=tree.execution_outcome,
                end_reason=tree.end_reason,
                skill_names=list(tree.skill_names),
                user_turns_count=tree.user_turns_count,
                messages_count=tree.messages_count,
                tools_count=tree.tools_count,
                errors_count=tree.errors_count,
                agents_count=tree.agents_count,
                tokens_total=tree.tokens_total,
                source_type=source_type,
                main_record_id=source_ids[(tree.runtime_key, tree.id, main_node.id)],
                imported_at=imported_at,
                updated_at=as_shanghai(completed_at),
            ),
        )
        for node in tree.nodes:
            await session.execute(
                agents.insert().values(
                    id=node.id,
                    runtime_key=tree.runtime_key,
                    root_session_id=tree.id,
                    parent_agent_id=node.parent_agent_id,
                    kind=node.kind,
                    agent_type=node.agent_type,
                    task_kind=node.task_kind,
                    team_name=node.team_name,
                    name=node.name,
                    skill_name=node.skill_name,
                    model=node.model,
                    requested_model=node.requested_model,
                    execution_outcome=node.execution_outcome,
                    end_reason=node.end_reason,
                    agent_definition_hash=node.agent_definition_hash,
                    definition_source=node.definition_source,
                    description=node.description,
                    tool_use_id=node.tool_use_id,
                    spawn_depth=node.spawn_depth,
                    transcript_record_id=source_ids.get(
                        (tree.runtime_key, tree.id, node.id),
                    ),
                    lines=node.lines,
                    messages_count=node.messages_count,
                    tokens_total=node.tokens_total,
                    tools_count=node.tools_count,
                    errors_count=node.errors_count,
                    meta=_json_value(node.agent_meta),
                    sort_key=node.sort_key,
                    tree_index=node.tree_index,
                ),
            )
        for node in tree.nodes:
            for event in node.events:
                await session.execute(
                    agent_events.insert().values(
                        agent_id=node.id,
                        event_index=event.event_index,
                        line_no=event.line_no,
                        message_offset=event.message_offset,
                        kind=event.kind,
                        name=event.name,
                        object_version=event.object_version,
                        object_revision=event.object_revision,
                        definition_hash=event.definition_hash,
                        file_read_hash=event.file_read_hash,
                        read_complete=event.read_complete,
                        description=event.description,
                        tool_use_id=event.tool_use_id,
                        triggered_at=event.triggered_at,
                        relation_confidence=event.relation_confidence,
                        document_id=event.document_id,
                        document_revision=event.document_revision,
                        source_path=event.source_path,
                        retrieval_kind=event.retrieval_kind,
                        retrieval_scope=event.retrieval_scope,
                    ),
                )
        for turn in tree.user_turns:
            await session.execute(
                user_turns.insert().values(
                    id=_turn_id(tree.id, turn.seq),
                    root_session_id=tree.id,
                    seq=turn.seq,
                    prompt_text=turn.prompt_text,
                    started_at=turn.started_at,
                    line_no=turn.line_no,
                    message_offset=turn.message_offset,
                ),
            )
        for payload in payloads:
            if payload.agent_id not in pending_agent_ids:
                continue
            await session.execute(
                source_records.update()
                .where(
                    source_records.c.runtime_key == payload.runtime_key,
                    source_records.c.root_session_id == tree.id,
                    source_records.c.agent_id == payload.agent_id,
                )
                .values(
                    kind=payload.agent_kind,
                    source_type=payload.source_type,
                    line_count=payload.line_count,
                    processed_at=as_shanghai(completed_at),
                    processed_hash=payload.content_hash,
                    parser_version=parser_version,
                    version_waived=None,
                    last_sync_run_id=sync_run_id,
                ),
            )
