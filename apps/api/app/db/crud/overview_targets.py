"""Batched read-only queries behind the evolution-target overview endpoints.

The service evaluates potential through the shared M10 matcher; this module only
supplies the facts that projection needs: window cases (with their display
titles), observed object versions, and attribution links for the potential case
ids. Every query is pinned to one workspace, so a broad identifier set can never
mix rows from another space. Nothing in this module writes.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import cast

from sqlalchemy import or_, select

from app.db.base import Database
from app.db.crud.read_scope import WorkspaceReadScope
from app.db.models.domain import (
    agent_events,
    agents,
    bad_case_analysis,
    bad_cases,
    probe_reports,
)
from app.db.models.evolution import evolution_runs
from app.utils.definition import parse_fingerprints
from app.utils.time import as_shanghai

_QUERY_CHUNK = 500


def _chunks(values: Sequence[str], size: int = _QUERY_CHUNK) -> Iterator[tuple[str, ...]]:
    """Yield stable identifier chunks so one IN predicate stays bounded."""
    for start in range(0, len(values), size):
        yield tuple(values[start : start + size])


def _fingerprints(value: object) -> tuple[str, ...] | None:
    """Return the stored prefix fingerprints of one event, or ``None``.

    Args:
        value: JSON-decoded ``agent_events.body_fingerprints`` column.

    Returns:
        The stored hex strings as a tuple, or ``None`` for a legacy ``NULL``
        row or a malformed value.
    """
    if parse_fingerprints(value) is None:
        return None
    return tuple(str(item) for item in cast(Sequence[object], value))


@dataclass(frozen=True, slots=True)
class WindowCaseFact:
    """One reported case inside the overview window and its display facts."""

    bad_case_id: str
    session_id: str
    bad_case_type: str
    source: str
    title: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ObjectVersionRecord:
    """One object trigger's persisted version and revision identities."""

    object_version: str | None
    object_revision: str | None


@dataclass(frozen=True, slots=True)
class ObjectVersionEventRecord:
    """One object trigger event with the identity the matcher aligns by.

    Unlike :class:`ObjectVersionRecord` this is one row per event, never
    deduplicated: the overview counts how many instances fell into each version
    bucket, so repeated identical triggers have to stay distinguishable.
    """

    object_version: str | None
    object_revision: str | None
    definition_hash: str | None
    body_fingerprints: tuple[str, ...] | None


@dataclass(frozen=True, slots=True)
class TargetRunVersionRecord:
    """One run's version evidence: selected ref, resolved revision, and commit."""

    target_version: str | None
    target_revision: str | None
    base_commit: str | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class AttributionLinkRecord:
    """One case-to-probe link reduced to what the target overview displays."""

    bad_case_id: str
    attribution_id: str
    object_version: str | None
    conclusion: str
    category: str | None
    created_at: datetime
    updated_at: datetime
    report_schema_version: str | None = None


