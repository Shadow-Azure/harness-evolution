"""Associate run candidates and probes with their evolution object and member.

The rename keeps ``evolution_targets.id`` as the evolution object id; no table is
added or renamed. The two cross-object member/object unique constraints are
removed so one member can belong to multiple evolution objects, while the
per-object constraints stay. New association columns are nullable for one
compatibility window and are backfilled only from the run that produced the row.

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-02
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy import inspect

from alembic import op

revision: str = "0042"
down_revision: str | None = "0041"
branch_labels: str | None = None
depends_on: str | None = None

RUNS = "evolution_runs"
RUN_TARGETS = "evolution_run_targets"
CANDIDATES = "evolution_run_candidates"
PROBES = "probe_reports"
TARGETS = "evolution_targets"
MEMBERS = "evolution_target_members"
BINDINGS = "attribution_skill_bindings"

RUN_OBJECT_INDEX = "ix_evolution_runs_evolution_object"
LEGACY_RUN_OBJECT_INDEX = "ix_evolution_runs_target_config"
CANDIDATE_OBJECT_INDEX = "ix_evolution_run_candidates_evolution_object"
PROBE_OBJECT_INDEX = "ix_probe_reports_evolution_object"

_CROSS_OBJECT_UNIQUES = (
    (TARGETS, "uq_evolution_targets_workspace_object"),
    (MEMBERS, "uq_evolution_target_members_workspace_object"),
)


def _has_table(bind: object, table: str) -> bool:
    """Return whether the named table exists on the current connection."""
    return inspect(bind).has_table(table)


def _columns(bind: object, table: str) -> set[str]:
    """Return the reflected column names of an existing table."""
    return {str(column["name"]) for column in inspect(bind).get_columns(table)}


def _indexes(bind: object, table: str) -> set[str]:
    """Return the reflected index names of an existing table."""
    return {
        str(index["name"])
        for index in inspect(bind).get_indexes(table)
        if index["name"] is not None
    }


def _unique_names(bind: object, table: str) -> set[str]:
    """Return the reflected unique constraint names of an existing table."""
    return {
        str(constraint["name"])
        for constraint in inspect(bind).get_unique_constraints(table)
        if constraint["name"] is not None
    }


def _rename_column(bind: object, table: str, old: str, new: str) -> None:
    """Rename one object FK column in a dialect-aware way."""
    columns = _columns(bind, table)
    if new in columns or old not in columns:
        return
    if bind.dialect.name == "mysql":  # type: ignore[attr-defined]
        op.alter_column(
            table,
            old,
            new_column_name=new,
            existing_type=sa.String(36),
            existing_nullable=True,
        )
        return
    op.execute(sa.text(f'ALTER TABLE "{table}" RENAME COLUMN "{old}" TO "{new}"'))


def _add_column(bind: object, table: str, name: str) -> None:
    """Add one nullable association column when the table lacks it."""
    if not _has_table(bind, table) or name in _columns(bind, table):
        return
    with op.batch_alter_table(table) as batch_op:
        batch_op.add_column(sa.Column(name, sa.String(36), nullable=True))


def _create_index(bind: object, table: str, name: str, columns: list[str]) -> None:
    """Create one association index when the table lacks it."""
    if not _has_table(bind, table) or name in _indexes(bind, table):
        return
    op.create_index(name, table, columns, unique=False)


def _drop_index(bind: object, table: str, name: str) -> None:
    """Drop one index when it exists."""
    if not _has_table(bind, table) or name not in _indexes(bind, table):
        return
    op.drop_index(name, table_name=table)


def _drop_column(bind: object, table: str, name: str) -> None:
    """Drop one column without rebuilding a table other rows reference."""
    if not _has_table(bind, table) or name not in _columns(bind, table):
        return
    if bind.dialect.name == "mysql":  # type: ignore[attr-defined]
        op.drop_column(table, name)
        return
    op.execute(sa.text(f'ALTER TABLE "{table}" DROP COLUMN "{name}"'))


def _drop_cross_object_uniques(bind: object) -> None:
    """Drop the two cross-object unique constraints.

    SQLite cannot drop a table constraint in place, so it rebuilds the parent
    table. Children referencing ``evolution_targets`` would cascade or null out
    during that rebuild, so their rows and object references are copied aside
    and restored afterwards.
    """
    if bind.dialect.name != "sqlite":  # type: ignore[attr-defined]
        for table, name in _CROSS_OBJECT_UNIQUES:
            if _has_table(bind, table) and name in _unique_names(bind, table):
                op.drop_constraint(name, table, type_="unique")
        return

    _backup_target_children(bind)
    try:
        if _has_table(bind, TARGETS) and (
            "uq_evolution_targets_workspace_object" in _unique_names(bind, TARGETS)
        ):
            with op.batch_alter_table(TARGETS, recreate="always") as batch_op:
                batch_op.drop_constraint(
                    "uq_evolution_targets_workspace_object",
                    type_="unique",
                )
        if _has_table(bind, MEMBERS) and (
            "uq_evolution_target_members_workspace_object" in _unique_names(bind, MEMBERS)
        ):
            with op.batch_alter_table(MEMBERS, recreate="always") as batch_op:
                batch_op.drop_constraint(
                    "uq_evolution_target_members_workspace_object",
                    type_="unique",
                )
    finally:
        _restore_target_children(bind)


def _backup_target_children(bind: object) -> None:
    """Copy every child row/reference a SQLite target rebuild would destroy."""
    for table in (MEMBERS, BINDINGS):
        if not _has_table(bind, table):
            continue
        backup = f"_0042_backup_{table}"
        if _has_table(bind, backup):
            continue
        bind.execute(sa.text(f'CREATE TABLE "{backup}" AS SELECT * FROM "{table}"'))  # noqa: S608
    for table in (RUNS, RUN_TARGETS):
        if not _has_table(bind, table):
            continue
        backup = f"_0042_backup_{table}"
        if _has_table(bind, backup):
            continue
        bind.execute(
            sa.text(
                f'CREATE TABLE "{backup}" AS SELECT id, evolution_object_id FROM "{table}"',  # noqa: S608
            ),
        )


def _restore_target_children(bind: object) -> None:
    """Restore child rows/references after a SQLite target rebuild."""
    for table in (RUN_TARGETS, RUNS):
        backup = f"_0042_backup_{table}"
        if not _has_table(bind, backup):
            continue
        bind.execute(
            sa.text(
                f'UPDATE "{table}" SET evolution_object_id = ('  # noqa: S608
                f'SELECT backup.evolution_object_id FROM "{backup}" AS backup '
                f'WHERE backup.id = "{table}".id) '
                f'WHERE id IN (SELECT id FROM "{backup}")',
            ),
        )
    for table in (MEMBERS, BINDINGS):
        backup = f"_0042_backup_{table}"
        if not _has_table(bind, backup):
            continue
        bind.execute(sa.text(f'DELETE FROM "{table}"'))  # noqa: S608
        bind.execute(sa.text(f'INSERT INTO "{table}" SELECT * FROM "{backup}"'))  # noqa: S608
    for table in (MEMBERS, BINDINGS, RUNS, RUN_TARGETS):
        backup = f"_0042_backup_{table}"
        if _has_table(bind, backup):
            bind.execute(sa.text(f'DROP TABLE "{backup}"'))


def _backfill_candidate_ownership(bind: object) -> None:
    """Copy the owning evolution object and member from the candidate's run."""
    if not _has_table(bind, CANDIDATES):
        return
    bind.execute(
        sa.text(
            f"UPDATE {CANDIDATES} SET evolution_object_id = ("  # noqa: S608
            f"SELECT r.evolution_object_id FROM {RUNS} r "
            f"WHERE r.id = {CANDIDATES}.run_id) "
            "WHERE evolution_object_id IS NULL",
        ),
    )
    bind.execute(
        sa.text(
            f"UPDATE {CANDIDATES} SET member_id = ("  # noqa: S608
            f"SELECT rt.member_id FROM {RUN_TARGETS} rt "
            f"WHERE rt.run_id = {CANDIDATES}.run_id "
            f"AND rt.object_type = {CANDIDATES}.object_type "
            f"AND rt.object_name = {CANDIDATES}.object_name "
            "LIMIT 1) "
            "WHERE member_id IS NULL AND evolution_object_id IS NOT NULL",
        ),
    )


