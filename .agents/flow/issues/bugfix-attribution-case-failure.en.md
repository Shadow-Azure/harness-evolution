# Mark failed bad cases with a reason without blocking self-evolution runs

English | [中文](bugfix-attribution-case-failure.md)

```yaml flow
kind: issue
id: bugfix-117
milestone: bugfix
depends:
  - bugfix-111
  - bugfix-115
priority: P2
status: in-progress
scope:
  - apps/api/**
  - apps/web/**
  - packages/contracts/**
  - tests/**
  - plans/**
  - .agents/**
  - docs/**
adr: []
github:
  number: 828
  url: https://github.com/Shadow-Azure/harness-evolution/issues/828
```

## Background

Production run `01M9297ZSHMEHCKZR4WB0AEXG7` (evolution object with `code-generator` and `codespec-subagent-driven-development` members) blocked at step 4 attribution. Six of the seven member-level attribution tasks wrote reports; the one for `codespec-subagent-driven-development` (`swe-ba7af8b8c52626e231f9`) timed out at the 1200-second limit. `AttributionRunner.run` re-raised the first non-configuration exception and `prepare` wrapped it as `RunBlocked("attribution failed", stage="attribution", error_stage="prepare", retryable=True)`, so the whole run stayed `blocked`. The six persisted reports could not progress to clustering, the page only showed the generic `attribution failed`, and the failed bad case had no failure reason of its own.

The requester asked for failed bad cases to carry a failure reason without blocking the whole self-evolution flow.

### Production evidence

- `attribution_batch` job `01M9298056Q3HMDW37Z6HCCPKD` started at 13:01:20, failed at 13:21:42 after 1222 seconds; observation `total=7`, `created=6`, `failed=1`, `p95LatencyMs=441591.6`. The slowest successful report took only 441.6 seconds, so the 1222 seconds can only come from the failed task's 1200-second CLI timeout.
- The six successful reports were written to `probe_reports` between 13:05:07 and 13:14:01; the run's `stats.attributed` was still 0, step 4 had only six rows, and the failed case had no row and no reason.
- Five of six events were `run_blocked`; `error.detail` only said `attribution failed`, with `run.error.stage=prepare`, `blocked_stage=attribution`, `retryAttempts=0`, `nextRetryAt=null`. `blocked_sweeper` only retries `blocked_stage="push"` automatically, so attribution blockage required a manual retry.
- The page could not tell which case, which member, or which cause (timeout, Provider, or report validation) failed; users could only infer it from "potential member hits − attribution rows".

## Analysis and location

- `AttributionRunner.run`'s `attribute_one` catches exceptions only for `object_level` and converts them to an `OBJECT_LEVEL_ATTRIBUTION_FAILED` skip; member-level exceptions are re-raised and enter `errors` (`apps/api/app/service/evolution/attribution.py`).
- After a batch, if `errors` is non-empty and the first error is not a `ConfigError`/`ValueError`/`RunBlocked`, `run` raises `RunBlocked("attribution failed")`; the whole batch is failed even when the other six member-level tasks succeeded.
- `prepare` catches `RunBlocked` in the `attribution` branch and re-raises it; the outer layer wraps it again. `JobRunner` marks the job `failed`, writes a `run_blocked` event, and leaves the run `blocked` without `write_stats`/`advance_unit`. The six reports are durable, but run statistics and step progression do not happen.
- `probe_reports` has no "failed report" row; `StepAttributionRow` is derived only from reports/candidate pointers, so failed cases have no displayable failure field. The job observation has only a `failed` count, no failed-case details.
- Attribution has no automatic retry: `EvolutionBlockedSweeper.list_blocked_due` only selects `blocked_stage="push"`, so attribution failures need manual recovery. #802/#804 established the "skip on failure, do not block" precedent for object-level reports, but member-level failures do not share that semantics.

## Root cause

Attribution failure is handled per batch job, not per case: a member-level failure becomes a run-level error, and there is no durable per-case failure entity or a "partial success continues" state machine. The only non-blocking failure path is `OBJECT_LEVEL_ATTRIBUTION_FAILED`, which covers only object-level reports; failure reasons exist only in job observation counts and sanitized exceptions and cannot be displayed reliably on the run/step/bad case.

## Goals

