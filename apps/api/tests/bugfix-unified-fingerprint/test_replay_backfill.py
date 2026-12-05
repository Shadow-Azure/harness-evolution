"""Parser-bump replay backfills fingerprints and the manual backfill entry (#820).

The parser bump raises ``parser_version`` to 9 with ``replay_scope="all"``: every
stale root is replayed so ``agent_events.body_fingerprints`` is derived, while
the sha256 ``definition_hash`` stays the content identity. The administrator
replay endpoint can backfill one root or one whole workspace.
"""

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
from sqlalchemy import func, insert, select

from app.config import DatabaseDialect, Settings
from app.db.base import Database
from app.db.models.domain import (
    agent_events,
    agents,
    bad_cases,
    session_families,
    source_records,
    sync_runs,
    workspace_bad_cases,
)
from app.db.models.jobs import job_runs
from app.db.models.workspace import workspaces
from app.main import create_app
from app.service.acquisition.parsers import TraceParserFactory
from app.service.acquisition.replay import replay_roots
from app.utils.definition import body_fingerprints, definition_hash
from tests.support.db_seeded_store import DbSeededFakeStore
from tests.support.seed_payload import seed_payload

CURRENT = TraceParserFactory.version("claude-code")
ROOT_A = "86000000-0000-4000-8000-000000000001"
ROOT_B = "86000000-0000-4000-8000-000000000002"
WORKSPACE = "ws-820-backfill"
WORKSPACE_B = "ws-820-backfill-b"

INJECTED_BODY = "# Review\n\n对 多行\n实参 执行\n\n## 尾\n结束。"


def transcript(*, session_id: str, injected: str) -> str:
    """Build one main transcript carrying a Skill injection."""

    def line(record: object) -> str:
        return json.dumps(record, ensure_ascii=False)

    records = [
        {
            "type": "user",
            "sessionId": session_id,
            "timestamp": "2026-11-01T00:00:00Z",
            "message": {"content": "synthetic task"},
        },
        {
            "type": "assistant",
            "sessionId": session_id,
            "timestamp": "2026-11-01T00:01:00Z",
            "message": {
                "id": "message-1",
                "model": "test-model",
                "stop_reason": "tool_use",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "tool-skill",
                        "name": "Skill",
                        "input": {"skill": "review"},
                    }
                ],
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
        },
        {
            "type": "user",
            "sessionId": session_id,
            "timestamp": "2026-11-01T00:02:00Z",
            "isMeta": True,
            "sourceToolUseID": "tool-skill",
            "message": {
                "content": (
                    "Base directory for this skill: /skills/review\n\n"
                    f"{injected}\n\n## Notes\nsuffix"
                ),
            },
        },
    ]
    return "\n".join(line(record) for record in records) + "\n"


def settings_for(tmp_path: Path) -> Settings:
    """Return an isolated app configuration with automatic ticks disabled."""
    return Settings(
        db_dialect=DatabaseDialect.SQLITE,
        data_dir=tmp_path,
        jwt_secret=SecretStr("backfill-820-test-signing-secret"),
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
        json={"oldPassword": "initial-password", "newPassword": "replacement-password"},
    )
    assert changed.status_code == 204
    authenticated = await client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "replacement-password"},
    )
    return {"Authorization": f"Bearer {authenticated.json()['accessToken']}"}


async def seed_workspace(database: Database, workspace_id: str) -> None:
    """Insert one active workspace row."""
    from app.utils.time import now_shanghai

    now = now_shanghai()
    async with database.transaction() as session:
        await session.execute(
            insert(workspaces).values(
                id=workspace_id,
                name=workspace_id,
                mark=workspace_id,
                quota=10,
                status="active",
                knowledge_roots=[],
                created_at=now,
                updated_at=now,
            ),
        )


