#!/usr/bin/env python3
"""Seed one candidate-source label scenario for the #723 browser smoke test.

The demo corpus supplies the workspace, users and one base bad case. This helper
adds one agent target whose candidate policy has a source rule, plus ten reports
from that source with eight distinct labels (including unlabelled), so the
source-card dropdown can be exercised end to end.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime
from pathlib import Path

from pydantic import SecretStr
from sqlalchemy import select, update

from app.config import DatabaseDialect, Settings
from app.db.crud.fixtures import (
    backfill_legacy_associations,
    ensure_fixture_external_tables,
)
from app.db.factory import create_database
from app.db.migrate import upgrade_database
from app.db.models.domain import bad_cases, evolution_targets
from app.utils.time import SHANGHAI

BASE_CASE_ID = "badcase-synthetic-0003"
TARGET_ID = "30000000-0000-4000-8000-000000000001"
TARGET_NAME = "candidate-labels-smoke"
TARGET_KIND = "skill"
LABELS: tuple[str | None, ...] = (
    "review",
    "review",
    "tool-use",
    "tool-use",
    "security",
    "perf",
    "docs",
    "test",
    "ux",
    None,
)


async def _seed(data_dir: Path, *, reports_only: bool = False) -> None:
    settings = Settings(
        data_dir=data_dir,
        db_dialect=DatabaseDialect.SQLITE,
        jwt_secret=SecretStr("issue-723-candidate-labels-seed-secret"),
    )
    database = create_database(settings)
    await database.start()
    try:
        await upgrade_database(database)
        await ensure_fixture_external_tables(database)
        async with database.transaction() as session:
            base = (
                (
                    await session.execute(
                        select(bad_cases).where(
                            bad_cases.c.bad_case_id == BASE_CASE_ID
                        ),
                    )
                )
                .mappings()
                .one()
            )
            base_row = dict(base)
            workspace_id = str(base_row["workspace_id"])
            now = datetime(2026, 11, 28, 10, 0, tzinfo=SHANGHAI)
            if not reports_only:
                await session.execute(
                    update(evolution_targets)
                    .where(evolution_targets.c.id == TARGET_ID)
                    .values(
                        object_name=TARGET_NAME,
                        sub_dir=f"skills/{TARGET_NAME}",
                        candidate_policy={
                            "mode": "combined",
                            "rules": [
                                {
                                    "kind": TARGET_KIND,
                                    "name": TARGET_NAME,
                                    "types": ["self", "discovery"],
                                    "relation": "any",
                                },
                            ],
                        },
                        updated_at=now,
                    ),
                )
            for index, label in enumerate(LABELS):
                case_id = f"badcase-issue-723-{index:02d}"
                exists = (
                    await session.execute(
                        select(bad_cases.c.bad_case_id).where(
                            bad_cases.c.bad_case_id == case_id,
                        ),
                    )
                ).first()
                if exists is not None:
                    continue
                row = dict(base_row)
                row.update(
                    {
                        "bad_case_id": case_id,
                        "workspace_id": workspace_id,
                        "bad_case_type": "self" if index % 2 == 0 else "discovery",
                        "object_type": TARGET_KIND,
                        "object_name": TARGET_NAME,
                        "object_version": "claude-code-2026-11",
                        "title": f"候选来源标签冒烟 {index + 1}",
                        "bad_case_description": f"issue 723 label scenario {label or 'unlabelled'}",
                        "catalog_label": label,
                        "created_at": now,
                        "updated_at": now,
                    },
                )
                await session.execute(bad_cases.insert().values(**row))
        await backfill_legacy_associations(database)
    finally:
        await database.dispose()


def main() -> None:
    """Parse the data directory and seed the scenario."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", required=True, type=Path)
    parser.add_argument(
        "--reports-only",
        action="store_true",
        help="Preserve the existing target and its rules.",
    )
    arguments = parser.parse_args()
    asyncio.run(_seed(arguments.data_dir, reports_only=arguments.reports_only))


if __name__ == "__main__":
    main()
