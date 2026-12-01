# Configurable evolution concurrency: split evolution stages off the global serial lane

English | [中文](bugfix-evolution-concurrency-lanes.md)

```yaml flow
kind: issue
id: bugfix-83
milestone: bugfix
depends: []
priority: P2
status: ready
scope:
  - .agents/flow/issues/bugfix-evolution-concurrency-lanes*
  - .agents/notes/**
  - .env.example
  - apps/api/app/config.py
  - apps/api/app/main.py
  - apps/api/tests/**
  - docs/architecture.md
  - docs/architecture.en.md
  - docs/architecture.i18n.yaml
  - plans/fullstack-design/04-backend-architecture.md
  - plans/fullstack-design/07-backend-implementation.md
  - scripts/doc-budgets.manifest.json
  - .agents/flow/issues/bugfix-evolution-pause-resume*
  - plans/2026-12-01-pr698-review.md
  - .agents/flow/issues/bugfix-bounded-version-replay*
adr:
  - ../../notes/implemented/architecture/2026-12-01-evolution-concurrency-lanes.md
github:
  number: 697
  url: https://github.com/Shadow-Azure/harness-evolution/issues/697
```

## Background

`JobRunner` defaults to a single process-wide `asyncio.Lock`: handlers that do not register their own `concurrency_limit` all share that serial lane and run one at a time. Today `pull`, `sync`, `bad_case_root_sync`, `bad_case_catalog_sync` and `evolution_advance/apply/finalize/retry` share it; only `evolution_prepare` has an independent lane, with concurrency hard-coded to 2. Evolution execution therefore actually runs at concurrency 1 and queues behind a 600-second bad case root sync. Production runs one process via `python -m app`, so the in-process lock is the real ceiling.

