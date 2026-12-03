"""Owned attribution snapshots, current reviews, audit events and run membership."""

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Text,
    false,
)

from app.db.models.evolution import EVOLUTION_METADATA, evolution_runs

snapshots = Table(
    "attribution_feedback_snapshots",
    EVOLUTION_METADATA,
    Column("revision", String(64), primary_key=True),
    Column("workspace_id", String(36), nullable=False),
    Column("bad_case_id", String(64), nullable=False),
    Column("evolution_object_id", String(36)),
    Column("member_id", String(36)),
    Column("probe_id", Text, nullable=False),
    Column("report_type", String(16)),
    Column("reporter", String(128)),
    Column("target", String(128), nullable=False),
    Column("skill_key", String(128)),
    Column("skill_revision", String(128)),
    Column("prompt_hash", String(128)),
    Column("record", JSON, nullable=False),
    Column("context", JSON, nullable=False),
    Index("ix_af_object_member", "workspace_id", "evolution_object_id", "member_id"),
    Index("ix_af_scene", "workspace_id", "report_type", "reporter", "target"),
    Index("ix_af_prompt", "workspace_id", "skill_key", "skill_revision", "prompt_hash"),
)
votes = Table(
    "attribution_feedback_votes",
    EVOLUTION_METADATA,
    Column("revision", ForeignKey(snapshots.c.revision), primary_key=True),
    Column("user_id", String(36), primary_key=True),
    Column("vote", String(8)),
    Column("version", Integer, nullable=False),
    Column("notes", JSON, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
    Index("ix_af_vote", "vote", "revision"),
)
events = Table(
    "attribution_feedback_events",
    EVOLUTION_METADATA,
    Column("id", String(36), primary_key=True),
    Column("workspace_id", String(36), nullable=False),
    Column("revision", ForeignKey(snapshots.c.revision)),
    Column("run_id", String(36)),
    Column("user_id", String(36), nullable=False),
    Column("action", String(16), nullable=False),
    Column("detail", JSON, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Index("ix_af_history", "revision", "user_id", "created_at"),
    Index("ix_af_run_events", "run_id", "created_at"),
)
members = Table(
    "evolution_attribution_inputs",
    EVOLUTION_METADATA,
    Column("run_id", ForeignKey(evolution_runs.c.id, ondelete="CASCADE"), primary_key=True),
    Column("bad_case_id", String(64), primary_key=True),
    Column("revision", ForeignKey(snapshots.c.revision), nullable=False),
    Column("excluded", Boolean, nullable=False, server_default=false()),
    Index("ix_af_input_revision", "run_id", "revision"),
)
