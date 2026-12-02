"""Evolution-object resolution and cross-object member reuse contracts."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from app.config import DatabaseDialect, Settings
from app.db.base import Database
from app.db.crud.evolution_targets import (
    EvolutionTargetMemberConflict,
    EvolutionTargetRepository,
)
from app.db.factory import create_database
from app.db.migrate import upgrade_database
from app.errors import AppError, ErrorCode
from app.service.evolution.targets import (
    EvolutionTargetMemberWrite,
    EvolutionTargetService,
    EvolutionTargetWrite,
)

APP_ROOT = Path(__file__).resolve().parents[2] / "app"


class _Remote:
    """Accept every repository and return one deterministic tag list."""

    async def validate(self, repo_url: str, ref: str) -> None:
        """Accept one configured repository and ref."""
        del repo_url, ref

    async def list_tags(self, repo_url: str) -> list[str]:
        """Return one stable tag."""
        del repo_url
        return ["v2.4.0"]


def _settings(tmp_path: Path) -> Settings:
    """Return one isolated SQLite database target."""
    return Settings(
        db_dialect=DatabaseDialect.SQLITE,
        db_url=f"sqlite+aiosqlite:///{tmp_path / 'target-resolution.db'}",
    )


def _write(*names: str) -> EvolutionTargetWrite:
    """Build one evolution-object write from member names."""
    return EvolutionTargetWrite(
        repo_url="https://git.example.com/agent-skills.git",
        default_ref="v2.4.0",
        validation_project_id="val-skills",
        test_project_id="test-skills",
        primary_metric_key="resolved_rate",
        enabled=True,
        members=[
            EvolutionTargetMemberWrite(
                object_type="skill",
                object_name=name,
                sub_dir=f"skills/{name}",
            )
            for name in names
        ],
    )


@pytest.fixture
async def repository(tmp_path: Path) -> AsyncIterator[EvolutionTargetRepository]:
    """Migrate one isolated database and bind the real target repository."""
    database: Database = create_database(_settings(tmp_path))
    await database.start()
    await upgrade_database(database)
    try:
        yield EvolutionTargetRepository(database)
    finally:
        await database.dispose()


@pytest.fixture
async def service(
    repository: EvolutionTargetRepository,
) -> AsyncIterator[EvolutionTargetService]:
    """Bind the real target service to the migrated repository."""
    yield EvolutionTargetService(repository, _Remote())  # type: ignore[arg-type]


async def test_same_member_can_be_saved_in_two_evolution_objects(
    service: EvolutionTargetService,
) -> None:
    """Reusing one member in a second object succeeds and both stay resolvable."""
    first = await service.create(_write("deep-research"), created_by=None)
    second = await service.create(_write("deep-research"), created_by=None)

    assert first.id != second.id
    rows = await service.enabled_objects("skill", "deep-research")
    assert {row.id for row in rows} == {first.id, second.id}
    assert all(
        [member.object_name for member in row.member_objects] == ["deep-research"] for row in rows
    )

    assert (await service.enabled_object_by_id(first.id)).id == first.id
    assert (await service.enabled_object_by_id(second.id)).id == second.id


async def test_legacy_object_resolution_is_ambiguous_not_first(
    service: EvolutionTargetService,
) -> None:
    """Two enabled matches report every candidate instead of returning the first."""
    first = await service.create(_write("deep-research"), created_by=None)
    second = await service.create(_write("deep-research"), created_by=None)

    with pytest.raises(AppError) as caught:
        await service.enabled_object("skill", "deep-research")

    assert caught.value.status_code == 409
    assert caught.value.code == ErrorCode.EVOLUTION_OBJECT_AMBIGUOUS
    candidates = caught.value.details["candidates"]
    assert {item["id"] for item in candidates} == {first.id, second.id}
    assert {item["objectName"] for item in candidates} == {"deep-research"}
    assert {item["workspaceId"] for item in candidates} == {"ws-default"}
    assert all(
        item["members"] == [{"objectType": "skill", "objectName": "deep-research"}]
        for item in candidates
    )
    assert caught.value.details["workspaces"] == ["ws-default"]


async def test_single_enabled_match_still_resolves(
    service: EvolutionTargetService,
) -> None:
    """A unique legacy match keeps the single-object compatibility behavior."""
    created = await service.create(_write("deep-research"), created_by=None)

    resolved = await service.enabled_object("skill", "deep-research")

    assert resolved.id == created.id


async def test_duplicate_member_inside_one_object_is_still_422(
    service: EvolutionTargetService,
) -> None:
    """A duplicate member inside one object is rejected before persistence."""
    with pytest.raises(AppError) as caught:
        await service.create(_write("deep-research", "deep-research"), created_by=None)

    assert caught.value.status_code == 422
    assert caught.value.code == ErrorCode.REPO_INVALID
    assert caught.value.details["reason"] == "member_duplicated"


async def test_per_object_member_uniqueness_race_is_422(
    repository: EvolutionTargetRepository,
) -> None:
    """The per-object unique index still maps a raced duplicate to member_duplicated."""
    values = {
        "repo_url": "https://git.example.com/agent-skills.git",
        "default_ref": "v2.4.0",
        "validation_project_id": "val-skills",
        "test_project_id": "test-skills",
        "primary_metric_key": "resolved_rate",
        "enabled": True,
        "object_type": "skill",
        "object_name": "deep-research",
        "sub_dir": "skills/deep-research",
        "members": [
            {
                "object_type": "skill",
                "object_name": "deep-research",
                "sub_dir": "skills/deep-research",
            },
            {
                "object_type": "skill",
                "object_name": "deep-research",
                "sub_dir": "skills/deep-research",
            },
        ],
    }
    with pytest.raises(EvolutionTargetMemberConflict):
        await repository.insert(values)


def test_member_already_configured_has_no_producer() -> None:
    """The retired uniqueness error appears only in the error catalog."""
    offenders = [
        str(path.relative_to(APP_ROOT))
        for root in ("service", "api")
        for path in (APP_ROOT / root).rglob("*.py")
        if "MEMBER_ALREADY_CONFIGURED" in path.read_text(encoding="utf-8")
    ]

    assert offenders == []
