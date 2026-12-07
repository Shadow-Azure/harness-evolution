"""Compiled-SQL and source guards for charset-independent name matching (#810).

These cases run on every API lane (no MySQL service needed): they fail when the
runtime SQL regresses to a charset-bound collation or when the value side of a
byte comparison stops binding as text.
"""

from pathlib import Path

from sqlalchemy import Column, MetaData, String, Table, select
from sqlalchemy.dialects import mysql, sqlite
from sqlalchemy.types import LargeBinary

from app.db.crud.name_match import binary_key, name_equals

API_ROOT = Path(__file__).resolve().parents[2]
BANNED = ("utf8mb4_bin", "utf8mb4_0900", 'collate("utf8', "collate('utf8")


def _table() -> Table:
    """Return a minimal stand-in for the bad case table."""
    return Table("bad_cases", MetaData(), Column("object_name", String(128)))


def test_name_equality_compiles_to_a_byte_comparison() -> None:
    """MySQL equality compares ``CAST(... AS BINARY)`` on both sides."""
    table = _table()
    compiled = (
        select(table)
        .where(name_equals(table.c.object_name, "Foo", mysql=True))
        .compile(dialect=mysql.dialect())
    )
    sql = str(compiled)
    assert sql.count("CAST(") == 2
    assert sql.count(" AS BINARY)") == 2
    assert "collate" not in sql.lower()
    # The value binds as text so the driver never receives a string for BLOB.
    assert not any(isinstance(bind.type, LargeBinary) for bind in compiled.binds.values())


def test_binary_key_compiles_into_group_and_order_by() -> None:
    """Grouping and ordering reuse the byte expression, never a collation."""
    table = _table()
    key = binary_key(table.c.object_name, mysql=True)
    statement = select(table.c.object_name).group_by(key).order_by(key)
    compiled = statement.compile(dialect=mysql.dialect())
    sql = str(compiled)
    assert "GROUP BY CAST(bad_cases.object_name AS BINARY)" in sql
    assert "ORDER BY CAST(bad_cases.object_name AS BINARY)" in sql
    assert "collate" not in sql.lower()


def test_sqlite_keeps_the_plain_column() -> None:
    """SQLite keeps its BINARY text collation, so no cast is emitted."""
    table = _table()
    sql = str(
        select(table)
        .where(name_equals(table.c.object_name, "Foo", mysql=False))
        .compile(dialect=sqlite.dialect())
    )
    assert "CAST(" not in sql
    assert "collate" not in sql.lower()


def test_runtime_sources_never_apply_a_charset_bound_collation() -> None:
    """No MySQL charset-bound collation may return to the runtime SQL."""
    offenders: list[str] = []
    for directory in (API_ROOT / "app", API_ROOT / "alembic"):
        for path in sorted(directory.rglob("*.py")):
            source = path.read_text(encoding="utf-8").lower()
            offenders.extend(
                f"{path.relative_to(API_ROOT)}: {needle}" for needle in BANNED if needle in source
            )
    assert offenders == []
