"""Scheduled bad-case root-session trajectory backfill."""

from __future__ import annotations

import hashlib
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol

from pydantic import ValidationError

from app.config import Settings
from app.db.base import Database
from app.db.crud.bad_case_sync import BadCaseRootSyncRepository, BadCaseRootSyncRow
from app.db.crud.local_sessions import write_local_payloads
from app.db.models.jobs import JobRunRecord
from app.errors import AppError, ErrorCode
from app.service.acquisition.local_sessions import LocalAgentPayload
from app.service.acquisition.parsers import UnsupportedTraceRuntime
from app.service.acquisition.payload_store import (
    PayloadStore,
    ReportUrlLocator,
    SessionQueryLocator,
    http_origin,
)
from app.service.acquisition.replay import replay_pending_payloads
from app.service.acquisition.replay_waiver import ReplayWaiverService
from app.third_party_api.bad_case_sync_source import BaseBadCaseSyncSource
from app.third_party_api.session_source import (
    SessionInfo,
    SessionSourceFetcher,
    SessionSourceSnapshot,
)
from app.utils.ids import new_id
from app.utils.time import now_shanghai


@dataclass(frozen=True, slots=True)
class BadCaseRootSyncResult:
    """Aggregate-only outcome of one bounded root-sync batch."""

    roots_considered: int
    roots_synced: int
    roots_failed: int
    roots_skipped: int
    agents_fetched: int
    payloads_inserted: int
    payloads_updated: int
    replayed: int
    skipped: int


@dataclass(slots=True)
class RootSyncProgress:
    """Mutable per-root counters; partial writes survive a later failure."""

    agent_count: int = 0
    inserted: int = 0
    updated: int = 0
    payloads: list[LocalAgentPayload] = field(default_factory=list)


class SessionFetcher(Protocol):
    """One signature shared by the report and global session readers."""

    async def fetch(
        self,
        *,
        session_id: str,
        expected_parent_id: str | None,
        snapshot: SessionSourceSnapshot,
    ) -> SessionInfo:
        """Return one runtime-agnostic session projection for a frozen source."""


@dataclass(frozen=True, slots=True)
class ReportSessionFetcher:
    """Adapt the report URL-template client to the unified fetcher signature."""

    fetcher: SessionSourceFetcher
    session_url_template: str

    async def fetch(
        self,
        *,
        session_id: str,
        expected_parent_id: str | None,
        snapshot: SessionSourceSnapshot,
    ) -> SessionInfo:
        """Fetch through the frozen report template and declared runtime."""
        return await self.fetcher.fetch(
            session_url_template=self.session_url_template,
            session_id=session_id,
            expected_parent_id=expected_parent_id,
            declared_runtime=snapshot.runtime,
        )


@dataclass(frozen=True, slots=True)
class GlobalSessionFetcher:
    """Read a global root through the factory-produced sync source."""

    source: BaseBadCaseSyncSource | None

    async def fetch(
        self,
        *,
        session_id: str,
        expected_parent_id: str | None,
        snapshot: SessionSourceSnapshot,
    ) -> SessionInfo:
        """Fetch one session or report the same unavailable error as before."""
        if self.source is None:
            raise AppError(
                status_code=503,
                code=ErrorCode.SESSION_QUERY_UNAVAILABLE,
                message="bad-case sync source is not configured",
            )
        if snapshot.provider is not None and self.source.provider != snapshot.provider:
            raise AppError(
                status_code=503,
                code=ErrorCode.SESSION_QUERY_UNAVAILABLE,
                message="frozen bad-case sync provider is not configured",
            )
        return await self.source.fetch_session(
            session_id=session_id,
            expected_parent_id=expected_parent_id,
            snapshot=snapshot,
        )


@dataclass(frozen=True, slots=True)
class SnapshotSessionFetcher:
    """Route one frozen session snapshot to its report or global reader.

    ``report`` snapshots must use the report client's frozen URL template even
    when the global sync line is disabled; only ``global`` snapshots depend on
    the factory-produced bad-case sync source.
    """

    report: SessionSourceFetcher | None
    global_source: BaseBadCaseSyncSource | None

    async def fetch(
        self,
        *,
        session_id: str,
        expected_parent_id: str | None,
        snapshot: SessionSourceSnapshot,
    ) -> SessionInfo:
        """Fetch through the reader selected by the frozen snapshot kind."""
        if snapshot.kind == "report":
            if self.report is None:
                raise AppError(
                    status_code=503,
                    code=ErrorCode.SESSION_QUERY_UNAVAILABLE,
                    message="session source client is not configured",
                )
            template = snapshot.session_url_template
            if template is None:
                raise AppError(
                    status_code=502,
                    code=ErrorCode.SESSION_SOURCE_INVALID_RESPONSE,
                    message="root sync source snapshot has no session URL template",
                )
            return await ReportSessionFetcher(self.report, template).fetch(
                session_id=session_id,
                expected_parent_id=expected_parent_id,
                snapshot=snapshot,
            )
        return await GlobalSessionFetcher(self.global_source).fetch(
            session_id=session_id,
            expected_parent_id=expected_parent_id,
            snapshot=snapshot,
        )


