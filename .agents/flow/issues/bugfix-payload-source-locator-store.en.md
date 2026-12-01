This is by an automated agent, not a human.

# Trace source locators and PayloadStore: index rows re-fetchable by locator, session-query concurrency 5 with a shared budget

English | [中文](bugfix-payload-source-locator-store.md)

```yaml flow
kind: issue
id: bugfix-86
milestone: bugfix
depends: [bugfix-85]
priority: P2
status: in-progress
scope:
  - apps/api/**
  - packages/contracts/**
  - .agents/**
  - plans/**
  - docs/**
adr: []
github:
  number: 703
  url: https://github.com/Shadow-Azure/harness-evolution/issues/703
```

## Background

The agreed design is: the database stores only index rows and source locators; raw text is re-fetched from upstream on demand. Three premises have been confirmed by the proposer — upstream retains raw text long-term; attribution `cache_key` does not include trace bytes, so re-fetched content is not required to match the original; the session-query trace endpoint can be raised to concurrency 5.

To make index rows "re-fetchable", three things are missing today:

- **Locator**: `trajectory_payloads.source_type` only has `script | http_api` and records neither URL nor file path; only bad-case paths freeze their source in `bad_case_root_sync.source_snapshot` (report URL template / global provider). Pull and local import cannot reconstruct the source.
- **An abstraction that funnels re-fetching**: the three readers R2/R3/R4 read the `payload` column directly today; before switching reads, a unified `PayloadStore` is needed, with hash verification and report URL fallback.
- **Concurrency budget**: `HttpSessionQuerySource._trajectory_lock` is an `asyncio.Lock` (`third_party_api/session_query/http.py`, "calls never overlap"). The global bad-case provider goes through the same `fetch_trajectory` (`bad_case_sync_source/claude_upstream.py`), so raising it to 5 must be implemented as **one semaphore shared by all callers**, not 5 each.

