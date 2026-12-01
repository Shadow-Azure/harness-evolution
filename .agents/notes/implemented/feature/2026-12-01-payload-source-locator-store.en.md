# Agent Note: Trace source locators and the on-demand PayloadStore

Status: implemented

English | [中文](2026-12-01-payload-source-locator-store.md)

## Problem

The database stores index rows and raw bytes, but `trajectory_payloads.source_type` only ever said `script | http_api`, with no URL or file path: once bytes were deleted, no row could say where to refetch. The three write paths (local import, pull, bad-case sync) each knew their source without persisting it; the bad-case path froze its source inside `bad_case_root_sync.source_snapshot`, which is service-internal state, not a row-level locator. Meanwhile session-query trace calls held a process-serial lock even though the query side confirmed it tolerates concurrency 5, so the lock only wasted throughput.

## Decision

`trajectory_payloads` gains `source_locator JSON NULL` holding a strict discriminated union: `local_file` (absolute path) / `trajectory_api` (origin + sessionId + agentId) / `session_query` (origin + sessionId) / `report_url` (a ≤2048 `{sessionId}` template + runtime) / `unresolved`. Each write path fills the locator: local import derives `local_file` from the new `LocalAgentPayload.source_path`, pull produces `trajectory_api` in `package_to_payloads`, and bad-case sync produces `report_url` or `session_query` from the frozen snapshot. `PayloadStore` (`service/acquisition/payload_store.py`) defines `put` (hash and line count only, no byte storage) / `get` / `get_root`: it refetches from the locator, compares sha256 against the index row, and on drift updates the row's hash and line count — `source_records.processed_hash` then mismatches, reusing the existing replay semantics to send the root back to pending. A `report_url` 4xx/timeout falls back to `session_query` with a `payload.refetch_fallback` log; `unresolved` raises the new stable code `PAYLOAD_LOCATOR_UNRESOLVED`. Legacy rows are filled by the idempotent `backfill_source_locators` (http_api derives from `source_snapshot`, script becomes `unresolved`), triggered by the global-admin endpoint `POST /api/acquisition/backfill-locators`. The session-query process-level `asyncio.Lock` becomes an instance-level `asyncio.Semaphore(HE_SESSION_QUERY_CONCURRENCY)`, default 5, range 1–16.

## Alternatives considered

Storing tokens, Authorization headers, or signed query strings in locators was rejected: locators land in database backups and logs, so any credential at rest turns "refetchable" into "leakable"; upstream authentication stays client-side, injected from the environment per request. Giving every caller its own budget of 5 was rejected: bad-case sync and replay share one upstream, so per-caller budgets multiply the load; the semaphore lives on the `HttpSessionQuerySource` instance, so every holder of that instance shares it. Making the backfill an automatic startup migration was rejected: derivation depends on the `session_query_base_url` setting and the snapshot shape, so automatic execution would silently write wrong sources under configuration drift; explicit admin triggering with `{updated, unresolved, skipped}` keeps the operation auditable. Switching existing readers to `PayloadStore` now was rejected: that is the #704 read-switch; this issue only adds, and the `payload` column keeps its dual write.

## Consequences

The `payload` column keeps being written and no existing reader changes; `get` has no production caller yet — it is groundwork for the read switch. Drifted refetches update the index hash, so the next sync sends that root back to pending, and replay volume grows with the upstream's append rate. A local `local_file` locator records a development-machine absolute path, valid only outside production and equivalent to `unresolved` once the service moves. With multiple instances the semaphore remains a per-process budget; a global upstream cap needs cross-process coordination, which this version does not attempt. For http_api rows when `session_query_base_url` is unset, the backfill can only write `unresolved`; rerun the backfill after the configuration lands — its idempotence allows that directly.
