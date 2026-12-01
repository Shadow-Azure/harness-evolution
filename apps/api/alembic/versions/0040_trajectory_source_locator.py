"""Add the trajectory payload source locator for on-demand refetching.

Revision ID: 0040
Revises: 0039
Create Date: 2026-12-01
"""

import sqlalchemy as sa
from sqlalchemy import inspect

from alembic import op

revision: str = "0040"
down_revision: str | None = "0039"
branch_labels: str | None = None
depends_on: str | None = None


def _existing_columns(bind: object, table: str) -> set[str]:
    """Return the reflected column names of an existing table."""
    return {str(column["name"]) for column in inspect(bind).get_columns(table)}


def upgrade() -> None:
    """Add the nullable locator column; legacy rows stay NULL until backfill."""
    bind = op.get_bind()
    if not inspect(bind).has_table("trajectory_payloads"):
        return
    if "source_locator" in _existing_columns(bind, "trajectory_payloads"):
        return
    with op.batch_alter_table("trajectory_payloads") as batch_op:
        batch_op.add_column(sa.Column("source_locator", sa.JSON(), nullable=True))


def downgrade() -> None:
    """Drop the locator column together with the refetch capability."""
    bind = op.get_bind()
    if not inspect(bind).has_table("trajectory_payloads"):
        return
    if "source_locator" not in _existing_columns(bind, "trajectory_payloads"):
        return
    with op.batch_alter_table("trajectory_payloads") as batch_op:
        batch_op.drop_column("source_locator")
