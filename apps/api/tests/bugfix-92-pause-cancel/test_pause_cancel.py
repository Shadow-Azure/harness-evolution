"""A pause cancels in-flight awaits instead of waiting for them to finish."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import pytest_asyncio

from app.db.base import Database
from app.db.crud.evolution import EvolutionRepository
from app.db.crud.evolution_control import EvolutionControlRepository
from app.db.crud.jobs import JobRepository
from app.db.crud.run_events import SqlRunEventStore
from app.db.models.evolution import EvolutionRunRecord
from app.db.models.jobs import JobRunRecord
from app.service.events import EventBus
from app.service.evolution.control import EvolutionControlService
from app.service.evolution.engine.contracts import RunBlocked
from app.service.evolution.events import EvolutionRunEventService
from app.service.jobs import JobRunner
from tests.v2_acceptance_support import migrated_database

NOW = datetime(2026, 12, 2, 15, 0, tzinfo=ZoneInfo("Asia/Shanghai"))


@dataclass(frozen=True)
class State:
    """Migrated SQLite state with one real durable event service."""

    database: Database
    repository: EvolutionRepository
    events: EvolutionRunEventService
    bus: EventBus


@pytest_asyncio.fixture
async def state(tmp_path: Path) -> AsyncIterator[State]:
    """Provide the same persistence boundary production uses."""
    database = await migrated_database(tmp_path, "bugfix-92-pause.db")
    repository = EvolutionRepository(database)
    bus = EventBus(queue_capacity=16)
    events = EvolutionRunEventService(SqlRunEventStore(database), repository, bus)
    try:
        yield State(database=database, repository=repository, events=events, bus=bus)
    finally:
        await bus.close()
        await database.dispose()


async def _create_run(
    repository: EvolutionRepository,
    run_id: str,
    *,
    status: str = "running",
    progress_unit: int = 5,
) -> EvolutionRunRecord:
    """Insert one active run with only the facts pause control reads."""
    await repository.create_run(
        {
            "id": run_id,
            "title": f"pause {run_id}",
            "mode": "full",
            "engine_key": "full",
            "eval_config": {},
            "evolution_object_id": None,
            "target_type": "skill",
            "target_name": "deep-research",
            "target_version": "v2.0.0",
            "repo_url": "https://example.invalid/skills.git",
            "sub_dir": "skills/deep-research",
            "branch_name": f"evo/20261202-{run_id}",
            "status": status,
            "progress_unit": progress_unit,
            "created_by": None,
            "created_at": NOW,
        },
    )
    run = await repository.get_run(run_id)
    assert run is not None
    return run


async def _eventually(
    predicate: Callable[[], Awaitable[Any]],
    *,
    budget_seconds: float = 5.0,
) -> Any:
    """Wait for one observable state without assuming a fixed scheduling order."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + budget_seconds
    while loop.time() < deadline:
        value = await predicate()
        if value:
            return value
        await asyncio.sleep(0.01)
    raise AssertionError("condition did not become true before the deadline")


async def _paused_run(repository: EvolutionRepository, run_id: str) -> EvolutionRunRecord | None:
    run = await repository.get_run(run_id)
    return run if run is not None and run.control_state == "paused" else None


def _build_runner(state: State) -> tuple[JobRunner, EvolutionControlService]:
    runner = JobRunner(JobRepository(state.database), state.bus, run_events=state.events)
    control = EvolutionControlService(
        EvolutionControlRepository(state.database),
        state.events,
        runner.schedule,
    )
    runner.set_evolution_control(control, state.repository)
    return runner, control


@pytest.mark.asyncio
async def test_pause_cancels_a_forever_handler_and_acknowledges_quickly(state: State) -> None:
    """A handler stuck in one await must yield as soon as the user pauses."""
    run = await _create_run(state.repository, "run-pause-forever")
    runner, control = _build_runner(state)
    entered = asyncio.Event()

    async def forever(_job: JobRunRecord) -> Mapping[str, Any]:
        entered.set()
        await asyncio.Event().wait()
        return {}

    runner.register_handler("evolution_advance", forever)
    try:
        job = await runner.submit(
            kind="evolution_advance",
            ref_id=run.id,
            payload={},
            created_by=None,
        )
        await asyncio.wait_for(entered.wait(), timeout=5)
        loop = asyncio.get_running_loop()
        started = loop.time()
        requested = await control.pause(run.id, run.workspace_id, "operator")
        assert requested.control_state == "pause_requested"
        paused = await _eventually(lambda: _paused_run(state.repository, run.id))
        elapsed = loop.time() - started
        assert elapsed < 5
        assert paused.paused_at is not None

        terminal = await JobRepository(state.database).get(job.id)
        assert terminal is not None
        assert terminal.status == "completed"
        assert terminal.result == {"runId": run.id, "yielded": True}

        page = await state.events.list(run.id, after_seq=0, limit=20, level=None)
        assert [event.event_type for event in page.items] == [
            "run_pause_requested",
            "run_paused",
        ]
        assert page.items[0].payload is not None
        assert page.items[0].payload["jobKinds"] == ["evolution_advance"]
        assert page.items[0].payload["jobStages"] == ["step"]
        assert page.items[0].payload["jobIds"] == [job.id]
    finally:
        await runner.close()


