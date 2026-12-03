"""Persist immutable attribution feedback and per-run clustering inputs."""

from alembic import op
from app.db.models.feedback import events, members, snapshots, votes

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in (snapshots, votes, members, events):
        table.create(op.get_bind(), checkfirst=True)


def downgrade() -> None:
    for table in (events, members, votes, snapshots):
        table.drop(op.get_bind(), checkfirst=True)