The upstream discussion and full analysis live in [#697](https://github.com/Shadow-Azure/harness-evolution/issues/697) and [#612](https://github.com/Shadow-Azure/harness-evolution/issues/612). Raising the global lane would also release both sync replays, triggering the duplicate replay, `source_records` overwrite and unique-key conflicts located in #612. The safe path is a dedicated, configurable evolution lane.

## Goals

- The evolution execution stages (`evolution_advance/apply/finalize/retry`) each get a bounded lane sharing `HE_EVOLUTION_CONCURRENCY`, default 4.
- `evolution_prepare` gets its own bounded lane, default 4, configurable through `HE_EVOLUTION_PREPARE_CONCURRENCY`; the hard-coded 2 is removed.
- The two sync domains (pull/sync and the two bad case syncs) keep sharing the serial lane; their mutual blocking is unchanged.
- A run still allows only one active stage; `RUN_BUSY` semantics are unchanged.
- This issue records the request, the discussion and the final design.

## Design authority

- [04 §7 Jobs and progress](../../../plans/fullstack-design/04-backend-architecture.md): the `JobRunner` serial baseline and the boundary for future parallel/CI executors.
- [07 §5.4 Execution engine](../../../plans/fullstack-design/07-backend-implementation.md): a stage method is a short job; concurrency and crash-recovery semantics stay unchanged.
- [07 §6.1 Serial executor](../../../plans/fullstack-design/07-backend-implementation.md): `submit` writes `job_runs`, handler registration and restart recovery.

## Implementation

### Configuration

- `Settings` gains `evolution_concurrency` and `evolution_prepare_concurrency`, both `Field(default=4, ge=1, le=8)`; an empty value means the default, changes apply after an API restart, with no runtime hot reload.
- `.env.example` registers both optional settings next to the attribution concurrency entries.

### Wiring

- `apps/api/app/main.py` registers `evolution_prepare` with `resolved_settings.evolution_prepare_concurrency`; `evolution_advance`, `evolution_apply`, `evolution_finalize` and `evolution_retry` each use `resolved_settings.evolution_concurrency` as `concurrency_limit`.
- `apps/api/app/service/jobs.py` lane implementation is unchanged: `register_handler(..., concurrency_limit=…)` already supports a per-kind semaphore.

### Tests

- Settings defaults, the 1–8 bounds and rejection outside them.
- With the default 4, at most 4 `evolution_advance` handlers from different runs run concurrently; setting 1 serializes them.
- With the default 4, at most 4 `evolution_prepare` handlers run concurrently; setting 1 serializes them.
- While a slow `sync` runs, `evolution_advance` starts immediately instead of queueing behind the global lane.
- A second stage of the same run still returns `RUN_BUSY`; tests and assertions that relied on the old defaults (prepare 2 / others 1) are updated.

### Documentation

- `docs/architecture.md` / `docs/architecture.en.md`: replace "general jobs run serially" with "sync domains are serial plus bounded evolution lanes", then run `pnpm record:i18n -- docs/architecture.md`.
- `plans/fullstack-design/04-backend-architecture.md` and `07-backend-implementation.md`: update the execution topology to the serial sync domain with bounded evolution lanes.
- Add an Agent Note recording why evolution was isolated first instead of raising the global lane, and the boundary with #612.

## Implementation steps

1. Create the flow issue following repository rules, with `github.number` pointing at #697.
2. Change `apps/api/app/config.py`, `apps/api/app/main.py` and `.env.example`; add Settings default/bound tests.
3. Add JobRunner lane-isolation and concurrency tests; update assertions that relied on the old defaults.
4. Update the bilingual `docs/architecture` pair, the design-doc execution topology and the Agent Note.
5. Run the verification commands and open a PR titled with `(#697)`; deliver after CI passes.

## Dependencies and boundary

- Dependencies: none. Builds on the current `Settings`, `JobRunner.register_handler` and `main.py` wiring.
- Delivery boundary: `.agents/**` (this issue's pair and the Agent Note), `.env.example`, `apps/api/app/config.py`, `apps/api/app/main.py`, `apps/api/tests/**`, `docs/architecture.*`, `plans/fullstack-design/04-backend-architecture.md`, `plans/fullstack-design/07-backend-implementation.md`.
- Do not change `apps/api/app/service/jobs.py`, `db/crud/jobs.py`, sync-domain services, the frontend, contracts, SSE or the run state machine.
- Trigger: evolution jobs need concurrency independent of sync jobs, or a deployment needs to tighten concurrency.

## Verification

```sh
pnpm lint:api
pnpm typecheck:api
pnpm test:api
pnpm test:gates
pnpm verify:docs
pnpm verify:flow
```

- With the default configuration (both env vars unset), prepare and each of the four execution stages default to 4; existing job/evolution tests pass after updating the old defaults.
- With the default 4, at most 4 advances from different runs enter the handler at once; setting 1 serializes them; a second stage of the same run still returns `RUN_BUSY`.
- With the default 4, at most 4 prepares run at once; setting 1 serializes prepare.
- While a long sync (simulated 600s) runs, `evolution_advance` starts immediately instead of waiting at the end of the global lane.
- The bilingual documentation pairing gate and the flow gate pass.

## Acceptance

- Both settings default to 4 with a 1–8 range; out-of-range values are rejected when `Settings` parses.
- `evolution_advance/apply/finalize/retry` no longer use the global `_worker_lock` and are each bounded by `HE_EVOLUTION_CONCURRENCY`.
- `evolution_prepare` no longer hard-codes 2 and is bounded by `HE_EVOLUTION_PREPARE_CONCURRENCY`.
- The sync domain remains strictly serial, a slow sync does not block evolution, and a second stage of the same run still raises `RUN_BUSY`.
- The bilingual `docs/architecture` pair, the design docs and the Agent Note are updated; `.env.example` registers both settings.
- No new secret, no API contract change, no frontend or evaluation-flow change.

## Gates and CI

- `pnpm lint:api`, `pnpm typecheck:api`, `pnpm test:api`, `pnpm test:gates`, `pnpm verify:docs` and `pnpm verify:flow` run in the regular CI lane.
- OpenAPI and the frontend are untouched, so `contract:generate`, `typecheck:web` and `test:e2e` are not needed.
- The Agent Note and the flow issue pair are checked per `.agents/notes/README.md` and `.agents/flow/README.md`.

## Non-goals

- Do not split the bad case upstream sync from the session trace upstream sync (they keep sharing the serial lane).
- Do not change replay claim, `trajectory_payloads` / `source_records` write semantics.
- Do not change attribution batch/case defaults or evaluation-platform concurrency.
- Do not change the frontend, contracts, SSE events or the run state machine.
- Do not add multi-instance workers / `SKIP LOCKED`.
