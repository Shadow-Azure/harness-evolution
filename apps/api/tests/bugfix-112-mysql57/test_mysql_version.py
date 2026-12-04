"""MySQL minimum-version guard tests for issue #801."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import cast

import pytest
from sqlalchemy.engine import Connection

from app.db.base import Database
from app.db.mysql import (
    MINIMUM_MYSQL_VERSION,
    UnsupportedDatabaseVersionError,
    ensure_supported_mysql_version,
    ensure_supported_mysql_version_connection,
    parse_mysql_version,
)


class _FakeSession:
    """Read-only session returning one configured version string."""

    def __init__(self, value: str | None) -> None:
        self._value = value

    async def scalar(self, _statement: object) -> str | None:
        """Return the configured ``SELECT VERSION()`` result."""
        return self._value


class _FakeDatabase:
    """Database double exposing only the session context used by the guard."""

    def __init__(self, value: str | None) -> None:
        self._value = value

    @asynccontextmanager
    async def session(self) -> AsyncIterator[_FakeSession]:
        """Yield one fake read session."""
        yield _FakeSession(self._value)


def as_database(database: _FakeDatabase) -> Database:
    """Treat the minimal double as the storage protocol in unit tests."""
    return cast(Database, database)


@pytest.mark.parametrize("raw", ["5.7.44", "8.0.0", "8.0.16"])
async def test_rejects_versions_below_minimum(raw: str) -> None:
    """5.7 and pre-8.0.17 servers fail with the documented minimum."""
    with pytest.raises(UnsupportedDatabaseVersionError, match=r"8\.0\.17"):
        await ensure_supported_mysql_version(as_database(_FakeDatabase(raw)))


@pytest.mark.parametrize(
    "raw",
    ["8.0.17", "8.0.36-log", "8.4.0", "8.0.17-0ubuntu0.22.04.1"],
)
async def test_accepts_supported_versions(raw: str) -> None:
    """The minimum version and newer patch/build suffixes are accepted."""
    await ensure_supported_mysql_version(as_database(_FakeDatabase(raw)))


@pytest.mark.parametrize("raw", ["", None, "not-a-version", "10.11.6-MariaDB"])
async def test_rejects_unparseable_or_mariadb(raw: str | None) -> None:
    """Malformed versions and MariaDB are never mistaken for supported MySQL."""
    with pytest.raises(UnsupportedDatabaseVersionError, match=r"8\.0\.17"):
        await ensure_supported_mysql_version(as_database(_FakeDatabase(raw)))


def test_minimum_version_is_eight_zero_seventeen() -> None:
    """The code's minimum matches the utf8mb4_0900_bin requirement."""
    assert MINIMUM_MYSQL_VERSION == (8, 0, 17)


def test_parse_version_keeps_patch() -> None:
    """Patch versions are parsed rather than collapsed to major.minor."""
    assert parse_mysql_version("8.0.16-0ubuntu0.22.04.1") == (8, 0, 16)


def test_version_error_carries_stable_code() -> None:
    """The startup error exposes the stable machine-readable code."""
    error = UnsupportedDatabaseVersionError("MySQL 5.7 is not supported")

    assert error.code == "DATABASE_VERSION_UNSUPPORTED"


class _FakeResult:
    """Minimal SQLAlchemy result for the connection-level guard."""

    def __init__(self, value: str) -> None:
        self._value = value

    def scalar_one(self) -> str:
        """Return the configured version string."""
        return self._value


class _FakeConnection:
    """Minimal sync connection double for the Alembic precheck."""

    def __init__(self, dialect_name: str, version: str = "8.0.36") -> None:
        self.dialect = SimpleNamespace(name=dialect_name)
        self._version = version

    def execute(self, _statement: object) -> _FakeResult:
        """Return the configured version only for MySQL connections."""
        if self.dialect.name != "mysql":
            raise AssertionError("SQLite must not query the MySQL version")
        return _FakeResult(self._version)


def test_connection_guard_rejects_old_mysql() -> None:
    """Alembic rejects a 5.7 server before running any migration."""
    connection = cast(Connection, _FakeConnection("mysql", "5.7.44"))

    with pytest.raises(UnsupportedDatabaseVersionError, match=r"8\.0\.17"):
        ensure_supported_mysql_version_connection(connection)


def test_connection_guard_skips_sqlite() -> None:
    """SQLite migrations never issue a MySQL version query."""
    connection = cast(Connection, _FakeConnection("sqlite", "3.45.0"))

    ensure_supported_mysql_version_connection(connection)
