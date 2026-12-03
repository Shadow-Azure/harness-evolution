"""Production-composition smoke for report_url refetch without a global source."""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from pydantic import SecretStr
from sqlalchemy import select

from app.config import DatabaseDialect, Settings
from app.db.factory import create_database
from app.db.migrate import upgrade_database
from app.db.models.domain import bad_cases, trajectory_payloads
from app.main import create_app
from app.service.acquisition.payload_store import RootIdentity
from app.utils.time import now_shanghai

ROOT = "smoke-root-000000000000000000000000"
CONTENT = "\n".join(
    [
        json.dumps(
            {
                "type": "user",
                "sessionId": ROOT,
                "timestamp": "2026-12-03T02:00:00Z",
                "message": {"content": "smoke prompt"},
            },
        ),
        json.dumps(
            {
                "type": "assistant",
                "sessionId": ROOT,
                "timestamp": "2026-12-03T02:00:01Z",
                "message": {
                    "id": "smoke-message",
                    "model": "claude-smoke",
                    "content": [{"type": "text", "text": "smoke answer"}],
                },
            },
        ),
    ],
) + "\n"


class ReportServer(BaseHTTPRequestHandler):
    """Serve one signed report envelope for any session path."""

    def do_GET(self) -> None:  # noqa: N802
        """Return the frozen envelope for the requested session."""
        session_id = self.path.split("/sessions/")[-1].split("?")[0]
        body = json.dumps(
            {
                "schemaVersion": 1,
                "sessionId": session_id,
                "runtime": "claude-code",
                "runtimeVersion": "smoke",
                "agentKind": "main",
                "parentSessionId": None,
                "childSessionIds": [],
                "agentMeta": None,
                "trajectory": {
                    "format": "ndjson",
                    "lineCount": len(CONTENT.splitlines()),
                    "content": CONTENT,
                },
                "updatedAt": None,
            },
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: Any) -> None:
        """Keep the smoke log quiet."""


async def run() -> dict[str, Any]:
    """Exercise root sync then payload refetch through the production app."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), ReportServer)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    template = f"http://127.0.0.1:{port}/sessions/{{sessionId}}?run=smoke&exp=1&sig=s"
    result: dict[str, Any] = {"template": template}
    with tempfile.TemporaryDirectory(prefix="issue-759-smoke-") as data_dir:
        settings = Settings(
            db_dialect=DatabaseDialect.SQLITE,
            data_dir=Path(data_dir),
            jwt_secret=SecretStr("issue-759-smoke-secret"),
            sync_interval_seconds=0,
            bad_case_sync_interval_seconds=0,
            bad_case_catalog_sync_interval_seconds=0,
            external_contract_check_interval_seconds=30,
        )
        logging.basicConfig(level=logging.INFO)
        database = create_database(settings)
        await database.start()
        await upgrade_database(database)
        app = create_app(settings, database=database, bad_case_sync_source=None)
        async with app.router.lifespan_context(app):
            if app.state.database_start_error is not None:
                raise RuntimeError(f"database startup error: {app.state.database_start_error}")
            fetcher = app.state.payload_store._session_fetcher
            result["wired_fetcher"] = type(fetcher).__name__
            result["global_source"] = fetcher.global_source
            result["report_client"] = type(fetcher.report).__name__

            now = now_shanghai()
            async with app.state.database.transaction() as session:
                await session.execute(
                    bad_cases.insert().values(
                        bad_case_id="smoke-case-1",
                        bad_case_session_id=ROOT,
                        bad_case_type="self",
                        object_name="smoke-object",
                        object_type="agent",
                        object_version="v1",
                        bad_case_agent_id=None,
                        title="smoke case",
                        bad_case_description="smoke",
                        meta_data=None,
                        source="smoke",
                        session_source={
                            "runtime": "claude-code",
                            "sessionUrlTemplate": template,
                        },
                        created_at=now,
                        updated_at=now,
                    ),
                )

            triggered = await app.state.bad_case_sync.trigger("smoke")
            result["trigger"] = triggered.status
            result["job_id"] = triggered.job_id
            if triggered.job_id is None:
                raise RuntimeError(f"sync was not triggered: {triggered}")
            terminal = await app.state.jobs.wait(triggered.job_id)
            result["job_status"] = terminal.status

            async with app.state.database.session() as session:
                rows = (
                    (
                        await session.execute(
                            select(trajectory_payloads).where(
                                trajectory_payloads.c.root_session_id == ROOT,
                            ),
                        )
                    )
                    .mappings()
                    .all()
                )
            result["locator_kinds"] = sorted(
                {str((row["source_locator"] or {}).get("kind")) for row in rows},
            )
            result["payload_agents"] = [row["agent_id"] for row in rows]

            payloads = await app.state.payload_store.get_root(
                RootIdentity(runtime_key="claude-code", root_session_id=ROOT),
            )
            result["refetched_agents"] = [payload.agent_id for payload in payloads]
            expected_records = [json.loads(line) for line in CONTENT.splitlines()]
            actual_records = [
                json.loads(line)
                for payload in payloads
                for line in payload.content.splitlines()
            ]
            result["refetch_lines"] = [payload.line_count for payload in payloads]
            result["refetch_matches"] = actual_records == expected_records
    server.shutdown()
    thread.join(timeout=5)
    return result


if __name__ == "__main__":
    output = asyncio.run(run())
    print(json.dumps(output, ensure_ascii=False, indent=2, default=str))
    sys.exit(0 if output.get("refetch_matches") else 1)
