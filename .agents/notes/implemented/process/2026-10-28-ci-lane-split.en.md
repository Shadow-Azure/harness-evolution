# Agent Note: CI split into concurrent lanes with a ci-ok aggregate gate

Status: implemented

English | [中文](2026-10-28-ci-lane-split.md)

## Problem

`ci.yml` serialized static checks, unit tests, database tests, integration, E2E, build, bundle, and docs gates inside one job `build-and-docs`, so CI wall time was the sum of all steps (timeout 20 minutes). Step-by-step script inspection confirmed that, except `verify:bundle` hard-depending on `pnpm build` artifacts, the steps are mutually independent — E2E spawns its own `run-api.mjs` + `vite` children and needs no build output, API steps only need the Python venv, and everything else only needs `pnpm install`. The serialization came from docs gates being embedded later, not from dependency constraints.

## Decision

- Split `build-and-docs` into concurrent lanes by environment: `web-static`, `api-static`, `unit-tests-web`, `unit-tests-api`, `db-sqlite`, `e2e`, `build-lane`, `docs-flow`; `mysql` and `flow-online` stay as they were. Each lane carries its own checkout and pnpm/pip setup with shared caches.
- The only real artifact dependency (build → verify:bundle) serializes inside `build-lane`; the coverage verdict is not aggregated across jobs — Web's vitest 80% and API's pytest 90% are each judged inside their suite, so `unit-tests` can split into parallel web/api jobs (see [2026-11-20 CI unit-test parallelization](2026-11-20-ci-unit-tests-parallelization.en.md)).
- Add a `ci-ok` aggregate job: `needs` every lane with `if: always()`, vetoing only `failure`/`cancelled` via the `needs.*.result` expression and letting `skipped` pass — covering `flow-online`'s PR-only condition being skipped on push events. Branch protection's required check moves to the single `ci-ok` point; adding or removing lanes later only touches the `needs` list.
- Every run still executes every gate with no path filtering; the "no bypass for code or docs" principle is unchanged.
- With the `unit-tests-api` suite grown to 2751 cases, one job measures 12–21 minutes; it now shards into a 3-leg matrix weighted by per-file declared case counts (`run-api.mjs --shard i/n`, still `-n 8 --dist worksteal` inside each shard). Shards only collect coverage; each uploads a `.coverage` data artifact, and the `api-coverage` job judges the 90% branch threshold once after `coverage combine`, joining `ci-ok.needs` ([bugfix-100 / #763](https://github.com/Shadow-Azure/harness-evolution/issues/763)).

## Alternatives considered

- Path filters (skip e2e/build lanes for docs-only PRs): bigger payoff, but violates the repo's explicit no-bypass principle by letting docs PRs dodge gates; rejected.
- Splitting `unit-tests` into web/api jobs: the first version rejected it because the 80% threshold seemed to need cross-job aggregation and a coverage-artifact merge facility; measurements showed both thresholds are judged per suite, so no aggregation is needed and [2026-11-20 CI unit-test parallelization](2026-11-20-ci-unit-tests-parallelization.en.md) adopts the split.
- Keeping one job and only raising the timeout: does not address wall time; rejected.
- Sharding E2E per file across jobs: at the time it was deferred over "changing `--test-concurrency=1` semantics and needing artifact merging"; e2e has no coverage artifacts and landed via #754/#761 as a 4-shard matrix. The unit lane's sharding and coverage-artifact merge are solved by bugfix-100/#763's `api-coverage` job; see Decision.

## Consequences

- The CI key path drops from "sum of all steps" to "longest lane plus one aggregate"; each lane pays an extra ~1–2 minutes of setup, with a net gain expected above half.
- Branch protection needs a one-time switch of the required check from `build-and-docs` to `ci-ok` (a repo-settings operation done around PR merge); a missed switch leaves the old check name pending forever.
- `ci-ok` correctness relies on GitHub Actions' `needs.*.result` semantics; locally only YAML parsing and expression review are possible, and the first real run is the final validation.
- Lane failure triage moves from one log to per-job logs; the `case` output line `lane results:` prints each lane's result for locating failures.
