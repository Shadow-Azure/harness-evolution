"""Mark one seeded session as derived by an older parser version for E2E."""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


def main() -> None:
    """Update one root's cursors and print its session identity."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--parser-version", type=int, required=True)
    args = parser.parse_args()

    database = Path(args.data_dir) / "harness.db"
    connection = sqlite3.connect(database)
    try:
        row = connection.execute(
            "select id, main_record_id from session_families "
            "where main_record_id is not null order by started_at desc limit 1",
        ).fetchone()
        if row is None:
            raise SystemExit("no seeded session family found")
        session_id, main_record_id = str(row[0]), int(row[1])
        connection.execute(
            "update source_records set parser_version = ?, version_waived = ? "
            "where root_session_id = ?",
            (args.parser_version - 1, args.parser_version, session_id),
        )
        connection.commit()
        print(session_id)
    finally:
        connection.close()


if __name__ == "__main__":
    main()
