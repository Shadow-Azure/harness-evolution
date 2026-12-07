"""Exact object-name matching on MySQL utf8mb3 and utf8mb4 (issue #810).

Every case creates a temporary database with the requested character set,
upgrades it to head with the application migrations, seeds names that differ
only in case, accent or trailing spaces, and asserts that the four entry points
keep the byte-exact contract without raising MySQL error 1253/1273.
"""

import os
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any
from uuid import uuid4

import asyncmy
import pytest
from sqlalchemy.engine import URL, make_url

from app.config import DatabaseDialect, Settings
from app.db.crud.candidate_sources import CandidateSourcesRepository, validate_sources
from app.db.crud.potential import PotentialRepository
from app.db.factory import create_database
from app.db.migrate import upgrade_database
from app.errors import AppError
from tests.m10_02_potential_support import NOW, seed_case, seed_event, seed_session, seed_workspace

pytestmark = pytest.mark.mysql

NAMES = ("Foo", "foo", "café", "cafe", "a", "a ", "中文")
CHARSETS = ("utf8", "utf8mb4")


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


async def _execute(parsed: URL, statement: str, parameters: tuple[Any, ...] | None = None) -> None:
    """Run one database-management statement on the configured server."""
    connection = await _connect(parsed)
    try:
        async with connection.cursor() as cursor:
            if parameters is None:
                await cursor.execute(statement)
            else:
                await cursor.execute(statement, parameters)
    finally:
        connection.close()


async def _scalar(parsed: URL, database: str, statement: str, parameters: tuple[Any, ...]) -> Any:
    """Return the first column of the first row of one query."""
    connection = await _connect(parsed, database)
    try:
        async with connection.cursor() as cursor:
            await cursor.execute(statement, parameters)
            row = await cursor.fetchone()
            return row[0] if row else None
    finally:
        connection.close()


async def _create_database(parsed: URL, charset: str) -> str:
    """Create a uniquely named temporary database with the requested charset."""
    name = f"he_charset_{uuid4().hex[:12]}"
    try:
        await _execute(parsed, f"CREATE DATABASE `{name}` CHARACTER SET {charset}")
    except asyncmy.errors.OperationalError as exc:
        if os.environ.get("HE_REQUIRE_MYSQL") == "1":
            raise
        pytest.skip(f"MySQL user cannot create a temporary database: {exc}")
    return name


async def _drop_database(parsed: URL, name: str) -> None:
    """Drop one temporary database."""
    await _execute(parsed, f"DROP DATABASE IF EXISTS `{name}`")


def _case_id(session_id: str, index: int) -> str:
    """Return the deterministic bad case id of one seeded name."""
    return f"{session_id[-8:]}-{index}"


async def _seed(database: Any, workspace_id: str, session_id: str) -> None:
    """Seed one event and one bad case per name in ``NAMES``."""
    await seed_workspace(database, workspace_id)
    agent_id = await seed_session(database, session_id=session_id, started_at=NOW, title=session_id)
    for index, name in enumerate(NAMES):
        await seed_event(database, agent_id=agent_id, event_index=index, kind="skill", name=name)
        await seed_case(
            database,
            case_id=_case_id(session_id, index),
            session_id=session_id,
            workspace_id=workspace_id,
            case_type="self" if index % 2 == 0 else "discovery",
            object_name=name,
            object_type="skill",
            label="quality",
        )


@pytest.fixture(params=CHARSETS)
async def charset_database(
    request: pytest.FixtureRequest,
) -> AsyncIterator[tuple[str, Any, str, str]]:
    """Yield a migrated utf8mb3/utf8mb4 database with seeded names."""
    parsed = _server_url()
    name = await _create_database(parsed, str(request.param))
    charset_sql = (
        "SELECT default_character_set_name FROM information_schema.SCHEMATA WHERE schema_name = %s"
    )
    stored = await _scalar(parsed, name, charset_sql, (name,))
    expected = {"utf8": ("utf8", "utf8mb3"), "utf8mb4": ("utf8mb4",)}[str(request.param)]
    assert stored in expected
    database = await _migrated_database(parsed, name)
    workspace_id = f"ws-{name[-8:]}"
    session_id = f"session-{name[-8:]}"
    try:
        await _seed(database, workspace_id, session_id)
        yield str(request.param), database, workspace_id, session_id
    finally:
        await database.dispose()
        await _drop_database(parsed, name)


async def _migrated_database(url: URL, name: str) -> Any:
    """Return a started database adapter pointed at one temporary database."""
    database = create_database(
        Settings(
            db_dialect=DatabaseDialect.MYSQL,
            db_url=url.set(database=name).render_as_string(hide_password=False),
        ),
    )
    await database.start()
    await upgrade_database(database)
    return database


async def test_potential_events_match_names_byte_exactly(
    charset_database: tuple[str, Any, str, str],
) -> None:
    """Case, accent and trailing spaces select exactly one event each."""
    _charset, database, _workspace_id, session_id = charset_database
    repository = PotentialRepository(database)
    for index, name in enumerate(NAMES):
        events = await repository.list_object_events(
            [session_id], object_type="skill", object_name=name
        )
        assert [event.object_name for event in events] == [name]
        assert [event.event_index for event in events] == [index]


async def test_candidate_counts_keep_names_apart(
    charset_database: tuple[str, Any, str, str],
) -> None:
    """Counts group by bytes, so ``a`` and ``a `` stay two rows."""
    _charset, database, workspace_id, _session_id = charset_database
    sources = CandidateSourcesRepository(database)
    rows = await sources.counts(workspace_id, NOW - timedelta(days=1), NOW + timedelta(days=1))
    assert {
        (row["kind"], row["name"], row["self_count"], row["discovery_count"]) for row in rows
    } == {
        ("skill", name, 1 if index % 2 == 0 else 0, 0 if index % 2 == 0 else 1)
        for index, name in enumerate(NAMES)
    }
    assert all(isinstance(row["name"], str) for row in rows)


async def test_source_reports_filter_one_exact_name(
    charset_database: tuple[str, Any, str, str],
) -> None:
    """The source filter uses the same byte equality as the matcher."""
    _charset, database, workspace_id, session_id = charset_database
    sources = CandidateSourcesRepository(database)
    for index, name in enumerate(NAMES):
        page = await sources.reports(
            workspace_id,
            NOW - timedelta(days=1),
            NOW + timedelta(days=1),
            kind="skill",
            name=name,
            types=["self", "discovery"],
            labels=[],
            unlabelled=False,
            filter_type=None,
            page=1,
            page_size=20,
        )
        assert [item["id"] for item in page["items"]] == [_case_id(session_id, index)]
        assert all(isinstance(item["id"], str) for item in page["items"])


async def test_policy_validation_requires_the_exact_name(
    charset_database: tuple[str, Any, str, str],
) -> None:
    """A rule passes only when the workspace stored that exact byte sequence."""
    _charset, database, workspace_id, _session_id = charset_database

    def policy(name: str) -> dict[str, Any]:
        return {
            "mode": "custom",
            "rules": [{"kind": "skill", "name": name, "types": ["self"], "relation": "after"}],
        }

    async with database.session() as session:
        await validate_sources(session, workspace_id, policy("a "))
        for wrong in ("FOO", "A ", "a  ", "CAFÉ"):
            with pytest.raises(AppError):
                await validate_sources(session, workspace_id, policy(wrong))