def _retry_delay(attempts: int) -> timedelta:
    """Return the documented 1m/5m/15m/1h retry ladder."""
    if attempts <= 1:
        return timedelta(minutes=1)
    if attempts == 2:
        return timedelta(minutes=5)
    if attempts == 3:
        return timedelta(minutes=15)
    return timedelta(hours=1)


def _stable_error(exc: Exception) -> str:
    """Keep only a stable code in the durable status row."""
    if isinstance(exc, AppError):
        return exc.code.value
    if isinstance(exc, UnsupportedTraceRuntime):
        return "UNSUPPORTED_RUNTIME"
    return ErrorCode.BAD_CASE_SYNC_FAILED.value


class BadCaseRootSyncService:
    """Walk bad_cases roots, write raw payloads, and update durable state."""

    def __init__(
        self,
        database: Database,
        repository: BadCaseRootSyncRepository,
        source: BaseBadCaseSyncSource | None,
        *,
        session_source_fetcher: SessionSourceFetcher | None = None,
        batch_size: int = 20,
        time_budget_seconds: float = 600.0,
        max_agents: int = 200,
        max_depth: int = 10,
        lease_seconds: int = 900,
        clock: Callable[[], datetime] = now_shanghai,
        waiver: ReplayWaiverService | None = None,
        settings: Settings | None = None,
        payload_store: PayloadStore,
    ) -> None:
        """Bind storage, the query source, and bounded-batch policy."""
        self._database = database
        self._repository = repository
        self._source = source
        self._settings = settings
        self._payload_store = payload_store
        self._session_source_fetcher = session_source_fetcher
        self._fetcher = SnapshotSessionFetcher(
            report=session_source_fetcher,
            global_source=source,
        )
        self._batch_size = max(1, batch_size)
        self._time_budget_seconds = max(0.0, time_budget_seconds)
        self._max_agents = max(1, max_agents)
        self._max_depth = max(0, max_depth)
        self._lease_seconds = max(1, lease_seconds)
        self._clock = clock
        self._waiver = waiver

    @classmethod
    def from_settings(
        cls,
        database: Database,
        repository: BadCaseRootSyncRepository,
        source: BaseBadCaseSyncSource | None,
        settings: Settings,
        payload_store: PayloadStore,
        session_source_fetcher: SessionSourceFetcher | None = None,
        waiver: ReplayWaiverService | None = None,
    ) -> BadCaseRootSyncService:
        """Build the service from environment-backed bounds."""
        return cls(
            database,
            repository,
            source,
            session_source_fetcher=session_source_fetcher,
            batch_size=settings.bad_case_sync_batch_size,
            time_budget_seconds=settings.bad_case_sync_time_budget_seconds,
            max_agents=settings.bad_case_sync_max_agents,
            max_depth=settings.bad_case_sync_max_depth,
            lease_seconds=settings.bad_case_sync_lease_seconds,
            waiver=waiver,
            settings=settings,
            payload_store=payload_store,
        )

    async def handle(self, job: JobRunRecord) -> Mapping[str, Any]:
        """Run one job through JobRunner and expose camel-case result counts."""
        result = await self.run(owner=job.id, sync_run_id=job.id)
        return {
            "rootsConsidered": result.roots_considered,
            "rootsSynced": result.roots_synced,
            "rootsFailed": result.roots_failed,
            "rootsSkipped": result.roots_skipped,
            "agentsFetched": result.agents_fetched,
            "payloadsInserted": result.payloads_inserted,
            "payloadsUpdated": result.payloads_updated,
            "replayed": result.replayed,
            "skipped": result.skipped,
        }

    async def run(
        self,
        *,
        owner: str,
        now: datetime | None = None,
        sync_run_id: str | None = None,
    ) -> BadCaseRootSyncResult:
        """Process one bounded batch; never raise for a single root's failure."""
        started_at = now or self._clock()
        deadline = time.monotonic() + self._time_budget_seconds
        candidates = await self._repository.list_candidates(
            started_at,
            limit=self._batch_size,
        )
        roots_synced = 0
        roots_failed = 0
        roots_skipped = 0
        agents_fetched = 0
        inserted = 0
        updated = 0
        wrote_payloads = False
        fetched_by_root: dict[tuple[str, str], list[LocalAgentPayload]] = {}

        for index, root_session_id in enumerate(candidates):
            if time.monotonic() >= deadline:
                roots_skipped += len(candidates) - index
                break
            root_now = now or self._clock()
            source_kind, source_snapshot = await self._select_source(root_session_id)
            claimed = await self._repository.claim(
                root_session_id,
                owner=owner,
                lease_seconds=self._root_lease_seconds,
                now=root_now,
                source_kind=source_kind,
                source_snapshot=source_snapshot,
            )
            if not claimed:
                roots_skipped += 1
                continue
            if self._waiver is not None:
                # A root the sync actually touches must not stay waived: this
                # is the "bad-case root claim" unwaive path from the design.
                await self._waiver.unwaive([root_session_id])

            progress = RootSyncProgress()
            try:
                state = await self._repository.get(root_session_id)
                selection = self._selection(state)
                await self._sync_root(
                    root_session_id,
                    root_now,
                    progress,
                    owner=owner,
                    deadline=deadline,
                    selection=selection,
                )
                inserted += progress.inserted
                updated += progress.updated
                agents_fetched += progress.agent_count
                wrote_payloads = wrote_payloads or progress.agent_count > 0
                self._collect_root_payloads(root_session_id, progress, fetched_by_root)
                await self._repository.mark_synced(
                    root_session_id,
                    agent_count=progress.agent_count,
                    now=root_now,
                )
                roots_synced += 1
            except Exception as exc:
                inserted += progress.inserted
                updated += progress.updated
                agents_fetched += progress.agent_count
                wrote_payloads = wrote_payloads or progress.agent_count > 0
                self._collect_root_payloads(root_session_id, progress, fetched_by_root)
                attempts = await self._attempts(root_session_id)
                retry_at = root_now + _retry_delay(attempts)
                await self._repository.mark_failed(
                    root_session_id,
                    error=_stable_error(exc),
                    next_retry_at=retry_at,
                    now=root_now,
                    agent_count=progress.agent_count,
                )
                roots_failed += 1

        replay = (
            await replay_pending_payloads(
                self._database,
                store=self._payload_store,
                in_memory={key: tuple(payloads) for key, payloads in fetched_by_root.items()},
                source_type="http_api",
                sync_run_id=sync_run_id or new_id(),
            )
            if wrote_payloads
            else None
        )
        return BadCaseRootSyncResult(
            roots_considered=len(candidates),
            roots_synced=roots_synced,
            roots_failed=roots_failed,
            roots_skipped=roots_skipped,
            agents_fetched=agents_fetched,
            payloads_inserted=inserted,
            payloads_updated=updated,
            replayed=replay.imported if replay is not None else 0,
            skipped=replay.skipped if replay is not None else 0,
        )

    @property
    def _root_lease_seconds(self) -> int:
        """Keep a root's lease longer than its own time budget."""
        return max(self._lease_seconds, int(self._time_budget_seconds) + 60)

    @staticmethod
    def _collect_root_payloads(
        root_session_id: str,
        progress: RootSyncProgress,
        fetched_by_root: dict[tuple[str, str], list[LocalAgentPayload]],
    ) -> None:
        """Keep this root's freshly fetched payloads for the in-memory replay."""
        for payload in progress.payloads:
            fetched_by_root.setdefault(
                (payload.runtime_key, root_session_id),
                [],
            ).append(payload)

    async def _attempts(self, root_session_id: str) -> int:
        row = await self._repository.get(root_session_id)
        return row.attempts if row is not None else 1

    async def _select_source(
        self,
        root_session_id: str,
    ) -> tuple[str, dict[str, object]]:
        """Choose the first-claim source without rebuilding an existing choice."""
        state = await self._repository.get(root_session_id)
        if state is not None and state.source_snapshot is not None:
            return state.source_kind, state.source_snapshot
        if state is not None and state.attempts > 0:
            return "global", self._global_snapshot()
        report = await self._repository.latest_report_source(root_session_id)
        if report is not None:
            return "report", report.snapshot()
        return "global", self._global_snapshot()

    def _global_snapshot(self) -> dict[str, object]:
        """Freeze the current provider when one is configured."""
        if self._source is None:
            return {"kind": "global"}
        return {"kind": "global", "provider": self._source.provider}

    def _locator_for(
        self,
        selection: SessionSourceSnapshot,
        session_id: str,
    ) -> ReportUrlLocator | SessionQueryLocator | None:
        """Derive the refetch locator from the frozen per-root source."""
        if selection.kind == "report" and selection.session_url_template is not None:
            return ReportUrlLocator(
                template=selection.session_url_template,
                runtime=selection.runtime or "claude-code",
            )
        if self._settings is None:
            return None
        origin = http_origin(self._settings.session_query_base_url or "")
        if origin is None:
            return None
        return SessionQueryLocator(baseUrl=origin, sessionId=session_id)

    @staticmethod
    def _selection(state: BadCaseRootSyncRow | None) -> SessionSourceSnapshot:
        """Read the frozen claim snapshot and reject a corrupted state row."""
        if state is None:
            raise AppError(
                status_code=502,
                code=ErrorCode.SESSION_SOURCE_INVALID_RESPONSE,
                message="root sync state disappeared after its claim",
            )
        if state.source_snapshot is None:
            if state.source_kind != "global":
                raise AppError(
                    status_code=502,
                    code=ErrorCode.SESSION_SOURCE_INVALID_RESPONSE,
                    message="root sync state is missing its frozen source snapshot",
                )
            return SessionSourceSnapshot(kind="global")
        try:
            snapshot = SessionSourceSnapshot.model_validate(state.source_snapshot)
        except ValidationError as exc:
            raise AppError(
                status_code=502,
                code=ErrorCode.SESSION_SOURCE_INVALID_RESPONSE,
                message="root sync source snapshot is invalid",
            ) from exc
        if snapshot.kind != state.source_kind:
            raise AppError(
                status_code=502,
                code=ErrorCode.SESSION_SOURCE_INVALID_RESPONSE,
                message="root sync source snapshot disagrees with its kind",
            )
        return snapshot

    async def _sync_root(
        self,
        root_session_id: str,
        now: datetime,
        progress: RootSyncProgress,
        *,
        owner: str,
        deadline: float,
        selection: SessionSourceSnapshot,
    ) -> None:
        fetcher = self._fetcher
        queue: deque[tuple[str, str | None, int]] = deque([(root_session_id, None, 0)])
        visited: set[str] = {root_session_id}
        while queue:
            self._check_deadline(deadline)
            session_id, parent_id, depth = queue.popleft()
            self._check_limits(depth, progress)
            info = await fetcher.fetch(
                session_id=session_id,
                expected_parent_id=parent_id,
                snapshot=selection,
            )
            payload = _payload_from_info(
                root_session_id=root_session_id,
                session_id=session_id,
                info=info,
                now=now,
                locator=self._locator_for(selection, session_id),
            )
            written = await write_local_payloads(
                self._database,
                (payload,),
                source_type="http_api",
            )
            progress.payloads.append(payload)
            progress.agent_count += 1
            progress.inserted += written.inserted_payloads
            progress.updated += written.updated_payloads
            await self._repository.renew_lease(
                root_session_id,
                owner=owner,
                lease_seconds=self._root_lease_seconds,
                now=self._clock(),
            )
            self._enqueue_children(
                queue,
                visited,
                info.child_session_ids,
                parent_id=session_id,
                depth=depth,
            )

    @staticmethod
    def _check_deadline(deadline: float) -> None:
        if time.monotonic() >= deadline:
            raise AppError(
                status_code=502,
                code=ErrorCode.BAD_CASE_SYNC_TIME_BUDGET,
                message="root sync exceeded the batch time budget",
            )

    def _check_limits(self, depth: int, progress: RootSyncProgress) -> None:
        if depth > self._max_depth or progress.agent_count >= self._max_agents:
            raise AppError(
                status_code=502,
                code=ErrorCode.TRAVERSAL_LIMIT_EXCEEDED,
                message="session traversal exceeded its configured limit",
            )

    def _enqueue_children(
        self,
        queue: deque[tuple[str, str | None, int]],
        visited: set[str],
        children: tuple[str, ...],
        *,
        parent_id: str,
        depth: int,
    ) -> None:
        for child in children:
            if not child or child in visited:
                continue
            if depth + 1 > self._max_depth:
                raise AppError(
                    status_code=502,
                    code=ErrorCode.TRAVERSAL_LIMIT_EXCEEDED,
                    message="session traversal exceeded its configured depth",
                )
            visited.add(child)
            queue.append((child, parent_id, depth + 1))


def _payload_from_info(
    *,
    root_session_id: str,
    session_id: str,
    info: SessionInfo,
    now: datetime,
    locator: ReportUrlLocator | SessionQueryLocator | None = None,
) -> LocalAgentPayload:
    """Project one session-source envelope onto the raw payload row."""
    encoded = info.trajectory.content.encode("utf-8")
    return LocalAgentPayload(
        root_session_id=root_session_id,
        agent_id=session_id,
        agent_kind=info.agent_kind,
        content=info.trajectory.content,
        content_hash=hashlib.sha256(encoded).hexdigest(),
        line_count=info.trajectory.line_count,
        agent_meta=dict(info.agent_meta) if info.agent_meta is not None else None,
        source_updated_at=now,
        discovered_at=now,
        runtime_key=info.runtime_key,
        locator=locator,
    )
