This is by an automated agent, not a human.

# Drop the trajectory_payloads.payload column and close out contracts, tests, and docs

English | [中文](bugfix-drop-payload-column.md)

```yaml flow
kind: issue
id: bugfix-88
milestone: bugfix
depends: [bugfix-87]
priority: P2
status: in-progress
scope:
  - apps/api/**
  - packages/contracts/**
  - scripts/**
  - .github/workflows/ci.yml
  - .agents/**
  - plans/**
  - docs/**
adr: []
github:
  number: 701
  url: https://github.com/Shadow-Azure/harness-evolution/issues/701
```

## Background

After the previous issue is done, reads of `trajectory_payloads.payload` on production code paths have dropped to zero (the read switch was completed by bugfix-87), but the column is still dual-written, still dominates table size, and is still replicated by the binlog and backups. This issue drops it and closes out three kinds of residue: tests that directly run `INSERT … payload=…`, the fixture seed, and the descriptions of the "payload table" in the contracts and standing docs.

The agreed final shape is: the database stores only index rows and source locators, and raw text is re-fetched from upstream on demand; the three premises — long-term upstream retention, attribution not requiring a match, and session-query concurrency of 5 — are confirmed. The decision record `2026-10-26-upstream-trace-contract` requires "only one copy of the raw text per trace" — that copy now lives upstream, and the database no longer holds a duplicate.

The file `plans/fullstack-design/19-trajectory-payload-offload.md` cited in the issue body does not exist in this checkout (neither on `main` nor on any remote branch), so this issue uses the body of GitHub issue #701 as the implementation and acceptance baseline; the current-state references are the existing design docs 04, 06, 07 and the Agent Notes (`implemented/feature/2026-12-01-payload-source-locator-store.md`, `implemented/feature/2026-12-02-root-streaming-replay-passthrough.md`).

## Goals

- A dual-dialect migration drops `trajectory_payloads.payload`; before the migration, assert that every row has `source_locator IS NOT NULL`, otherwise fail with a hint to run the backfill first.
- The fixture seed no longer writes `payload`; `LocalAgentPayload.content` is used only to compute hash / line_count and for in-memory pass-through (since bugfix-86, fixtures write a `local_file` locator pointing at the fixture path, and in the demo environment the `local_file` branch of `PayloadStore` reads it directly).
- The content of `RootPayload` comes from the `PayloadStore` or memory (done in bugfix-87; this issue only closes out residual references).
- Test files that insert `payload` directly switch to the `seed_payload()` helper (writes the index row and registers it with the fake store / or goes through a `local_file` locator).
- The field description of `AcquisitionStatusResponse.payload_table` is updated and `contract:generate` runs; the data-layer strategy in `docs/architecture.md` is updated in sync (both languages as a pair).
- One Agent Note records the overall plan and the rollback path.

## Design basis

