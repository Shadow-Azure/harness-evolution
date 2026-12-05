"""Target overview folds aligned instance digests into the template bucket (#820)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest_asyncio
from pydantic import SecretStr
from sqlalchemy import select

from app.config import DatabaseDialect, Settings
from app.db.base import Database
from app.db.crud.fixtures import ensure_fixture_external_tables
from app.db.models.domain import evolution_targets
from app.main import create_app
from app.service.evolution.target_content import ResolvedTargetVersion
from app.service.evolution.template_blocks import split_template
from app.utils.definition import body_fingerprints, definition_hash, normalize_definition_body
from tests.m10_02_potential_support import (
    NOW,
    FakeGitRemote,
    seed_case,
    seed_event,
    seed_session,
    seed_target,
    seed_workspace,
)
from tests.v2_acceptance_support import seed_identity

WORKSPACE = "ws-820-overview"
TARGET_NAME = "report-writer"
TEMPLATE = "# 报告\n\n对 $ARGUMENTS 执行以下流程。\n\n## 尾部\n逐项确认后输出结论。"
SEP = "$ARGUMENTS"


def _hash(text: str) -> str:
    value = definition_hash(text)
    assert value is not None
    return value


TEMPLATE_DIGEST = _hash(TEMPLATE)
ALIGNED = TEMPLATE.replace(SEP, "多行\n实参")
TAMPERED = TEMPLATE.replace(SEP, "别的实参").replace("输出结论", "输出结果")


class BlocksResolver:
    """Return the configured ref's digest and frozen template blocks."""

    async def resolve(
        self,
        *,
        object_type: str,
        repo_url: str,
        sub_dir: str,
        version: str,
    ) -> ResolvedTargetVersion:
        del object_type, repo_url, sub_dir
        normalized = normalize_definition_body(TEMPLATE)
        assert normalized is not None
        structure = split_template(normalized, SEP)
        return ResolvedTargetVersion(
            version,
            f"digest:{TEMPLATE_DIGEST}",
            blocks=structure.blocks,
            has_separator=True,
        )


@pytest_asyncio.fixture
async def overview_api(tmp_path: Path) -> AsyncIterator[Any]:
    """Provide an app, one flagged target, and three Session/event/case rows."""
    settings = Settings(
        db_dialect=DatabaseDialect.SQLITE,
        data_dir=tmp_path,
        jwt_secret=SecretStr("overview-820-test-signing-secret"),
        sync_interval_seconds=0,
    )
    app = create_app(settings, git_remote=FakeGitRemote(), target_version_resolver=BlocksResolver())
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        database = app.state.database
        await ensure_fixture_external_tables(database)
        await seed_workspace(database, WORKSPACE)
        await seed_target(
            database,
            workspace_id=WORKSPACE,
            object_name=TARGET_NAME,
            default_ref="main",
        )
        # A bound definition pins the configured ref to the template digest.
        async with database.transaction() as session:
            await session.execute(
                evolution_targets.update()
                .where(evolution_targets.c.object_name == TARGET_NAME)
                .values(
                    attribution_snapshot={
                        "definition": {"revision": f"digest:{TEMPLATE_DIGEST}"},
                    },
                ),
            )
        identity = await seed_identity(
            app,
            database,
            username="overview-820-admin",
            workspace_id=WORKSPACE,
            workspace_role="space_admin",
        )
        for index, (body, digest) in enumerate(
            (
                (ALIGNED, _hash(ALIGNED)),
                (TAMPERED, _hash(TAMPERED)),
                (TEMPLATE, TEMPLATE_DIGEST),
            ),
        ):
            session_id = f"session-820-overview-{index}"
            agent_id = await seed_session(database, session_id=session_id, started_at=NOW)
            await seed_event(
                database,
                agent_id=agent_id,
                event_index=0,
                kind="skill",
                name=TARGET_NAME,
                object_version="main" if index == 1 else None,
                object_revision=f"digest:{digest}",
                definition_hash=digest,
                body_fingerprints=body_fingerprints(body),
            )
            await seed_case(
                database,
                case_id=f"case-820-overview-{index}",
                session_id=session_id,
                workspace_id=WORKSPACE,
                case_type="self",
                object_name=TARGET_NAME,
                created_at=NOW,
            )
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield app, client, identity.headers, database


def _detail_path(target_id: str) -> str:
    return f"/api/workspaces/{WORKSPACE}/overview/targets/{target_id}/detail"


async def _target_id(database: Database) -> str:
    async with database.session() as session:
        row: str = (
            (
                await session.execute(
                    select(evolution_targets.c.id).where(
                        evolution_targets.c.object_name == TARGET_NAME,
                    ),
                )
            )
            .scalars()
            .one()
        )
    return row


async def test_overview_folds_aligned_instances_into_one_template_row(
    overview_api: Any,
) -> None:
    """Aligned instance digests share the template bucket and expose occurrences."""
    app, client, headers, database = overview_api
    assert app is not None
    target_id = await _target_id(database)
    response = await client.get(
        _detail_path(target_id),
        headers=headers,
        params={"from": "2026-11-01", "to": "2026-11-30"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["target"]["separator"] == SEP
    options = body["target"]["versionOptions"]
    template_version = next(option for option in options if option["template"])
    assert template_version["version"] == f"digest:{TEMPLATE_DIGEST}"
    assert template_version["occurrences"] == 2
    assert body["stats"]["unmatchedVersions"] == 1
    rows = {row["version"]: row for row in body["byVersion"]}
    template_row = rows[f"digest:{TEMPLATE_DIGEST}"]
    assert template_row["template"] is True
    assert template_row["occurrences"] == 2
    assert template_row["potential"] == 2
    assert body["stats"]["versions"] == 2


async def test_diverged_instance_stays_its_own_unmatched_version(
    overview_api: Any,
) -> None:
    """A tampered body keeps its instance digest instead of joining the bucket."""
    app, client, headers, database = overview_api
    assert app is not None
    target_id = await _target_id(database)
    response = await client.get(
        _detail_path(target_id),
        headers=headers,
        params={"from": "2026-11-01", "to": "2026-11-30"},
    )

    body = response.json()
    rows = {row["version"]: row for row in body["byVersion"]}
    diverged = rows[f"digest:{_hash(TAMPERED)}"]
    assert diverged["template"] is False
    assert diverged["ref"] == "main"
    assert diverged["occurrences"] == 1
    assert diverged["potential"] == 1
    # A ref-bearing instance digest is still unmatched and counted: the card
    # hides it from the rendered rows, so the single counter must include it.
    assert body["stats"]["unmatchedVersions"] == 1
