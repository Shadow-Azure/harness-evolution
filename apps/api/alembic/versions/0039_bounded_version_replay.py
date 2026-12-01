"""Add the bounded replay waiver cursor and per-runtime parser version state."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy import inspect

from alembic import op

revision = "0039"
down_revision = "0038"

_PARSER_VERSION_STATE = "parser_version_state"


def _existing_columns(bind: object, table: str) -> set[str]:
    """Return the reflected column names of an existing table."""
    return {str(column["name"]) for column in inspect(bind).get_columns(table)}


def upgrade() -> None:
    """Add the independent waiver marker without backfilling old cursors.

    Skipped rows keep their old ``parser_version``; ``version_waived`` records
    that the runtime version moved past them so the UI can show the stale
    derivation honestly. A NULL marker means "not waived", which is also every
    row before this migration.
    """
    bind = op.get_bind()
    inspector = inspect(bind)
    if inspector.has_table("source_records") and (
        "version_waived" not in _existing_columns(bind, "source_records")
    ):
        op.add_column(
            "source_records",
            sa.Column("version_waived", sa.Integer(), nullable=True),
        )
    if not inspector.has_table(_PARSER_VERSION_STATE):
        op.create_table(
            _PARSER_VERSION_STATE,
            sa.Column("runtime_key", sa.String(32), nullable=False),
            sa.Column("last_version", sa.Integer(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.PrimaryKeyConstraint("runtime_key"),
        )


def downgrade() -> None:
    """Drop the waiver marker and the version state table."""
    bind = op.get_bind()
    inspector = inspect(bind)
    if inspector.has_table(_PARSER_VERSION_STATE):
        op.drop_table(_PARSER_VERSION_STATE)
    if inspector.has_table("source_records") and (
        "version_waived" in _existing_columns(bind, "source_records")
    ):
        op.drop_column("source_records", "version_waived")
