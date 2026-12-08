"""Catalog label options stay byte-exact on MySQL ci collations (#866).

The label contract treats ``Review`` and ``review`` as distinct values
(``17-workspace-bad-case-label-routing.md`` §3: 匹配区分大小写), but the
``catalog_label`` column inherits the case-insensitive collation of the
database. This case migrates a temporary ``utf8mb4_unicode_ci`` database,
seeds case-variant labels, and asserts the options aggregate keeps them
apart as distinct rows with separate counts.
"""

import os
from typing import Any
from uuid import uuid4

import asyncmy
import pytest
from sqlalchemy.engine import URL, make_url

from app.config import DatabaseDialect, Settings
from app.db.crud.workspace_bad_case_labels import WorkspaceBadCaseLabelRepository
from app.db.factory import create_database
from app.db.migrate import upgrade_database
from tests.m10_02_potential_support import NOW, seed_case, seed_session, seed_workspace

pytestmark = pytest.mark.mysql

LABELS = (("Review", 2), ("review", 1))


def _server_url() -> URL:
    """Return the configured MySQL server URL or skip the case."""
    url = os.environ.get("HE_DB_URL", "")
    if not url.startswith("mysql+asyncmy://"):
        if os.environ.get("HE_REQUIRE_MYSQL") == "1":
            pytest.fail("HE_DB_URL must point to MySQL when HE_REQUIRE_MYSQL=1")
        pytest.skip("MySQL integration requires HE_DB_URL")
    return make_url(url)


async def _connect(parsed: URL, database: str | None = None) -> Any:
    """Open one direct asyncmy connection to the configured server."""
    return await asyncmy.connect(
        host=parsed.host or "127.0.0.1",
        port=parsed.port or 3306,
        user=parsed.username or "",
        password=parsed.password or "",
        database=database,
        charset="utf8mb4",
    )


async def _execute(parsed: URL, statement: str) -> None:
    """Run one database-management statement on the configured server."""
    connection = await _connect(parsed)
    try:
        async with connection.cursor() as cursor:
            await cursor.execute(statement)
    finally:
        connection.close()


async def test_options_keep_case_variant_labels_apart() -> None:
    """Case-variant labels surface as distinct rows with separate counts."""
    parsed = _server_url()
    name = f"he_label_options_{uuid4().hex[:12]}"
    create = f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
    try:
        await _execute(parsed, create)
    except asyncmy.errors.OperationalError as exc:
        if os.environ.get("HE_REQUIRE_MYSQL") == "1":
            raise
        pytest.skip(f"MySQL user cannot create a temporary database: {exc}")
    database = create_database(
        Settings(
            db_dialect=DatabaseDialect.MYSQL,
            db_url=parsed.set(database=name).render_as_string(hide_password=False),
        ),
    )
    try:
        await database.start()
        await upgrade_database(database)
        workspace_id = f"ws-{name[-8:]}"
        session_id = f"session-{name[-8:]}"
        await seed_workspace(database, workspace_id)
        agent_id = await seed_session(
            database,
            session_id=session_id,
            started_at=NOW,
            title=session_id,
        )
        index = 0
        for label, total in LABELS:
            for _ in range(total):
                index += 1
                await seed_case(
                    database,
                    case_id=f"{session_id[-8:]}-{index}",
                    session_id=session_id,
                    workspace_id=workspace_id,
                    case_type="self",
                    object_type="skill",
                    agent_id=agent_id,
                    label=label,
                )

        options = await WorkspaceBadCaseLabelRepository(database).options()

        assert [(option.label, option.count) for option in options] == list(LABELS)
    finally:
        await database.dispose()
        await _execute(parsed, f"DROP DATABASE IF EXISTS `{name}`")