- Every attribution failure of an included bad case has a durable failure annotation: `bad_case_id`, member (or the joint-attribution member set), `reason` (timeout/provider/report_invalid/evidence_unavailable/unknown), `errorType`, sanitized `detail`, attempt count, job id, start/end time.
- A single case failure no longer blocks the batch or the run: successful reports are kept, stats are written, and clustering proceeds; failed cases do not write fake reports and do not enter clustering, but step 4, bad case detail, and the run log show the failure reason explicitly.
- With partial failures the `attribution_batch` job is `completed` (observation `failed>0` with failure details), `error=null`, and no `run_blocked` is written; the run stays `running` and keeps progressing instead of becoming `blocked`.
- Distinguish run-level fatal errors from case-level failures: engine/Skill snapshot/model identity/DB write/pause-cancel errors still fail or block; a single case's timeout, Provider runtime error, report validation error, or evidence read error is a case failure.
- A failed case can be retried while step 4 is still in attribution via the existing job retry; retry only fills failed cases and does not rerun successful reports. Historical runs that already finished clustering are not backfilled automatically.
- Historical blocked runs are not unlocked automatically; this issue only changes the failure semantics of new runs and provides an explicit compatible read path.

## Design authority

- [`plans/fullstack-design/18-multi-member-evolution-target.md` §5.2 Bound attribution](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因): object-level report failures only write an explicit skip and do not block member-level reports; this issue extends the same "annotatable failure, non-blocking" semantics to member-level cases.
- [§6.4 Run detail](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/18-multi-member-evolution-target.md#64-run-详情): step 4 is grouped by "evolution object · attribution member"; failed cases need an independent row and failure reason.
- [`plans/fullstack-design/07-backend-implementation.md`](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/07-backend-implementation.md): layering of the attribution runner, prepare, jobs, and events.
- [`plans/fullstack-design/06-database-design.md`](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/06-database-design.md): `evolution_run_candidates`, `probe_reports`, and migration conventions.
- [`plans/fullstack-design/08-frontend-implementation.md`](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/08-frontend-implementation.md): data flow for step 4 and the run log.
- [Agent Note: attribution Skill timeout raised to 1200 seconds with distinct object-level skip reasons](../../notes/implemented/bug-fix/2026-12-04-attribution-timeout-1200.en.md): existing boundaries of timeout, skip semantics, and frontend copy.
- [Agent Note: multi-member object-level attribution reports and existing-data repair](../../notes/implemented/feature/2026-12-04-object-level-attribution-reports.en.md): the non-blocking precedent of `OBJECT_LEVEL_ATTRIBUTION_FAILED`.
- Production analysis [#802](https://github.com/Shadow-Azure/harness-evolution/issues/802) and this run's blockage analysis.

## Implementation

### 1. Failure model and persistence

- Add `AttributionCaseFailure` (dataclass): `bad_case_id`, `member_id`/`member_ids`, `object_name`, `reason`, `error_type`, `detail` (sanitized, ≤200 chars), `attempt`, `duration_ms`, `started_at`, `finished_at`, `job_id`.
- Add a nullable JSON column `attribution_failure` to `evolution_run_candidates` (migration for both dialects): a single-member failure stores one `{memberId, objectName, reason, errorType, detail, ...}`; a joint-attribution failure stores `{members: [...], reason, ...}`. Do not add report rows and do not fake `probe_reports`.
- Extend `AttributionRunSummary` with `failures: tuple[AttributionCaseFailure, ...]` and a `failed` count; add a bounded `failed_cases[]` (≤20) and `failure_reasons` counts to `AttributionJobObservation`; add `failure` to `StepAttributionRow` and `failed`/`failedCases` to `StepAttributionSummary`.
- Read path: `stages.py` builds failure rows from the candidate JSON (`attributionId=null`, `conclusion="failed"`, `source="failed"`) while successful rows stay unchanged; bad case detail reads the latest run's failure annotation; old runs without the JSON fall back to 0 and keep historical rows unchanged.

### 2. Runner and prepare

- `attribute_one` no longer raises member-level exceptions directly: catch `TimeoutError`, Provider runtime errors, report validation `ValueError`, and evidence read errors for that case, turn them into an `AttributionCaseFailure` and return a failed outcome; `object_level` keeps the existing `OBJECT_LEVEL_ATTRIBUTION_FAILED` skip.
- `ConfigError` (engine/Skill snapshot/model identity mismatch), run-level `ValueError` (frozen Skill file validation/input construction), DB write failures, and `PauseAtCheckpoint`/cancellation remain fatal: do not write failure JSON and continue through the blocked/pause path.
- After a batch `run` no longer raises `RunBlocked` for case failures; it returns failures in the summary. `prepare` writes stats (`attributed`, `failed`, `byCategory`), writes failures into candidates, records a `warn` event (e.g. `attribution_partial`: "N attribution failures, keeping other reports and continuing"), and calls `advance_unit` to 4; it does not write `run_blocked` or set `blocked`.
- `attribution_jobs` marks the job `completed` with `error=null` and failures in the observation on partial failure; `run_for_prepare` no longer converts this case to `RunBlocked`.
- When every included case fails, do not set `blocked`: keep writing failure annotations and stats; if there is no clusterable source, use an explicit empty-source state/event and let the existing cluster/iteration empty state handle it. Do not silently drop failures or pretend success.

### 3. Frontend and API

- Step 4 shows an independent row/badge for failed cases: `归因失败 · <reason>`, expanding to member, error type, sanitized detail, attempts, and time; the stats card adds `归因失败 N 个`; the banner no longer shows the `attribution failed` blocked message.
- Fixed reason copy: `timeout` → 归因执行超时（上限 1200 秒）; `provider_error` → Provider 调用失败; `report_invalid` → 归因报告校验失败; `evidence_unavailable` → 案例证据不可用; `unknown` → 归因执行失败. `detail` shows only a sanitized summary, never raw exception stacks, Prompts, or Session bodies.
- The bad case detail page shows the latest failure reason in the attribution area; the run log adds an `attribution_partial` warn event; run list cards no longer become blocked for a single-case failure.
- Failed cases do not enter step 5 clustering sources; the step 4 failure row can open the case but does not fake empty clustering/iteration data.

### 4. Retry and compatibility

- While step 4 is still in attribution, the existing `attribution-jobs/{job}/retry` can retry failed cases; successful reports are skipped via `linked_probe_reports` and only failed cases are retried; on success, clear the candidate's `attribution_failure` and refresh stats/step.
- Once the run has left step 4, do not automatically put failed cases back into clustering; repair/backfill of historical blocked runs is a separate issue.
- Historical `run_blocked` events and `attribution failed` stay readable; new runs no longer produce that blocking semantics.

## Implementation steps

1. Write failure-path tests first: a fake provider raises `TimeoutError` for one member-level case; assert the batch continues, successful reports are kept, failure JSON/step row/job observation exist, and the run is not blocked.
2. Add `AttributionCaseFailure`, the summary/job/step contracts and the `evolution_run_candidates.attribution_failure` migration; update repositories and the `stages.py` projection.
3. Change exception classification and failure aggregation in `AttributionRunner.run`/`attribute_one`; change `prepare`/`attribution_jobs` completed semantics, stats/events/advance.
4. Update step 4, bad case detail, and the run log frontend; add component tests and failure reason copy.
5. Add retry tests: only failed cases are retried and the failure annotation is cleared on success; add fatal tests (ConfigError/DB failure still blocks).
6. Update 18 §5.2/§6.4, the Agent Note and i18n; run gates and submit the PR.

## Dependencies and boundary

- Depends on: bugfix-111 (1200-second timeout and object-level failure display) and bugfix-115 (member-level reports and run-report links).
- Boundary with bugfix-116: this issue owns failure annotation and non-blocking behavior; joint-attribution findings are defined by #116. Whether or not #116 lands first, failures are recorded per case; a joint failure lists all members in `members[]` and does not fake findings.
- No new automatic retry; no automatic backfill of historical blocked runs; do not change the 1200-second default or Provider selection.
- Requires a DB migration; do not modify production data, rerun the production run, or write production Sessions or screenshots into the repository.

## Independent verification

```sh
pnpm test:api -- tests/attribution tests/attribution_jobs tests/m5-11-evolution-recovery
pnpm test:web -- src/pages/evolution/components/StepAttributionJobs.test.ts src/pages/evolution/components/StepContent.test.ts
pnpm typecheck:api
pnpm typecheck:web
pnpm lint:api
pnpm lint:web
pnpm test:gates
pnpm verify:flow
pnpm contract:check
```

- Fake provider raises `TimeoutError` for one member-level case: job `completed`, observation `failed=1`, run continues to clustering, candidate JSON and step 4 row contain `timeout`/detail, the six successful reports stay readable, the event is warn, and there is no `run_blocked`.
- `ConfigError`/DB write failures still take the blocked/pause path and produce no failure JSON.
- Multiple failed cases are all recorded; when all fail the run is still not blocked and the page shows every failure reason.
- Step 4 retry only fills failed cases; on success the failure annotation is cleared and successful reports are not rerun.
- Historical blocked runs keep their old display; old and new read paths are compatible.
- Browser screenshots cover the expanded failure row and the run continuing (screenshots are not committed).

## Acceptance

- A single member-level attribution failure no longer blocks the batch/run; the failed bad case has a durable reason and successful reports keep progressing.
- Step 4, bad case detail, the run log, and job observation all show the failed case, member, and reason; the page no longer only says `attribution failed`.
- Run-level config/infrastructure failures still block clearly; failures are not silently swallowed.
- Retry only fills failed cases; historical runs are compatible; the DB migration passes for both dialects.
- API/Web/contract tests and gates pass; real browser evidence covers the failure row.

## Gates and CI

- `pnpm test:api`, `pnpm test:web`, `pnpm typecheck:api`, `pnpm typecheck:web`, `pnpm lint:api`, `pnpm lint:web`, `pnpm test:gates`, `pnpm verify:flow`, `pnpm contract:check`.
- Coverage stays at or above 80%; add an Agent Note and keep it bilingual; run `pnpm record:i18n` for this issue and its pairs.

## Non-goals

- Do not change the 1200-second default, add automatic retries, or retry forever.
- Do not unlock/backfill historical blocked runs automatically, and do not reinsert failed cases into runs that already finished clustering.
- Do not implement the joint-attribution findings contract (owned by #116), change clustering algorithms, evaluation asset contracts, or patch scope unions.
- Do not write raw exception stacks, Prompts, Session bodies, or production credentials into runs/steps/pages.
- Do not write production Sessions, screenshots, or credentials into the repository; do not rerun this production run.

## Prototype comparison (2026-12-05)

The step 4 "object attribution" prototype was updated: a member-level attribution failure keeps an independent failed row with a fixed reason, while the other reports are kept and clustering continues; the run is no longer blocked because of it.

- Baseline: the original prototype on `main` @ a4d77fb0, where the failed case only appeared as skipped / no report with no failure reason.
- Changed revision: this issue's prototype branch `agent/prototype-828-failure-mark-ad2f1473a96c` (commit c3167dfa), same demo run `EV-20261109-01`, 1440×900.

| Before · failed case only shown as skipped / no report | After · failed row + reason + partial-failure banner |
| --- | --- |
| ![before step 4](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/c3167dfae28c2876416ed0c5dab28fe144f4d02c/plans/ui-prototype-v2/evidence/issue-828-failure-mark/before-step4-attribution.png) | ![after step 4](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/c3167dfae28c2876416ed0c5dab28fe144f4d02c/plans/ui-prototype-v2/evidence/issue-828-failure-mark/after-step4-attribution.png) |

The run log adds an `attribution_partial` warn event:

| Before | After |
| --- | --- |
| ![before log](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/c3167dfae28c2876416ed0c5dab28fe144f4d02c/plans/ui-prototype-v2/evidence/issue-828-failure-mark/before-run-log.png) | ![after log](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/c3167dfae28c2876416ed0c5dab28fe144f4d02c/plans/ui-prototype-v2/evidence/issue-828-failure-mark/after-run-log.png) |

Bad case detail shows the latest failure reason in the attribution area:

| Before | After |
| --- | --- |
| ![before case detail](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/c3167dfae28c2876416ed0c5dab28fe144f4d02c/plans/ui-prototype-v2/evidence/issue-828-failure-mark/before-case-detail.png) | ![after case detail](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/c3167dfae28c2876416ed0c5dab28fe144f4d02c/plans/ui-prototype-v2/evidence/issue-828-failure-mark/after-case-detail.png) |
