"""Administrator replay endpoint and acquisition status waiver counters."""

from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest_asyncio
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select

from app.config import DatabaseDialect, Settings
from app.db.base import Database
from app.db.models.domain import source_records, trajectory_payloads
from app.main import create_app
from app.service.acquisition.parsers import TraceParserFactory

CURRENT = TraceParserFactory.version("claude-code")
ROOT = "85000000-0000-4000-8000-000000000001"
WAIVED_ROOT = "85000000-0000-4000-8000-000000000002"
WORKSPACE = "ws-replay-api"


def settings_for(tmp_path: Path) -> Settings:
    """Return an isolated app configuration with automatic ticks disabled."""
    return Settings(
        db_dialect=DatabaseDialect.SQLITE,
        data_dir=tmp_path,
        jwt_secret=SecretStr("replay-api-test-signing-secret"),
        admin_username="admin",
        admin_password=SecretStr("initial-password"),
        sync_interval_seconds=0,
    )


async def authenticate_admin(client: httpx.AsyncClient) -> dict[str, str]:
    """Complete the forced password change and return a bearer header."""
    login = await client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "initial-password"},
    )
    initial = login.json()["accessToken"]
    changed = await client.post(
        "/api/auth/change-password",
        headers={"Authorization": f"Bearer {initial}"},
        json={
            "oldPassword": "initial-password",
            "newPassword": "replacement-password",
        },
    )
    assert changed.status_code == 204
    authenticated = await client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "replacement-password"},
    )
    return {"Authorization": f"Bearer {authenticated.json()['accessToken']}"}


@pytest_asyncio.fixture
async def app_environment(
    tmp_path: Path,
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient, Database, dict[str, str]]]:
    """Provide a live SQLite app with the scheduler disabled."""
    app = create_app(settings_for(tmp_path))
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as client,
    ):
        headers = await authenticate_admin(client)
        yield app, client, app.state.database, headers


async def seed_waived_root(database: Database, root_id: str, index: int) -> None:
    """Insert one source row that is stale but explicitly waived."""
    started_at = datetime(2026, 11, 1, tzinfo=UTC) + timedelta(hours=index)
    content = (
        json.dumps(
            {
                "type": "user",
                "sessionId": root_id,
                "timestamp": "2026-11-01T00:00:00Z",
                "message": {"content": f"api root {index}"},
            },
        )
        + "\n"
        + json.dumps(
            {
                "type": "assistant",
                "sessionId": root_id,
                "timestamp": "2026-11-01T00:01:00Z",
                "message": {
                    "id": f"msg-{index}",
                    "model": "test-model",
                    "content": [{"type": "text", "text": "ok"}],
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                },
            },
        )
        + "\n"
    )
    digest = hashlib.sha256(content.encode()).hexdigest()
    async with database.transaction() as session:
        await session.execute(
            trajectory_payloads.insert().values(
                runtime_key="claude-code",
                root_session_id=root_id,
                agent_id=root_id,
                agent_kind="main",
                payload=content,
                agent_meta=None,
                content_hash=digest,
                line_count=2,
                source_type="script",
                updated_at=started_at,
            ),
        )
        await session.execute(
            source_records.insert().values(
                runtime_key="claude-code",
                root_session_id=root_id,
                agent_id=root_id,
                kind="main",
                source_type="script",
                line_count=2,
                received_at=started_at,
                processed_at=started_at,
                processed_hash=digest,
                parser_version=CURRENT - 1,
                version_waived=CURRENT,
                last_sync_run_id=None,
            ),
        )


async def test_status_reports_waived_and_parser_versions(
    app_environment: tuple[FastAPI, httpx.AsyncClient, Database, dict[str, str]],
) -> None:
    """The status response exposes the waiver count and per-runtime versions."""
    _, client, database, headers = app_environment
    await seed_waived_root(database, ROOT, 0)

    response = await client.get("/api/acquisition/status", headers=headers)

    assert response.status_code == 200
    body = response.json()
    assert body["waived"] == 1
    assert body["parserVersions"] == {"claude-code": CURRENT}
    assert body["pending"] == 0


async def test_admin_replay_unwaives_only_the_requested_roots(
    app_environment: tuple[FastAPI, httpx.AsyncClient, Database, dict[str, str]],
) -> None:
    """The explicit replay endpoint clears waivers and queues the next batch."""
    _, client, database, headers = app_environment
    await seed_waived_root(database, ROOT, 0)
    await seed_waived_root(database, WAIVED_ROOT, 1)

    response = await client.post(
        "/api/acquisition/replay",
        headers=headers,
        json={"rootIds": [ROOT]},
    )

    assert response.status_code in {200, 202}
    async with database.session() as session:
        rows = (
            (
                await session.execute(
                    select(
                        source_records.c.root_session_id,
                        source_records.c.version_waived,
                    ),
                )
            )
            .mappings()
            .all()
        )
    waivers = {row["root_session_id"]: row["version_waived"] for row in rows}
    assert waivers[ROOT] is None
    assert waivers[WAIVED_ROOT] == CURRENT


async def test_manual_sync_does_not_unwaive(
    app_environment: tuple[FastAPI, httpx.AsyncClient, Database, dict[str, str]],
) -> None:
    """A plain manual sync keeps every waiver in place."""
    _, client, database, headers = app_environment
    await seed_waived_root(database, ROOT, 0)

    response = await client.post("/api/acquisition/sync", headers=headers)

    assert response.status_code == 200
    async with database.session() as session:
        waived: int | None = (
            await session.execute(
                select(source_records.c.version_waived).where(
                    source_records.c.root_session_id == ROOT,
                ),
            )
        ).scalar_one()
    assert waived == CURRENT
