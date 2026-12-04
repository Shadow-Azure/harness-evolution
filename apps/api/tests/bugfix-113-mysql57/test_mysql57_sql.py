"""Static MySQL 5.7 compatibility guards for issue #801."""

from pathlib import Path


def test_app_source_has_no_mysql80_only_window_or_collation() -> None:
    """Runtime SQL stays free of MySQL 8-only window functions and 0900 collations."""
    app_dir = Path(__file__).resolve().parents[2] / "app"
    offenders: list[str] = []
    for path in sorted(app_dir.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        if "row_number(" in source or "utf8mb4_0900" in source:
            offenders.append(str(path.relative_to(app_dir)))
    assert offenders == []
