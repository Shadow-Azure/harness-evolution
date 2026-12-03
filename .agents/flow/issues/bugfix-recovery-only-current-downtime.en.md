# Startup recovery adopts only interrupted jobs written by the current shutdown

English | [中文](bugfix-recovery-only-current-downtime.md)

```yaml flow
kind: issue
id: bugfix-102
milestone: bugfix
depends:
  - bugfix-49
  - bugfix-11
priority: P2
status: ready
scope:
  - apps/api/**
  - apps/web/**
  - packages/contracts/**
  - tests/**
  - docs/**
  - plans/**
  - .agents/**
  - deploy/**
adr: []
github:
  number: 770
  url: https://github.com/Shadow-Azure/harness-evolution/issues/770
```

## Background

### Symptom

On 2026-12-03 (+08), a PR that only changed CI merged to main, Deploy restarted the service through the existing pipeline, and the evaluation platform then received new calls. The PR merge gate and Deploy do not submit evaluations: `ci-ok` in `ci.yml` only aggregates test, build, docs, and flow gates, and Deploy only publishes and restarts the service without launching an eval. The path that can reach the evaluation platform is the evolution run lifecycle: on startup, `JobRunner.recover()` re-enqueues interrupted work, `start_queued()` dispatches it immediately, and `EvolutionEvalPoller.start()` runs one immediate poll pass (`apps/api/app/main.py:686`, `:696`, `:698`). If recovery selects an old interrupted job, prepare, advance, or finalize submits a baseline or candidate or polls an in-flight evaluation, so the platform sees calls after an unrelated deployment restart.

Startup recovery has no persistent boundary for "the current shutdown", which is the direct source of the problem: any `interrupted` row that is still the newest row for its `(kind, ref_id)` pair can be adopted by any later startup. The observed correlation "merge a PR, restart, the evaluation platform starts" is real, but the root cause is the overly broad recovery selection, not the PR merge gate.

### User request

- Automatic recovery adopts only `interrupted` jobs written by the immediately preceding process during the current shutdown; older interrupted rows must not be automatically re-enqueued or re-run, and must not call the evaluation platform again.
- Old interruptions must not silently strand a run: the page must stop promising "the system will recover automatically" unconditionally and must expose a clear manual recovery entry.
- Crash leftovers that are still `running` must still be marked `interrupted` and adopted by the current startup under the existing semantics; narrowing the boundary must not drop them.
- The fix must be idempotent: no duplicate replacement jobs and no repeated attribution, evaluation, or push work.

### Analysis and localization

1. Exclude the PR gate and the deployment chain first: `ci.yml` and the Deploy workflow only test, build, publish, and restart, and do not submit evaluations; evaluation calls can only come from evolution stages inside the service.
2. Read the startup order: `JobRunner.recover()` (`apps/api/app/service/jobs.py:157`) first handles crash leftovers with `mark_running_interrupted()`, then performs a second adoption pass over `latest_interrupted(...)`; `start_queued()` dispatches immediately afterwards, and the eval poller begins polling immediately.
3. Read `JobRepository.latest_interrupted` (`apps/api/app/db/crud/jobs.py:438`): it takes the newest row per `(kind, ref_id)` and filters only `status=interrupted`, `cancel_requested=false`, and `attempt < max_attempts`. It has no `finished_at` boundary against the previous or current startup and no shutdown-generation field. An older interrupted row therefore remains eligible on every startup as long as it is still the newest row for that `(kind, ref_id)`.
4. Read the remaining control fence, `EvolutionControlRepository.requeue_interrupted` (`apps/api/app/db/crud/evolution_control.py:409`): it skips paused, completed, failed, blocked, and already-active jobs, and uses `run.resumed_at >= job.finished_at` to hold back an old row after pause and resume. That comparison cannot express "the current shutdown". Separately, `EvolutionRepository.mark_resumed` (`apps/api/app/db/crud/evolution.py:330`) does not write `resumed_at` on blocked → retry resume, so the fence does not work on the retry path.
5. Read the existing tests: `apps/api/tests/bugfix-49-shutdown-recovery/` covers adoption after a graceful-shutdown write, but not the case where an older interrupted row remains the newest row during an unrelated startup, so no regression test locks this gap.
6. Conclusion: the recovery predicate is too broad; the evaluation platform is not falsely triggered and the PR gate is not overstepping. Merging the PR only restarted the service through Deploy, which exposed old interrupted rows to startup recovery.

