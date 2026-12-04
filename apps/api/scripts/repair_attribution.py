#!/usr/bin/env python3
"""Repair legacy first-member attribution pointers for one multi-member run.

The command is deliberately a local maintenance tool, not an HTTP surface. It
detaches only candidate pointers that still point at the old first-member
fallback, then runs the normal attribution executor so object-level reports are
regenerated. ``--dry-run`` prints the exact cleanup list without writing.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

API_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API_ROOT))

from app.config import Settings  # noqa: E402
from app.db.factory import create_database  # noqa: E402
from app.main import create_app  # noqa: E402


def _audit_path(settings: Settings, run_id: str) -> Path:
    directory = settings.data_dir / "attribution_repair"
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return directory / f"{run_id}-{stamp}.json"


async def repair(run_id: str, *, dry_run: bool, actor: str) -> dict[str, Any]:
    """Run one repair against the configured database and write the audit record."""
    settings = Settings()
    database = create_database(settings)
    await database.start()
    try:
        app = create_app(settings, database=database)
        report = await app.state.attribution_repair.repair(run_id, dry_run=dry_run)
        payload: dict[str, Any] = {
            "schemaVersion": 1,
            "runId": report.run_id,
            "dryRun": report.dry_run,
            "actor": actor,
            "executor": report.executor,
            "firstMemberId": report.first_member_id,
            "cleaned": report.cleaned,
            "created": report.created,
            "reused": report.reused,
            "failed": report.failed,
            "skipped": report.skipped,
            "objectLevelAttributed": report.object_level_attributed,
            "objectLevelSkipped": report.object_level_skipped,
            "reportIds": list(report.report_ids),
            "matches": [asdict(match) for match in report.matches],
            "recordedAt": datetime.now(UTC).isoformat(),
        }
        if not dry_run:
            path = _audit_path(settings, report.run_id)
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=2))
            payload["auditPath"] = str(path)
        return payload
    finally:
        await database.dispose()


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Repair legacy first-member attribution pointers")
    parser.add_argument("--run", required=True, help="multi-member evolution run id")
    parser.add_argument("--dry-run", action="store_true", help="only list cleanup candidates")
    parser.add_argument(
        "--actor",
        default=os.environ.get("USER") or "operator",
        help="audit actor recorded in the repair log",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and print the auditable repair outcome."""
    args = _parse_args(argv if argv is not None else sys.argv[1:])
    try:
        payload = asyncio.run(repair(args.run, dry_run=args.dry_run, actor=args.actor))
    except (LookupError, ValueError) as exc:
        print(f"attribution:repair: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
