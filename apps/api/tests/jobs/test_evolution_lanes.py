"""Bounded evolution lanes and their settings wiring."""

import asyncio
from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from app.config import DatabaseDialect, Settings
from app.db.base import Database
from app.db.crud.jobs import JobRepository
from app.db.models.jobs import JobRunRecord
from app.main import create_app
from app.service.events import EventBus
from app.service.jobs import JobRunner

JobEnvironment = tuple[Database, JobRepository, EventBus, JobRunner]
# Shared CI runners are heavily loaded; give lane scheduling generous headroom.
LANE_TIMEOUT_SECONDS = 60.0
EVOLUTION_EXECUTION_KINDS = (
    "evolution_advance",
    "evolution_apply",
    "evolution_finalize",
    "evolution_retry",
)
EVOLUTION_KINDS = ("evolution_prepare", *EVOLUTION_EXECUTION_KINDS)


def test_settings_default_both_evolution_lanes_to_four() -> None:
    """Both concurrency knobs start at 4 and accept the documented 1-8 range."""
    settings = Settings()

    assert settings.evolution_concurrency == 4
    assert settings.evolution_prepare_concurrency == 4
    assert Settings(evolution_concurrency=1).evolution_concurrency == 1
    assert Settings(evolution_concurrency=8).evolution_concurrency == 8
    assert Settings(evolution_prepare_concurrency=1).evolution_prepare_concurrency == 1
    assert Settings(evolution_prepare_concurrency=8).evolution_prepare_concurrency == 8


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("evolution_concurrency", 0),
        ("evolution_concurrency", 9),
        ("evolution_prepare_concurrency", 0),
        ("evolution_prepare_concurrency", 9),
    ],
)
def test_settings_reject_out_of_range_evolution_concurrency(
    field: str,
    value: int,
) -> None:
    """Values outside 1-8 fail at Settings parse time instead of reaching the runner."""
    with pytest.raises(ValidationError):
        Settings(**{field: value})  # type: ignore[arg-type]