Limitation: no production journal, run id, or evaluation-platform request log was available, so the exact job adopted in this incident cannot be named; the causal chain above comes from the code path and the timeline. The missing "current shutdown" boundary in `latest_interrupted` is reproducible with a test, so the root-cause conclusion does not depend on identifying a single incident job.

### Root cause

- Primary: startup recovery has no persistent boundary for "the current shutdown". `latest_interrupted` only selects the newest interrupted row per `(kind, ref_id)` and never compares against the previous process start or a shutdown generation; `recover()` always runs the second adoption pass on every startup.
- Secondary: `mark_resumed` does not write `resumed_at`, so an old interrupted row after blocked → retry cannot be reliably held back by the `resumed_at >= finished_at` fence.
- Impact: an unrelated deployment restart can re-enqueue an old prepare, advance, or finalize, resubmit or poll evaluations, and cause platform calls, duplicate cost, and stage confusion. The page still says "the system will recover automatically", while the row may be skipped or the wrong stage may be recovered.

## Goals

- Give every process lifecycle a durable, auditable shutdown generation; automatic recovery selects only interrupted jobs written by the immediately preceding shutdown.
- Keep crash-leftover recovery: residual `running` rows are marked interrupted by the current startup and adopted under the existing semantics.
- Stop adopting old interrupted rows automatically, provide a clear and visible manual recovery path, and make the page copy match actual behavior.
- Write the common fence on blocked → retry, continue, and every other resume path so old rows cannot slip through.
- Keep the whole path idempotent, make SQLite and MySQL behave the same, and cover it with assertable tests and logs.

## Design authority

