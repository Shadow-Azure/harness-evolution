"""Bounded parser-version replay keeps only the newest bad-case roots."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from app.config import DatabaseDialect, Settings
from app.db.base import Database
from app.db.crud.acquisition_replay import (
    count_pending_payloads,
    count_waived_payloads,
    list_pending_index,
    read_parser_version_state,
)
from app.db.factory import create_database
from app.db.migrate import upgrade_database
from app.db.models.domain import (
    bad_cases,
    parser_version_state,
    session_families,
    source_records,
    workspace_bad_cases,
)
from app.db.models.workspace import workspaces
from app.service.acquisition.parsers import TraceParserFactory
from app.service.acquisition.parsers.claude_code import ClaudeCodeTraceParser
from app.service.acquisition.replay import replay_roots
from app.service.acquisition.replay_waiver import ReplayWaiverService
from app.utils.time import now_shanghai
from tests.support.db_seeded_store import DbSeededFakeStore
from tests.support.seed_payload import seed_payload

CURRENT = TraceParserFactory.version("claude-code")
WORKSPACE_A = "ws-replay-a"
WORKSPACE_B = "ws-replay-b"
BASE_START = datetime(2026, 11, 1, 0, 0, tzinfo=UTC)


def settings_for(tmp_path: Path, *, per_workspace: int = 200, global_cap: int = 1_000) -> Settings:
    """Return an isolated SQLite database with explicit replay bounds."""
    return Settings(
        db_dialect=DatabaseDialect.SQLITE,
        db_url=f"sqlite+aiosqlite:///{tmp_path / 'replay-waiver.db'}",
        replay_waiver_per_workspace=per_workspace,
        replay_waiver_global_cap=global_cap,
    )


def root_id(index: int) -> str:
    """Return a stable UUID-shaped root identity for an index."""
    return f"84000000-0000-4000-8000-{index:012d}"


def payload_for(index: int) -> str:
    """Return a minimal main transcript whose cursor can be seeded."""
    return (
        json.dumps(
            {
                "type": "user",
                "sessionId": root_id(index),
                "timestamp": "2026-11-01T00:00:00Z",
                "message": {"content": f"synthetic {index}"},
            },
        )
        + "\n"
        + json.dumps(
            {
                "type": "assistant",
                "sessionId": root_id(index),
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


async def seed_workspace(database: Database, workspace_id: str) -> None:
    """Insert one workspace row used by bad-case visibility joins."""
    now = now_shanghai()
    async with database.transaction() as session:
        await session.execute(
            workspaces.insert().values(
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


async def seed_root(
    database: Database,
    *,
    index: int,
    workspace_id: str | None,
    started_at: datetime,
    parser_version: int = CURRENT - 1,
    waived_version: int | None = None,
    extra_workspace_ids: tuple[str, ...] = (),
) -> None:
    """Insert one normalized family plus its raw payload and processing cursor."""
    content = payload_for(index)
    digest = hashlib.sha256(content.encode()).hexdigest()
    async with database.transaction() as session:
        await session.execute(
            source_records.insert().values(
                runtime_key="claude-code",
                root_session_id=root_id(index),
                agent_id=root_id(index),
                kind="main",
                source_type="script",
                line_count=1,
                received_at=started_at,
                processed_at=started_at,
                processed_hash=digest,
                parser_version=parser_version,
                version_waived=waived_version,
                last_sync_run_id=None,
            ),
        )
        source_id = int(
            (
                await session.execute(
                    select(source_records.c.id).where(
                        source_records.c.runtime_key == "claude-code",
                        source_records.c.root_session_id == root_id(index),
                        source_records.c.agent_id == root_id(index),
                    ),
                )
            ).scalar_one(),
        )
        await seed_payload(
            session,
            root_session_id=root_id(index),
            agent_id=root_id(index),
            agent_kind="main",
            content=content,
            source_type="script",
            updated_at=started_at,
        )
        await session.execute(
            session_families.insert().values(
                id=root_id(index),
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
        workspaces_for_root = tuple(
            dict.fromkeys(
                ([] if workspace_id is None else [workspace_id]) + list(extra_workspace_ids),
            ),
        )
        now = now_shanghai()
        for reporting_workspace in workspaces_for_root:
            case_id = f"bc-{index}-{reporting_workspace}"
            await session.execute(
                bad_cases.insert().values(
                    bad_case_id=case_id,
                    workspace_id=reporting_workspace,
                    bad_case_session_id=root_id(index),
                    bad_case_type="self",
                    object_name="skill",
                    object_type="skill",
                    title=f"case {index}",
                    bad_case_description="synthetic bounded replay case",
                    created_at=now,
                    updated_at=now,
                ),
            )
            await session.execute(
                workspace_bad_cases.insert().values(
                    workspace_id=reporting_workspace,
                    bad_case_id=case_id,
                    assignment_source="legacy_owner",
                    label=None,
                    assigned_at=now,
                ),
            )


async def record_previous_version(database: Database, settings: Settings) -> None:
    """Pretend a deployment previously ran one parser version lower."""
    service = ReplayWaiverService(database, settings)
    await service.detect_and_apply()
    async with database.transaction() as session:
        await session.execute(
            parser_version_state.update().values(last_version=CURRENT - 1),
        )


async def test_bump_keeps_newest_bad_case_roots_and_waives_the_rest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """250 roots with 50 cases replay the 50 cases and waive the other 200."""
    # The bounded frontier is the generic mechanism; production opts out of it.
    monkeypatch.setattr(ClaudeCodeTraceParser, "replay_scope", "recent")
    settings = settings_for(tmp_path)
    database = create_database(settings)
    await database.start()
    try:
        await upgrade_database(database)
        await seed_workspace(database, WORKSPACE_A)
        for index in range(250):
            await seed_root(
                database,
                index=index,
                workspace_id=WORKSPACE_A if index < 50 else None,
                started_at=BASE_START + timedelta(hours=index),
            )
        await record_previous_version(database, settings)
        service = ReplayWaiverService(database, settings)

        reports = await service.detect_and_apply()

        assert len(reports) == 1
        assert reports[0].runtime_key == "claude-code"
        assert reports[0].eligible_roots == 50
        assert reports[0].waived_roots == 200
        assert await count_pending_payloads(database, TraceParserFactory.versions()) == 50
        assert await count_waived_payloads(database, TraceParserFactory.versions()) == 200
        async with database.session() as session:
            waived: list[str] = list(
                (
                    await session.execute(
                        select(source_records.c.root_session_id).where(
                            source_records.c.version_waived == CURRENT,
                        ),
                    )
                )
                .scalars()
                .all()
            )
        assert len(waived) == 200
        async with database.session() as session:
            waived_versions: list[int] = list(
                (
                    await session.execute(
                        select(source_records.c.parser_version).where(
                            source_records.c.version_waived == CURRENT,
                        ),
                    )
                )
                .scalars()
                .all()
            )
        assert set(waived_versions) == {CURRENT - 1}
        assert await read_parser_version_state(database) == {"claude-code": CURRENT}
    finally:
        await database.dispose()


async def test_second_tick_does_not_replay_waived_rows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cap is stable: a later tick sees the same 50 pending roots."""
    monkeypatch.setattr(ClaudeCodeTraceParser, "replay_scope", "recent")
    settings = settings_for(tmp_path)
    database = create_database(settings)
    await database.start()
    try:
        await upgrade_database(database)
        await seed_workspace(database, WORKSPACE_A)
        for index in range(100):
            await seed_root(
                database,
                index=index,
                workspace_id=WORKSPACE_A if index < 20 else None,
                started_at=BASE_START + timedelta(hours=index),
            )
        await record_previous_version(database, settings)
        service = ReplayWaiverService(database, settings)
        await service.detect_and_apply()

        reports = await service.detect_and_apply()

        assert reports == ()
        pending = await list_pending_index(database, TraceParserFactory.versions())
        assert {item.root_session_id for item in pending} == {root_id(index) for index in range(20)}
        assert await count_waived_payloads(database, TraceParserFactory.versions()) == 80
    finally:
        await database.dispose()