class TargetOverviewRepository:
    """Read the case, version, and attribution facts for one workspace at a time."""

    def __init__(self, database: Database) -> None:
        """Bind this read-only repository to the application database."""
        self._database = database

    async def list_window_cases(
        self,
        *,
        workspace_id: str,
        window_start: datetime,
        window_end: datetime,
    ) -> tuple[WindowCaseFact, ...]:
        """Return self/discovery cases in ``[start, end)`` with their titles.

        The type predicate matches the shared overview and matcher definition:
        legacy catalog-sync rows outside self/discovery never enter any target
        aggregate, so potential and its three states stay on the same denominator.
        """
        statement = (
            select(
                bad_cases.c.bad_case_id,
                bad_cases.c.bad_case_session_id,
                bad_cases.c.bad_case_type,
                bad_cases.c.object_name,
                bad_cases.c.title,
                bad_cases.c.created_at,
            )
            .where(
                WorkspaceReadScope.for_workspace(workspace_id).case_condition(),
                bad_cases.c.created_at >= window_start,
                bad_cases.c.created_at < window_end,
                bad_cases.c.bad_case_type.in_(("self", "discovery")),
            )
            .order_by(bad_cases.c.created_at, bad_cases.c.bad_case_id)
        )
        async with self._database.session() as session:
            rows = (await session.execute(statement)).mappings().all()
        return tuple(
            WindowCaseFact(
                bad_case_id=str(row["bad_case_id"]),
                session_id=str(row["bad_case_session_id"]),
                bad_case_type=str(row["bad_case_type"]),
                source=str(row["object_name"]),
                title=str(row["title"]),
                created_at=as_shanghai(row["created_at"]),
            )
            for row in rows
        )

    async def list_object_versions(
        self,
        session_ids: Sequence[str],
        *,
        object_type: str,
        object_name: str,
    ) -> tuple[ObjectVersionRecord, ...]:
        """Return the distinct object trigger identities of one kind/name.

        Version filtering is deliberately left to the shared matcher: this query
        returns the raw identity pair so the service can discover the versions a
        target actually appeared as, including knowledge digest revisions.
        """
        if not session_ids:
            return ()
        records: list[ObjectVersionRecord] = []
        for chunk in _chunks(tuple(dict.fromkeys(session_ids))):
            statement = (
                select(
                    agent_events.c.object_version,
                    agent_events.c.object_revision,
                )
                .select_from(agent_events)
                .join(agents, agents.c.id == agent_events.c.agent_id)
                .where(
                    agents.c.root_session_id.in_(chunk),
                    agent_events.c.kind == object_type,
                    agent_events.c.name == object_name,
                )
                .distinct()
            )
            async with self._database.session() as session:
                rows = (await session.execute(statement)).mappings().all()
            records.extend(
                ObjectVersionRecord(
                    object_version=(
                        str(row["object_version"]) if row["object_version"] is not None else None
                    ),
                    object_revision=(
                        str(row["object_revision"]) if row["object_revision"] is not None else None
                    ),
                )
                for row in rows
            )
        return tuple(records)

    async def list_object_version_events(
        self,
        session_ids: Sequence[str],
        *,
        object_type: str,
        object_name: str,
    ) -> tuple[ObjectVersionEventRecord, ...]:
        """Return every object trigger event of one kind/name with its alignment identity.

        The filter matches :meth:`list_object_versions`, but rows are never
        deduplicated: each event keeps its own ``definition_hash`` and
        ``body_fingerprints`` so the service can align it with a template and
        count the instances that fell into each version bucket.

        Args:
            session_ids: Root Sessions to scan.
            object_type: One object kind (``skill``/``agent``/...).
            object_name: One exact object name.

        Returns:
            Trigger events ordered by root, tree index, then event index.
        """
        if not session_ids:
            return ()
        records: list[ObjectVersionEventRecord] = []
        for chunk in _chunks(tuple(dict.fromkeys(session_ids))):
            statement = (
                select(
                    agent_events.c.object_version,
                    agent_events.c.object_revision,
                    agent_events.c.definition_hash,
                    agent_events.c.body_fingerprints,
                )
                .select_from(agent_events)
                .join(agents, agents.c.id == agent_events.c.agent_id)
                .where(
                    agents.c.root_session_id.in_(chunk),
                    agent_events.c.kind == object_type,
                    agent_events.c.name == object_name,
                )
                .order_by(
                    agents.c.root_session_id,
                    agents.c.tree_index,
                    agent_events.c.event_index,
                )
            )
            async with self._database.session() as session:
                rows = (await session.execute(statement)).mappings().all()
            records.extend(
                ObjectVersionEventRecord(
                    object_version=(
                        str(row["object_version"]) if row["object_version"] is not None else None
                    ),
                    object_revision=(
                        str(row["object_revision"]) if row["object_revision"] is not None else None
                    ),
                    definition_hash=(
                        str(row["definition_hash"]) if row["definition_hash"] is not None else None
                    ),
                    body_fingerprints=_fingerprints(row["body_fingerprints"]),
                )
                for row in rows
            )
        return tuple(records)

    async def list_target_runs(
        self,
        *,
        workspace_id: str,
        object_type: str,
        object_name: str,
        evolution_object_id: str | None = None,
        limit: int = 200,
    ) -> tuple[TargetRunVersionRecord, ...]:
        """Return recent runs' ref/revision/commit evidence for one target.

        Display labels need the ref a run selected and the commit its revision
        resolved to. The query is intentionally bounded and newest-first: the
        latest run wins when one revision was used from several refs. Legacy
        runs without an evolution object id stay visible to every object.
        """
        conditions = [
            evolution_runs.c.workspace_id == workspace_id,
            evolution_runs.c.target_type == object_type,
            evolution_runs.c.target_name == object_name,
        ]
        if evolution_object_id is not None:
            conditions.append(
                or_(
                    evolution_runs.c.evolution_object_id == evolution_object_id,
                    evolution_runs.c.evolution_object_id.is_(None),
                ),
            )
        statement = (
            select(
                evolution_runs.c.target_version,
                evolution_runs.c.target_revision,
                evolution_runs.c.base_commit,
                evolution_runs.c.created_at,
            )
            .where(*conditions)
            .order_by(evolution_runs.c.created_at.desc(), evolution_runs.c.id.desc())
            .limit(limit)
        )
        async with self._database.session() as session:
            rows = (await session.execute(statement)).mappings().all()
        return tuple(
            TargetRunVersionRecord(
                target_version=(
                    str(row["target_version"]) if row["target_version"] is not None else None
                ),
                target_revision=(
                    str(row["target_revision"]) if row["target_revision"] is not None else None
                ),
                base_commit=(str(row["base_commit"]) if row["base_commit"] is not None else None),
                created_at=as_shanghai(row["created_at"]),
            )
            for row in rows
        )

    async def list_attributions(
        self,
        *,
        workspace_id: str,
        object_type: str,
        object_name: str,
        case_ids: Sequence[str],
        evolution_object_id: str | None = None,
    ) -> tuple[AttributionLinkRecord, ...]:
        """Return newest-first links for one target identity and the given cases.

        Only the two product conclusions are readable here; rows with another
        stored value stay invisible so they cannot turn a potential case into an
        unexpected fourth state. Ordering is stable on ties through ``probe_id``.
        Legacy probes without an evolution object id stay visible to every
        object, matching the documented compatibility behavior.
        """
        if not case_ids:
            return ()
        records: list[AttributionLinkRecord] = []
        for chunk in _chunks(tuple(dict.fromkeys(case_ids))):
            conditions = [
                bad_case_analysis.c.bad_case_id.in_(chunk),
                probe_reports.c.workspace_id == workspace_id,
                probe_reports.c.probe_type == object_type,
                probe_reports.c.probe_object == object_name,
                probe_reports.c.conclusion.in_(("attributed", "non_target")),
            ]
            if evolution_object_id is not None:
                conditions.append(
                    or_(
                        probe_reports.c.evolution_object_id == evolution_object_id,
                        probe_reports.c.evolution_object_id.is_(None),
                    ),
                )
            statement = (
                select(
                    bad_case_analysis.c.bad_case_id,
                    probe_reports.c.probe_id,
                    probe_reports.c.object_version,
                    probe_reports.c.conclusion,
                    probe_reports.c.report_schema_version,
                    probe_reports.c.attribute_type,
                    probe_reports.c.created_at,
                    probe_reports.c.updated_at,
                )
                .select_from(
                    bad_case_analysis.join(
                        probe_reports,
                        probe_reports.c.probe_id == bad_case_analysis.c.probe_id,
                    ),
                )
                .where(*conditions)
                .order_by(
                    probe_reports.c.updated_at.desc(),
                    probe_reports.c.probe_id.desc(),
                )
            )
            async with self._database.session() as session:
                rows = (await session.execute(statement)).mappings().all()
            records.extend(
                AttributionLinkRecord(
                    bad_case_id=str(row["bad_case_id"]),
                    attribution_id=str(row["probe_id"]),
                    report_schema_version=row["report_schema_version"],
                    object_version=(
                        str(row["object_version"]) if row["object_version"] is not None else None
                    ),
                    conclusion=str(row["conclusion"]),
                    category=(
                        str(row["attribute_type"]) if row["attribute_type"] is not None else None
                    ),
                    created_at=as_shanghai(row["created_at"]),
                    updated_at=as_shanghai(row["updated_at"]),
                )
                for row in rows
            )
        return tuple(records)
