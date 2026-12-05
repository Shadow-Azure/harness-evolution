"""Run snapshots freeze template blocks and the wizard exposes the separator hint (#820)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest_asyncio
from sqlalchemy import select

from app.config import Settings
from app.db.crud.fixtures import ensure_fixture_external_tables
from app.db.models.evolution import (
    EvolutionRunRecord,
    EvolutionRunTargetRecord,
    evolution_run_targets,
)
from app.main import create_app
from app.service.evolution.prepare import EvolutionPrepareService
from app.service.evolution.target_content import ResolvedTargetVersion
from app.service.evolution.template_blocks import split_template
from app.utils.definition import (
    TemplateBlock,
    body_fingerprints,
    definition_hash,
    normalize_definition_body,
)
from app.utils.time import SHANGHAI
from tests.identity.helpers import identity_settings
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

WORKSPACE_ID = "ws-820-hint"
TARGET_NAME = "report-writer"
TARGET_VERSION = "main"
TEMPLATE = "# 报告\n\n对 $ARGUMENTS 执行以下流程。\n\n## 尾部\n逐项确认后输出结论。"
PLAIN = "# 报告\n\n没有占位符的正文。"
SEPARATOR = "$ARGUMENTS"


def _blocks(body: str) -> tuple[TemplateBlock, ...]:
    normalized = normalize_definition_body(body)
    assert normalized is not None
    return split_template(normalized, SEPARATOR).blocks


class BlocksTargetResolver:
    """Resolve a bare version to a body hash plus the template block structure."""

    def __init__(self, body: str, *, edge: bool = False) -> None:
        self.body = body
        self.edge = edge

    async def resolve(
        self,
        *,
        object_type: str,
        repo_url: str,
        sub_dir: str,
        version: str,
    ) -> ResolvedTargetVersion:
        """Return the deterministic digest and blocks of the configured body."""
        del object_type, repo_url, sub_dir
        normalized = normalize_definition_body(self.body)
        assert normalized is not None
        structure = split_template(normalized, SEPARATOR)
        return ResolvedTargetVersion(
            version,
            f"digest:{definition_hash(self.body)}",
            blocks=structure.blocks,
            has_separator=structure.has_separator,
            separator_edge=self.edge or structure.edge,
            empty_blocks=structure.empty_blocks,
        )


@pytest_asyncio.fixture
async def hint_client(tmp_path: Path) -> AsyncIterator[Any]:
    """Provide an authenticated space administrator, one target, and one Session."""
    settings: Settings = identity_settings(tmp_path, ai_agent_failure_policy="degrade")
    app = create_app(
        settings,
        git_remote=FakeGitRemote(),
        target_version_resolver=BlocksTargetResolver(TEMPLATE),
    )
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        database = app.state.database
        await ensure_fixture_external_tables(database)
        await seed_workspace(database, WORKSPACE_ID)
        await seed_target(
            database,
            workspace_id=WORKSPACE_ID,
            object_name=TARGET_NAME,
            default_ref=TARGET_VERSION,
        )
        identity = await seed_identity(
            app,
            database,
            username="issue-820-hint-admin",
            workspace_id=WORKSPACE_ID,
            workspace_role="space_admin",
        )
        main_id = await seed_session(database, session_id="session-820-hint", started_at=NOW)
        aligned = TEMPLATE.replace("$ARGUMENTS", "本次参数")
        await seed_event(
            database,
            agent_id=main_id,
            event_index=0,
            kind="skill",
            name=TARGET_NAME,
            object_version=TARGET_VERSION,
            object_revision=f"digest:{definition_hash(aligned)}",
            definition_hash=definition_hash(aligned),
            body_fingerprints=body_fingerprints(aligned),
            triggered_at=NOW,
        )
        await seed_case(
            database,
            case_id="case-820-hint",
            session_id="session-820-hint",
            workspace_id=WORKSPACE_ID,
            case_type="self",
            object_name=TARGET_NAME,
            created_at=NOW,
        )
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client, identity.headers, database, app


async def test_target_hint_reports_the_detected_separator(hint_client: Any) -> None:
    """The wizard hint names the separator and the flagged member."""
    client, headers, _, _ = hint_client

    response = await client.post(
        f"/api/workspaces/{WORKSPACE_ID}/evolution/preview/target-hint",
        headers=headers,
        json={"targetType": "skill", "targetName": TARGET_NAME, "targetVersion": TARGET_VERSION},
    )

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["separator"] == SEPARATOR
    member = body["members"][0]
    assert member["hasSeparator"] is True
    assert member["resolved"] is True
    assert member["matchByName"] is False
    assert body["suggestNameMatch"] is False


async def test_target_hint_without_separator_is_explicit(hint_client: Any) -> None:
    """A template without the placeholder reports no separator."""
    client, headers, _, app = hint_client
    app.state.potential_preview._resolver = BlocksTargetResolver(PLAIN)

    response = await client.post(
        f"/api/workspaces/{WORKSPACE_ID}/evolution/preview/target-hint",
        headers=headers,
        json={"targetType": "skill", "targetName": TARGET_NAME, "targetVersion": TARGET_VERSION},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["separator"] == SEPARATOR
    assert body["members"][0]["hasSeparator"] is False
    assert body["suggestNameMatch"] is False


async def test_launch_freezes_the_template_blocks_on_the_run_member(hint_client: Any) -> None:
    """A run member snapshot keeps the ordered blocks of its template."""
    client, headers, database, _ = hint_client

    response = await client.post(
        f"/api/workspaces/{WORKSPACE_ID}/evolution/cluster-previews",
        headers=headers,
        json={
            "targetType": "skill",
            "targetName": TARGET_NAME,
            "targetVersion": TARGET_VERSION,
            "mode": "cluster_only",
            "cacheEnabled": False,
        },
    )

    assert response.status_code == 202
    run_id = response.json()["runId"]
    async with database.session() as session:
        row = (
            (
                await session.execute(
                    select(evolution_run_targets).where(evolution_run_targets.c.run_id == run_id),
                )
            )
            .mappings()
            .one()
        )
    assert row["has_separator"] is True
    expected = [block.to_json() for block in _blocks(TEMPLATE)]
    assert row["blocks"] == expected


def test_prepare_condition_carries_the_frozen_blocks() -> None:
    """The prepare matcher condition keeps the member's frozen blocks."""
    target = EvolutionRunTargetRecord(
        id="run-target-1",
        run_id="run-1",
        seq=0,
        object_type="skill",
        object_name=TARGET_NAME,
        target_version=TARGET_VERSION,
        target_revision=f"digest:{definition_hash(TEMPLATE)}",
        sub_dir="skills/report-writer",
        blocks=_blocks(TEMPLATE),
        has_separator=True,
    )
    run = EvolutionRunRecord(
        id="run-1",
        title="t",
        mode="cluster_only",
        engine_key="cluster_only",
        eval_config={},
        target_config_id="target-1",
        target_type="skill",
        target_name=TARGET_NAME,
        target_version=TARGET_VERSION,
        target_revision=f"digest:{definition_hash(TEMPLATE)}",
        repo_url="https://example.invalid/r.git",
        sub_dir="skills/report-writer",
        repo_path=None,
        base_ref=TARGET_VERSION,
        base_commit=None,
        branch_name=None,
        workspace_path=None,
        remote_name="origin",
        push_status="pending",
        pushed_at=None,
        push_error=None,
        window_from=date(2026, 11, 1),
        window_to=date(2026, 11, 30),
        models=[],
        status="preparing",
        blocked_stage=None,
        retry_attempts=0,
        next_retry_at=None,
        eval_status="pending",
        error_stage=None,
        error_message=None,
        error_at=None,
        progress_unit=0,
        stats={},
        created_by=None,
        created_at=datetime(2026, 11, 20, tzinfo=SHANGHAI),
        finished_at=None,
        workspace_id=WORKSPACE_ID,
        targets=(target,),
    )
    service = object.__new__(EvolutionPrepareService)
    condition = service._condition(
        run,
        ResolvedTargetVersion(
            TARGET_VERSION,
            f"digest:{definition_hash(TEMPLATE)}",
            blocks=_blocks(TEMPLATE),
            has_separator=True,
        ),
    )

    assert condition.targets[0].blocks == _blocks(TEMPLATE)
    assert condition.targets[0].has_separator is True
