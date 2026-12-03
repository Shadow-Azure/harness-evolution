# The PR e2e gate takes 18–20 minutes: why 98 real-browser cases run serially and how to speed them up

English | [中文](bugfix-e2e-gate-speedup.md)

```yaml flow
kind: issue
id: bugfix-34
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - .github/workflows/**
  - scripts/run-e2e.mjs
  - scripts/gates.spec.mjs
  - tests/support/**
  - tests/e2e/**
  - package.json
  - docs/development.md
  - docs/development.en.md
  - docs/development.i18n.yaml
  - AGENTS.md
  - .agents/**
adr:
  - ../../notes/implemented/process/2026-11-22-e2e-time-limit.md
github:
  number: 754
  url: https://github.com/Shadow-Azure/harness-evolution/issues/754
```

## Background

### Problem scenario

`ci-ok` is the only required branch-protection check and waits for every lane; on 2026-12-02 PR runs, `e2e` was already the longest lane. Recent successful e2e jobs measured:

| Run | PR | e2e job | Real-browser step |
|---|---|---:|---:|
| [46946522060](https://github.com/Shadow-Azure/harness-evolution/actions/runs/46946522060) | #746 | 19:58 | 18:14 |
| [46922259271](https://github.com/Shadow-Azure/harness-evolution/actions/runs/46922259271) | #749 | 20:07 | 18:58 |
| [46926226833](https://github.com/Shadow-Azure/harness-evolution/actions/runs/46926226833) | #735 | 17:59 | — |
| [46921298916](https://github.com/Shadow-Azure/harness-evolution/actions/runs/46921298916) | #746 | 19:36 | — |

`unit-tests-api` took 17:18–19:55 in the same period, so e2e is tied for the longest lane and the mergeable time of a PR is pinned at 18–20 minutes. The 2026-11-22 Agent Note recorded 79 cases and 8–13 minutes on shared runners and said explicitly that once a healthy run approaches 15 minutes the suite should be parallelised or the lane split rather than raising the ceiling again; the suite is now 98 cases across 33 files and has passed that trigger.

### Time breakdown

Based on the e2e job log of run 46946522060 (job 19:02:10–19:22:08, 19m58s):

| Phase | Log time | Duration | Share of job |
|---|---|---:|---:|
| checkout + pnpm/pip setup + Python venv | 19:02:11–19:02:51 | 40s | 3% |
| Cross-stack integration tests | 19:02:51–19:03:48 | 57s | 5% |
| Real-browser E2E (`pnpm test:e2e`) | 19:03:48–19:22:02 | 18:14 | 91% |
| Teardown | 19:22:02–19:22:08 | 6s | <1% |

The real-browser TAP run reports 98 cases across 33 test files with `duration_ms` 1093425 (18m13s); the sum of per-case durations is 1085 seconds, almost the whole suite wall clock. The time is spent executing the cases serially, not in Node runner overhead.

### Why it takes 18 minutes

1. **One file at a time**: `scripts/run-e2e.mjs` hard-codes `--test-concurrency=1`, so on a 4 vCPU runner only one API, one Vite and one Chrome work at any moment while three cores sit idle; the 33 files run in filename order.
2. **Every file starts its runtime from scratch**: the 32 browser test files each create a SQLite data directory in `before`, run `pnpm fixtures:seed` (including Alembic migrations), start `scripts/run-api.mjs start` and Vite, then wait for readiness. issue-436 and issue-722 both log 6.5 seconds of setup, so 32 files cost at least 3.5 minutes in fixed startup.
3. **Every browser case launches a new Chrome**: 95 `createBrowserPage()` calls each start a headless Chrome, create a target and delete a profile. One launch costs about 0.5–1 second, close to a minute in total, and every launch can hit the CDP handshake jitter of a shared runner.
4. **The time sits in a few large files**: the top 10 of 33 files account for 52% of the wall clock:

| File | Cases | Wall clock (incl. setup) |
|---|---:|---:|
| m8-04-overview | 13 | 122s |
| m10-06-run-detail-v2 | 6 | 68s |
| m12-09-bad-case-list-filters | 6 | 56s |
| m3-session-browser | 4 | 54s |
| m5-run-list | 3 | 54s |
| m1-shell | 5 | 49s |
| m12-08-overview-actions-context | 5 | 49s |
| m4-problem-cards | 4 | 39s |
| m11-05-v2-cross-stack | 1 | 38s |
| m7-08-workspace-shell | 4 | 37s |

So this is not one slow case: optimising the slowest file alone saves two minutes; the execution topology has to change.

5. **The budget has been raised repeatedly**: the internal suite ceiling went from 600 to 900 seconds, CI then set `HE_E2E_TIMEOUT_MS=1200000` (20 minutes); the step allows 42 minutes, the job 50 minutes, and a failure retries the entire suite once. A healthy run at 18–19 minutes leaves only 1–2 minutes of headroom: a slow runner crosses the line, retries the whole suite and can take 40 minutes, while "slow runner" is indistinguishable from "failing case".

### Feasible foundations

- Every test file already uses a `mkdtemp` data directory and `availablePort()` dynamic ports (71 `mkdtemp` sites across `tests/e2e/*.test.mjs`; 32 files start their own API/Vite), so files share neither a database nor a fixed port and are theoretically parallelisable.
- The only real shared points are the Vite dependency cache under `node_modules/.vite` (29 files start Vite with `--force`) and the runner's CPU/memory. The former needs a per-file cacheDir or one warm-up before fan-out; the latter decides the concurrency.
- Cross-job sharding needs no coverage or artifact merging: e2e has no coverage threshold and `ci-ok` aggregates only `needs.*.result`. The 2026-10-28 Agent Note's "sharding needs artifact merging" concern does not apply to e2e.

Conclusion: serial execution is the main cause, per-file fixed startup is second, and individual slow cases are not the problem.

## Goals

- On a standard 4 vCPU GitHub-hosted runner, cut the real-browser suite wall clock from 18:14 to ≤8 minutes and the e2e lane (setup, integration and all shards) to ≤10 minutes.
- Keep the complete suite: all 98 cases across 33 files run, with no skips, no path filters and no weakened assertions.
- Stay stable for three consecutive PR runs; a flake must be traceable to a specific case/shard and rerunnable on its own, never hidden by a whole-suite retry.
- Write per-file (or per-shard) durations and the slowest cases into the e2e job summary so later growth stays visible.
- Keep `ci-ok` as the only required check, with every e2e shard in `needs` and any failure vetoing the run.

## Design authority

- [AGENTS.md development flow](https://github.com/Shadow-Azure/harness-evolution/blob/main/AGENTS.md#L67): behaviour changes ship with unit and cross-stack tests; CI must execute tests and cannot trade skipping or weakened coverage for speed.
- [03 §10 Build, performance and quality gates](../../../plans/fullstack-design/03-frontend-architecture.md#10-构建性能与质量门禁): test execution is one configuration shared by CI and local; this issue changes only the execution topology, not the test set or assertions.
- [Agent Note: the real-browser E2E time limit follows measured runner behaviour](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/process/2026-11-22-e2e-time-limit.md): it says to parallelise or split the lane rather than raise the ceiling once a healthy run approaches 15 minutes, and records why the suite stayed serial; this issue is that follow-up.
- [Agent Note: CI split into concurrent lanes and the ci-ok aggregate gate](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/process/2026-10-28-ci-lane-split.md): the `ci-ok` aggregation semantics and the deferred "evaluate E2E per-file sharding in a separate issue" item; this issue also corrects its "sharding needs artifact merging" concern because e2e has no coverage artifact.
- [scripts/run-e2e.mjs](https://github.com/Shadow-Azure/harness-evolution/blob/main/scripts/run-e2e.mjs): `--test-concurrency=1` and `--test-timeout=180000` are the physical location of serial execution and the wall-clock budget.
- [tests/support/runtime.mjs](https://github.com/Shadow-Azure/harness-evolution/blob/main/tests/support/runtime.mjs): `createBrowserPage` starts and stops Chrome per case, the source of fixed cost and CDP jitter.

## Implementation

- Start with visibility and a recorded baseline: have `scripts/run-e2e.mjs` parse `node --test` durations, aggregate wall clock, setup and slowest cases per test file, and write them to `GITHUB_STEP_SUMMARY`; emit the same locally and freeze three baselines in the PR description.
- Fix the isolation prerequisites for concurrency: give each test file its own Vite `cacheDir` (or drop `--force` and warm the cache once before fan-out), and confirm the 32 files' `mkdtemp` data directories, dynamic ports and Chrome profiles have no shared write point; run two files concurrently three times first.
- Enable file-level concurrency: add `--test-concurrency` (overridable with `HE_E2E_CONCURRENCY`) to `run-e2e.mjs`, start CI at 2 and tune against the 4 vCPU measurements; keep tests inside a file serial and preserve the existing before/after lifecycle.
- Lower fixed cost: reuse one Chrome browser process per file (create a new target/page per case instead of a new process), removing 95 process starts and profile deletions; run the five 5-second `runtime-boundaries` suspension cases with an injectable short timeout while keeping their assertions.
- If in-job concurrency cannot reach ≤8 minutes, split e2e into a GitHub Actions matrix (prefer 2–4 shards, deterministic file allocation by rotation or hash), each shard runs its own files and uploads logs; `ci-ok.needs` still refers to `e2e` and all matrix shards are aggregated. Sharding needs no coverage or artifact merging.
- Stop blocking the browser step on the integration test: move `pnpm test:integration` to its own lane (or a job parallel to the browser shards), saving the 27–57 seconds currently in front of the e2e job.
- Tighten timeouts: set the suite and step/job limits from the measured p95 while keeping hard hang detection; retry only the failed shard instead of the whole suite.
- Add self-tests to `scripts/gates.spec.mjs` for the new `run-e2e.mjs` options and shard allocation; update `AGENTS.md`, `docs/development.md` and the bilingual pairing.

## Implementation steps

1. Record the baseline from three PR runs: e2e lane, real-browser step, per-file duration, setup and case counts; put it in the PR description.
2. Add the job summary and per-file duration output without changing execution; confirm the data matches local runs.
3. Fix the Vite cache and other shared write points; run two files concurrently locally three times, confirming 98 green cases with no port or data-directory conflicts.
4. Enable `HE_E2E_CONCURRENCY=2` in CI and observe three PR runs; record wall clock, failure rate and the slowest shard.
5. If ≤8 minutes is still missed, add matrix sharding (2→4 shards) and tune the concurrency from measurements; confirm `ci-ok` and branch protection still recognise a single required check.
6. Tighten timeouts, update AGENTS/development docs and the Agent Note, and write the final run IDs, before/after table and remaining bottleneck back into this issue.
7. If concurrency amplifies flake, align with the CDP/click hardening in #744 first instead of masking it with relaxed assertions or automatic retries.

## Dependencies and boundary

- Dependencies: a standard 4 vCPU GitHub-hosted runner. Matrix sharding multiplies runner minutes (2–4×); the accepted boundary is that PR wall clock matters more than total minutes. No external service or credential is needed.
- Coordination: #744 is hardening navigation/click races in the real-browser suite; concurrency and sharding should land only after that fix is merged or confirmed compatible.
- Boundary: only the CI topology and e2e test infrastructure change; application behaviour, production code, database schema and test assertions stay untouched. No test is deleted or skipped, no path filter is added, no new framework such as Playwright is introduced, and no coverage or artifact merging is added.
- If three consecutive runs cannot meet the target, keep the completed sharding/concurrency work and record the blocker; do not substitute the first measurement for completion.

## Verification

```sh
pnpm test:e2e
HE_E2E_CONCURRENCY=2 pnpm test:e2e
pnpm test:gates
pnpm verify:flow
pnpm verify:docs
```

- The local serial baseline must still pass all 98 cases; the concurrent run must match its pass/fail set and reduce wall clock.
- Three consecutive local concurrent runs must show no port, data-directory or CDP isolation failure.
- Record three consecutive PR runs: e2e lane ≤10 minutes, browser suite ≤8 minutes, all shards green; if any run misses, tune concurrency/shards rather than raising the acceptance line.
- A failed shard reruns only that shard and names the failing case; `ci-ok` goes red when any shard fails and stays green when a shard is skipped.

## Acceptance

- Three consecutive PR runs have an `e2e` lane (including setup, integration and all shards) ≤10 minutes and a real-browser suite ≤8 minutes.
- All 98 cases across 33 files execute; the pass/fail set matches the serial run, with no skips, path filters or weakened assertions.
- `ci-ok` remains the only required branch-protection check; every shard is in `needs`, any failure/cancellation vetoes the run, and a skipped shard does not false-fail.
- The job summary contains per-file/per-shard durations and the slowest cases; the timeout budget matches the measurement while a real hang is still caught by the hard limit.
- Three consecutive runs introduce no new isolation flake; if one appears, it is traced to a specific case and fixed rather than hidden by whole-suite retries.
- The PR description carries the before/after table, run IDs, the commands actually run and the remaining bottleneck.

## Gates and CI

- `pnpm test:gates`: self-tests for the `run-e2e.mjs` options, shard allocation and summary parsing.
- `pnpm verify:flow` / `verify-flow --diff`: this issue's scope covers every changed file and the PR/commit titles carry `(#N)`.
- `pnpm verify:docs`: `AGENTS.md` and `docs/development*` stay bilingual and the pairing record is refreshed.
- GitHub Actions: e2e shard jobs, `ci-ok.needs`, and branch protection still keyed on one required check; the first run and the three-run stability observation use real PR runs.

## Non-goals

- Do not delete, skip or weaken any e2e case, add a path filter, or lower assertions or coverage for speed.
- Do not optimise the 17–20 minute `unit-tests-api`/`unit-tests-web` bottleneck here; it becomes the next critical path after this work and will be registered separately.
- Do not change application runtime behaviour, test semantics, database schema or fixture coverage.
- Do not introduce Playwright/Jest or another test framework, and do not add cross-job coverage/artifact merging.
- Do not "solve" slowness by raising `HE_E2E_TIMEOUT_MS` again or adding automatic retries.
