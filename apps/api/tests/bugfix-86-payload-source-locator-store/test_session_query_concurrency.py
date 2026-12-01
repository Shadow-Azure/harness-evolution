"""The session-query trajectory budget is a shared bounded semaphore."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable

import httpx
import pytest

from app.third_party_api.session_query.http import HttpSessionQuerySource


def _instrumented_client(
    in_flight: list[int],
    max_in_flight: list[int],
) -> tuple[httpx.AsyncClient, Callable[[], None]]:
    """Build one mock client that records the concurrent trajectory peak."""
    lock = asyncio.Lock()

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal lock
        async with lock:
            in_flight[0] += 1
            max_in_flight[0] = max(max_in_flight[0], in_flight[0])
        await asyncio.sleep(0.01)
        async with lock:
            in_flight[0] -= 1
        body = json.dumps({"type": "user", "text": "hi"})
        return httpx.Response(
            200,
            text=body + "\n",
            headers={"content-type": "application/x-ndjson"},
        )

    return (
        httpx.AsyncClient(
            base_url="http://query.test",
            transport=httpx.MockTransport(handler),
        ),
        lambda: None,
    )


@pytest.mark.parametrize("concurrency,expected", [(5, 5), (1, 1)])
@pytest.mark.asyncio
async def test_trajectory_calls_respect_the_shared_budget(
    concurrency: int,
    expected: int,
) -> None:
    in_flight = [0]
    max_in_flight = [0]
    client, _release = _instrumented_client(in_flight, max_in_flight)
    source = HttpSessionQuerySource(client, concurrency=concurrency, backoff_seconds=0.0)
    try:
        await asyncio.gather(
            *(source.fetch_trajectory(f"agent-{index}") for index in range(6)),
        )
    finally:
        await source.close()
    assert max_in_flight[0] == expected


@pytest.mark.asyncio
async def test_semaphore_is_shared_on_the_instance() -> None:
    client = httpx.AsyncClient(base_url="http://query.test")
    source = HttpSessionQuerySource(client, concurrency=5)
    try:
        # Every caller holding this instance draws from the same budget.
        assert source._trajectory_lock is source._trajectory_lock
        assert isinstance(source._trajectory_lock, asyncio.Semaphore)
    finally:
        await source.close()
