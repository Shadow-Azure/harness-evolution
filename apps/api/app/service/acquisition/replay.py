"""Root-atomic, idempotent replay from raw payloads to canonical tree rows."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal, cast

from app.config import Settings
from app.db.base import Database
from app.db.crud.acquisition_replay import (
    PendingIndex,
    RootPayload,
    bad_cases_table_present,
    count_payloads,
    create_sync_run,
    finish_sync_run,
    list_missing_payload_sources,
    list_pending_index,
    list_root_agent_ids,
    list_root_payload_cursors,
    list_workspace_knowledge_roots,
    replace_normalized_root,
)
from app.db.factory import create_database
from app.db.migrate import upgrade_database
from app.service.acquisition.agent_tree import assemble_agent_trees
from app.service.acquisition.local_sessions import (
    LocalAgentPayload,
    import_local_sessions,
    scan_local_sessions,
)
from app.service.acquisition.normalize import ParsedIssue
from app.service.acquisition.parsers import (
    TraceParserFactory,
    TracePayload,
)
from app.service.acquisition.parsers.factory import (
    AmbiguousTraceRuntime,
    UnsupportedTraceRuntime,
)
from app.service.acquisition.payload_store import (
    PayloadStore,
    RootIdentity,
    UpstreamPayloadStore,
)
from app.utils.ids import new_id
from app.utils.time import now_shanghai


@dataclass(frozen=True, slots=True)
class ReplayResult:
    """Privacy-safe counts from one pending-payload replay batch."""

    status: str
    sync_run_id: str
    root_sessions: int
    payloads: int
    imported: int
    skipped: int
    failed: int
    errors: int


@dataclass(frozen=True, slots=True)
class LocalReplayResult:
    """Aggregate-only result for importing and replaying local payloads."""

    status: str
    sync_run_id: str
    root_sessions: int
    jsonl_files: int
    subagents: int
    payloads: int
    imported: int
    skipped: int
    failed: int
    errors: int


def _trace_payload(
    payload: RootPayload,
    knowledge_roots: tuple[str, ...],
) -> TracePayload:
    """Build the parser input for one stored payload."""
    return TracePayload(
        content=payload.payload,
        root_session_id=payload.root_session_id,
        agent_id=payload.agent_id,
        agent_kind=cast(Literal["main", "subagent"], payload.agent_kind),
        runtime_key=payload.runtime_key,
        agent_meta=payload.agent_meta,
        knowledge_roots=knowledge_roots,
    )


def _issue_record(
    root_session_id: str,
    agent_id: str,
    code: str,
    message: str,
) -> dict[str, object]:
    """Build one stable storage issue for a failed root boundary."""
    return ParsedIssue(
        session_id=root_session_id,
        agent_id=agent_id,
        line_no=0,
        code=code,
        message=message,
    ).as_sync_error()


def _from_local(payload: LocalAgentPayload, source_type: str) -> RootPayload:
    """Convert one refetched or in-memory local payload into the replay row."""
    return RootPayload(
        runtime_key=payload.runtime_key,
        root_session_id=payload.root_session_id,
        agent_id=payload.agent_id,
        agent_kind=payload.agent_kind,
        payload=payload.content,
        agent_meta=payload.agent_meta,
        content_hash=payload.content_hash,
        line_count=payload.line_count,
        source_type=source_type,
        updated_at=payload.source_updated_at,
        source_id=None,
        received_at=None,
    )


def _with_cursors(
    payloads: tuple[RootPayload, ...],
    cursors: Mapping[str, tuple[int | None, datetime | None]],
) -> tuple[RootPayload, ...]:
    """Attach durable cursor identity to payloads that came from memory."""
    return tuple(
        (
            payload
            if payload.source_id is not None
            else RootPayload(
                runtime_key=payload.runtime_key,
                root_session_id=payload.root_session_id,
                agent_id=payload.agent_id,
                agent_kind=payload.agent_kind,
                payload=payload.payload,
                agent_meta=payload.agent_meta,
                content_hash=payload.content_hash,
                line_count=payload.line_count,
                source_type=payload.source_type,
                updated_at=payload.updated_at,
                source_id=cursors.get(payload.agent_id, (None, None))[0],
                received_at=cursors.get(payload.agent_id, (None, None))[1],
            )
        )
        for payload in payloads
    )


async def replay_pending_payloads(
    database: Database,
    *,
    store: PayloadStore,
    in_memory: Mapping[tuple[str, str], tuple[LocalAgentPayload, ...]] | None = None,
    on_progress: Callable[[int, int], Awaitable[None]] | None = None,
    sync_run_id: str | None = None,
    source_type: str | None = None,
    root_ids: Sequence[str] | None = None,
) -> ReplayResult:
    """Replay every pending root atomically and return aggregate-only counts.

    ``in_memory`` carries payloads the caller just fetched in the same job so
    those roots never read raw bytes back from storage. Roots with agents
    missing from memory fetch exactly those agents once through
    ``store.get_root`` right before the root is processed. ``root_ids`` limits
    the batch to the requested roots; attribution and the unwaive hooks use it
    to recompute exactly one touched root without waking the rest of the
    database.
    """
    parser_versions = TraceParserFactory.versions()
    pending = await list_pending_index(database, parser_versions, root_ids=root_ids)
    total_payloads = await count_payloads(database, root_ids=root_ids)
    started_at = now_shanghai()
    resolved_sync_run_id = sync_run_id or new_id()
    await create_sync_run(
        database,
        sync_run_id=resolved_sync_run_id,
        source_type=(pending[0].source_type if pending else source_type or "script"),
        started_at=started_at,
        records_total=total_payloads,
    )

    grouped: dict[tuple[str, str], list[PendingIndex]] = {}
    for payload in pending:
        grouped.setdefault((payload.runtime_key, payload.root_session_id), []).append(payload)

    missing_sources = await list_missing_payload_sources(database, root_ids=root_ids)
    missing_by_root: dict[tuple[str, str], list[str]] = {}
    for source in missing_sources:
        missing_by_root.setdefault(
            (source.runtime_key, source.root_session_id),
            [],
        ).append(source.agent_id)

    imported = 0
    failed = 0
    errors: list[dict[str, object]] = [
        _issue_record(
            source.root_session_id,
            source.agent_id,
            "MISSING_PAYLOAD_SOURCE",
            "Source payload no longer exists",
        )
        for source in missing_sources
    ]
    rebuilt_roots = 0
    processed_candidates = 0

    bad_cases_present = await bad_cases_table_present(database)
    progress_callback = on_progress

    async def notify_progress(
        root_session_id: str,
        agent_id: str,
        done: int,
    ) -> None:
        nonlocal progress_callback
        if progress_callback is None:
            return
        try:
            await progress_callback(done, len(pending))
        except Exception:
            errors.append(
                _issue_record(
                    root_session_id,
                    agent_id,
                    "SYNC_PROGRESS_FAILED",
                    "Replay progress notification failed",
                ),
            )
            progress_callback = None

    for runtime_key, root_session_id in sorted(grouped):
        root_pending = tuple(grouped[(runtime_key, root_session_id)])
        if (runtime_key, root_session_id) in missing_by_root:
            failed += len(root_pending)
            processed_candidates += len(root_pending)
            await notify_progress(
                root_session_id,
                root_pending[0].agent_id,
                processed_candidates,
            )
            continue
        try:
            root_agent_ids = await list_root_agent_ids(database, runtime_key, root_session_id)
            fallback_source_type = (
                root_pending[0].source_type if root_pending else source_type or "script"
            )
            memory = tuple(
                _from_local(payload, fallback_source_type)
                for payload in (in_memory or {}).get((runtime_key, root_session_id), ())
            )
            memory_agent_ids = frozenset(payload.agent_id for payload in memory)
            absent_agent_ids = [
                agent_id for agent_id in root_agent_ids if agent_id not in memory_agent_ids
            ]
            supplemented: tuple[RootPayload, ...] = ()
            if absent_agent_ids:
                missing = frozenset(absent_agent_ids)
                supplemented = tuple(
                    _from_local(payload, fallback_source_type)
                    for payload in await store.get_root(
                        RootIdentity(
                            runtime_key=runtime_key,
                            root_session_id=root_session_id,
                        ),
                    )
                    if payload.agent_id in missing
                )
            payloads = tuple(sorted(memory + supplemented, key=lambda p: p.agent_id))
            cursors = await list_root_payload_cursors(
                database,
                runtime_key,
                root_session_id,
                [payload.agent_id for payload in payloads],
            )
            payloads = _with_cursors(payloads, cursors)
            knowledge_roots = await list_workspace_knowledge_roots(
                database,
                root_session_id,
                bad_cases_present=bad_cases_present,
            )
            session_payloads = tuple(
                _trace_payload(payload, knowledge_roots) for payload in payloads
            )
            main_count = sum(1 for payload in session_payloads if payload.agent_kind == "main")
            if main_count != 1:
                errors.append(
                    _issue_record(
                        root_session_id,
                        root_pending[0].agent_id,
                        "MISSING_MAIN_AGENT" if main_count == 0 else "DUPLICATE_MAIN_AGENT",
                        (
                            "Root session has no main Agent transcript"
                            if main_count == 0
                            else "Root session has multiple main Agent transcripts"
                        ),
                    ),
                )
                failed += len(root_pending)
                processed_candidates += len(root_pending)
                await notify_progress(
                    root_session_id,
                    root_pending[0].agent_id,
                    processed_candidates,
                )
                continue
            try:
                parser = TraceParserFactory.for_trace(session_payloads)
            except AmbiguousTraceRuntime:
                errors.append(
                    _issue_record(
                        root_session_id,
                        root_pending[0].agent_id,
                        "AMBIGUOUS_RUNTIME",
                        "Trace shape matches multiple parsers",
                    ),
                )
                failed += len(root_pending)
                processed_candidates += len(root_pending)
                await notify_progress(
                    root_session_id,
                    root_pending[0].agent_id,
                    processed_candidates,
                )
                continue
            except UnsupportedTraceRuntime:
                errors.append(
                    _issue_record(
                        root_session_id,
                        root_pending[0].agent_id,
                        "UNSUPPORTED_RUNTIME",
                        f"Unsupported trace runtime: {runtime_key}",
                    ),
                )
                failed += len(root_pending)
                processed_candidates += len(root_pending)
                await notify_progress(
                    root_session_id,
                    root_pending[0].agent_id,
                    processed_candidates,
                )
                continue
            session = parser.normalize_session()
            assembled = assemble_agent_trees(
                session.transcripts,
                {root_session_id: session.links},
            )
            root_issues = [_issue.as_sync_error() for _issue in assembled.issues]
            if not assembled.trees:
                if not root_issues:
                    root_issues.append(
                        _issue_record(
                            root_session_id,
                            root_pending[0].agent_id,
                            "ROOT_ASSEMBLY_FAILED",
                            "Root session could not be assembled",
                        ),
                    )
                errors.extend(root_issues)
                failed += len(root_pending)
                processed_candidates += len(root_pending)
                await notify_progress(
                    root_session_id,
                    root_pending[0].agent_id,
                    processed_candidates,
                )
                continue
            if len(assembled.trees) != 1:
                errors.append(
                    _issue_record(
                        root_session_id,
                        root_pending[0].agent_id,
                        "ROOT_ASSEMBLY_AMBIGUOUS",
                        "Root replay produced an ambiguous session identity",
                    ),
                )
                failed += len(root_pending)
                processed_candidates += len(root_pending)
                await notify_progress(
                    root_session_id,
                    root_pending[0].agent_id,
                    processed_candidates,
                )
                continue
            await replace_normalized_root(
                database,
                tree=assembled.trees[0],
                payloads=payloads,
                pending_agent_ids=frozenset(payload.agent_id for payload in root_pending),
                parser_version=parser.parser_version,
                sync_run_id=resolved_sync_run_id,
                completed_at=now_shanghai(),
            )
        except Exception:
            errors.append(
                _issue_record(
                    root_session_id,
                    root_pending[0].agent_id,
                    "ROOT_REPLAY_FAILED",
                    "Root session replay failed",
                ),
            )
            failed += len(root_pending)
            processed_candidates += len(root_pending)
            await notify_progress(
                root_session_id,
                root_pending[0].agent_id,
                processed_candidates,
            )
            continue
        errors.extend(root_issues)
        imported += len(root_pending)
        processed_candidates += len(root_pending)
        rebuilt_roots += 1
        await notify_progress(
            root_session_id,
            root_pending[0].agent_id,
            processed_candidates,
        )

    skipped = max(0, total_payloads - len(pending))
    await finish_sync_run(
        database,
        sync_run_id=resolved_sync_run_id,
        finished_at=now_shanghai(),
        records_done=imported + skipped + failed,
        imported=imported,
        skipped=skipped,
        errors=errors,
    )
    return ReplayResult(
        status="completed",
        sync_run_id=resolved_sync_run_id,
        root_sessions=rebuilt_roots,
        payloads=total_payloads,
        imported=imported,
        skipped=skipped,
        failed=failed,
        errors=len(errors),
    )


async def replay_roots(
    database: Database,
    roots: Sequence[str],
    *,
    store: PayloadStore,
) -> ReplayResult:
    """Replay only the pending payloads of the requested root sessions.

    Attribution calls this after unwaiving a touched root so the evidence it
    reads is derived with the current parser version. Roots with no pending
    payload return a completed batch without rewriting anything.
    """
    return await replay_pending_payloads(
        database,
        store=store,
        root_ids=roots,
        source_type="attribution",
    )


async def replay_local_payloads(
    settings: Settings,
    source_root: Path,
) -> LocalReplayResult:
    """Import current local files, replay pending roots, and emit safe aggregates."""
    imported_files = await import_local_sessions(settings, source_root)
    corpus = scan_local_sessions(source_root)
    database = create_database(settings)
    await database.start()
    try:
        await upgrade_database(database)
        result = await replay_pending_payloads(
            database,
            store=UpstreamPayloadStore(database),
        )
    finally:
        await database.dispose()
    return LocalReplayResult(
        status=result.status,
        sync_run_id=result.sync_run_id,
        root_sessions=result.root_sessions,
        jsonl_files=imported_files.jsonl_files,
        subagents=corpus.subagents,
        payloads=result.payloads,
        imported=result.imported,
        skipped=result.skipped,
        failed=result.failed,
        errors=result.errors,
    )