This issue only "adds"; it does not change reads: the `payload` column keeps being written and keeps being read by existing readers; it paves the way for the read switch (issue #704).

The file `plans/fullstack-design/19-trajectory-payload-offload.md` cited in the issue body does not exist in this checkout (neither on `main` nor on any remote branch), so this issue uses the body of GitHub issue #703 as the implementation and acceptance baseline; existing design docs 04, 06, 07, 11 and Agent Notes serve as the current-state references.

## Goals

- `trajectory_payloads` gains `source_locator JSON NULL`; a strict `SourceLocator` model covers the four source kinds plus `unresolved`.
- Each of the three write paths fills a locator; `LocalAgentPayload` gains `source_path`.
- New `PayloadStore` (`service/acquisition/payload_store.py`, upstream backend): `put` only computes hash / line_count and stores no bytes; `get` / `get_root` re-fetch by locator, verify sha256, and update the index row on mismatch; on `report_url` failure, fall back to `session_query`.
- Backfill of existing rows: `http_api` rows derived from `bad_case_root_sync.source_snapshot`; `script` rows marked `unresolved`.
- `HttpSessionQuerySource` swaps the Lock for a `Semaphore(N)`; `HE_SESSION_QUERY_CONCURRENCY` defaults to 5 with range 1–16.
- Test fixture `FakeUpstreamPayloadStore`.

## Design basis

- [06 §3 `trajectory_payloads`](../../../plans/fullstack-design/06-database-design.md): the index-row primary key and the `content_hash` derivation; this issue only appends the `source_locator` column.
- [07 §2 Raw trace ingestion and normalization](../../../plans/fullstack-design/07-backend-implementation.md): current state of the pull / import / bad-case write paths.
- [11 §3 External query service contract](../../../plans/fullstack-design/11-bad-case-session-sync.md#3-外部查询服务契约): existing serial lock and limit semantics; this issue only replaces the shape of the lock.
- Agent Note `implemented/feature/2026-10-30-bad-case-session-sync.md`: the freezing of `source_snapshot` and "retry does not switch source" — backfill derivation reuses it.
- GitHub issue [#703](https://github.com/Shadow-Azure/harness-evolution/issues/703): the complete implementation and acceptance baseline while design doc 19 is missing.

## Implementation

**Migration**: Alembic, dual-dialect, adds `trajectory_payloads.source_locator JSON NULL`; `db/models/domain.py` adds the column in sync.

**`SourceLocator`** (`service/acquisition/payload_store.py`): Pydantic `extra="forbid"`, discriminated union by `kind`:

```json
{"kind": "local_file",     "path": "/abs/.../abc.jsonl", "fetchedAt": "…"}
{"kind": "trajectory_api", "baseUrl": "https://host", "sessionId": "<root>", "agentId": "<id|root>"}
{"kind": "session_query",  "baseUrl": "https://host", "sessionId": "<agent>"}
{"kind": "report_url",     "template": "https://…/{sessionId}", "runtime": "claude-code"}
{"kind": "unresolved"}
```

Validation: `baseUrl` must be an http/https origin (no path/query/userinfo); `template` ≤ 2048 with `{sessionId}` appearing exactly once; no locator may contain `token / authorization / headers / signature` fields or query strings (rejected at the model layer).

**Write paths fill locators**:

- `LocalAgentPayload` gains `source_path: Path | None = None`; `local_sessions.py` fills it on import; `write_local_payloads` gains a `locator: SourceLocator | None` parameter and writes `unresolved` when it is empty and `source_type == "script"`.
- Pull: `package_to_payloads` produces `trajectory_api{baseUrl=origin(settings.upstream_base_url), sessionId=package.session_id, agentId}` per transcript (on main, `agentId == sessionId`).
- Bad-case sync: `_payload_from_info` produces `report_url{template, runtime}` or `session_query{baseUrl=origin(settings.session_query_base_url), sessionId=session_id}` according to `selection.kind`.

**`PayloadStore`**:

```python
class PayloadStore(Protocol):
    async def put(self, content: bytes, *, locator: SourceLocator) -> PutResult  # content_hash, line_count, locator
    async def get(self, identity: PayloadIdentity) -> str
    async def get_root(self, root: RootIdentity) -> tuple[RootPayload, ...]
```

- `UpstreamPayloadStore` holds `database`, a `TrajectorySource`, the bad-case `SessionFetcher`, and a file-reading function.
- `get`: routes by kind — `trajectory_api` calls `fetch(sessionId)` for the whole package and picks the transcript by `agentId`; `session_query` / `report_url` reuse the fetcher of `BadCaseRootSyncService`; `local_file` reads the file; `unresolved` raises the new error code `PAYLOAD_LOCATOR_UNRESOLVED`.
- After fetching, `sha256(content)` is compared with the index row's `content_hash`: on match, return directly; on mismatch (session still appending), update the index row's `content_hash / line_count / updated_at` and return the new content — `source_records.processed_hash` then mismatches and enters pending, reusing the existing replay semantics.
- `report_url` 4xx / timeout → fall back to `session_query{sessionId}` re-fetch, logging the event `payload.refetch_fallback {runtime, reason}`.
- In this issue `put` is still `write_local_payloads` writing the `payload` column (dual write); `get` has no production caller yet.

**Backfill of existing rows** `backfill_source_locators(database)`: re-derives rows with `source_locator IS NULL` and http_api rows whose stored locator is unresolved or incomplete — `source_type == "http_api"`: look up `bad_case_root_sync.source_snapshot`, `kind=report` → `report_url`, otherwise → `session_query{sessionId=agent_id}`; `source_type == "script"` → `unresolved`. Idempotent: correctly derived rows are left untouched; triggered by `POST /api/acquisition/backfill-locators` (global admin), returns `{updated, unresolved, skipped}`.

**Concurrency budget**: `Settings.session_query_concurrency: int = Field(default=5, ge=1, le=16)` (`HE_SESSION_QUERY_CONCURRENCY`); `HttpSessionQuerySource.__init__(..., concurrency=5)` changes `_trajectory_lock` to `asyncio.Semaphore(concurrency)`, and the `async with` in `fetch_trajectory` stays unchanged. `HttpTrajectorySource.fetch_many` keeps ordering.

**Test fixture** `apps/api/tests/support/fake_payload_store.py`: `FakeUpstreamPayloadStore` returns preset bytes by hash and can inject "content drift" and "404".

## Steps

1. Failing tests first: locator model rejections (missing placeholder / multiple placeholders / non-http(s) / baseUrl with a path / fields containing tokens); `write_local_payloads` writes the correct `kind` for each of the three paths.
2. Migration + model column + `LocalAgentPayload.source_path` + three write paths fill locators; `test_database.py` adds column assertions.
3. `UpstreamPayloadStore` unit tests (httpx `MockTransport`): hash match / mismatch updates index / 404 → stable error code / report 4xx falls back to session_query / unresolved.
4. Concurrency test: 6 coroutines call `fetch_trajectory` simultaneously; an instrumented client records max in-flight == configured value; with the config at 1 it degrades to serial.
5. Backfill: preset an `http_api` row + `source_snapshot`, run the backfill and assert the locator shapes; a second run updates 0 rows.
6. The new error code enters `ErrorCode`; if it appears in OpenAPI, run `pnpm contract:generate`.
7. One Agent Note: locator shapes, why no credentials are stored, and why the concurrency budget lives on the client instance.

## Dependencies and delivery boundary

- Dependencies: bugfix-85 (R1 already compares by hash, so this issue's upsert only needs to write the locator along; corresponding GitHub issue #702, already merged).
- Non-goals: see below.

## Independent verification

```sh
pnpm test:api -- tests/m6-15-bad-case-session-sync tests/m2-08-upstream-contract tests/m9-07-report-session-source tests/m2-02-local-session-import
pnpm test:db && pnpm test:db:mysql
pnpm contract:generate && pnpm contract:check
pnpm verify:flow
```

- After pulling a root, every row of that root has `source_locator.kind == "trajectory_api"`, with `baseUrl` an origin and free of credentials.
- After bad-case sync, report sources are `report_url`, global sources are `session_query`; local import is `local_file`.
- `PayloadStore.get` re-fetches on content drift and returns the new content; the index row's `content_hash` is updated and that root subsequently enters pending.
- The max in-flight count for 6 concurrent `fetch_trajectory` calls is 5.
- After backfill, the count of `http_api` rows with `source_locator IS NULL` is 0; all `script` rows are `unresolved`.

## Acceptance criteria

- The `payload` column keeps being written and keeps being read by R2/R3/R4; existing readers change zero lines; m2-05 / m6-15 / m9-07 tests pass without assertion changes.
- No locator contains token / header / signature query strings (test assertions).
- The concurrency budget is shared globally: when bad-case sync and replay request session-query at the same time, in-flight ≤ configured value.
- `contract:check`, `verify:flow`, and `lint:docs` all green; the Agent Note lands in the same PR.

## Gates and CI

- API unit tests, dual-dialect database tests, contracts (regenerated), flow and docs gates; no new gates.

## Non-goals

- Not switching any reader to `PayloadStore` (issue #704).
- Not deleting the `payload` column (issue #701).
- No local read cache, no added concurrency for the pull path's trace API, no cross-process semaphore.
- No changes to the report URL / session-query upstream contracts.