def _backfill_probe_ownership(bind: object) -> None:
    """Copy the owning evolution object and member from the probe's origin run."""
    if not _has_table(bind, PROBES):
        return
    bind.execute(
        sa.text(
            f"UPDATE {PROBES} SET evolution_object_id = ("  # noqa: S608
            f"SELECT r.evolution_object_id FROM {RUNS} r "
            f"WHERE r.id = {PROBES}.created_run_id) "
            "WHERE created_run_id IS NOT NULL AND evolution_object_id IS NULL",
        ),
    )
    bind.execute(
        sa.text(
            f"UPDATE {PROBES} SET member_id = ("  # noqa: S608
            f"SELECT rt.member_id FROM {RUN_TARGETS} rt "
            f"WHERE rt.run_id = {PROBES}.created_run_id "
            f"AND rt.object_type = {PROBES}.probe_type "
            f"AND rt.object_name = {PROBES}.probe_object "
            "LIMIT 1) "
            "WHERE member_id IS NULL AND evolution_object_id IS NOT NULL",
        ),
    )
    bind.execute(
        sa.text(
            f"UPDATE {PROBES} SET member_id = ("  # noqa: S608
            f"SELECT c.member_id FROM {CANDIDATES} c "
            f"WHERE c.probe_id = {PROBES}.probe_id AND c.member_id IS NOT NULL "
            "LIMIT 1) "
            "WHERE member_id IS NULL AND evolution_object_id IS NOT NULL",
        ),
    )