async def test_touched_root_is_unwaived_and_replayed_again(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A bad case touch clears the waiver and the next batch replays that root."""
    monkeypatch.setattr(ClaudeCodeTraceParser, "replay_scope", "recent")
    settings = settings_for(tmp_path)
    database = create_database(settings)
    await database.start()
    try:
        await upgrade_database(database)
        await seed_workspace(database, WORKSPACE_A)
        for index in range(10):
            await seed_root(
                database,
                index=index,
                workspace_id=WORKSPACE_A if index == 0 else None,
                started_at=BASE_START + timedelta(hours=index),
            )
        await record_previous_version(database, settings)
        service = ReplayWaiverService(database, settings)
        await service.detect_and_apply()
        touched = root_id(5)
        assert await service.root_waived(touched)

        assert await service.unwaive([touched]) == 1
        assert not await service.root_waived(touched)
        assert await count_pending_payloads(database, TraceParserFactory.versions()) == 2
        pending = await list_pending_index(database, TraceParserFactory.versions())
        assert {item.root_session_id for item in pending} == {root_id(0), touched}

        result = await replay_roots(database, [touched], store=DbSeededFakeStore(database))

        assert result.root_sessions == 1
        assert result.imported == 1
        async with database.session() as session:
            row = (
                (
                    await session.execute(
                        select(source_records).where(
                            source_records.c.root_session_id == touched,
                        ),
                    )
                )
                .mappings()
                .one()
            )
        assert row["parser_version"] == CURRENT
        assert row["version_waived"] is None
    finally:
        await database.dispose()


async def test_replay_scope_all_waives_nothing(tmp_path: Path) -> None:
    """A parser that derives a new column opts out of waiving: every stale root replays."""
    assert ClaudeCodeTraceParser.replay_scope == "all"
    settings = settings_for(tmp_path)
    database = create_database(settings)
    await database.start()
    try:
        await upgrade_database(database)
        await seed_workspace(database, WORKSPACE_A)
        for index in range(10):
            await seed_root(
                database,
                index=index,
                workspace_id=WORKSPACE_A if index == 0 else None,
                started_at=BASE_START + timedelta(hours=index),
            )
        await record_previous_version(database, settings)
        service = ReplayWaiverService(database, settings)

        reports = await service.detect_and_apply()

        assert len(reports) == 1
        assert reports[0].scope == "all"
        assert reports[0].waived_roots == 0
        assert await count_waived_payloads(database, TraceParserFactory.versions()) == 0
        assert await count_pending_payloads(database, TraceParserFactory.versions()) == 10
    finally:
        await database.dispose()


async def test_workspace_change_clears_only_its_newest_roots(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """D3 replays the newest roots and waives the older stale ones."""
    monkeypatch.setattr(ClaudeCodeTraceParser, "replay_scope", "recent")
    settings = settings_for(tmp_path, per_workspace=3)
    database = create_database(settings)
    await database.start()
    try:
        await upgrade_database(database)
        await seed_workspace(database, WORKSPACE_A)
        for index in range(6):
            await seed_root(
                database,
                index=index,
                workspace_id=WORKSPACE_A,
                started_at=BASE_START + timedelta(hours=index),
            )
        service = ReplayWaiverService(database, settings)

        cleared, waived = await service.bound_workspace(WORKSPACE_A)

        assert cleared == 3
        assert waived == 3
        async with database.session() as session:
            rows = (
                (
                    await session.execute(
                        select(
                            source_records.c.root_session_id,
                            source_records.c.parser_version,
                            source_records.c.version_waived,
                        ).order_by(source_records.c.root_session_id),
                    )
                )
                .mappings()
                .all()
            )
        by_root = {row["root_session_id"]: row for row in rows}
        for index in (3, 4, 5):
            assert by_root[root_id(index)]["parser_version"] is None
            assert by_root[root_id(index)]["version_waived"] is None
        for index in (0, 1, 2):
            assert by_root[root_id(index)]["parser_version"] == CURRENT - 1
            assert by_root[root_id(index)]["version_waived"] == CURRENT
    finally:
        await database.dispose()


async def test_cross_workspace_union_deduplicates_and_caps(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A shared root counts once and the global cap drops the oldest roots."""
    monkeypatch.setattr(ClaudeCodeTraceParser, "replay_scope", "recent")
    settings = settings_for(tmp_path, per_workspace=3, global_cap=4)
    database = create_database(settings)
    await database.start()
    try:
        await upgrade_database(database)
        await seed_workspace(database, WORKSPACE_A)
        await seed_workspace(database, WORKSPACE_B)
        # Workspace A reports 1..4, workspace B reports 3..6. Per-workspace
        # frontiers are {2,3,4} and {4,5,6}; the union is {2,3,4,5,6} and the
        # global cap keeps the newest four: {3,4,5,6}.
        for index in (1, 2):
            await seed_root(
                database,
                index=index,
                workspace_id=WORKSPACE_A,
                started_at=BASE_START + timedelta(hours=index),
            )
        for index in (3, 4):
            await seed_root(
                database,
                index=index,
                workspace_id=WORKSPACE_A,
                extra_workspace_ids=(WORKSPACE_B,),
                started_at=BASE_START + timedelta(hours=index),
            )
        for index in (5, 6):
            await seed_root(
                database,
                index=index,
                workspace_id=WORKSPACE_B,
                started_at=BASE_START + timedelta(hours=index),
            )
        service = ReplayWaiverService(database, settings)

        eligible = await service.eligible_roots(
            "claude-code",
            per_workspace=3,
            global_cap=4,
        )

        assert eligible == {root_id(3), root_id(4), root_id(5), root_id(6)}
    finally:
        await database.dispose()
