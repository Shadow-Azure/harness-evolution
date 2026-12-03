"""User control independent of evolution execution and blocked-run recovery."""

from collections.abc import Callable
from datetime import datetime

from app.db.crud.evolution import EvolutionRepository
from app.db.crud.evolution_control import ACTIVE_RUN, ControlChange, EvolutionControlRepository
from app.db.models.evolution import EvolutionRunRecord, RunControlState
from app.service.evolution.events import EvolutionRunEventService
from app.service.identity.schemas import IdentityModel


class EvolutionRunControl(IdentityModel):
    """Server-authoritative controls shared by mutations, cards and details."""

    run_id: str
    control_state: RunControlState = "running"
    pause_requested_at: datetime | None = None
    paused_at: datetime | None = None
    paused_by: str | None = None
    can_cancel: bool = False
    can_pause: bool = False
    can_resume: bool = False


def control_view(run: EvolutionRunRecord) -> EvolutionRunControl:
    active = run.status in ACTIVE_RUN
    return EvolutionRunControl(
        run_id=run.id,
        control_state=run.control_state,
        pause_requested_at=run.pause_requested_at,
        paused_at=run.paused_at,
        paused_by=run.paused_by,
        can_cancel=run.status == "blocked" and run.control_state != "cancel_requested",
        can_pause=active and run.control_state == "running",
        can_resume=active and run.control_state == "paused",
    )


class PauseAtCheckpoint(Exception):
    """The handler has persisted its current unit and can release the worker."""


async def checkpoint(runs: EvolutionRepository, run_id: str) -> None:
    run = await runs.get_run(run_id)
    if run and run.control_state != "running":
        raise PauseAtCheckpoint


class EvolutionControlService:
    def __init__(
        self,
        repository: EvolutionControlRepository,
        events: EvolutionRunEventService,
        schedule: Callable[[str], None],
        request_pause: Callable[[str, tuple[str, ...]], int] | None = None,
    ) -> None:
        self.repository = repository
        self._events = events
        self._schedule = schedule
        self._request_pause = request_pause

    def set_pause_requester(
        self, request_pause: Callable[[str, tuple[str, ...]], int] | None
    ) -> None:
        """Bind the local runner after both services share the same process."""
        self._request_pause = request_pause

    def _publish(self, change: ControlChange) -> EvolutionRunControl:
        for event in change.events:
            self._events.publish_committed(event)
        return control_view(change.run)

    async def cancel(self, run_id: str, wid: str, actor: str) -> EvolutionRunControl:
        return self._publish(await self.repository.cancel(run_id, wid, actor))

    async def pause(self, run_id: str, wid: str, actor: str) -> EvolutionRunControl:
        change = await self.repository.pause(run_id, wid, actor)
        view = self._publish(change)
        # The transaction has committed ``pause_requested``; cancelling the
        # selected local tasks lets their cancellation handler complete as
        # ``yielded`` and acknowledge ``paused`` without waiting for the next
        # cooperative checkpoint.
        if self._request_pause is not None and change.active_jobs:
            self._request_pause(run_id, tuple(job.id for job in change.active_jobs))
        return view

    async def resume(self, run_id: str, wid: str, actor: str) -> EvolutionRunControl:
        change = await self.repository.resume(run_id, wid, actor)
        try:
            return self._publish(change)
        finally:
            if change.job_id:
                self._schedule(change.job_id)

    async def acknowledge(self, run_id: str) -> None:
        change = await self.repository.acknowledge(run_id)
        if change:
            self._publish(change)