@pytest.mark.parametrize(
    "kind",
    ["evolution_prepare", "evolution_advance", "evolution_apply", "evolution_finalize"],
)
@pytest.mark.asyncio
async def test_pause_cancels_each_stage_job_kind(state: State, kind: str) -> None:
    """Every evolution stage kind shares the same in-flight cancellation path."""
    run = await _create_run(state.repository, f"run-pause-{kind}")
    runner, control = _build_runner(state)
    entered = asyncio.Event()

    async def forever(_job: JobRunRecord) -> Mapping[str, Any]:
        entered.set()
        await asyncio.Event().wait()
        return {}

    runner.register_handler(kind, forever)
    try:
        job = await runner.submit(kind=kind, ref_id=run.id, payload={}, created_by=None)
        await asyncio.wait_for(entered.wait(), timeout=5)
        requested = await control.pause(run.id, run.workspace_id, "operator")
        assert requested.control_state == "pause_requested"
        await _eventually(lambda: _paused_run(state.repository, run.id))
        terminal = await JobRepository(state.database).get(job.id)
        assert terminal is not None
        assert terminal.status == "completed"
        assert terminal.result == {"runId": run.id, "yielded": True}
    finally:
        await runner.close()


@pytest.mark.asyncio
async def test_pause_cancels_prepare_and_its_attribution_child(state: State) -> None:
    """The pause transaction selects both the stage job and its attribution child."""
    run = await _create_run(
        state.repository, "run-pause-batch", status="preparing", progress_unit=3
    )
    runner, control = _build_runner(state)
    prepare_entered = asyncio.Event()
    batch_entered = asyncio.Event()

    async def prepare(_job: JobRunRecord) -> Mapping[str, Any]:
        prepare_entered.set()
        await asyncio.Event().wait()
        return {}

    async def batch(_job: JobRunRecord) -> Mapping[str, Any]:
        batch_entered.set()
        await asyncio.Event().wait()
        return {}

    runner.register_handler("evolution_prepare", prepare)
    runner.register_handler("attribution_batch", batch, concurrency_limit=2)
    try:
        parent = await runner.submit(
            kind="evolution_prepare",
            ref_id=run.id,
            payload={},
            created_by=None,
        )
        child = await JobRepository(state.database).insert(
            kind="attribution_batch",
            payload={"runId": run.id, "source": "prepare"},
            ref_id=run.id,
            created_by=None,
        )
        runner.schedule(child.id)
        await asyncio.wait_for(
            asyncio.gather(prepare_entered.wait(), batch_entered.wait()),
            timeout=5,
        )

        requested = await control.pause(run.id, run.workspace_id, "operator")
        assert requested.control_state == "pause_requested"
        await _eventually(lambda: _paused_run(state.repository, run.id))

        jobs = JobRepository(state.database)
        for job_id in (parent.id, child.id):
            terminal = await jobs.get(job_id)
            assert terminal is not None
            assert terminal.status == "completed"
            assert terminal.result == {"runId": run.id, "yielded": True}
        page = await state.events.list(run.id, after_seq=0, limit=20, level=None)
        assert [event.event_type for event in page.items] == [
            "run_pause_requested",
            "run_paused",
        ]
        assert page.items[0].payload is not None
        assert set(page.items[0].payload["jobKinds"]) == {
            "evolution_prepare",
            "attribution_batch",
        }
    finally:
        await runner.close()


@pytest.mark.asyncio
async def test_pause_retires_a_queued_attribution_child(state: State) -> None:
    """A child that has not started is fenced before an acknowledged pause."""
    run = await _create_run(
        state.repository, "run-pause-queued", status="preparing", progress_unit=3
    )
    runner, control = _build_runner(state)
    try:
        child = await JobRepository(state.database).insert(
            kind="attribution_batch",
            payload={"runId": run.id, "source": "prepare"},
            ref_id=run.id,
            created_by=None,
        )
        view = await control.pause(run.id, run.workspace_id, "operator")
        assert view.control_state == "paused"
        terminal = await JobRepository(state.database).get(child.id)
        assert terminal is not None
        assert terminal.status == "completed"
        assert terminal.result == {"runId": run.id, "yielded": True}
    finally:
        await runner.close()


