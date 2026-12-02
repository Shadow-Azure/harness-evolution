"""Drop the trajectory_payloads raw payload column.

Database keeps only the index row and the source locator; raw bytes are
re-fetched from upstream on demand (issue #701).

Revision ID: 0041
Revises: 0040
Create Date: 2026-12-02
"""

import sqlalchemy as sa
from sqlalchemy import inspect

from alembic import op

revision: str = "0041"
down_revision: str | None = "0040"
branch_labels: str | None = None
depends_on: str | None = None


def _existing_columns(bind: object, table: str) -> set[str]:
    """Return the reflected column names of an existing table."""
    return {str(column["name"]) for column in inspect(bind).get_columns(table)}


def upgrade() -> None:
    """Drop ``payload`` after asserting every row carries a source locator."""
    bind = op.get_bind()
    if not inspect(bind).has_table("trajectory_payloads"):
        return
    if "payload" not in _existing_columns(bind, "trajectory_payloads"):
        return
    missing = bind.execute(
        sa.text("SELECT COUNT(*) FROM trajectory_payloads WHERE source_locator IS NULL")
    ).scalar_one()
    if int(missing) > 0:
        raise RuntimeError("run backfill-locators first")
    if bind.dialect.name == "mysql":
        op.execute("ALTER TABLE trajectory_payloads DROP COLUMN payload")
    else:
        with op.batch_alter_table("trajectory_payloads") as batch_op:
            batch_op.drop_column("payload")


def downgrade() -> None:
    """Restore the column shell; raw bytes stay upstream and are not restored."""
    bind = op.get_bind()
    if not inspect(bind).has_table("trajectory_payloads"):
        return
    if "payload" in _existing_columns(bind, "trajectory_payloads"):
        return
    with op.batch_alter_table("trajectory_payloads") as batch_op:
        batch_op.add_column(
            sa.Column("payload", sa.Text(), nullable=False, server_default=sa.text("''")),
        )