async def seed_stale_root(
    database: Database,
    *,
    root_id: str,
    workspace_id: str,
    index: int,
    omitted_locator: bool = False,
    parser_version: int | None = None,
    waived_version: int | None = None,
    with_case: bool = False,
) -> None:
    """Insert one stale reported root whose payload can (or cannot) be re-read."""
    started_at = datetime(2026, 11, 1, tzinfo=UTC) + timedelta(hours=index)
    content = transcript(session_id=root_id, injected=INJECTED_BODY)
    async with database.transaction() as session:
        if not omitted_locator:
            await seed_payload(
                session,
                root_session_id=root_id,
                agent_id=root_id,
                agent_kind="main",
                content=content,
                source_type="script",
                updated_at=started_at,
            )
        await session.execute(
            source_records.insert().values(
                runtime_key="claude-code",
                root_session_id=root_id,
                agent_id=root_id,
                kind="main",
                source_type="script",
                line_count=3,
                received_at=started_at,
                processed_at=started_at,
                processed_hash=hashlib.sha256(content.encode()).hexdigest(),
                parser_version=CURRENT - 1 if parser_version is None else parser_version,
                version_waived=waived_version,
                last_sync_run_id=None,
            ),
        )
        if not with_case:
            return
        source_id = int(
            (
                await session.execute(
                    select(source_records.c.id).where(
                        source_records.c.runtime_key == "claude-code",
                        source_records.c.root_session_id == root_id,
                        source_records.c.agent_id == root_id,
                    ),
                )
            ).scalar_one(),
        )
        await session.execute(
            insert(session_families).values(
                id=root_id,
                runtime_key="claude-code",
                short_title=f"session {index}",
                title=f"synthetic session {index}",
                search_text=f"session {index}",
                repo_name="example/repository",
                project_path="/workspace/repository",
                git_branch="main",
                cli_version="1.0.0",
                entrypoint="cli",
                model="test-model",
                models=[],
                started_at=started_at,
                ended_at=started_at + timedelta(minutes=5),
                duration_seconds=300,
                status="ok",
                execution_outcome="completed",
                end_reason="end_turn",
                skill_names=[],
                user_turns_count=1,
                messages_count=1,
                tools_count=0,
                errors_count=0,
                agents_count=1,
                tokens_total=1,
                source_type="script",
                main_record_id=source_id,
                imported_at=started_at,
                updated_at=started_at,
            ),
        )
        case_id = f"case-{root_id[-4:]}"
        await session.execute(
            insert(bad_cases).values(
                bad_case_id=case_id,
                workspace_id=workspace_id,
                bad_case_session_id=root_id,
                bad_case_type="self",
                object_name="review",
                object_type="skill",
                title="synthetic",
                bad_case_description="synthetic backfill case",
                created_at=started_at,
                updated_at=started_at,
            ),
        )
        await session.execute(
            insert(workspace_bad_cases).values(
                workspace_id=workspace_id,
                bad_case_id=case_id,
                assignment_source="legacy_owner",
                label=None,
                assigned_at=started_at,
            ),
        )


