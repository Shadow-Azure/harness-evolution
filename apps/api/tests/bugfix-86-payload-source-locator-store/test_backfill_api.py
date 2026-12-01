"""The administrator backfill endpoint derives and reports locator counts."""

from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from pydantic import SecretStr

from app.config import DatabaseDialect, Settings
from app.db.crud.fixtures import ensure_fixture_external_tables
from app.db.models.domain import trajectory_payloads
from app.main import create_app
from app.utils.time import now_shanghai

ROOT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        db_dialect=DatabaseDialect.SQLITE,
        data_dir=tmp_path,
        jwt_secret=SecretStr("backfill-api-test-secret"),
        admin_username="admin",
        admin_password=SecretStr("initial-password"),
        bad_case_sync_interval_seconds=0,
        session_query_base_url="http://query.test",
    )


async def _authenticate_admin(client: httpx.AsyncClient) -> dict[str, str]:
    login = await client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "initial-password"},
    )
    initial = login.json()["accessToken"]
    changed = await client.post(
        "/api/auth/change-password",
        headers={"Authorization": f"Bearer {initial}"},
        json={"oldPassword": "initial-password", "newPassword": "replacement-password"},
    )
    assert changed.status_code == 204
    authenticated = await client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "replacement-password"},
    )
    return {"Authorization": f"Bearer {authenticated.json()['accessToken']}"}


@pytest_asyncio.fixture
async def app_client(
    tmp_path: Path,
) -> AsyncIterator[tuple[httpx.AsyncClient, dict[str, str], FastAPI]]:
    app = create_app(_settings(tmp_path))
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://testserver") as client,
    ):
        await ensure_fixture_external_tables(app.state.database)
        headers = await _authenticate_admin(client)
        yield client, headers, app


async def _insert_script_payload(app: FastAPI) -> None:
    content = json.dumps({"type": "user"}) + "\n"
    now = now_shanghai()
    from app.db.base import Database

    database: Database = app.state.database
    async with database.transaction() as session:
        await session.execute(
            trajectory_payloads.insert().values(
                runtime_key="claude-code",
                root_session_id=ROOT,
                agent_id=ROOT,
                agent_kind="main",
                payload=content,
                agent_meta=None,
                content_hash=hashlib.sha256(content.encode("utf-8")).hexdigest(),
                line_count=1,
                source_type="script",
                updated_at=now,
            ),
        )


@pytest.mark.asyncio
async def test_backfill_endpoint_reports_and_is_idempotent(
    app_client: tuple[httpx.AsyncClient, dict[str, str], FastAPI],
) -> None:
    client, headers, app = app_client
    await _insert_script_payload(app)
    first = await client.post(
        "/api/acquisition/backfill-locators",
        headers=headers,
    )
    assert first.status_code == 200
    assert first.json() == {"updated": 1, "unresolved": 1, "skipped": 0}
    second = await client.post("/api/acquisition/backfill-locators", headers=headers)
    assert second.json() == {"updated": 0, "unresolved": 0, "skipped": 0}


@pytest.mark.asyncio
async def test_backfill_endpoint_requires_admin(
    app_client: tuple[httpx.AsyncClient, dict[str, str], FastAPI],
) -> None:
    client, _headers, _app = app_client
    unauthenticated = await client.post("/api/acquisition/backfill-locators")
    assert unauthenticated.status_code == 401
