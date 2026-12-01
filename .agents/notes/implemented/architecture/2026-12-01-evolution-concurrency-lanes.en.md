# Agent Note: Bounded evolution lanes with configurable concurrency

Status: implemented

English | [中文](2026-12-01-evolution-concurrency-lanes.md)

## Problem

`JobRunner` puts every kind without a registered `concurrency_limit` behind one process-wide `asyncio.Lock`: `pull`, `sync`, `bad_case_root_sync`, `bad_case_catalog_sync` and the four advance stages all share that serial lane, while only `evolution_prepare` has an independent lane with concurrency hard-coded to 2. Evolution execution therefore actually runs at concurrency 1 and queues behind minute-long sync jobs; in the single-process production deployment the in-process lock is the real ceiling. Raising the global lock would also release both sync replays, triggering the duplicate replay, `source_records` overwrite and unique-key conflicts located in #612.

## Decision

- The sync domain (`pull`, `sync`, `bad_case_root_sync`, `bad_case_catalog_sync`) keeps sharing the global serial lane, with unchanged behavior.
- `evolution_prepare` uses an independent bounded lane, `HE_EVOLUTION_PREPARE_CONCURRENCY`, default 4, range 1–8.
- `evolution_advance`, `evolution_apply`, `evolution_finalize` and `evolution_retry` each register a bounded lane that shares `HE_EVOLUTION_CONCURRENCY`, default 4, range 1–8.
- Only composition passes the settings to `register_handler(..., concurrency_limit=…)`; the per-kind semaphore implementation in `JobRunner` is unchanged, and so are `find_active` / `RUN_BUSY` per-run stage exclusion.
- Both lanes are open by default; a deployment may tighten them to 1–3 through `.env`, applied after an API restart with no hot reload.

## Alternatives considered

- **Raise the global lane directly**: it would also release both the bad case and the session trace sync replays; the duplicate replay, `source_records` overwrite and unique-key conflict risk is unacceptable.
- **One lane shared by all five evolution kinds**: prepare and advance differ in cost, external calls and resource usage; sharing makes one queue behind the other and prevents independent tuning.
- **Keep prepare hard-coded at 2**: the default would disagree with the other lane and could not be tightened to 1 without a code change.
- **Split the two sync domains in this issue too**: that needs replay claim, atomic payload/source_records upsert and a sync-domain split, beyond the "release evolution only" boundary, and stays in #612.

## Consequences

- The default 4 is a clear increase over 1/2: AI agent calls, git clone/push, external evaluation submission and the database pool all come under more pressure; watch the evaluation queue and pool waits after rollout and lower the settings if needed.
- Prepare for the same target/ref is still serialized by the git cache lock; only different target/ref pairs can run in parallel.
- The two sync domains still block each other; this decision does not change that correctness boundary.
- The four execution kinds count against their own kind-level semaphores, so the cross-stage total can reach 4×4; a cross-stage cap would need named lanes (#612). This issue keeps `JobRunner` unchanged per the #697 wiring constraint.
- A new evolution kind must register `concurrency_limit` explicitly or it falls back to the global serial lane; lane membership is a composition-time fact that does not vary per run.