- [06 §3 `trajectory_payloads`](../../../plans/fullstack-design/06-database-design.md): the boundary of the index table; after this issue the table has no raw-text field.
- [07 §2 Raw trace ingestion and normalization](../../../plans/fullstack-design/07-backend-implementation.md): the current state of pull / replay (no raw-text reads after bugfix-87).
- Agent Note `implemented/feature/2026-12-01-payload-source-locator-store.md`: the `local_file` branch means fixtures do not need a fake.
- Agent Note `implemented/feature/2026-12-02-root-streaming-replay-passthrough.md`: the completed read switch and the deployment order.
- GitHub issue [#701](https://github.com/Shadow-Azure/harness-evolution/issues/701): the complete implementation and acceptance baseline while design doc 19 is missing.

## Implementation

**Migration `drop_trajectory_payload.py` (dual-dialect)**: a pre-check `SELECT COUNT(*) FROM trajectory_payloads WHERE source_locator IS NULL` > 0 → `raise RuntimeError("run backfill-locators first")`; MySQL `ALTER TABLE … DROP COLUMN payload`; SQLite rebuilds the table via `batch_alter_table`, keeping indexes and the primary key.

**`db/models/domain.py`**: drop the `payload` column; remove the `LONGTEXT` import if nothing references it anymore.

**`db/crud/local_sessions.py`**: drop `payload` from `values`; `inserted / updated / unchanged` are decided by the bugfix-85 hash rule (kept as is); the `source_type` validation is unchanged.

**`db/crud/acquisition_replay.py`**: confirm `list_root_payloads` / `_joined_payload_query` have already moved out in bugfix-87; this time only residual payload projections or imports are cleaned up (skip if none). `RootPayload` keeps the `payload: str` field but it is filled only by the `PayloadStore` / in-memory pass-through.

**Fixtures (`db/crud/fixtures.py`)**: the seed no longer writes a `payload` value (the index row + `local_file` locator are in place, and the demo reads via the `local_file` branch of `PayloadStore`).

**Tests**: add `apps/api/tests/support/seed_payload.py` — `seed_payload(session, *, runtime_key, root_session_id, agent_id, agent_kind, content, locator=None) -> str`: compute hash/line_count, write the `trajectory_payloads` index row (`source_locator` defaults to a temp-file `local_file` on disk, or the locator given by the caller), and register with the test store as needed. Rework all test files that insert `payload` directly (the actual list comes from `grep "payload=" apps/api/tests`; #701 lists 17 files as a reference; assertions that target derived rows or the cursor are not changed). Keep one grep-style unit test: `trajectory_payloads.c.payload` has zero occurrences under `apps/api/app`, and the write values contain no `"payload"` key.

**Contracts**: the `Field(description=…)` of `AcquisitionStatusResponse.payload_table` becomes "the index table name; raw text is re-fetched from upstream via the locator and is not in this table"; the value is unchanged; `pnpm contract:generate` → `contract:check`; the web-side fixture value is unchanged.

**Docs**: in the data-layer strategy of `docs/architecture.md`, descriptions like "pull first writes the `http_api` payload and then shares the replay" become "pull first writes the index row and locator, with in-memory pass-through replay in the same batch; raw text is re-fetched from upstream on demand and verified by hash"; `architecture.en.md` is updated in sync; `pnpm record:i18n -- docs/architecture.md`; `pnpm lint:docs` passes the budget.

**Agent Note** `implemented/architecture/<date>-trajectory-payload-offload.md` (both languages as a pair): three facts (reads dropped to zero, locator and PayloadStore in place, fixtures local_file), the drop decision, the rollback path (plan B: a rebuild migration that re-imports from upstream is not implemented in this issue, only recorded), deployment impact: the order is backfill-locators → deploy → this migration → off-peak `OPTIMIZE TABLE trajectory_payloads` to reclaim space; backup size is expected to drop significantly.

## Steps

1. Failing tests: `test_database.py` asserts `trajectory_payloads.c` has no `payload`; a grep-style unit test (if none exists yet).
2. Migration (with the pre-assertion) + model + `write_local_payloads` cleanup.
3. The fixture seed stops writing `payload`; after `pnpm fixtures:check && pnpm fixtures:seed` the derived tables are identical to before the change (the `local_file` branch is readable).
4. Add `seed_payload()`; rework the test files that insert `payload` directly; full `pnpm test:api`.
5. Contract description + `contract:generate`; web tests.
6. Both sides of `docs/architecture.md` + `record:i18n`; both sides of the Agent Note + `record:i18n`.
7. `pnpm performance:report` is optional; if run, use `--local` to compare the `trajectory_payloads` size change and record it.

## Dependencies and delivery boundary

- Dependencies: bugfix-87 (the read switch is done, corresponding GitHub issue #704, already merged).
- Non-goals: see below.

## Independent verification

```sh
pnpm test:api
pnpm test:db && pnpm test:db:mysql
pnpm fixtures:check && pnpm fixtures:seed
pnpm contract:generate && pnpm contract:check
pnpm test:gates
pnpm typecheck && pnpm typecheck:web && pnpm lint:web
pnpm test:e2e
pnpm lint:docs && pnpm verify:docs
pnpm verify:flow
```

- `trajectory_payloads` has no `payload` column; no `trajectory_payloads.c.payload` reference remains under `apps/api/app`.
- Test files have no direct `payload=` inserts; `test:api` is all green.
- After the fixture seed, the derived tables are identical to before the change (the `local_file` branch is readable).
- The `docs/architecture.md` pairing record has been re-recorded; `lint:docs` / `verify:docs` all green.

## Acceptance criteria

- The column is dropped; the write path no longer produces LONGTEXT; the derived tables are verbatim identical to the snapshot after bugfix-87.
- Contracts, fixtures, tests, docs, Agent Note, and the flow gates are all green.
- The ops order (backfill-locators → deploy → migration → OPTIMIZE) is written into the Agent Note.

## Gates and CI

- Full `test:api`, dual-dialect database tests, fixtures, contracts, `test:gates`, TS typecheck, web lint, E2E, docs (quick + full), flow gates; a grep-style unit test, no new script gates.

## Non-goals

- No local read cache, no change to the frozen `traces.json` format, no slow backfill, no tuning of the bounded replay parameters.
- No changes to the upstream contracts or the `PayloadStore` interface.
- No backfilling or migrating of any raw text to other storage (the rollback rebuild is recorded only, not implemented in this issue).
