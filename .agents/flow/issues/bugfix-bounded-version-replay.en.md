This is by an automated agent, not a human.

# Bounded version replay: a parser_version bump replays only the newest 200 roots per workspace

English | [中文](bugfix-bounded-version-replay.md)

```yaml flow
kind: issue
id: bugfix-84
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/**
  - apps/web/**
  - packages/contracts/**
  - .agents/**
  - .env.example
  - plans/**
  - docs/**
  - tests/**
adr: []
github:
  number: 700
  url: https://github.com/Shadow-Azure/harness-evolution/issues/700
```

## Background

The parser version is a class constant (`parser_version` in `apps/api/app/service/acquisition/parsers/claude_code.py`) and pending detection compares versions without looking at content hashes (`_pending_condition` in `apps/api/app/db/crud/acquisition_replay.py`). The 60-second sync scheduler re-parses every historical payload for that runtime; the version moved from 1 to 8 in a month, and every bump reread the whole database. Under the "fetch the original from upstream on demand" direction, a whole-database reread becomes a whole-database redownload: at concurrency 5 and about 1 second per request, 10k rows take about 33 minutes, and 100k rows take about 5.6 hours and 75 GB.

This checkout does not contain `plans/fullstack-design/19-trajectory-payload-offload.md`, the document the GitHub issue links to (`main` and every remote branch lack it). This issue therefore treats the GitHub issue #700 body as the implementation and acceptance authority, and uses the existing 04, 06, and 07 design documents plus Agent Notes for the current-state references.

## Goals

- Add `source_records.version_waived Integer NULL`; the pending version condition becomes `parser_version < current AND COALESCE(version_waived, 0) < current`.
- On a bump, waive once: eligible roots are the newest 200 bad-case roots per workspace by `session_families.started_at DESC`; their union is truncated to the newest 1000 globally by `started_at DESC`; every other stale row gets `version_waived = new version`, written as an index-only update with no payload read.
- Three unwaive paths: a bad case pointing at the waived root, attribution requesting that root, and the administrator `POST /api/acquisition/replay {rootIds}`; a plain manual sync must not unwaive.
- Make D3 (workspace knowledge-root change replays reported roots) bounded the same way: clear `parser_version` only for the newest `per_workspace` roots and record the waiver on the rest.
- Expose `waived` and `parserVersions` in the status contract, `parserVersion` in the Session detail contract, and show "派生口径 vN" for old-version sessions in the web UI.
- Let a parser declare `replay_scope = recent | all | none` (default `recent`); only an "old-format fix" bump chooses `all`.

## Design authority