async def _event_fingerprints(
    database: Database, root_id: str
) -> tuple[list[str] | None, str | None]:
    """Return the skill event's stored fingerprints and definition hash."""
    async with database.session() as session:
        row = (
            (
                await session.execute(
                    select(
                        agent_events.c.body_fingerprints,
                        agent_events.c.definition_hash,
                    )
                    .select_from(agent_events)
                    .join(agents, agents.c.id == agent_events.c.agent_id)
                    .where(
                        agents.c.root_session_id == root_id,
                        agent_events.c.kind == "skill",
                    ),
                )
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        return None, None
    return row["body_fingerprints"], row["definition_hash"]


async def _create_case_tables(database: Database) -> None:
    """Create the external bad-case tables a workspace-scoped root needs."""

    def create(connection: object) -> None:
        bad_cases.metadata.create_all(
            connection,  # type: ignore[arg-type]
            tables=(bad_cases, workspace_bad_cases),
            checkfirst=True,
        )

    async with database.engine.begin() as connection:
        await connection.run_sync(create)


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
        await _create_case_tables(app.state.database)
        yield app, client, app.state.database, headers


async def test_replay_backfills_trace_fingerprints_without_touching_the_hash(
    app_environment: tuple[FastAPI, httpx.AsyncClient, Database, dict[str, str]],
) -> None:
    """A stale root gains fingerprints while its sha256 identity stays fixed."""
    _, _, database, _ = app_environment
    await seed_workspace(database, WORKSPACE)
    await seed_stale_root(database, root_id=ROOT_A, workspace_id=WORKSPACE, index=0)

    result = await replay_roots(database, [ROOT_A], store=DbSeededFakeStore(database))

    assert result.imported == 1
    stored, digest = await _event_fingerprints(database, ROOT_A)
    expected = body_fingerprints(INJECTED_BODY)
    assert expected is not None
    assert stored == list(expected)
    assert digest == definition_hash(INJECTED_BODY)


async def test_missing_payload_source_is_reported_and_leaves_fingerprints_empty(
    app_environment: tuple[FastAPI, httpx.AsyncClient, Database, dict[str, str]],
) -> None:
    """A root whose locator is gone records ``MISSING_PAYLOAD_SOURCE`` and no fingerprints."""
    _, _, database, _ = app_environment
    await seed_workspace(database, WORKSPACE)
    await seed_stale_root(
        database,
        root_id=ROOT_A,
        workspace_id=WORKSPACE,
        index=0,
        omitted_locator=True,
    )

    result = await replay_roots(database, [ROOT_A], store=DbSeededFakeStore(database))

    errors = await _sync_run_errors(database, result.sync_run_id)
    assert any(error.get("code") == "MISSING_PAYLOAD_SOURCE" for error in errors)
    stored, digest = await _event_fingerprints(database, ROOT_A)
    assert stored is None
    assert digest is None


async def test_workspace_selector_unwaives_only_that_workspace_and_limits_the_job(
    app_environment: tuple[FastAPI, httpx.AsyncClient, Database, dict[str, str]],
) -> None:
    """``workspaceId`` unwaives its own roots and freezes exactly them in the job."""
    _, client, database, headers = app_environment
    await seed_workspace(database, WORKSPACE)
    await seed_workspace(database, WORKSPACE_B)
    await seed_stale_root(
        database,
        root_id=ROOT_A,
        workspace_id=WORKSPACE,
        index=0,
        waived_version=CURRENT,
        with_case=True,
    )
    await seed_stale_root(
        database,
        root_id=ROOT_B,
        workspace_id=WORKSPACE_B,
        index=1,
        waived_version=CURRENT,
        with_case=True,
    )

    response = await client.post(
        "/api/acquisition/replay",
        headers=headers,
        json={"workspaceId": WORKSPACE},
    )

    assert response.status_code == 202
    async with database.session() as session:
        waivers: dict[str, int | None] = dict(
            (
                await session.execute(
                    select(
                        source_records.c.root_session_id,
                        source_records.c.version_waived,
                    ),
                )
            ).all(),
        )
    assert waivers[ROOT_A] is None
    assert waivers[ROOT_B] == CURRENT
    payload = await _sync_job_payload(database)
    assert payload["rootIds"] == [ROOT_A]


async def test_root_selector_limits_the_job_to_the_requested_root(
    app_environment: tuple[FastAPI, httpx.AsyncClient, Database, dict[str, str]],
) -> None:
    """``rootIds`` freezes exactly the requested roots in the sync job payload."""
    _, client, database, headers = app_environment
    await seed_workspace(database, WORKSPACE)
    await seed_stale_root(database, root_id=ROOT_A, workspace_id=WORKSPACE, index=0)
    await seed_stale_root(
        database,
        root_id=ROOT_B,
        workspace_id=WORKSPACE,
        index=1,
        waived_version=CURRENT,
        with_case=True,
    )

    response = await client.post(
        "/api/acquisition/replay",
        headers=headers,
        json={"rootIds": [ROOT_B]},
    )

    assert response.status_code == 202
    payload = await _sync_job_payload(database)
    assert payload["rootIds"] == [ROOT_B]


async def test_both_or_neither_selector_is_rejected(
    app_environment: tuple[FastAPI, httpx.AsyncClient, Database, dict[str, str]],
) -> None:
    """The endpoint requires exactly one selector."""
    _, client, database, headers = app_environment
    await seed_workspace(database, WORKSPACE)

    both = await client.post(
        "/api/acquisition/replay",
        headers=headers,
        json={"rootIds": [ROOT_A], "workspaceId": WORKSPACE},
    )
    neither = await client.post("/api/acquisition/replay", headers=headers, json={})

    assert both.status_code == 422
    assert neither.status_code == 422


async def test_empty_workspace_selector_stays_idle_instead_of_replaying_globally(
    app_environment: tuple[FastAPI, httpx.AsyncClient, Database, dict[str, str]],
) -> None:
    """A workspace with no reported roots must not fall back to a global replay."""
    _, client, database, headers = app_environment
    await seed_workspace(database, WORKSPACE)
    await seed_workspace(database, WORKSPACE_B)
    await seed_stale_root(
        database,
        root_id=ROOT_B,
        workspace_id=WORKSPACE_B,
        index=0,
        waived_version=CURRENT,
        with_case=True,
    )

    response = await client.post(
        "/api/acquisition/replay",
        headers=headers,
        json={"workspaceId": WORKSPACE},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "idle"
    async with database.session() as session:
        jobs = (
            await session.execute(
                select(func.count()).select_from(job_runs).where(job_runs.c.kind == "sync"),
            )
        ).scalar_one()
    assert jobs == 0


async def _sync_run_errors(database: Database, sync_run_id: str) -> list[dict[str, object]]:
    """Return the durable error list of one replay audit row."""
    async with database.session() as session:
        row: object = (
            (
                await session.execute(
                    select(sync_runs.c.errors).where(sync_runs.c.id == sync_run_id),
                )
            )
            .scalars()
            .one()
        )
    return [item for item in row if isinstance(item, dict)] if isinstance(row, list) else []


async def _sync_job_payload(database: Database) -> dict[str, object]:
    """Return the payload of the newest queued/running sync job."""
    async with database.session() as session:
        row: object = (
            (
                await session.execute(
                    select(job_runs.c.payload)
                    .where(job_runs.c.kind == "sync")
                    .order_by(job_runs.c.created_at.desc())
                    .limit(1),
                )
            )
            .scalars()
            .one()
        )
    assert isinstance(row, dict)
    return row
