"""Prepare-stage push retry and blocked-detail propagation."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from app.service.evolution import prepare as prepare_module
from app.service.evolution.engine.contracts import RunBlocked
from app.service.evolution.prepare import EvolutionPrepareService
from app.third_party_api.git.workspace import GitOperationError
from app.utils.time import now_shanghai


class _RaisingWorkspaces:
    """A workspace preparer that always raises the supplied push failure."""

    def __init__(self, error: GitOperationError) -> None:
        self._error = error
        self.calls = 0

    async def prepare_with_checkpoint(
        self,
        run: object,
        *,
        checkpoint: object = None,
    ) -> None:
        """Count one attempt and fail with the configured error."""
        self.calls += 1
        raise self._error


def _service(workspaces: object) -> EvolutionPrepareService:
    """Build the prepare service with only the push failure seam bound."""
    return EvolutionPrepareService(
        runs=AsyncMock(),
        candidates=None,  # type: ignore[arg-type]
        attributions=None,  # type: ignore[arg-type]
        matcher=None,  # type: ignore[arg-type]
        attribution=None,  # type: ignore[arg-type]
        workspaces=workspaces,  # type: ignore[arg-type]
    )


def _run(retry_attempts: int = 0) -> Any:
    """Return the minimal run facts consumed by workspace preparation."""
    return SimpleNamespace(
        id="run-push-retry",
        repo_url="https://github.com/acme/widgets.git",
        retry_attempts=retry_attempts,
    )


def _job() -> Any:
    """Return the minimal job identity consumed by workspace preparation."""
    return SimpleNamespace(id="job-push-retry")


async def test_terminal_push_failure_keeps_the_cause_and_skips_retry() -> None:
    """A 401 blocks immediately with the provider status in the detail."""
    error = GitOperationError(
        "push fork preparation failed (HTTP 401: token rejected or expired)",
        stage="push",
        retryable=False,
    )
    workspaces = _RaisingWorkspaces(error)
    service = _service(workspaces)

    with pytest.raises(RunBlocked) as blocked:
        await service._prepare_workspace(_run(), _job())

    assert workspaces.calls == 1
    assert blocked.value.stage == "push"
    assert blocked.value.next_retry_at is None
    assert "HTTP 401" in (blocked.value.detail or "")
    service._runs.mark_blocked.assert_awaited_once()  # type: ignore[attr-defined]
    kwargs = service._runs.mark_blocked.await_args.kwargs  # type: ignore[attr-defined]
    assert kwargs["next_retry_at"] is None
    assert kwargs["retry_attempts"] == 0
    assert "HTTP 401" in kwargs["message"]


async def test_transient_push_failure_retries_three_times_then_backs_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 503 gets three immediate attempts and then the one-minute backoff."""
    error = GitOperationError(
        "push fork preparation failed (HTTP 503: host temporarily unavailable)",
        stage="push",
        retryable=True,
    )
    workspaces = _RaisingWorkspaces(error)
    service = _service(workspaces)
    waits: list[None] = []

    async def wait() -> None:
        waits.append(None)

    monkeypatch.setattr(service, "_wait_before_push_retry", wait)

    with pytest.raises(RunBlocked) as blocked:
        await service._prepare_workspace(_run(), _job())

    assert workspaces.calls == prepare_module.PUSH_RETRY_ATTEMPTS
    assert len(waits) == prepare_module.PUSH_RETRY_ATTEMPTS - 1
    assert blocked.value.next_retry_at is not None
    expected = now_shanghai() + timedelta(minutes=1)
    assert abs((blocked.value.next_retry_at - expected).total_seconds()) < 10
    kwargs = service._runs.mark_blocked.await_args.kwargs  # type: ignore[attr-defined]
    assert kwargs["next_retry_at"] == blocked.value.next_retry_at
    assert kwargs["retry_attempts"] == 0
    assert "HTTP 503" in kwargs["message"]


@pytest.mark.parametrize(
    ("attempts", "delay_minutes"),
    [(0, 1), (1, 5), (2, 15), (3, None)],
)
async def test_backoff_follows_the_design_ladder_and_keeps_the_attempt_count(
    monkeypatch: pytest.MonkeyPatch,
    attempts: int,
    delay_minutes: int | None,
) -> None:
    """The run keeps its retry counter and uses the frozen 1/5/15-minute ladder."""
    error = GitOperationError(
        "push fork preparation failed (HTTP 503: host temporarily unavailable)",
        stage="push",
        retryable=True,
    )
    service = _service(_RaisingWorkspaces(error))

    async def wait() -> None:
        return None

    monkeypatch.setattr(service, "_wait_before_push_retry", wait)

    with pytest.raises(RunBlocked) as blocked:
        await service._prepare_workspace(_run(attempts), _job())

    assert blocked.value.retry_attempts == attempts
    kwargs = service._runs.mark_blocked.await_args.kwargs  # type: ignore[attr-defined]
    assert kwargs["retry_attempts"] == attempts
    if delay_minutes is None:
        assert blocked.value.next_retry_at is None
        assert kwargs["next_retry_at"] is None
        return
    expected = now_shanghai() + timedelta(minutes=delay_minutes)
    assert blocked.value.next_retry_at is not None
    assert abs((blocked.value.next_retry_at - expected).total_seconds()) < 10