def upgrade() -> None:
    """Rename object FK columns, add ownership columns, and backfill history."""
    bind = op.get_bind()
    _rename_column(bind, RUNS, "target_config_id", "evolution_object_id")
    _create_index(bind, RUNS, RUN_OBJECT_INDEX, ["evolution_object_id"])
    _drop_index(bind, RUNS, LEGACY_RUN_OBJECT_INDEX)
    _rename_column(bind, RUN_TARGETS, "target_config_id", "evolution_object_id")
    _drop_cross_object_uniques(bind)
    for table in (CANDIDATES, PROBES):
        _add_column(bind, table, "evolution_object_id")
        _add_column(bind, table, "member_id")
    _backfill_candidate_ownership(bind)
    _backfill_probe_ownership(bind)
    _create_index(
        bind,
        CANDIDATES,
        CANDIDATE_OBJECT_INDEX,
        ["evolution_object_id", "bad_case_id"],
    )
    _create_index(
        bind,
        PROBES,
        PROBE_OBJECT_INDEX,
        ["evolution_object_id", "member_id"],
    )


def downgrade() -> None:
    """Restore the legacy column names without re-adding cross-object uniqueness.

    The two cross-object unique constraints are intentionally not restored:
    multiple rows may already share one member or object after this revision,
    so re-adding them could fail or force a destructive dedupe.
    """
    bind = op.get_bind()
    _drop_index(bind, CANDIDATES, CANDIDATE_OBJECT_INDEX)
    _drop_index(bind, PROBES, PROBE_OBJECT_INDEX)
    _drop_column(bind, CANDIDATES, "member_id")
    _drop_column(bind, CANDIDATES, "evolution_object_id")
    _drop_column(bind, PROBES, "member_id")
    _drop_column(bind, PROBES, "evolution_object_id")
    _rename_column(bind, RUN_TARGETS, "evolution_object_id", "target_config_id")
    _rename_column(bind, RUNS, "evolution_object_id", "target_config_id")
    _drop_index(bind, RUNS, RUN_OBJECT_INDEX)
    _create_index(bind, RUNS, LEGACY_RUN_OBJECT_INDEX, ["target_config_id"])