- [04 §2 Backend architecture](../../../plans/fullstack-design/04-backend-architecture.md): the `api → service → db` dependency direction and transaction boundaries.
- [06 §3.1 source_records](../../../plans/fullstack-design/06-database-design.md): the processing index stores no payload and versions are interpreted per runtime; this issue only appends `version_waived` and the small `parser_version_state` table.
- [07 §2 Raw trace ingestion and normalization](../../../plans/fullstack-design/07-backend-implementation.md): pending detection, root-atomic replay, and the 60-second schedule.
- Agent Note `implemented/architecture/2026-10-25-idempotent-replay.md`: pending is decided by `processed_hash` and `parser_version`; this issue only appends `version_waived` to the version branch, leaving the hash branch and root-atomic transaction unchanged.
- GitHub issue [#700](https://github.com/Shadow-Azure/harness-evolution/issues/700): the complete implementation and acceptance authority while design document 19 is missing.

## Implementation

**Migration**: add `source_records.version_waived Integer NULL` in both dialects and a small `parser_version_state(runtime_key String(32) PK, last_version Integer NOT NULL, updated_at DateTime)` table.

**`acquisition_replay.py`**: append `COALESCE(version_waived, 0) < parser_version` to the stale branch of `_pending_condition`; add `_waived_condition`, `count_waived_payloads`, the `waived` status snapshot field, parser-version state reads and writes, per-workspace bad-case root queries, waive/unwaive, root waiver checks, and the D3 cursor clear.

**`ReplayWaiverService`**: `detect_and_apply` compares `TraceParserFactory.versions()` with `parser_version_state.last_version`; when a runtime rises it applies the configured `replay_scope`, waives, and updates the state. A first start only records the current version. `eligible_roots`, `waive`, `unwaive`, `root_waived`, and `bound_workspace` own the frontier, waiver, unwaive, and D3 behavior.

**Scheduler**: `SyncCoordinator.start_scheduler` and every `run_once` call `detect_and_apply` before doing anything else; the operation is idempotent.

**Unwaive hooks**: `BadCaseIngestService.ingest`, after a `BadCaseCatalogSyncService` page lands, after `BadCaseRootSyncService.run` claims a root, before `LocalAttribution._session_evidence` reads evidence, and the administrator `POST /api/acquisition/replay` route (which reuses `SyncCoordinator.trigger("manual")`).

**Contract**: add `waived` and `parserVersions` to `AcquisitionStatusResponse` and `parserVersion` to `SessionTree`; regenerate `openapi.json` and the TypeScript types with `pnpm contract:generate`.

**Web**: show an `ElTag` "派生口径 vN" in the Session header when `parserVersion < parserVersions[runtimeKey]`, and include the waiver count in the top-bar status popover's normalization row.

**Configuration**: `Settings.replay_waiver_per_workspace = 200` and `replay_waiver_global_cap = 1000`, exposed as `HE_REPLAY_WAIVER_PER_WORKSPACE` and `HE_REPLAY_WAIVER_GLOBAL_CAP`.

## Implementation steps

1. Failing tests first: with 250 roots and 50 bad cases, a bump leaves pending at exactly 50 and waived at 200; a later tick cannot re-collect waived rows; a bad case pointing at a waived root unwaives and replays it; `replay_scope=all` waives nothing; D3 clears only eligible `parser_version` values; a root reported by two workspaces counts once and the global cap drops the oldest.
2. Migration, model, `_pending_condition`, and `_waived_condition`.
3. `ReplayWaiverService`, `replay_roots`, scheduler wiring, and the `replay.waived` log event.
4. Unwaive hooks, `POST /api/acquisition/replay`, and bounded D3.
5. Contract generation, the web marker, and an E2E case.
6. One Agent Note, and update the current-state description in `2026-10-25-idempotent-replay`.

## Dependencies and boundary

- Dependency: none. Issue #700 declared a dependency on bugfix-83; in this repository `bugfix-83` actually points at #697 (evolution concurrency lanes), which is unrelated to streaming payload replay, and no streaming implementation exists here. This issue therefore reuses the existing `replay_pending_payloads` / `replay_roots` structure and adds no new dependency.
- Non-goals: no low-priority slow backfill; no local read cache; no change to per-runtime `parser_version` comparison; no change to `replace_normalized_root` or the root-atomic transaction; no cross-process semaphore or multi-instance coordination.

## Verification

```sh
pnpm test:api -- tests/bugfix-84-bounded-version-replay tests/m2-05-idempotent-replay tests/m2-07-sync-scheduler tests/m6-15-bad-case-session-sync tests/m9-02-trace-metadata-completion-parser tests/m9-03-session-relation tests/m9-05-knowledge-document-triggers
pnpm test:db && pnpm test:db:mysql
pnpm contract:generate && pnpm contract:check
pnpm test:gates
pnpm typecheck:web && pnpm lint:web
pnpm test:e2e -- --pattern session
pnpm verify:flow && pnpm lint:docs
```

- With the 250-root / 50-bad-case database: `pending == 50` and `waived == 200` after the bump; the second tick keeps `pending == 50` without adding waivers.
- After `POST /api/acquisition/replay {rootIds:[x]}`, `x.version_waived` is NULL and the root enters the next sync job.
- A plain manual `POST /api/acquisition/sync` changes no `version_waived`.
- The Session detail response contains `parserVersion`; an old-version session shows the "派生口径 vN" marker.
- `contract:check` passes and generated types were not hand-edited.

## Acceptance

- The number of roots replayed after a bump is ≤ `min(workspaces × per_workspace, global_cap)`, and each comes from the eligible bad-case set.
- Waived rows keep their old `parser_version` (no lying cursor); the status `waived` count matches `_waived_condition`.
- All three unwaive paths work; a plain manual sync does not unwaive.
- Existing bump-triggered replay tests pass after their fixtures are adjusted.
- Contract, both-dialect migrations, flow, docs, and web gates are all green; the Agent Note ships in the same PR.

## Gates and CI

- API unit tests, both database dialects, contract regeneration, `test:gates`, web typecheck/lint, the session E2E mode, and the flow and docs gates; no new gate.

## Non-goals

- No low-priority slow backfill; no local read cache.
- Do not delete the `trajectory_payloads.payload` column (bugfix-85).
- Do not change per-runtime `parser_version` comparison or `replace_normalized_root` and the root-atomic transaction.
- No cross-process semaphore or multi-instance coordination.
