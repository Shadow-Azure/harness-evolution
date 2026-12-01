This is by an automated agent, not a human.

# Trace payload read/write amplification: compare by content_hash on upsert, reuse in-memory payloads during replay

English | [中文](bugfix-payload-rw-amplification.md)

[English](bugfix-payload-rw-amplification.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-85
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/**
  - .github/workflows/ci.yml
  - .agents/**
  - plans/**
  - docs/**
adr: []
github:
  number: 702
  url: https://github.com/Shadow-Azure/harness-evolution/issues/702
```

## Background

`trajectory_payloads.payload` (LONGTEXT) stores the raw agent JSONL verbatim, one row per agent; the real-data acceptance baseline is ≈750 KB per row on average. A payload goes from download to derived tables through at least 1 full write + 3 full reads, two of which are pure waste:

- **R1 upsert comparison**: `write_local_payloads` (`apps/api/app/db/crud/local_sessions.py:57-61`, `:78-83`) does a `SELECT *` (including the LONGTEXT) per payload, then compares every field in Python — including `payload` itself. But `content_hash` is `sha256(payload)` (`service/acquisition/upstream.py:45`, `bad_case_sync.py:509`, and the import path in `local_sessions.py`), so comparing the hash is exactly equivalent to comparing bytes. The bad-case root sync re-pulls every existing root on its first run (decision record `2026-10-30-bad-case-session-sync`), so R1's "read 750 KB to conclude: unchanged" happens thousands of times.
- **R3 replay double read**: `replay_pending_payloads` (`service/acquisition/replay.py:115`) first reads all pending payloads into memory via `list_pending_payloads` and groups them by root, then before executing each root (`:189`) calls `list_root_payloads` to read the same payloads from the database again. The database is used as a substitute for memory.

This issue is Phase 0 of the "trace payload offload" plan: no table changes, no contract changes, no behavior changes — only removing these two amplifications, independently deployable and rollback-safe.

The file `plans/fullstack-design/19-trajectory-payload-offload.md` cited in the issue body does not exist in this checkout (neither on `main` nor on any remote branch), so this issue uses the body of GitHub issue #702 as the implementation and acceptance baseline; existing design docs 04, 06, 07 and Agent Notes serve as the current-state references.

## Goals

- R1: upsert reads only `content_hash / agent_kind / line_count / source_type / updated_at / agent_meta`, never `payload`; content change is decided by `content_hash` — equal means unchanged, different triggers an UPDATE that includes `payload`.
- R3: replay builds `TracePayload` directly from the in-memory pending payloads of each root; `list_root_payloads` is only called when a root has "non-pending sibling agents that participate in the group tree", and only fetches the missing agents.
- Zero semantic change: `inserted / updated / unchanged` counters, `sync_runs` audit, progress callbacks, error codes, and cursor advancement rules all stay as-is.

## Design basis

- [06 §3 `trajectory_payloads`](../../../plans/fullstack-design/06-database-design.md): the payload column, primary key, and how `content_hash` is derived; comparing the hash is equivalent to comparing bytes.
- [07 §2 Raw trace ingestion and normalization](../../../plans/fullstack-design/07-backend-implementation.md): current shape of upsert and replay; this issue only reduces reads, never transaction boundaries.
- GitHub issue [#702](https://github.com/Shadow-Azure/harness-evolution/issues/702): the full implementation and acceptance baseline while design doc 19 is missing.
- The idempotent-replay contract lives in Agent Note `implemented/architecture/2026-10-25-idempotent-replay.md`: pending is decided by hash and parser_version; only the current batch's pending cursors advance, unchanged siblings keep `processed_at / last_sync_run_id` — this issue does not touch those rules.

## Implementation

**R1 · `apps/api/app/db/crud/local_sessions.py`**

- Change `select(trajectory_payloads).where(*key)` to explicit columns: `content_hash, agent_kind, line_count, source_type, updated_at, agent_meta`.
- Decision logic:
  - `existing is None` → INSERT (including payload), `inserted += 1`;
  - `existing.content_hash == payload.content_hash` → payload considered unchanged; the other columns (`source_type / updated_at / agent_kind / line_count / agent_meta`) still diff via the original per-field `_comparable` check to decide UPDATE, but the UPDATE column list no longer contains `payload`; with no diff at all, `unchanged += 1`;
  - hash differs → UPDATE includes payload, `updated += 1`.
- The `source_records` branch and transaction boundaries stay unchanged.

**R3 · `apps/api/app/db/crud/acquisition_replay.py` + `apps/api/app/service/acquisition/replay.py`**

- `list_root_payloads(database, runtime_key, root_session_id, *, exclude_agent_ids: frozenset[str] = frozenset())`: new optional parameter, default empty keeps current behavior; when non-empty the `WHERE` gains `agent_id NOT IN (...)`, ordering unchanged.
- `replay_pending_payloads` already holds every root's full pending payloads (including raw text) in `grouped`. When executing a root:
  - in-memory set = `grouped[(runtime_key, root_session_id)]`;
  - call `list_root_payloads(..., exclude_agent_ids=frozenset(p.agent_id for p in root_pending))` to fetch only non-pending siblings;
  - `payloads = tuple(sorted(in-memory + fetched, key=agent_id))`; the subsequent `MISSING_MAIN_AGENT / DUPLICATE_MAIN_AGENT / AMBIGUOUS_RUNTIME` checks and the `pending_agent_ids` argument stay unchanged.

## Steps

1. Failing tests first:
   - (a) upsert the same payload twice; the second run reports `unchanged == 1, updated == 0`, and the captured `SELECT` column set does not contain `payload`;
   - (b) replay a root (main + 1 subagent, both pending): `list_root_payloads` returns 0 rows when called; derived tables match the pre-change snapshot verbatim;
   - (c) replay a root (main pending, subagent already processed with unchanged hash): `list_root_payloads` returns only the subagent row; the subagent's `processed_at / last_sync_run_id` stay unchanged.
2. Implement R1; run the m2-02 local import tests and confirm `inserted / updated / unchanged` counters match the pre-change values.
3. Implement R3; run the m2-05 idempotent replay tests and confirm derived rows and cursors match verbatim.
4. Count `payload` column reads during one pull in tests: before = upsert N + replay 2N; after ≤ replay N (upsert path 0 times).
5. One Agent Note (`implemented/bug-fix/`): record the R1/R3 amplification facts and the argument that "hash comparison is equivalent to byte comparison", in both languages.

## Dependencies and delivery boundary

- Dependencies: none.
- Non-goals: see below.

## Independent verification

```sh
pnpm test:api -- tests/m2-02-local-session-import tests/m2-05-idempotent-replay tests/m2-07-sync-scheduler tests/m2-08-upstream-contract tests/m6-15-bad-case-session-sync
pnpm test:db && pnpm test:db:mysql
pnpm contract:check
pnpm verify:flow
```

- Re-upserting the same payload: second run reports `unchanged == N`, `updated == 0`, and the captured `SELECT` excludes the `payload` column.
- Replaying a root whose payloads are all pending: `list_root_payloads` returns 0 rows; derived tables match the pre-change snapshot verbatim.
- Replaying a partially pending root: only non-pending siblings are fetched; their cursor fields stay unchanged.
- `contract:check` unchanged (this issue does not touch contracts).

## Acceptance criteria

- No table, contract, or API changes.
- Raw-byte reads: 0 on the upsert path; ≤ 1 per payload on the replay path.
- Existing m2-02 / m2-05 / m2-07 / m2-08 / m6-15 tests pass without assertion changes.
- The Agent Note lands in the same PR as this issue; `verify:flow` and `lint:docs` green.

## Gates and CI

- API unit tests, dual-dialect database tests, contracts, flow and docs gates; no new gates.

## Non-goals

- No table structure changes, no new columns, no contract changes.
- No lazy payload fetch or per-root streaming (bugfix-83).
- R2 untouched (`list_pending_payloads` still reads all pending raw text at once).
- R4 attribution path untouched.
- Parsers, group trees, and `replace_normalized_root` untouched.
