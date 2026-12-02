"""Seed ``trajectory_payloads`` index rows without raw bytes (#701).

Since the ``payload`` column is dropped, tests seed content behind a
``local_file`` locator that points at a per-process temporary file, or pass an
explicit ``locator`` for upstream-resolvable rows. Reads go through
``tests.support.root_payloads`` / ``DbSeededFakeStore``.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.domain import trajectory_payloads
from app.service.acquisition.payload_store import (
    LocalFileLocator,
    SourceLocator,
    local_file_locator,
    locator_document,
)

# Per-process directory so pytest-xdist workers never share seed files.
_SEED_ROOT = Path(tempfile.gettempdir()) / f"he-seed-payloads-{os.getpid()}"


def _content_path(root_session_id: str, agent_id: str) -> Path:
    """Return the temporary file holding one seeded agent's raw content."""
    path = _SEED_ROOT / f"{root_session_id}-{agent_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def overwrite_seeded_content(root_session_id: str, agent_id: str, content: str) -> str:
    """Rewrite one seeded agent's file and return the new content hash."""
    path = _content_path(root_session_id, agent_id)
    path.write_text(content, encoding="utf-8")
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class SeedPayloadValues:
    """One index-row document ready to insert into ``trajectory_payloads``."""

    values: dict[str, object]
    content_hash: str
    line_count: int


def seed_payload_values(
    *,
    runtime_key: str = "claude-code",
    root_session_id: str,
    agent_id: str,
    agent_kind: str,
    content: str,
    agent_meta: Mapping[str, object] | None = None,
    source_type: str = "script",
    updated_at: datetime | None = None,
    locator: SourceLocator | None = None,
    omit_locator: bool = False,
) -> SeedPayloadValues:
    """Build one index-row document; content lands in a temporary file.

    ``omit_locator=True`` reproduces the legacy pre-backfill state where
    ``source_locator`` is NULL (only tests need this).
    """
    content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
    line_count = len(content.splitlines())
    document: dict[str, object] | None
    if omit_locator:
        document = None
    elif locator is not None:
        document = locator_document(locator)
    else:
        path = _content_path(root_session_id, agent_id)
        path.write_text(content, encoding="utf-8")
        file_locator: LocalFileLocator = local_file_locator(path)
        document = locator_document(file_locator)
    values: dict[str, object] = {
        "runtime_key": runtime_key,
        "root_session_id": root_session_id,
        "agent_id": agent_id,
        "agent_kind": agent_kind,
        "agent_meta": agent_meta,
        "content_hash": content_hash,
        "line_count": line_count,
        "source_type": source_type,
        "updated_at": updated_at if updated_at is not None else datetime.now(UTC),
    }
    if not omit_locator:
        # Omit the key instead of binding None: a JSON column binds None as
        # the JSON literal `null`, which the NULL-based backfill cannot see.
        values["source_locator"] = document
    return SeedPayloadValues(
        values=values,
        content_hash=content_hash,
        line_count=line_count,
    )


async def seed_payload(
    session: AsyncSession,
    *,
    runtime_key: str = "claude-code",
    root_session_id: str,
    agent_id: str,
    agent_kind: str,
    content: str,
    agent_meta: Mapping[str, object] | None = None,
    source_type: str = "script",
    updated_at: datetime | None = None,
    locator: SourceLocator | None = None,
    omit_locator: bool = False,
) -> str:
    """Insert one index row and return the content hash."""
    seeded = seed_payload_values(
        runtime_key=runtime_key,
        root_session_id=root_session_id,
        agent_id=agent_id,
        agent_kind=agent_kind,
        content=content,
        agent_meta=agent_meta,
        source_type=source_type,
        updated_at=updated_at,
        locator=locator,
        omit_locator=omit_locator,
    )
    await session.execute(insert(trajectory_payloads).values(**seeded.values))
    return seeded.content_hash
