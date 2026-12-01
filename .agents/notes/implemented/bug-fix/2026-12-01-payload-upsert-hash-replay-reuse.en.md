# Agent Note: payload upsert compares content_hash, replay reuses in-memory bytes

Status: implemented

English | [中文](2026-12-01-payload-upsert-hash-replay-reuse.md)

## Problem

`trajectory_payloads.payload` is a LONGTEXT column holding each agent's raw JSONL (acceptance data averages ≈750 KB per row), and a single sync reads and writes it whole multiple times, two of which are pure waste. First, `write_local_payloads` runs `SELECT *` (including the LONGTEXT body) for every payload and then diffs every field in Python — including `payload` itself; the bad-case root sync re-pulls every known root on its first pass, so "read 750 KB to conclude nothing changed" happens thousands of times. Second, `replay_pending_payloads` already loads every pending body into memory via `list_pending_payloads` and groups them by root, then calls `list_root_payloads` per root to read the very same bodies from the database again — the database acts only as a stand-in for memory.

## Decision

The upsert existence probe now selects explicit columns `content_hash / agent_kind / line_count / source_type / updated_at / agent_meta` and never reads `payload`; content change is decided by `content_hash` — equal hash means unchanged (other fields still diff per-field as before, but the UPDATE list excludes `payload`), and a different hash is required before UPDATE includes `payload`. This is sound: `content_hash` is derived as `sha256(payload)` on every write path (local-session import, upstream pull, and bad-case sync agree), sha256 is treated as collision-resistant, so an equal hash is equivalent to byte equality and differing bytes imply a differing hash; rows hand-written past these derivation paths are outside what this repository supports. On the replay path, `list_root_payloads` gains an optional `exclude_agent_ids` (default empty, preserving current behavior), and `replay_pending_payloads` builds parser input from the pending payloads it already holds in memory, calling `list_root_payloads(exclude_agent_ids=…)` only to supplement non-pending siblings; the pending agents' `source_id / received_at` come from `list_root_payload_cursors`, a lightweight cursor lookup that reads no payload bytes, keeping `_ensure_sources` behavior identical. Counts, `sync_runs` audit, progress callbacks, error codes, and cursor-advance rules are all unchanged.

## Alternatives considered

- **Keep reading the whole body back for byte comparison**: the most "intuitive" check, but it costs an extra 750 KB read per unchanged payload for nothing; the hash check preserves semantics while dropping those reads to zero.
- **Fixing R2 as well by streaming pending payloads per root**: would drag `list_pending_payloads`' memory model along, breaking this bugfix's independent-ship/independent-rollback boundary; deferred to the payload-offload follow-up (bugfix-83 direction).
- **Reusing `_joined_payload_query` with a reduced column list for pending cursors**: saves one helper, but that query includes `payload` and changing its column list would couple two call sites; a separate small query is clearer.
- **Making `_ensure_sources` tolerate duplicate cursor rows** (blind INSERT when in-memory `source_id=None`, then catching the unique violation): hides a missing fact behind exception-driven control flow and alters in-transaction behavior; explicitly fetching cursor facts is cleaner.

## Consequences

- The upsert path performs zero `payload` byte reads; the replay path reads each payload at most once (only non-pending siblings come from the database; all pending payloads of the batch are reused from memory).
- Hand-written rows that bypass the standard derivation paths create a two-way drift: a row whose `payload` changes without updating `content_hash` is now judged unchanged by upsert, so the corrupt raw text persists silently (byte comparison used to detect and repair it, and such a row will not be judged pending either); a row whose `content_hash` changes without updating `payload` triggers one payload-carrying UPDATE (the counter shifts from unchanged to updated, but the result matches the declaration). Every repository write path maintains both together, so the practical risk is near zero, but the boundary is a one-way narrowing: the automatic repair of corrupt raw text is removed.
- One wording deviation from the spec: the implementation "always calls `list_root_payloads` with an `exclude_agent_ids` exclusion set" rather than "only calling it when a non-pending sibling exists" — with an all-pending root the query returns 0 empty rows, so behavior and read volume are fully equivalent; only the call shape differs.
- The new `list_root_payloads` parameter defaults to empty, so existing callers and contracts are unaffected; `test:db`, `contract:check`, and the m2-02 / m2-05 / m2-07 / m2-08 / m6-15 suites stay green.
- Lazy payload fetch and per-root streaming remain later phases; this change is their Phase 0.
