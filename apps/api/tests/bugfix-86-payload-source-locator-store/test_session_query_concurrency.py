"""The session-query trajectory budget is a shared bounded semaphore."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from app.config import DatabaseDialect, Settings
from app.main import create_app
from app.service.acquisition.bad_case_catalog_sync import (
    KIND as BAD_CASE_CATALOG_SYNC_KIND,
)
from app.service.acquisition.bad_case_catalog_sync import BadCaseCatalogSyncService
from app.service.acquisition.bad_case_sync import BadCaseRootSyncService
from app.service.acquisition.bad_case_sync_coordinator import (
    KIND as BAD_CASE_ROOT_SYNC_KIND,
)
from app.third_party_api.bad_case_sync_source.claude_upstream import (
    ClaudeUpstreamBadCaseSyncSource,
)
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


def _wiring_settings(tmp_path: Path, concurrency: int) -> Settings:
    return Settings(
        db_dialect=DatabaseDialect.SQLITE,
        data_dir=tmp_path,
        jwt_secret=SecretStr("concurrency-wiring-test-secret"),
        bad_case_sync_provider="claude-upstream",
        bad_case_sync_interval_seconds=0,
        session_query_base_url="http://query.test",
        session_query_token=SecretStr("session-token"),
        bad_case_query_base_url="http://catalog.test",
        bad_case_query_token=SecretStr("catalog-token"),
        session_query_concurrency=concurrency,
    )


def _root_sync_source(app: FastAPI) -> ClaudeUpstreamBadCaseSyncSource:
    """Extract the composed bad-case source behind the root-sync job handler."""
    handler = app.state.jobs._handlers[BAD_CASE_ROOT_SYNC_KIND]
    service = handler.__self__
    assert isinstance(service, BadCaseRootSyncService)
    source = service._source
    assert isinstance(source, ClaudeUpstreamBadCaseSyncSource)
    return source


@pytest.mark.asyncio
async def test_wired_callers_share_one_semaphore_instance(tmp_path: Path) -> None:
    """Wired callers draw from one HttpSessionQuerySource semaphore."""
    app = create_app(_wiring_settings(tmp_path, concurrency=5))
    root_sync_source = _root_sync_source(app)
    catalog_handler = app.state.jobs._handlers[BAD_CASE_CATALOG_SYNC_KIND]
    catalog_service = catalog_handler.__self__
    assert isinstance(catalog_service, BadCaseCatalogSyncService)
    # The catalog sync line is composed with the same source instance, so its
    # trajectory reads draw from the identical semaphore object.
    assert catalog_service._source is root_sync_source
    semaphore = root_sync_source._session._trajectory_lock
    assert isinstance(semaphore, asyncio.Semaphore)
    assert semaphore._value == 5


@pytest.mark.asyncio
async def test_two_callers_together_stay_within_the_budget(tmp_path: Path) -> None:
    """Concurrent callers together never exceed the configured budget."""
    concurrency = 3
    app = create_app(_wiring_settings(tmp_path, concurrency=concurrency))
    source = _root_sync_source(app)
    in_flight = [0]
    max_in_flight = [0]
    lock = asyncio.Lock()

    async def handler(request: httpx.Request) -> httpx.Response:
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

    # Re-point the composed reader at an instrumented client that counts the
    # concurrent trajectory peak across both callers.
    source._session._client = httpx.AsyncClient(
        base_url="http://query.test",
        transport=httpx.MockTransport(handler),
    )
    # Caller A goes through the bad-case source facade; caller B holds the
    # session-query reader directly, mirroring the production wiring where both
    # paths share one HttpSessionQuerySource instance.
    await asyncio.gather(
        *(source.fetch_trajectory(f"bad-case-{index}") for index in range(4)),
        *(source._session.fetch_trajectory(f"reader-{index}") for index in range(4)),
    )
    assert max_in_flight[0] == concurrency
