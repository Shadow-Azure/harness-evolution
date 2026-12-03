# PR unit-tests-api gate takes 12–21 minutes: why 2751 cases run in one job and the matrix-sharding speedup plan

English | [中文](bugfix-api-unit-tests-sharding.md)

```yaml flow
kind: issue
id: bugfix-100
milestone: bugfix
depends:
  - bugfix-07
priority: P2
status: in-progress
scope:
  - .github/workflows/**
  - scripts/run-api.mjs
  - scripts/flow-lib.mjs
  - scripts/flow-new-issue.mjs
  - scripts/gates.spec.mjs
  - apps/api/pyproject.toml
  - apps/api/tests/**
  - package.json
  - docs/development.md
  - docs/development.en.md
  - docs/development.i18n.yaml
  - AGENTS.md
  - .agents/**
adr:
  - ../../notes/implemented/process/2026-10-28-ci-lane-split.md
github:
  number: 763
  url: https://github.com/Shadow-Azure/harness-evolution/issues/763
```

## Background

### Problem scenario

`ci-ok` is the only required check on branch protection (ruleset "Protect main") and must wait for every lane; the serial-execution problem of the real-browser e2e suite is handled separately by [#754](https://github.com/Shadow-Azure/harness-evolution/issues/754) (implementation PR [#761](https://github.com/Shadow-Azure/harness-evolution/pull/761) now merged), and `unit-tests-api` is the only lane over 10 minutes. Successful runs on 2026-12-02/03 show this lane's job wall clock:

| Run | Branch/event | unit-tests-api job | setup | pytest step |
|---|---|---:|---:|---:|
| [47007966443](https://github.com/Shadow-Azure/harness-evolution/actions/runs/47007966443) | PR (#761 branch) | 20:58 | — | — |
| [46998987409](https://github.com/Shadow-Azure/harness-evolution/actions/runs/46998987409) | main push | 20:30 | — | — |
| [47011710187](https://github.com/Shadow-Azure/harness-evolution/actions/runs/47011710187) | main push | 16:53 | 19s | 16:24 |
| [47017621982](https://github.com/Shadow-Azure/harness-evolution/actions/runs/47017621982) | PR | 12:50 | 15s | 723.42s |

Every successful run in the same window falls between 706–1258 seconds (11:46–20:58), a roughly 40% gap between fast and slow runners on the same suite; the mergeable time of a PR is decided by this lane.

### Time composition

Per the `unit-tests-api` job log of run [47017621982](https://github.com/Shadow-Azure/harness-evolution/actions/runs/47017621982) (job 02:11:19–02:24:09, 12m50s):

| Phase | Duration | Share of job |
|---|---:|---:|
| checkout + venv + `pip install -e apps/api[dev]` | 15s | 2% |
| API pytest (`-n 8 --dist worksteal`, coverage collection) | 723.42s | 94% |
| coverage summary + job summary | <12s | 4% |

pytest reports 2718 passed / 28 skipped; today's main collects 2751 cases across 238 test files via `pytest --collect-only -q` locally. The time is spent neither in setup nor in the coverage summary — it all goes to executing the whole suite inside one job.

### Why 12–21 minutes

1. **The single job already saturates 4 vCPUs**: `ci.yml` runs `-n 8 --dist worksteal`, squeezing 8 workers into 4 vCPUs by overlapping I/O waits; xdist only rebalances inside one job's worker pool and cannot add cores. The suite grew from 1724 cases in bugfix-07 to 2751, and the wall clock grows linearly with it.
2. **The slow tail caps the run**: the top 4 of `--durations=25` are 33.29s (m5-05 launch wizard startup claim with a shared provider), 28.56s (wizard→clustering full path), 25.57s and 25.15s (m2-07 sync scheduler shutdown semantics) — about 113 seconds together. Whichever worker hosts them decides the lower bound; a single-job topology cannot spread such cases over more machines.
3. **Shared-runner variance leaves no margin**: the same suite takes 12:03 on a fast runner and 16:54 on a slow one; the job timeout is already relaxed to 30 minutes. Once a slow runner crosses 20 minutes, PR merge waiting returns to pre-sharding e2e levels, and hitting the job timeout forces a full re-run.
4. **The coverage threshold is welded to one job**: the [ci.yml](https://github.com/Shadow-Azure/harness-evolution/blob/main/.github/workflows/ci.yml#L92-L145) comment states the 90% branch threshold is judged by this job alone with no cross-job coverage aggregation; [run-api.mjs](https://github.com/Shadow-Azure/harness-evolution/blob/main/scripts/run-api.mjs#L43-L53) turns any explicit path selection into a focused run via `selectsTests()` with `--no-cov`. pytest-cov only merges xdist worker data inside one job, so splitting the suite across jobs must first solve cross-job `.coverage` aggregation — the only structural blocker.
5. **The old road of raising budgets**: bugfix-07 recorded the cost of treating the timeout as "normal"; today there is no per-shard visibility beyond the 30-minute timeout, and newly slow files silently push the wall clock up.

### Existing foundation

- Test files share no state: `tests/conftest.py` only injects an offline provider and a signing secret, and files use their own temp data directories and dynamic ports; 238 files are ready-made shard units. The `mysql`-marked cases in `tests/test_database.py` keep their default skip semantics in the unit lane regardless of sharding.
- The aggregation semantics of matrix sharding are already proven by #761 on the e2e lane: `ci-ok.needs` referencing a job name covers all matrix legs, failure/cancelled veto and skipped pass through; this issue does not touch the aggregate gate.
- Coverage merging is a ready-made capability: `coverage combine` + `coverage report --fail-under=90` (`coverage[toml]` is already a dev dependency), and matrix legs share the same runner path layout, so one combined judgement after `combine` is enough.
- The delivery boundary of [bugfix-07 (#445)](https://github.com/Shadow-Azure/harness-evolution/issues/445) listed "suite-level cross-runner sharding, which needs coverage artifact merging" as a fallback requiring separate evaluation; [#754](https://github.com/Shadow-Azure/harness-evolution/issues/754) already corrected the same concern for e2e in the 2026-10-28 Agent Note (e2e has no coverage artifacts). On the unit lane the concern holds, and this issue implements it via artifact merging.

Conclusion: the main cause is 2751 cases sharing a single job's 4 vCPUs, followed by the slow tail and runner variance; raising `-n` or the timeout again cannot help — the suite must spread over matrix shards with coverage judged from a cross-job merge.

## Goals

- On standard 4-vCPU GitHub-hosted runners, bring the `unit-tests-api` lane (all matrix shards plus the aggregation job) from 12–21 minutes down to ≤8 minutes; stable across 3 consecutive PR runs.
- Keep the suite complete: all 2751 cases execute, and the passed/failed/skipped sets match the single-job full run; no deletions, no path filters, no assertion changes.
- Keep the coverage contract: the repo-wide ≥90% branch threshold over `app/` is still judged exactly once, by the aggregation job after `coverage combine`; individual shards do not judge the threshold.
- Any failing shard is re-runnable alone (re-run failed jobs only reruns red shards), and `ci-ok` remains the only required check.
- Each shard's job summary reports file count/case count/wall clock and slowest cases, and the aggregation job prints the full coverage table; timeouts tighten to measured p95 plus margin so suite growth stays visible.

## Design authority

- [AGENTS.md development flow](https://github.com/Shadow-Azure/harness-evolution/blob/main/AGENTS.md): CI must run the tests and coverage may not drop below 80%; gate parameters go through the API runner, and gate script changes must update this file and `scripts/gates.spec.mjs`.
- [03 §10 build, performance and quality gates](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/03-frontend-architecture.md#10-构建性能与质量门禁): test execution is the same configuration in CI and locally; this issue changes only the execution topology, not the test set or assertions.
- [bugfix-07 (#445)](https://github.com/Shadow-Azure/harness-evolution/issues/445): the predecessor that introduced pytest-xdist and pytest-cov, whose delivery boundary listed "cross-runner sharding needs coverage artifact merging, evaluate separately"; this issue is that separate case.
- [Agent Note: CI split into concurrent lanes and the ci-ok aggregate gate](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/process/2026-10-28-ci-lane-split.md): the home of the `ci-ok` aggregation semantics and the "sharding needs artifact merging" concern; #754 corrected it for e2e, and this issue implements the unit-lane side and updates the note.
- [#754 / PR #761](https://github.com/Shadow-Azure/harness-evolution/pull/761): the landed pattern of the e2e browser suite's 4-shard matrix — deterministic sharding, `fail-fast: false`, original lifecycle preserved inside shards, unchanged `ci-ok.needs` list; this issue reuses the same topology.
- [scripts/run-api.mjs](https://github.com/Shadow-Azure/harness-evolution/blob/main/scripts/run-api.mjs#L43-L53): `selectsTests()` treats explicit path selections as focused runs with `--no-cov`, and `--cov-fail-under=90` is injected only on full runs — shard mode must be distinguished from focused selection or shards lose coverage.
- [apps/api/pyproject.toml](https://github.com/Shadow-Azure/harness-evolution/blob/main/apps/api/pyproject.toml#L45-L52): `[tool.coverage.run] branch = true, source = ["app"]` and `[tool.coverage.report] fail_under = 90` are the existing contract the aggregation judges against.

## Implementation

- Registration prerequisite: widen flow issue ids from two digits to two or more (the id regex in `scripts/flow-lib.mjs` and `scripts/flow-new-issue.mjs`); this issue is the first three-digit id, and no other changes unrelated to sharding are carried.
- Add `--shard i/n` (same shape as `run-e2e.mjs`'s `--shard`) and `--list` to `scripts/run-api.mjs`: first collect each test file's declared case count via `pytest --collect-only -q`, then assign greedily weighted by case count (heaviest file first into the currently lightest shard) — the same input always yields the same mapping; `--list` prints the mapping, and CI writes it to `GITHUB_STEP_SUMMARY`.
- Distinguish shard mode from focused selection: `--shard` must not trigger `selectsTests()`'s `--no-cov` shortcut — collection stays `--cov=app --cov-branch` with an explicit `--cov-fail-under=0` overriding pyproject's `fail_under = 90` (the threshold stays with the aggregation job); the full-run semantics without `--shard` (including the 90% threshold) stay unchanged.
- Turn `unit-tests-api` in [ci.yml](https://github.com/Shadow-Azure/harness-evolution/blob/main/.github/workflows/ci.yml#L92-L145) into a matrix (start at 3 shards, `fail-fast: false`), each shard with its own venv + pip running its files under `-n 8 --dist worksteal`, uploading a `.coverage` artifact named by shard index; tighten the job timeout to the measured slowest shard.
- Add an aggregation job `api-coverage`: `needs: [unit-tests-api]` (runs after all matrix legs pass), downloads each shard's artifact, runs `coverage combine` then `coverage report --fail-under=90`, and writes the full coverage table into the job summary; failure vetoes, and the job joins `ci-ok.needs`.
- If `combine` reveals cross-runner path differences, add a `[tool.coverage.paths]` mapping; the 90% contract stays unchanged.
- Add self-tests in `scripts/gates.spec.mjs`: assignment determinism (same input, same mapping), weighted balance (the heaviest shard's declared count stays within the mean plus one heavy file), the three coverage flag combinations (`--shard` / focused selection / full run), errors on invalid shard arguments, and the widened id rule (three digits accepted, single digit rejected).
- Update the command notes in `AGENTS.md` and the `docs/development.md` / `.en.md` bilingual pair; the implementation PR updates the 2026-10-28 ci-lane-split Agent Note to record the shard parameters and the aggregation judgement location.

## Implementation steps

1. Fix the baseline into the PR description: lane wall clock, setup/pytest split, case counts and top durations from 3 PR runs (the two tables in Background are the starting point).
2. Implement `run-api.mjs --shard` and the assignment algorithm with gates self-tests; verify locally that the union of shards equals the full collection (no missing or duplicated files, identical case totals, deterministic mapping).
3. Run the three shards in parallel locally and confirm the passed/failed/skipped sets match the full run; the three `.coverage` files pass `--fail-under=90` after `combine`.
4. Change `ci.yml`: matrix shards + artifact upload + the `api-coverage` aggregation job, and update `ci-ok.needs`; confirm skipped does not turn red and failure/cancelled vetoes.
5. Observe 3 consecutive runs of the first implementation PR: record the slowest shard's wall clock, adjust the shard count between 2–4 per measurements and re-check `-n` if needed; if the target is missed, keep tuning the topology instead of raising the acceptance line.
6. Tighten job timeouts to measured p95 plus margin; update AGENTS/docs/Agent Note; backfill the before/after table, run ids and remaining bottlenecks.

## Dependencies and boundary

- Dependencies: the xdist + pytest-cov foundation of bugfix-07 (done); standard 4-vCPU GitHub-hosted runners; the matrix multiplies this lane's runner minutes by 2–4, and the accepted tradeoff is that PR wall clock outranks total minute cost.
- Coordination: after #761 (e2e sharding) lands, this lane is the only one over 10 minutes; the two do not depend on each other and their merge order is free, but more concurrent jobs per PR intensify shared-runner queueing, so wall-clock comparisons should avoid peak windows.
- Delivery boundary: only CI topology and the API test runner change (`ci.yml`, `run-api.mjs`, coverage aggregation, gates self-tests, docs); no application behavior, test assertions, fixtures, or database schema changes; no case deletions or skips, no path filters, no new test frameworks.
- If 3 consecutive runs miss the target, keep the shard topology and finished self-tests and record the blocking reason; do not close on first-run data alone.

## Verification

```sh
apps/api/.venv/bin/python -m pytest --collect-only -q | tail -1
pnpm test:api -- --shard 1/3
pnpm test:api -- --shard 2/3
pnpm test:api -- --shard 3/3
pnpm test:api
pnpm test:gates
pnpm verify:flow
pnpm verify:docs
```

- `--collect-only -q` reports 2751 collected; the union of the three shards matches it in file and case counts, and repeating `--shard 1/3` prints the same file list.
- The three shards run green in parallel, and the passed/failed/skipped sets match the `pnpm test:api` full run; the three `.coverage` files pass `coverage report --fail-under=90` after combine.
- `pnpm test:api` without `--shard` remains the full run with the 90% threshold, unchanged from before; focused selection still takes the `--no-cov` path.
- On CI, 3 consecutive PR runs: slowest shard ≤8 minutes and `api-coverage` reports ≥90% repo-wide; `re-run failed jobs` reruns only red shards; any failed shard turns `ci-ok` red.

## Acceptance

- Across 3 consecutive PR runs, all `unit-tests-api` matrix shards plus the aggregation job finish within 8 minutes.
- All 2751 cases execute; the passed/failed/skipped sets match the single-job full run, with no skips, path filters, or weakened assertions.
- The 90% branch threshold is judged exactly once by `api-coverage`, never by individual shards; the contract matches the current `apps/api/pyproject.toml`.
- Shard assignment is deterministically reproducible; `--shard`, focused selection, and full run do not interfere with each other (covered by gates self-tests).
- `ci-ok` remains the only required check; all matrix shards and `api-coverage` enter `needs`, with failure/cancelled vetoing and skipped passing through.
- Job summaries include per-shard file/case counts, wall clock and slowest cases, and `api-coverage` prints the full coverage table; timeouts match the measured p95 and real hangs are still caught by the hard gate.
- The PR description carries a before/after table, run ids, measured commands and remaining bottlenecks.

## Gates and CI

- `pnpm test:gates`: self-tests for shard assignment, coverage flag combinations, and argument parsing.
- `pnpm verify:flow` / `verify-flow --diff`: this issue's scope covers every changed file; commit and PR titles carry `(#N)`.
- `pnpm verify:docs`: the `AGENTS.md` and `docs/development*` bilingual pairs and pairing records stay updated.
- GitHub Actions: matrix shards, the `api-coverage` aggregation, and `ci-ok` semantics are judged by real PR runs; the 3-run stability window is backfilled into the PR.

## Non-goals

- Do not optimize `api-static`: measured at 35–110 seconds (venv+pip ~14s, mypy ~16s, contract ~6s, ruff ~1s) and fully parallel with other lanes, it is not on the merge-gate critical path.
- Do not change the topology of `unit-tests-web`, `db-sqlite`, `mysql`, `build-lane`, or other lanes; the e2e browser suite's sharding belongs to #754/#761.
- Do not delete, skip, or weaken any case, do not lower coverage thresholds, and do not introduce new test frameworks.
- Do not optimize per-case fixed costs (`create_app` rebuilds, Alembic migrations, argon2 dummy hashes are bugfix-07's recorded Phase 2 leftovers, to be registered separately).
- Do not mask slowness by raising timeouts or adding automatic retries.
