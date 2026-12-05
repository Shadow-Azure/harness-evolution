"""Persist trace-side prefix fingerprints and frozen run-member template blocks.

Issue #820 aligns an injected Skill or Agent definition with a template that
carries an argument placeholder. Two nullable JSON columns carry the structure:

* ``agent_events.body_fingerprints`` stores the per-line 61-bit prefix
  fingerprints of every Skill injection and Agent definition a trace recorded.
  Rows written before this revision stay ``NULL`` until the parser bump replays
  them; the matcher treats ``NULL`` as the legacy candidate-set path.
* ``evolution_run_targets.blocks`` freezes the ordered template blocks of a run
  member at admission time, so later edits to the template file never change the
  blocks a running member was launched with. ``has_separator`` records whether
  that template carried the placeholder (a separator-less template keeps the
  exact whole-body match semantics).

Revision ID: 0046
Revises: 0045
Create Date: 2026-12-05
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy import inspect

from alembic import op

revision: str = "0046"
down_revision: str | None = "0045"
branch_labels: str | None = None
depends_on: str | None = None

AGENT_EVENTS = "agent_events"
RUN_TARGETS = "evolution_run_targets"

NEW_COLUMNS: tuple[tuple[str, str], ...] = (
    (AGENT_EVENTS, "body_fingerprints"),
    (RUN_TARGETS, "blocks"),
    (RUN_TARGETS, "has_separator"),
)


def _has_table(bind: object, table: str) -> bool:
    """Return whether the named table exists on the current connection."""
    return inspect(bind).has_table(table)


def _columns(bind: object, table: str) -> set[str]:
    """Return the reflected column names of an existing table."""
    return {str(column["name"]) for column in inspect(bind).get_columns(table)}


def upgrade() -> None:
    """Add the nullable fingerprint, block, and separator-flag columns."""
    bind = op.get_bind()
    for table, column in NEW_COLUMNS:
        if _has_table(bind, table) and column not in _columns(bind, table):
            with op.batch_alter_table(table) as batch_op:
                if column == "has_separator":
                    batch_op.add_column(
                        sa.Column(column, sa.Boolean(), nullable=False, server_default=sa.false()),
                    )
                else:
                    batch_op.add_column(sa.Column(column, sa.JSON(), nullable=True))


def downgrade() -> None:
    """Drop the fingerprint and template-block columns."""
    bind = op.get_bind()
    for table, column in NEW_COLUMNS:
        if _has_table(bind, table) and column in _columns(bind, table):
            if bind.dialect.name == "mysql":  # type: ignore[attr-defined]
                op.drop_column(table, column)
            else:
                op.execute(sa.text(f'ALTER TABLE "{table}" DROP COLUMN "{column}"'))
