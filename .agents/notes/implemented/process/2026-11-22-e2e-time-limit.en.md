# Agent Note: The real-browser E2E time limit follows measured runner behaviour

Status: implemented

English | [中文](2026-11-22-e2e-time-limit.md)

## Problem

The real-browser E2E suite (79 cases, M1–M8) has a 10-minute internal ceiling in `scripts/run-e2e.mjs`. A healthy run takes about 8 minutes locally, but shared GitHub runners measured 8–13 minutes: on 2026-11-22 several runs were killed at 600 seconds (exit 124) while `pnpm test:e2e` passed locally on the same commit. The failure message is "suite exceeded its time limit", not a failing case, so maintainers can only rerun repeatedly — wasting CI time and eroding what a red CI tells you.

## Decision

- Raise the internal ceiling in `scripts/run-e2e.mjs` from 600 to 900 seconds (`HE_E2E_TIMEOUT_MS` default) while keeping it environment-overridable.
- Raise the CI e2e step limit from 12 to 18 minutes and the job limit from 15 to 25 minutes, leaving a 3-minute and a 10-minute margin over the suite budget.
- The ceiling stays a hard gate: a genuine hang is still killed at 15 minutes and returns 124, so a performance regression cannot masquerade as a pass — it only separates "slow runner" from "failing case".
- The suite stays serial with its existing performance assertions; this decision changes only the time budget, not the tests.
- Follow-up on 2026-11-23: raising the budget alone cannot explain a hang that prints "TAP version 13" and then nothing for 15 minutes. The CDP websocket handshake and every CDP command in `tests/support/runtime.mjs` now have a 30-second bound (`HE_E2E_CDP_TIMEOUT_MS` overrides it), `run-e2e.mjs` adds `--test-timeout=180000` as a backstop, and the CI e2e step retries once after a failure or stall. A transient Chrome handshake stall on a shared runner now becomes a named failure that the retry can recover from instead of consuming the whole suite budget. In addition, the `issue-436` screenshot helper is now best-effort: a screenshot is evidence, not an assertion, so a headless target that detaches under memory pressure should lose one PNG rather than fail a correct pause/resume flow.
- Follow-up on 2026-12-03: after the suite reached 98 cases and healthy shared-runner runs took 18–20 minutes, the real-browser lane is split into four deterministic shards balanced by declared case count (`run-e2e.mjs --shard i/4`). Each shard still runs test files serially and keeps every case; the cross-stack integration test becomes its own `e2e-integration` lane running beside the shards. A shard keeps a 10-minute suite ceiling and retries only itself, never the whole suite; `ci-ok` still aggregates `e2e` and `e2e-integration`.

## Alternatives considered

- **Keep 10 minutes and rerun on failure**: it does eventually pass, but each rerun costs 10+ minutes and treats a slow runner as a random event; maintainers cannot tell a flake from a regression from the failure message.
- **Disable e2e or path-filter it**: loses the real-browser M1–M8 coverage and conflicts with the repository rule that CI must execute tests.
- **Parallelise the browser cases**: the 2026-11-22 assessment assumed the shared browser/port harness had to be rewritten. Re-checked on 2026-12-03: every test file already owns its API/Vite/SQLite/Chrome, so per-file sharding needs no test-lifecycle rewrite. In-job concurrency was not chosen because several API+Vite+Chrome stacks would contend for 4 vCPU and share the Vite dependency cache; cross-job shards are more deterministic at roughly 4× the runner minutes.

## Consequences

- A genuine E2E hang is noticed up to 5 minutes later (10 → 15 minutes), an acceptable delay in diagnosis.
- Slow shared-runner starts are no longer recorded as failures; the failure signal returns to "a case assertion failed".
- If the suite keeps growing and a healthy run approaches 15 minutes, parallelise or split the lane instead of raising the ceiling again.
- After sharding, the e2e wall clock drops from 18–20 minutes to roughly 7 minutes at about 4× the total e2e runner minutes; a shard failure affects only that shard, so diagnosis and retry cost fall as well.
