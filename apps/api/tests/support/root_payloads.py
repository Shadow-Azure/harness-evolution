"""Test-only reader for persisted raw payloads.

Production replay never touches the ``payload`` column; this module exists so
fixtures and test doubles (``DbSeededFakeStore``) can seed bytes from the
database. It must never be imported by ``app.`` code.
"""

from __future__ import annotations

from datetime import datetime
from typing import cast

from sqlalchemy import select
from sqlalchemy.sql.elements import ColumnElement

from app.db.base import Database
from app.db.crud.acquisition_replay import RootPayload
from app.db.models.domain import source_records, trajectory_payloads
from app.utils.time import as_shanghai


def _root_payload_values(row: object) -> RootPayload:
    """Project one payload and its optional source cursor."""
    values = cast(dict[str, object], row)
    metadata = values["agent_meta"]
    source_id = values.get("source_id")
    received_at = values.get("received_at")
    return RootPayload(
        runtime_key=str(values["runtime_key"]),
        root_session_id=str(values["root_session_id"]),
        agent_id=str(values["agent_id"]),
        agent_kind=str(values["agent_kind"]),
        payload=str(values["payload"]),
        agent_meta=cast(dict[str, object] | None, metadata),
        content_hash=str(values["content_hash"]),
        line_count=int(str(values["line_count"])),
        source_type=str(values["source_type"]),
        updated_at=as_shanghai(cast(datetime, values["updated_at"])),
        source_id=int(str(source_id)) if source_id is not None else None,
        received_at=(as_shanghai(cast(datetime, received_at)) if received_at is not None else None),
    )


async def list_root_payloads(
    database: Database,
    runtime_key: str,
    root_session_id: str,
    *,
    exclude_agent_ids: frozenset[str] = frozenset(),
) -> tuple[RootPayload, ...]:
    """Return every persisted payload for one runtime root, regardless of cursor."""
    conditions: list[ColumnElement[bool]] = [
        trajectory_payloads.c.runtime_key == runtime_key,
        trajectory_payloads.c.root_session_id == root_session_id,
    ]
    if exclude_agent_ids:
        conditions.append(trajectory_payloads.c.agent_id.not_in(list(exclude_agent_ids)))
    async with database.session() as session:
        rows = (
            (
                await session.execute(
                    select(
                        trajectory_payloads.c.runtime_key,
                        trajectory_payloads.c.root_session_id,
                        trajectory_payloads.c.agent_id,
                        trajectory_payloads.c.agent_kind,
                        trajectory_payloads.c.payload,
                        trajectory_payloads.c.agent_meta,
                        trajectory_payloads.c.content_hash,
                        trajectory_payloads.c.line_count,
                        trajectory_payloads.c.source_type,
                        trajectory_payloads.c.updated_at,
                        source_records.c.id.label("source_id"),
                        source_records.c.received_at,
                    )
                    .select_from(
                        trajectory_payloads.outerjoin(
                            source_records,
                            (source_records.c.runtime_key == trajectory_payloads.c.runtime_key)
                            & (
                                source_records.c.root_session_id
                                == trajectory_payloads.c.root_session_id
                            )
                            & (source_records.c.agent_id == trajectory_payloads.c.agent_id),
                        ),
                    )
                    .where(*conditions)
                    .order_by(trajectory_payloads.c.agent_id),
                )
            )
            .mappings()
            .all()
        )
    return tuple(_root_payload_values(dict(row)) for row in rows)
