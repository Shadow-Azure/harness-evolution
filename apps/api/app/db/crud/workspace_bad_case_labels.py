"""Persistence for workspace label rules and derived badcase assignments."""

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import delete, func, insert, literal, select, update

from app.db.base import Database
from app.db.crud.name_match import binary_key
from app.db.models.domain import (
    bad_cases,
    workspace_bad_case_labels,
    workspace_bad_cases,
)
from app.db.models.workspace import workspaces
from app.utils.time import now_shanghai

CATALOG_ASSIGNMENT_SOURCE = "catalog_label"


@dataclass(frozen=True, slots=True)
class WorkspaceBadCaseLabelRecord:
    """One complete label configuration and its distinct visible case count."""

    items: tuple[str, ...]
    assigned_bad_case_count: int


@dataclass(frozen=True, slots=True)
class WorkspaceBadCaseLabelOptionRecord:
    """One distinct public catalog label and its carrying case count."""

    label: str
    count: int


class WorkspaceBadCaseLabelRepository:
    """Atomically replace label rules and their derived historical assignments."""

    def __init__(self, database: Database) -> None:
        """Bind the repository to the application database boundary."""
        self._database = database

    async def get(self, workspace_id: str) -> WorkspaceBadCaseLabelRecord:
        """Return sorted rules and the distinct assigned badcase count."""
        async with self._database.session() as session:
            labels: Sequence[str] = (
                (
                    await session.execute(
                        select(workspace_bad_case_labels.c.label)
                        .where(workspace_bad_case_labels.c.workspace_id == workspace_id)
                        .order_by(workspace_bad_case_labels.c.label),
                    )
                )
                .scalars()
                .all()
            )
            assigned_count = int(
                (
                    await session.execute(
                        select(func.count(func.distinct(workspace_bad_cases.c.bad_case_id))).where(
                            workspace_bad_cases.c.workspace_id == workspace_id,
                        ),
                    )
                ).scalar_one(),
            )
        return WorkspaceBadCaseLabelRecord(
            items=tuple(labels),
            assigned_bad_case_count=assigned_count,
        )

    async def replace(
        self,
        workspace_id: str,
        labels: Sequence[str],
    ) -> WorkspaceBadCaseLabelRecord | None:
        """Replace rules and rebuild catalog assignments in one transaction."""
        now = now_shanghai()
        async with self._database.transaction() as session:
            if self._database.dialect == "sqlite":
                # SQLite has no row locks; a no-op write takes the database
                # write lock so concurrent replacements serialize like MySQL.
                await session.execute(
                    update(workspaces)
                    .where(workspaces.c.id == workspace_id)
                    .values(updated_at=workspaces.c.updated_at),
                )
            workspace_exists = (
                await session.execute(
                    select(workspaces.c.id)
                    .where(workspaces.c.id == workspace_id)
                    .with_for_update(),
                )
            ).scalar_one_or_none()
            if workspace_exists is None:
                return None

            await session.execute(
                delete(workspace_bad_case_labels).where(
                    workspace_bad_case_labels.c.workspace_id == workspace_id,
                ),
            )
            if labels:
                await session.execute(
                    insert(workspace_bad_case_labels),
                    [
                        {
                            "workspace_id": workspace_id,
                            "label": label,
                            "created_at": now,
                            "updated_at": now,
                        }
                        for label in labels
                    ],
                )

            await session.execute(
                delete(workspace_bad_cases).where(
                    workspace_bad_cases.c.workspace_id == workspace_id,
                    workspace_bad_cases.c.assignment_source == CATALOG_ASSIGNMENT_SOURCE,
                ),
            )
            if labels:
                matching_cases = (
                    select(
                        literal(workspace_id),
                        bad_cases.c.bad_case_id,
                        literal(CATALOG_ASSIGNMENT_SOURCE),
                        bad_cases.c.catalog_label,
                        literal(now),
                    )
                    .select_from(
                        bad_cases.join(
                            workspace_bad_case_labels,
                            workspace_bad_case_labels.c.label == bad_cases.c.catalog_label,
                        ),
                    )
                    .where(workspace_bad_case_labels.c.workspace_id == workspace_id)
                )
                await session.execute(
                    insert(workspace_bad_cases).from_select(
                        [
                            "workspace_id",
                            "bad_case_id",
                            "assignment_source",
                            "label",
                            "assigned_at",
                        ],
                        matching_cases,
                    ),
                )

            assigned_count = int(
                (
                    await session.execute(
                        select(func.count(func.distinct(workspace_bad_cases.c.bad_case_id))).where(
                            workspace_bad_cases.c.workspace_id == workspace_id,
                        ),
                    )
                ).scalar_one(),
            )

        return WorkspaceBadCaseLabelRecord(
            items=tuple(labels),
            assigned_bad_case_count=assigned_count,
        )

    async def options(self) -> tuple[WorkspaceBadCaseLabelOptionRecord, ...]:
        """Return every distinct public catalog label with its case count.

        The catalog label column is a plain VARCHAR projection, so a single
        SQL aggregate stays identical across SQLite and MySQL without parsing
        JSON in the database. Grouping and ordering go through the byte-wise
        key (``binary_key``) so labels that differ only in case stay distinct
        rows under MySQL's case-insensitive collations, as the case-sensitive
        label contract requires.
        """
        async with self._database.session() as session:
            mysql = self._database.dialect == "mysql"
            key = binary_key(bad_cases.c.catalog_label, mysql=mysql)
            # ONLY_FULL_GROUP_BY rejects the bare column next to the CAST key;
            # group members are byte-identical, so min() is that exact label.
            label = func.min(bad_cases.c.catalog_label) if mysql else bad_cases.c.catalog_label
            rows = await session.execute(
                select(label, func.count().label("case_count"))
                .where(bad_cases.c.catalog_label.is_not(None))
                .group_by(key)
                .order_by(key),
            )
        return tuple(
            WorkspaceBadCaseLabelOptionRecord(label=str(row[0]), count=int(row[1])) for row in rows
        )
