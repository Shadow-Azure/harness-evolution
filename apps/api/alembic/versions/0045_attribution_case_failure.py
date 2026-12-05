"""Persist the durable per-case attribution failure annotation.

Issue #828 keeps a failed member-level attribution visible without writing a
fake probe report or blocking the run. ``evolution_run_candidates`` carries the
sanitized failure JSON; the column stays nullable so every historical row and
successful case reads back unchanged.

Revision ID: 0045
Revises: 0044
Create Date: 2026-12-05
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy import inspect

from alembic import op

revision: str = "0045"
down_revision: str | None = "0044"
branch_labels: str | None = None
depends_on: str | None = None

CANDIDATES = "evolution_run_candidates"


def _has_table(bind: object, table: str) -> bool:
    """Return whether the named table exists on the current connection."""
    return inspect(bind).has_table(table)


def _columns(bind: object, table: str) -> set[str]:
    """Return the reflected column names of an existing table."""
    return {str(column["name"]) for column in inspect(bind).get_columns(table)}


def upgrade() -> None:
    """Add the nullable failure JSON column to run candidates."""
    bind = op.get_bind()
    if not _has_table(bind, CANDIDATES) or "attribution_failure" in _columns(bind, CANDIDATES):
        return
    with op.batch_alter_table(CANDIDATES) as batch_op:
        batch_op.add_column(sa.Column("attribution_failure", sa.JSON(), nullable=True))


def downgrade() -> None:
    """Drop the failure annotation; successful and historical rows are unaffected."""
    bind = op.get_bind()
    if not _has_table(bind, CANDIDATES) or "attribution_failure" not in _columns(bind, CANDIDATES):
        return
    if bind.dialect.name == "mysql":  # type: ignore[attr-defined]
        op.drop_column(CANDIDATES, "attribution_failure")
    else:
        op.execute(sa.text(f'ALTER TABLE "{CANDIDATES}" DROP COLUMN "attribution_failure"'))