class SlowBlockedEvents(EvolutionRunEventService):
    """Hold the blocked event write open so a pause lands during finalization."""

    def __init__(
        self, *args: Any, entered: asyncio.Event, release: asyncio.Event, **kwargs: Any
    ) -> None:
        super().__init__(*args, **kwargs)
        self._entered = entered
        self._release = release

    async def record_blocked(self, run_id: str, **kwargs: Any) -> int:
        """Signal that terminal bookkeeping is in flight, then persist it."""
        self._entered.set()
        await self._release.wait()
        return await super().record_blocked(run_id, **kwargs)


@pytest.mark.asyncio
async def test_pause_during_terminal_bookkeeping_keeps_the_real_blocked_outcome(
    state: State,
) -> None:
    """Cancellation must not drop an outcome the handler already decided."""
    run = await _create_run(state.repository, "run-pause-blocked")
    entered, release = asyncio.Event(), asyncio.Event()
    events = SlowBlockedEvents(
        SqlRunEventStore(state.database),
        state.repository,
        state.bus,
        entered=entered,
        release=release,
    )
    runner = JobRunner(JobRepository(state.database), state.bus, run_events=events)
    control = EvolutionControlService(
        EvolutionControlRepository(state.database),
        events,
        runner.schedule,
    )
    runner.set_evolution_control(control, state.repository)

    async def blocked(_job: JobRunRecord) -> Mapping[str, Any]:
        raise RunBlocked("remote unavailable", stage="push", retryable=True, next_retry_at=NOW)

    runner.register_handler("evolution_advance", blocked)
    try:
        job = await runner.submit(
            kind="evolution_advance",
            ref_id=run.id,
            payload={},
            created_by=None,
        )
        await asyncio.wait_for(entered.wait(), timeout=5)
        assert (
            await control.pause(run.id, run.workspace_id, "operator")
        ).control_state == "pause_requested"
        release.set()
        await runner.wait(job.id)
        current = await state.repository.get_run(run.id)
        assert current is not None
        assert current.status == "blocked"
        assert current.blocked_stage == "push"
        terminal = await JobRepository(state.database).get(job.id)
        assert terminal is not None
        assert terminal.status == "failed"
    finally:
        release.set()
        await runner.close()


class SlowAckControl(EvolutionControlService):
    """Hold the pause acknowledgement open so a late cancel can hit it."""

    def __init__(
        self,
        repository: EvolutionControlRepository,
        events: EvolutionRunEventService,
        schedule: Any,
        *,
        entered: asyncio.Event,
        release: asyncio.Event,
    ) -> None:
        super().__init__(repository, events, schedule)
        self._entered = entered
        self._release = release

    async def acknowledge(self, run_id: str) -> None:
        """Signal that the terminal acknowledgement is in flight."""
        self._entered.set()
        await self._release.wait()
        await super().acknowledge(run_id)


@pytest.mark.asyncio
async def test_late_pause_cancel_does_not_interrupt_terminal_acknowledgement(
    state: State,
) -> None:
    """A pause that races a completed job must not strand its acknowledgement."""
    run = await _create_run(state.repository, "run-pause-ack")
    started = asyncio.Event()
    finish = asyncio.Event()
    ack_entered = asyncio.Event()
    ack_release = asyncio.Event()
    runner = JobRunner(JobRepository(state.database), state.bus, run_events=state.events)
    control = SlowAckControl(
        EvolutionControlRepository(state.database),
        state.events,
        runner.schedule,
        entered=ack_entered,
        release=ack_release,
    )
    runner.set_evolution_control(control, state.repository)

    async def quickly(_job: JobRunRecord) -> Mapping[str, Any]:
        started.set()
        await finish.wait()
        return {}

    runner.register_handler("evolution_advance", quickly)
    try:
        job = await runner.submit(
            kind="evolution_advance",
            ref_id=run.id,
            payload={},
            created_by=None,
        )
        await asyncio.wait_for(started.wait(), timeout=5)
        # Pause through the repository only, so this test controls exactly when
        # the late cancel arrives relative to the job's terminal write.
        requested = await EvolutionControlRepository(state.database).pause(
            run.id, run.workspace_id, "operator"
        )
        assert requested.run.control_state == "pause_requested"
        finish.set()
        await asyncio.wait_for(ack_entered.wait(), timeout=5)
        assert runner.request_pause(run.id, (job.id,)) == 0
        ack_release.set()
        await _eventually(lambda: _paused_run(state.repository, run.id))
    finally:
        ack_release.set()
        await runner.close()
