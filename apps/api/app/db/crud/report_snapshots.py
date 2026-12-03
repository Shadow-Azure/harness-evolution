"""Freeze the output and its attribution context together with a run's candidate link."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import Select, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.db.models.domain import agents, bad_cases
from app.db.models.evolution import evolution_run_candidates
from app.db.models.feedback import members, snapshots

# Reusing a report changes its counters, display ref and updated_at, but never its output.
REVISION_FIELDS = (
    "workspace_id",
    "evolution_object_id",
    "member_id",
    "bad_case_id",
    "probe_id",
    "session_id",
    "probe_type",
    "probe_object",
    "object_version",
    "attribute_type",
    "conclusion",
    "confidence",
    "probe_description",
    "probe_analysis",
    "report_schema_version",
    "report_payload",
    "execution_manifest",
    "execution_manifest_hash",
    "policy_version",
    "attribution_engine",
    "analyzed_at",
    "created_run_id",
    "binding_generation",
)


def revision_of(record: Mapping[str, Any]) -> str:
    fields = [record.get(key) for key in REVISION_FIELDS]
    return hashlib.sha256(
        json.dumps(
            fields, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=_json_time
        ).encode()
    ).hexdigest()


def _json_time(value: object) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"unsupported snapshot type {type(value)}")


def _json_record(values: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: _json_time(value) if isinstance(value, datetime) else value
        for key, value in values.items()
    }


def candidate_evidence() -> Select[Any]:
    """Read trigger coordinates and the corresponding agents' tree positions together."""
    candidate = evolution_run_candidates.c
    obj, case = aliased(agents), aliased(agents)
    return (
        select(
            candidate.id,
            candidate.run_id,
            candidate.evolution_object_id,
            candidate.member_id,
            candidate.order_state,
            candidate.included,
            candidate.included_reason,
            candidate.object_trigger_agent_id,
            candidate.case_trigger_agent_id,
            candidate.object_trigger_event_index,
            candidate.case_trigger_event_index,
            candidate.object_trigger_at,
            candidate.case_trigger_at,
            obj.c.tree_index.label("object_tree_index"),
            case.c.tree_index.label("case_tree_index"),
        )
        .select_from(
            evolution_run_candidates.outerjoin(
                obj, obj.c.id == candidate.object_trigger_agent_id
            ).outerjoin(case, case.c.id == candidate.case_trigger_agent_id)
        )
        .order_by(candidate.created_at.desc(), candidate.id.desc())
        .limit(1)
    )


async def archive_report(
    session: AsyncSession,
    record: Mapping[str, Any],
    run_id: str | None = None,
    *,
    provenance: Mapping[str, Any] | None = None,
) -> str:
    revision = revision_of(record)
    dialect = session.get_bind().dialect.name
    case_id = record["bad_case_id"]
    # Preserve the evidence location and reporting object. Raw Session payloads live in the
    # existing evidence archive and do not need a second copy for every attribution revision.
    source = select(
        bad_cases.c.bad_case_id,
        bad_cases.c.bad_case_session_id,
        bad_cases.c.bad_case_type,
        bad_cases.c.object_type,
        bad_cases.c.object_name,
        bad_cases.c.object_version,
        bad_cases.c.bad_case_agent_id,
        bad_cases.c.trigger_line,
        bad_cases.c.title,
        bad_cases.c.bad_case_description,
        bad_cases.c.source,
    )
    case = (
        (await session.execute(source.where(bad_cases.c.bad_case_id == case_id)))
        .mappings()
        .one_or_none()
    )
    candidate = None
    if run_id or not provenance:
        query = candidate_evidence().where(
            evolution_run_candidates.c.bad_case_id == case_id,
            evolution_run_candidates.c.workspace_id == record["workspace_id"],
        )
        if run_id:
            query = query.where(evolution_run_candidates.c.run_id == run_id)
        else:
            query = query.where(evolution_run_candidates.c.probe_id == record["probe_id"])
        candidate = (await session.execute(query)).mappings().first()
    skill = (record.get("execution_manifest") or {}).get("skill") or {}
    origin = dict(provenance or {})
    values = dict(
        revision=revision,
        workspace_id=record["workspace_id"],
        evolution_object_id=record.get("evolution_object_id"),
        member_id=record.get("member_id"),
        bad_case_id=case_id,
        probe_id=record["probe_id"],
        target=record["probe_object"],
        report_type=case["bad_case_type"] if case else None,
        reporter=case["object_name"] if case else None,
        skill_key=skill.get("key") or record.get("attribution_skill_name"),
        skill_revision=skill.get("revision"),
        prompt_hash=origin.get("promptHash"),
        record=_json_record(record),
        context={
            "case": _json_record(dict(case)) if case else {},
            "candidate": _json_record(dict(candidate)) if candidate else {},
            "origin": origin,
        },
    )
    stmt: Any
    if dialect == "mysql":
        stmt = mysql_insert(snapshots).values(**values).on_duplicate_key_update(revision=revision)
    else:
        stmt = (
            sqlite_insert(snapshots)
            .values(**values)
            .on_conflict_do_nothing(index_elements=["revision"])
        )
    await session.execute(stmt)
    if run_id and candidate and candidate["included"]:
        link = dict(run_id=run_id, bad_case_id=case_id, revision=revision)
        if dialect == "mysql":
            await session.execute(
                mysql_insert(members).values(**link).on_duplicate_key_update(revision=revision)
            )
        else:
            await session.execute(
                sqlite_insert(members)
                .values(**link)
                .on_conflict_do_update(
                    index_elements=["run_id", "bad_case_id"], set_={"revision": revision}
                )
            )
    return revision