- [06 §3.9 job_runs](../../../plans/fullstack-design/06-database-design.md#39-job_runs--统一任务表): the existing job status, lease, and recovery fields; this issue adds the shutdown-generation field and selection condition.
- [06 §5.2 evolution_runs](../../../plans/fullstack-design/06-database-design.md#52-evolution_runs): the existing `control_state` and `resumed_at` control semantics; this issue requires retry to write `resumed_at`.
- [07 §5.8.1 Blocked retry policy](../../../plans/fullstack-design/07-backend-implementation.md#581-阻塞重试策略): the existing blocked → retry path; this issue keeps failure-retry semantics and only completes the recovery fence and the manual entry for interrupted runs.
- [07 §5.6 Single-turn execution](../../../plans/fullstack-design/07-backend-implementation.md#56-单轮执行candidate--push--提交评测fullevolutionengineadvance_one_round): stage gates and resume boundaries; recovery must derive the next step from durable facts, not blindly rerun an old job.
- [04 §3 Layering and directories](../../../plans/fullstack-design/04-backend-architecture.md#3-分层与目录): lifecycle and recovery orchestration stay in service, and state queries stay in db.
- [Agent Note: process recovery](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/architecture/2026-10-28-evolution-recovery.md): the current contract says rows written as interrupted by a graceful shutdown take the same recovery path, taking the newest row per `(kind, ref_id)`; this issue narrows "the same path" to "written by the immediately preceding shutdown".
- #474 (bugfix-11) and #578 (bugfix-49): the existing lease/drain, startup recovery, and `job_recovered` implementation; this issue fixes their uncovered case where an old interrupted row can still be selected.
- [docs/deployment.md](https://github.com/Shadow-Azure/harness-evolution/blob/main/docs/deployment.md): the current drain and "re-enqueued on next startup" description, which must change with the behavior.

## Implementation

### 1. Persistent lifecycle and shutdown generation

- Add a `service_lifecycles` table with one row per process lifecycle: `id`, `started_at`, `stopped_at`, and `recovery_completed_at`. The migration supports both SQLite and MySQL.
- On startup, first read the newest lifecycle whose `recovery_completed_at` is not null as the previous lifecycle, then insert the current row. The second recovery pass accepts only rows whose `interrupted_by` equals `previous.id`. Mark the current lifecycle's `recovery_completed_at` after recovery finishes.
- If startup crashes in the middle of recovery, the current lifecycle keeps a null `recovery_completed_at`; the next startup retries with the same previous boundary, while the control fence and replacement deduplication keep it idempotent.
- On graceful shutdown, record the current lifecycle's `stopped_at` before writing `interrupted`, and pass the current lifecycle id as `interrupted_by` to `JobRepository.interrupt`. Only the shutdown path writes this field; runtime interruptions such as lease expiry leave it null, so the next startup cannot adopt them by mistake.
- Add a nullable `job_runs.interrupted_by` field and a `(status, interrupted_by)` index. Existing rows stay NULL and count as "not proven to come from the current shutdown", so they are not recovered automatically.
- Extend `JobRepository.latest_interrupted` with the `interrupted_by` condition; after the first pass handles crash leftovers, `JobRunner.recover()` queries with the previous lifecycle id and adopts the result. The `restarted` rows written by the current startup's first pass still follow the existing direct adoption path and do not depend on the new field.
- With no previous lifecycle (first install, or first start after the upgrade), no existing interrupted rows are recovered automatically; those runs stay interrupted and use the manual recovery entry. Log the skipped count and reason, and do not fabricate `job_recovered`.

### 2. Complete the control fence

- Make `EvolutionRepository.mark_resumed` write `resumed_at = now` on blocked → retry resume (keeping the existing blocked/error cleanup), so the `resumed_at >= job.finished_at` fence in `EvolutionControlRepository.requeue_interrupted` actually works on the retry path.
- Audit `continue`, manual retry, and every recovery path to use the same fence; any state advance that moves past an old stage must leave `resumed_at` or an equivalent generation proof.

### 3. Manual recovery of old interruptions

- Add an explicit manual recovery entry (preferably `POST /api/evolution/runs/{run_id}/recover`, or extend `/retry` to interrupted): accept only an `interrupted` run with no active job and no pause/completion; derive the next stage from durable state instead of blindly rerunning "the newest interrupted job".
- Reuse the same pause/blocked/active fence in `EvolutionControlRepository.requeue_interrupted`, write `resumed_at` and the recovery event, and make repeated calls return the existing job or 409 without enqueueing duplicates.
- In `RunDetail.vue`, stop showing "the system will recover automatically" unconditionally for interrupted runs. Use "the task was interrupted; if it did not recover automatically after startup, recover it manually" and provide a recovery button; the server returns 409 for an ineligible state. Change the existing test that expects no retry for interrupted runs to cover both the "waiting for automatic recovery" and "manual recovery available" states.
- If the manual entry needs a contract change, define it in `packages/contracts` and regenerate the types; if it reuses the existing retry response, state that it reuses `202 {jobId, reused}`.

### 4. Observability and documentation

- Add `skippedStaleCount`, `previousLifecycleId`, and `interruptedBy` to startup recovery logs; never log Session content, prompts, or credentials.
- Emit `job_recovered` only for rows actually enqueued; rows skipped by the boundary keep their original `run_interrupted` and do not receive a fake recovery event.
- Update `docs/deployment.md` / `docs/deployment.en.md`: automatic recovery covers only interrupted rows written by the previous shutdown, and old interruptions need manual recovery.
- Update Agent Note `2026-10-28-evolution-recovery` and its English side with the current "current shutdown boundary" semantics and the handling of old interruptions.

## Implementation steps

1. Write failing tests first: an old interrupted row (an older `interrupted_by` generation) is not adopted; a row written by the immediately preceding shutdown is adopted exactly once; a crash-leftover `running` row is adopted; no previous lifecycle means no adoption; two consecutive startups do not enqueue duplicates.
2. Add the lifecycle table, `job_runs.interrupted_by`, and repository methods, with SQLite/MySQL migrations and existing-row semantics.
3. Wire the lifecycle into startup and shutdown: record `stopped_at` and `interrupted_by`, make `recover()` select by the previous id, and log skipped rows.
4. Add `resumed_at` to `mark_resumed` and add a retry-path fence test.
5. Implement the manual recovery entry and the web entry/copy, covering both recoverable and non-recoverable API results.
6. Update the docs and Agent Note, then run the independent verification and gates.

## Dependencies and boundary

- Dependencies: bugfix-11 (#474) for the lease/drain and startup-recovery base; bugfix-49 (#578) for the graceful-shutdown interrupted adoption and `job_recovered` event; m5-11 (#60) through the process-recovery semantics that bugfix-49 builds on.
- Boundary: only narrow the shutdown boundary of automatic recovery and complete the old-interruption manual entry and retry fence. Do not change blocked business-failure semantics, the evaluation protocol, the evaluation platform, or the Deploy trigger, and do not change the seven-step algorithm or the attribution executor.
- Existing data: the first startup after the upgrade has no previous lifecycle, so no existing interrupted rows are adopted automatically; those runs need manual recovery. The release notes must say so and provide an actionable recovery entry.
- The migration must be reversible and must not rewrite existing job rows; rows with a NULL `interrupted_by` stay readable.

## Verification

```sh
pnpm test:api -- tests/bugfix-102-recovery-downtime-boundary tests/bugfix-49-shutdown-recovery tests/bugfix-11-durable-jobs tests/m5-11-evolution-recovery
pnpm test:db
pnpm test:db:mysql
pnpm test:web
pnpm typecheck:api
pnpm typecheck:web
pnpm test:gates
pnpm verify:flow
pnpm lint:docs
```

- Scenario A (old interruption): create an interrupted job with a NULL `interrupted_by` or an older lifecycle id while the run is active; after `recover()`, the job stays interrupted, `list_queued` is empty, no `job_recovered` is written, and the fake eval gateway counts zero submits and polls.
- Scenario B (current shutdown): the previous shutdown wrote `interrupted_by = previous.id`; `recover()` enqueues exactly one replacement, and a second `recover()` does not enqueue another.
- Scenario C (crash leftover): the job is still `running`; the current startup marks it interrupted and adopts it, and the run continues from its durable state.
- Scenario D (no previous lifecycle): existing interrupted rows are not adopted; the manual recovery entry can recover them.
- Scenario E (retry fence): after blocked → retry, `resumed_at` is non-null, and an old interrupted row is not selected by `requeue_interrupted`.
- Scenario F (manual recovery): a stale interrupted run reaches the correct stage through the new entry, with `resumed_at` and a recovery event; repeated calls reuse the existing job or return 409 and do not call the evaluation platform again.
- Scenario G (web): the interrupted page no longer promises unconditioned automatic recovery; a recoverable state shows the entry, and a non-recoverable state shows a clear 409 message.

## Acceptance

- Automatic recovery adopts only interrupted jobs written by the immediately preceding shutdown; older interrupted rows, rows with a NULL `interrupted_by`, and rows from a different generation are never enqueued automatically.
- Crash-leftover `running` rows are still marked interrupted by the current startup and recovered under the existing semantics, with a regression test.
- After blocked → retry / continue, `resumed_at` is written, and an old interrupted row cannot pass the control fence.
- An old interrupted run has a visible, usable, idempotent manual recovery entry, and the web copy no longer promises unconditional automatic recovery.
- Recovery writes `job_recovered` only for rows actually enqueued; logs distinguish "recovered" from "skipped by the shutdown boundary".
- SQLite and MySQL migrations, API tests, web tests, and flow gates pass; no production Session content, prompts, or credentials enter the repository.

## Gates and CI

- `pnpm test:api`, `pnpm test:db`, `pnpm test:db:mysql`, `pnpm test:web`, `pnpm typecheck:api`, `pnpm typecheck:web`, `pnpm test:gates`, `pnpm verify:flow`, `pnpm lint:docs`.
- The new shutdown-generation and manual-recovery tests must run in CI; recovery tests use a fake eval gateway to assert that no external call occurs.
- Run `pnpm contract:generate` and `pnpm contract:check` when the contract changes; run `pnpm verify:docs` for documentation changes.
- Do not write production Session content, prompts, credentials, or real evaluation output into tests, logs, or the issue.

## Non-goals

- Do not change the evaluation platform protocol, the Deploy trigger, or the PR merge gate; do not attribute platform calls to CI.
- Do not avoid the root cause by extending the drain window, freezing deployments, or relying on manual retry.
- Do not automatically retry real blocked/failed runs, and do not change the evaluation-failure retry semantics.
- Do not add multi-instance leader election, an external workflow engine, or cross-instance recovery coordination.
- Do not rewrite or clean up historical interrupted rows; old rows enter the new lifecycle only through manual recovery.
- Do not change the prepare/advance/apply/finalize stage algorithms or their idempotency keys.
