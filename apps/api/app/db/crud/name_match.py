"""Charset-independent exact matching for skill and agent object names.

MySQL compares text with the column collation, so a plain equality predicate is
case-insensitive under the usual ``utf8mb4_unicode_ci`` / ``utf8_general_ci``
setup, and a charset-bound collation cannot be applied to a column of another
character set at all (MySQL error 1253). ``CAST(... AS BINARY)`` compares the
encoded bytes instead: it works on every MySQL character set, keeps the
case/accent/trailing-space contract, and exists on MySQL 5.7. SQLite already
compares TEXT with the BINARY collation, so it keeps the plain column.
"""

from typing import Any

from sqlalchemy import cast, literal
from sqlalchemy.types import LargeBinary


def binary_key(column: Any, *, mysql: bool) -> Any:
    """Return the expression that groups or orders names byte by byte.

    Args:
        column: Text column holding an object name.
        mysql: Whether the active dialect is MySQL.

    Returns:
        ``CAST(column AS BINARY)`` on MySQL; the column itself otherwise.
    """
    return cast(column, LargeBinary) if mysql else column


def name_equals(column: Any, value: str, *, mysql: bool) -> Any:
    """Compare one object name through its bytes, including case and spacing.

    Args:
        column: Text column holding an object name.
        value: Name coming from a target definition or a query string.
        mysql: Whether the active dialect is MySQL.

    Returns:
        An equality predicate that is byte-exact on both dialects.
    """
    if not mysql:
        return column == value
    return cast(column, LargeBinary) == cast(literal(value), LargeBinary)
