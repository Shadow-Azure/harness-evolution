This is by an automated agent, not a human.

# Replay streams by root with same-job in-memory pass-through, and attribution evidence goes through PayloadStore

English | [中文](bugfix-root-streaming-replay.md)

```yaml flow
kind: issue
id: bugfix-87
milestone: bugfix
depends: [bugfix-86]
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
  number: 704
  url: https://github.com/Shadow-Azure/harness-evolution/issues/704
```

## Background

The previous issue (bugfix-86) delivered source locators and the `PayloadStore`, but no reader uses them yet. This issue switches the three historical readers over, and turns "write → replay" into an in-memory pass-through within the same job:

- **R2 reads all pending raw text in one go** (`service/acquisition/replay.py`): the larger the history, the more raw bytes a single sync keeps resident in memory — a potential OOM point.
- **Read-back right after writing**: both pull and bad-case sync first call `write_local_payloads` and then `replay_pending_payloads` within the same job, so raw text just fetched over HTTP and just written to the database is immediately read back verbatim.
- **R4 reads the payload column directly for attribution** (`service/evolution/local_attribution.py`).

Once the read switch is done, the `payload` column has no readers left on production code paths, and dropping the column (issue #701) becomes safe.

The file `plans/fullstack-design/19-trajectory-payload-offload.md` cited in the issue body does not exist in this checkout (neither on `main` nor on any remote branch), so this issue uses the body of GitHub issue #704 as the implementation and acceptance baseline; existing design docs 04, 06, 07 and Agent Notes serve as the current-state references.

## Goals

- In-memory pass-through on the write path: pull and bad-case sync hand the fetched `LocalAgentPayload` objects directly to replay; the roots of that batch never read raw text from any storage.
- Replay streams by root: pending reads only index rows; before each root executes, `PayloadStore.get_root` fills in siblings that are not in memory; memory is released right after processing.
- Attribution R4 `_session_evidence` switches to `PayloadStore.get_root`; the `trace_coverage` semantics are unchanged and the `CaseInputArchive` freeze is unchanged.
- Queries in `acquisition_replay` no longer select the `payload` column; reads of that column on production code paths drop to zero.

## Design basis

- [06 §3 `trajectory_payloads`](../../../plans/fullstack-design/06-database-design.md): the boundary between index rows and raw text; after this issue the production read path no longer touches the raw-text column.
- [07 §2 Raw trace ingestion and normalization](../../../plans/fullstack-design/07-backend-implementation.md): the current structure of pull / sync / replay; this issue only changes the data source, not the judgment or transaction logic.
- Agent Note `implemented/feature/2026-12-01-payload-source-locator-store.md`: `PayloadStore.get_root` hash verification and "on content drift, update the index row and return the new content".
- Agent Note `implemented/architecture/2026-11-17-session-attribution-context.md`: the bundle contains no raw text; `traces.json` serves only as frozen evidence.
- GitHub issue [#704](https://github.com/Shadow-Azure/harness-evolution/issues/704): the complete implementation and acceptance baseline while design doc 19 is missing.

## Implementation

**`apps/api/app/db/crud/acquisition_replay.py`**

- Add `PendingIndex` (no `payload` field: runtime_key / root_session_id / agent_id / agent_kind / content_hash / line_count / source_type / source_locator) and `list_pending_index(database, parser_versions)`; `_pending_condition` stays unchanged, it just no longer JOINs out `payload`.
- `list_pending_payloads` is deleted (once production has no callers); `list_root_payloads` is kept for fixtures and tests and is not used on the replay path.

**`apps/api/app/service/acquisition/replay.py`**

- `replay_pending_payloads(database, *, store: PayloadStore, in_memory: Mapping[tuple[str, str], tuple[RootPayload, ...]] | None = None, on_progress=None, sync_run_id=None, source_type=None)`.
- Flow: `list_pending_index` → group by root → for each root: `memory = in_memory.get(key, ())`; the set of missing agents is all agent ids of that root in `source_records` minus those in memory; if non-empty, call `store.get_root(runtime_key, root)` and keep only the missing agents; merge, sort by `agent_id`, and build the `TracePayload`; everything afterwards — parser / `assemble_agent_trees` / `replace_normalized_root` / error codes / progress / `sync_runs` — stays unchanged.
- The `MissingPayloadSource` sweep (`list_missing_payload_sources`) stays unchanged.

**In-memory pass-through**

- `UpstreamPullService.handle`: group the result of `package_to_payloads` by `(runtime_key, root_session_id)`, convert them together with the locators produced by the previous issue into `RootPayload`, and pass them via `in_memory`.
- `BadCaseRootSyncService.run`: `_sync_root` accumulates the `LocalAgentPayload` objects fetched per agent of this root into `progress.payloads`; at the end of the run they are merged by root and passed via `in_memory`. `RootSyncProgress` gains `payloads: list`; the returned counts are unchanged.

**Attribution R4 · `apps/api/app/service/evolution/local_attribution.py`**

- `__init__` injects `payload_store: PayloadStore`; `_session_evidence` becomes `payloads = await self._payload_store.get_root(tree.session.runtime_key, item.session_id)`; the `with_trace / missing / status` and `traces.json` generation logic are unchanged.

**Wiring · `apps/api/app/main.py`** (lifespan): construct the `UpstreamPayloadStore` and inject it into `UpstreamPullService`, `BadCaseRootSyncService`, and the attribution runner.

## Steps

1. Failing tests first: (a) capture SQL during replay, the `SELECT` does not include `payload`; (b) pull a new root: `get_root` is called 0 times; (c) replay a root with "partial pending + one non-pending sibling": `get_root` is called once and fills exactly 1 agent; (d) attribution takes traces from a fake store, and `trace_coverage.status == "partial"` on upstream 404.
2. Extract `PendingIndex` and `list_pending_index`, make replay streaming; m2-05 tests switch to `FakeUpstreamPayloadStore` with preset bytes.
3. In-memory pass-through for pull / bad-case; m2-08 / m6-15 tests assert the number of `get_root` calls.
4. Wire attribution; attribution tests use a fake store.
5. Lifespan wiring; a startup smoke test asserts the store is injected into the three consumers.
6. One Agent Note: the motivation for streaming by root (the OOM risk), the in-memory pass-through, and how "content drift" is handled under hash verification.

## Dependencies and delivery boundary

- Dependencies: bugfix-86 (locator, `PayloadStore`, `FakeUpstreamPayloadStore`; corresponding GitHub issue #703, already merged).
- Non-goals: see below.

## Independent verification

```sh
pnpm test:api -- tests/bugfix-87-root-streaming-replay tests/m2-05-idempotent-replay tests/m2-07-sync-scheduler tests/m2-08-upstream-contract tests/m6-15-bad-case-session-sync tests/attribution_jobs
pnpm test:db && pnpm test:db:mysql
pnpm contract:check
pnpm verify:flow
```

- SQL captured during replay does not include `trajectory_payloads.payload`.
- Pulling a new root: `get_root` 0 times; replaying a historical root without memory: `get_root` once per root.
- Attribution traces come from the store; `trace_coverage.status` is `partial` for a 404.
- The derived tables are verbatim identical to the snapshot after the previous issue's merge; `contract:check` shows no change.

## Acceptance criteria

- Reads of the `payload` column on production code paths are 0: `trajectory_payloads.c.payload` appears only on writes; the `PendingIndex` type contains no raw-text field at the type level.
- The m2-05 / m2-07 / m2-08 / m6-15 / attribution tests all pass; the contracts are unchanged.
- The return counts of the pull and bad-case jobs (`payloadsInserted / replayed / skipped …`) match the pre-change values.
- The Agent Note lands in the same PR; `verify:flow` and `lint:docs` all green.

## Gates and CI

- API unit tests, dual-dialect database tests, contracts, flow and docs gates; no new gates.

## Non-goals

- Not deleting the `payload` column, not changing the contracts (issue #701).
- No local read cache, no added concurrency for the pull path's trace API.
- No changes to the parser, tree assembly, or `replace_normalized_root`.
- No changes to the report URL / session-query upstream contracts.
