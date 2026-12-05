"""Record the member of a cluster and every report a run candidate consumed.

Issue #814 needs two persisted facts that the v2 schema does not carry:

* ``probe_clusters.member_id`` names the member a cluster belongs to. It stays
  nullable because object-level clusters and historical rows have no member.
* ``evolution_run_candidate_probes`` links a run candidate to every report the
  run consumed. A candidate can now own one report per member, while the legacy
  single ``probe_id`` pointer stays for one compatibility window.

Revision ID: 0044
Revises: 0043
Create Date: 2026-12-05
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy import inspect

from alembic import op

revision: str = "0044"
down_revision: str | None = "0043"
branch_labels: str | None = None
depends_on: str | None = None

CLUSTERS = "probe_clusters"
RUN_PROBES = "evolution_run_candidate_probes"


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


def upgrade() -> None:
    """Add the nullable cluster member and the run-report membership table."""
    bind = op.get_bind()
    if _has_table(bind, CLUSTERS) and "member_id" not in _columns(bind, CLUSTERS):
        with op.batch_alter_table(CLUSTERS) as batch_op:
            batch_op.add_column(sa.Column("member_id", sa.String(36), nullable=True))
    if _has_table(bind, RUN_PROBES):
        return
    constraints: list[object] = [
        sa.ForeignKeyConstraint(
            ["run_id"],
            ["evolution_runs.id"],
            name="fk_evolution_run_candidate_probes_run",
            ondelete="CASCADE",
        ),
    ]
    # External tables may be created later by their owner; the runtime upgrade
    # runs with bootstrap_external_tables=False, so only reference tables that
    # actually exist (same convention as migration 0006/0020).
    if _has_table(bind, "bad_cases"):
        constraints.append(
            sa.ForeignKeyConstraint(
                ["bad_case_id"],
                ["bad_cases.bad_case_id"],
                name="fk_evolution_run_candidate_probes_case",
                ondelete="CASCADE",
            ),
        )
    if _has_table(bind, "probe_reports"):
        constraints.append(
            sa.ForeignKeyConstraint(
                ["probe_id"],
                ["probe_reports.probe_id"],
                name="fk_evolution_run_candidate_probes_probe",
            ),
        )
    op.create_table(
        RUN_PROBES,
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer(), "sqlite"),
            primary_key=True,
            autoincrement=True,
        ),
        sa.Column("run_id", sa.String(36), nullable=False),
        sa.Column("bad_case_id", sa.String(64), nullable=False),
        sa.Column("probe_id", sa.String(64), nullable=False),
        sa.Column("member_id", sa.String(36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        *constraints,
        sa.UniqueConstraint(
            "run_id",
            "bad_case_id",
            "probe_id",
            name="uq_evolution_run_candidate_probes_triple",
        ),
        sa.UniqueConstraint(
            "run_id",
            "bad_case_id",
            "member_id",
            name="uq_evolution_run_candidate_probes_case_member",
        ),
    )
    op.create_index(
        "ix_evolution_run_candidate_probes_run_case",
        RUN_PROBES,
        ["run_id", "bad_case_id"],
        unique=False,
    )
    op.create_index(
        "ix_evolution_run_candidate_probes_probe",
        RUN_PROBES,
        ["probe_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop the run-report membership table and the cluster member column."""
    bind = op.get_bind()
    if _has_table(bind, RUN_PROBES):
        for name in (
            "ix_evolution_run_candidate_probes_probe",
            "ix_evolution_run_candidate_probes_run_case",
        ):
            if name in _indexes(bind, RUN_PROBES):
                op.drop_index(name, table_name=RUN_PROBES)
        op.drop_table(RUN_PROBES)
    if _has_table(bind, CLUSTERS) and "member_id" in _columns(bind, CLUSTERS):
        if bind.dialect.name == "mysql":  # type: ignore[attr-defined]
            op.drop_column(CLUSTERS, "member_id")
        else:
            op.execute(sa.text(f'ALTER TABLE "{CLUSTERS}" DROP COLUMN "member_id"'))
