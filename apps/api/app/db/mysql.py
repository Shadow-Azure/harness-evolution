"""MySQL adapter used by production and MySQL integration tests."""

import re
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.config import Settings
from app.db.base import Database
from app.db.database import SqlAlchemyDatabase

MINIMUM_MYSQL_VERSION = (8, 0, 17)
"""Lowest MySQL server version accepted by the application (8.0.17+)."""

_VERSION_PREFIX = re.compile(r"^(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)")


class UnsupportedDatabaseVersionError(RuntimeError):
    """Raised when the connected MySQL server is older than the supported range."""

    code = "DATABASE_VERSION_UNSUPPORTED"


def parse_mysql_version(raw: str) -> tuple[int, int, int]:
    """Parse a MySQL version string into its major.minor.patch tuple.

    Args:
        raw: The value returned by ``SELECT VERSION()``.

    Returns:
        The numeric version tuple.

    Raises:
        ValueError: When the value is empty, MariaDB, or not a MySQL version.
    """
    value = raw.strip()
    if not value:
        raise ValueError("empty MySQL version")
    if "mariadb" in value.lower():
        raise ValueError("MariaDB is not supported")
    match = _VERSION_PREFIX.match(value)
    if match is None:
        raise ValueError(f"cannot parse MySQL version {value!r}")
    return (int(match["major"]), int(match["minor"]), int(match["patch"]))


def _minimum_version_text() -> str:
    """Return the human-readable minimum version requirement."""
    major, minor, patch = MINIMUM_MYSQL_VERSION
    return f"MySQL {major}.{minor}.{patch} or newer is required"


def validate_mysql_version(raw: str) -> None:
    """Validate one raw ``SELECT VERSION()`` value.

    Args:
        raw: The value returned by ``SELECT VERSION()``.

    Raises:
        UnsupportedDatabaseVersionError: When the server is MariaDB, cannot be
            parsed, or is older than ``MINIMUM_MYSQL_VERSION``.
    """
    version = raw.strip()
    try:
        current = parse_mysql_version(version)
    except ValueError as exc:
        raise UnsupportedDatabaseVersionError(f"{exc}; {_minimum_version_text()}") from None
    if current < MINIMUM_MYSQL_VERSION:
        raise UnsupportedDatabaseVersionError(
            f"MySQL {current[0]}.{current[1]}.{current[2]} is not supported; "
            f"{_minimum_version_text()}"
        )


async def ensure_supported_mysql_version(database: Database) -> None:
    """Reject a MySQL server below the documented minimum version.

    Args:
        database: The started database adapter.

    Raises:
        UnsupportedDatabaseVersionError: When the server is MariaDB, cannot be
            parsed, or is older than ``MINIMUM_MYSQL_VERSION``.
    """
    async with database.session() as session:
        raw = await session.scalar(text("SELECT VERSION()"))
    validate_mysql_version(str(raw or ""))


def ensure_supported_mysql_version_connection(connection: Connection) -> None:
    """Reject an unsupported MySQL version before running Alembic migrations.

    Args:
        connection: The synchronous connection opened by Alembic.

    Raises:
        UnsupportedDatabaseVersionError: When the connection is MySQL and the
            server is MariaDB, cannot be parsed, or is too old.
    """
    if connection.dialect.name != "mysql":
        return
    raw: str = str(connection.execute(text("SELECT VERSION()")).scalar_one() or "")
    validate_mysql_version(raw)


class MySqlDatabase(SqlAlchemyDatabase):
    """SQLAlchemy database adapter configured for asyncmy."""

    def __init__(self, settings: Settings) -> None:
        """Create a MySQL adapter from environment-backed settings."""
        super().__init__(dialect="mysql", url=settings.effective_db_url, echo=settings.db_echo)
        self._pool_size = settings.db_pool_size
        self._max_overflow = settings.db_max_overflow

    def _build_engine(self) -> AsyncEngine:
        """Create an asyncmy engine with pool health and Shanghai time."""
        engine = create_async_engine(
            self._url,
            echo=self._echo,
            pool_size=self._pool_size,
            max_overflow=self._max_overflow,
            pool_recycle=1800,
            pool_pre_ping=True,
        )

        @event.listens_for(engine.sync_engine, "connect")
        def configure_mysql(dbapi_connection: Any, _record: object) -> None:
            cursor = dbapi_connection.cursor()
            try:
                cursor.execute("SET time_zone = '+08:00'")
            finally:
                cursor.close()

        return engine