def test_settings_read_evolution_lane_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both knobs use the HE_ prefix and empty values do not override defaults."""
    monkeypatch.setenv("HE_EVOLUTION_CONCURRENCY", "2")
    monkeypatch.setenv("HE_EVOLUTION_PREPARE_CONCURRENCY", "3")
    settings = Settings()
    assert settings.evolution_concurrency == 2
    assert settings.evolution_prepare_concurrency == 3

    monkeypatch.setenv("HE_EVOLUTION_CONCURRENCY", "")
    monkeypatch.setenv("HE_EVOLUTION_PREPARE_CONCURRENCY", "   ")
    empty = Settings()
    assert empty.evolution_concurrency == 4
    assert empty.evolution_prepare_concurrency == 4

    monkeypatch.delenv("HE_EVOLUTION_CONCURRENCY")
    monkeypatch.delenv("HE_EVOLUTION_PREPARE_CONCURRENCY")
    defaults = Settings()
    assert defaults.evolution_concurrency == 4
    assert defaults.evolution_prepare_concurrency == 4


def test_create_app_registers_evolution_lane_limits(tmp_path: Path) -> None:
    """The composition root binds both settings to the evolution kinds only."""
    app = create_app(
        Settings(
            db_dialect=DatabaseDialect.SQLITE,
            data_dir=tmp_path / "db",
            jwt_secret=SecretStr("bugfix-83-composition-secret"),
            evolution_concurrency=3,
            evolution_prepare_concurrency=2,
        ),
    )

    lanes = app.state.jobs._kind_lanes
    for kind in EVOLUTION_EXECUTION_KINDS:
        assert lanes[kind]._value == 3
    assert lanes["evolution_prepare"]._value == 2
    assert "sync" not in lanes
    assert "pull" not in lanes


async def test_four_different_runs_advance_in_parallel(job_environment: JobEnvironment) -> None:
    """A lane registered with limit 4 admits four different runs at once."""
    _, _, _, runner = job_environment
    release = asyncio.Event()
    first_four = asyncio.Event()
    active = 0
    max_active = 0

    async def hold(_job: JobRunRecord) -> dict[str, object]:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        if active == 4:
            first_four.set()
        await release.wait()
        active -= 1
        return {"ok": True}

    runner.register_handler("evolution_advance", hold, concurrency_limit=4)
    await runner.start()
    submitted = [
        await runner.submit(
            kind="evolution_advance",
            payload={},
            ref_id=f"run-advance-{index}",
            created_by=None,
        )
        for index in range(6)
    ]

    await asyncio.wait_for(first_four.wait(), timeout=LANE_TIMEOUT_SECONDS)
    assert max_active == 4

    release.set()
    for job in submitted:
        await asyncio.wait_for(runner.wait(job.id), timeout=LANE_TIMEOUT_SECONDS)
    assert max_active == 4


async def test_four_different_runs_prepare_in_parallel(job_environment: JobEnvironment) -> None:
    """The prepare lane also admits four different runs at once."""
    _, _, _, runner = job_environment
    release = asyncio.Event()
    first_four = asyncio.Event()
    active = 0
    max_active = 0

    async def hold(_job: JobRunRecord) -> dict[str, object]:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        if active == 4:
            first_four.set()
        await release.wait()
        active -= 1
        return {"ok": True}

    runner.register_handler("evolution_prepare", hold, concurrency_limit=4)
    await runner.start()
    submitted = [
        await runner.submit(
            kind="evolution_prepare",
            payload={},
            ref_id=f"run-prepare-{index}",
            created_by=None,
        )
        for index in range(6)
    ]

    await asyncio.wait_for(first_four.wait(), timeout=LANE_TIMEOUT_SECONDS)
    assert max_active == 4

    release.set()
    for job in submitted:
        await asyncio.wait_for(runner.wait(job.id), timeout=LANE_TIMEOUT_SECONDS)
    assert max_active == 4


@pytest.mark.parametrize("kind", ["evolution_prepare", "evolution_advance"])
async def test_limit_one_serializes_the_lane(
    job_environment: JobEnvironment,
    kind: str,
) -> None:
    """Setting either evolution lane to 1 restores strict serial execution."""
    _, _, _, runner = job_environment
    release = asyncio.Event()
    started = asyncio.Event()
    started_refs: list[str] = []
    first_ref = f"{kind}-serial-0"
    second_ref = f"{kind}-serial-1"
    active = 0
    max_active = 0

    async def hold(job: JobRunRecord) -> dict[str, object]:
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        started_refs.append(job.ref_id or "")
        started.set()
        await release.wait()
        active -= 1
        return {"ok": True}

    runner.register_handler(kind, hold, concurrency_limit=1)
    await runner.start()
    first = await runner.submit(
        kind=kind,
        payload={},
        ref_id=first_ref,
        created_by=None,
    )
    second = await runner.submit(
        kind=kind,
        payload={},
        ref_id=second_ref,
        created_by=None,
    )

    # Either queued job may win the single permit; only one may enter at a time.
    await asyncio.wait_for(started.wait(), timeout=LANE_TIMEOUT_SECONDS)
    assert len(started_refs) == 1
    await asyncio.sleep(0.5)
    assert len(started_refs) == 1

    release.set()
    await asyncio.wait_for(runner.wait(first.id), timeout=LANE_TIMEOUT_SECONDS)
    await asyncio.wait_for(runner.wait(second.id), timeout=LANE_TIMEOUT_SECONDS)
    assert max_active == 1
    assert set(started_refs) == {first_ref, second_ref}


async def test_slow_sync_does_not_block_evolution_advance(
    job_environment: JobEnvironment,
) -> None:
    """A long sync holds the serial lane without delaying an evolution advance."""
    _, _, _, runner = job_environment
    sync_release = asyncio.Event()
    sync_started = asyncio.Event()
    advance_started = asyncio.Event()

    async def slow_sync(_job: JobRunRecord) -> dict[str, object]:
        sync_started.set()
        await sync_release.wait()
        return {"ok": True}

    async def advance(_job: JobRunRecord) -> dict[str, object]:
        advance_started.set()
        return {"ok": True}

    runner.register_handler("sync", slow_sync)
    runner.register_handler("evolution_advance", advance, concurrency_limit=4)
    await runner.start()
    sync_job = await runner.submit(kind="sync", payload={}, ref_id="sync-slow", created_by=None)
    await asyncio.wait_for(sync_started.wait(), timeout=LANE_TIMEOUT_SECONDS)
    advance_job = await runner.submit(
        kind="evolution_advance",
        payload={},
        ref_id="run-independent",
        created_by=None,
    )

    await asyncio.wait_for(advance_started.wait(), timeout=LANE_TIMEOUT_SECONDS)
    assert (await runner.get(sync_job.id)).status == "running"

    sync_release.set()
    await asyncio.wait_for(runner.wait(sync_job.id), timeout=LANE_TIMEOUT_SECONDS)
    await asyncio.wait_for(runner.wait(advance_job.id), timeout=LANE_TIMEOUT_SECONDS)
