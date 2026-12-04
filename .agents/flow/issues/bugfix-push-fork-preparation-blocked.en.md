# Push-stage fork preparation failure: the cause is overwritten and the run stays blocked

English | [中文](bugfix-push-fork-preparation-blocked.md)

```yaml flow
kind: issue
id: bugfix-109
milestone: bugfix
depends:
  - bugfix-09
  - bugfix-11
priority: P2
status: in-progress
scope:
  - apps/api/**
  - apps/web/**
  - packages/contracts/**
  - tests/**
  - docs/**
  - plans/**
  - reports/**
  - .agents/**
adr: []
github:
  number: 795
  url: https://github.com/Shadow-Azure/harness-evolution/issues/795
```

## Background

On 2026-12-04 at 10:29:58 (+08), run `01M8ZE64EW3R0KTTQ490VWREQ4` started in the production space `OpenSpec-cn_SWE-bench` for `code-generator` and `codespec-subagent-driven-development` (version `openspec-cn-main-copy-ar-a7ec200-claude-core`, repository `https://github.com/Shadow-Azure/openspec-cn-snapshots.git`). At 10:41:34 the run ended with `blocked(push)` plus `run branch publication failed`. The prepare stage had recorded `clusters_created` but no `workspace_prepared`, and the run detail showed only the generic message.

### Evidence

- run: `status=blocked`, `blockedStage=push`, `pushStatus=failed`, `retryAttempts=0`, `nextRetryAt=null`; `error={stage:push, message:run branch publication failed, at:2026-12-04T10:41:34+08:00}`. `workspace.repoPath`, `branchName` and `workspacePath` are all null.
- prepare job: `01M8ZE64EVKN6ADF35QDBY5EV1`, `attempt=1`, `maxAttempts=3`, started 10:29:59, finished 10:41:34, `status=failed`, and its `error` is the same generic message.
- events: 11 in total. `clusters_created` is recorded at 10:41:33 (1 cluster) and `run_blocked` immediately at 10:41:34; there is no `workspace_prepared`, and the `run_blocked` event's `error.detail` also keeps only the generic message.
- remote: the last push to fork `ZTGolem/openspec-cn-snapshots` was at `2026-12-04T02:19:51Z` (10:19:51 +08, from the previous run); neither the fork nor the upstream has the `evo/20261204-01M8ZE64EW3R0KTTQ490VWREQ4` branch. `git push` never reached the remote.
- credentials: production environment `HE_GIT_PUSH_TOKEN` was last updated at `2026-11-21T13:35:19Z`, and `HE_GIT_PUSH_PROVIDER` at `2026-11-21T06:29:05Z`; the token was not rotated during the incident, and the same token pushed successfully at 10:19:51 in the previous run.
- deployment: Deploy run `47253110678` started at 02:38:09Z; the git egress proxy was ready at 02:40:54Z; `.env` was injected at 02:41:19–02:41:28Z; release ran at 02:41:28–02:41:49Z; `harness-api` restarted at 02:41:49Z; the health check ran at 02:41:50Z. This run failed at 02:41:34Z, 15 seconds before the restart.
- the same deploy window also hit another run: `01M8ZE9F3MVTQ0H9B8EXF3S4RJ` (created 10:31:48) entered blocked with `attribution failed` at 10:41:50, the same second as the restart. The timing points to the restart cancelling an in-flight attribution call, and this is a different failure point from this run's fork preparation failure.

### Root-cause analysis

1. The run did not fail inside `git push`. `prepare_with_checkpoint` writes the workspace savepoint (`branch_name`, `workspace_path`, `push_repo_url`, and so on) before pushing; those columns are still null, so the exception happened before that savepoint.
2. The blocked stage is `push`. Before the savepoint, the paths that can produce this stage are mainly push-target resolution (`_resolve_push_url` → `ensure_fork`) and remote ref lookups; the latter records stderr as `GitOperationError.detail` in the event. This `run_blocked` detail is empty and the event falls back to `str(error)`, leaving the generic message, which matches an `ensure_fork` failure (a `GitOperationError` without stderr).
3. When `ensure_fork` fails, `_prepare_workspace` first writes `push fork preparation failed (HTTP ...)` through `mark_blocked(message=str(exc))`; the job layer then marks the same run blocked again and overwrites `error_message` and `push_error` with `RunBlocked("run branch publication failed")`. `RunBlocked.detail` takes `exc.detail`, which is None for provider failures, so the event falls back to `str(error)` and also keeps only the generic message. The exact HTTP status (401/403/404/429/5xx) or network error is therefore lost.
4. Candidate causes: a one-off failure while `ensure_fork` used the direct `httpx` client (the provider API does not go through `HE_GIT_PROXY`; only git subprocesses do, so the server's direct egress to `api.github.com` can fail intermittently), or a GitHub API 401/403/429/5xx. The token was not rotated during the incident (the secret was last updated on 2026-11-21 and the same token pushed successfully at 10:19:51), so revocation by rotation is ruled out; scheduled expiry cannot be fully excluded. The deployment restart came 15 seconds after the failure and cannot explain it; `inject-config.py` only rewrites `.env` and does not change the token of the running process. The available data cannot decide among 401/403/429/5xx/network because step 3 discarded the evidence, but "direct egress flakiness" plus "no automatic retry" is the combination that best fits the timeline.
5. There is no automatic retry after the failure: `retryAttempts=0`, `nextRetryAt=null`. Automatic retry is driven by `EvolutionBlockedSweeper`, which only scans `blocked_stage=push` runs with a non-null `next_retry_at`; `classify_git_failure` always returns blocked for `stage=push`, and the `RunBlocked` raised by `_prepare_workspace` sets no `next_retry_at`, so even a transient failure is not picked up and requires a manual retry.

### Why this needs its own issue

- #457 addressed the provider abstraction and PAT injection, and #474 addressed leases and recovery for deploy interruptions, but neither covers "fork preparation failure": the cause is overwritten at the job boundary and transient failures are not retried.
- Fixing only "retain the detail" locates the next occurrence but still needs a human for transient failures; fixing only "retry" makes 401/403 loop pointlessly. Both must be separated at the same error boundary.

## Goals

- Retain the original push-stage cause: the HTTP status, provider error class or git stderr must reach the run's `error_message`, `push_error`, event `error.detail`, run detail and log panel, and must not be overwritten by the generic message.
- Separate retryable from terminal failures: network errors, 429, 5xx and retryable git transport failures retry automatically with the existing backoff; 401/403/404 stay blocked with actionable text (for example, an expired PAT or missing permission).
- Let the run detail answer whether the failure was in fork preparation, ref lookup or `git push`, and show the next automatic retry time.
- Pin the error propagation chain with tests so a later change cannot drop the detail again at the job boundary.

## Design authority

- [07 §5.6 single-turn execution](../../../plans/fullstack-design/07-backend-implementation.md#56-单轮执行candidate--push--提交评测fullevolutionengineadvance_one_round): push semantics and failure classification across prepare/candidate/final.
- [07 §5.8.1 blocked retry policy](../../../plans/fullstack-design/07-backend-implementation.md#581-阻塞重试策略): existing blocked/retry semantics; this issue adds backoff for retryable push-stage failures on top.
- [06 §5.7 evolution_run_events](../../../plans/fullstack-design/06-database-design.md#57-evolution_run_events--执行过程与异常追加): persistence rules for `run_blocked` and `error_detail`.
- [04 §3 layering and directories](../../../plans/fullstack-design/04-backend-architecture.md#3-分层与目录): provider errors stay in third_party_api and the state machine stays in service.
- [docs/git-workspace.en.md](../../../docs/git-workspace.en.md): current workspace, push remote and credential strategy.
- [bugfix-git-push-provider.en.md](bugfix-git-push-provider.en.md) (#457) and [bugfix-deploy-interrupt-recovery.en.md](bugfix-deploy-interrupt-recovery.en.md) (#474): the preceding provider and deploy-interruption fixes.

## Implementation

### 1. Carry the cause through the blocked path

- When `_prepare_workspace` catches a `GitOperationError`, pass `str(exc)` (or `exc.detail or str(exc)`) as `RunBlocked.detail` to the job layer instead of only `exc.detail`.
- `record_blocked` assembles the run's `error_message`/`push_error` from the generic stage message plus the detail; within the same failure, the job layer must not overwrite the specific cause with a short message that lacks the detail.
- The `run_blocked` event's `error.type/message/detail` keeps the provider status mapping, for example `push fork preparation failed (HTTP 401: token rejected or expired)`.
- All third-party details continue through `sanitize_message`/`sanitize_detail`; never write tokens, full URLs or credentials from raw stderr.

### 2. Retry classification and backoff

- When `GitOperationError.retryable` is true, `_prepare_workspace` sets `RunBlocked.next_retry_at` from `backoff.next_retry_at(now, run.retry_attempts)`; this covers provider network/429/5xx (`ensure_fork`'s `GitPushProviderError.status_code` is `None` or `{429, 500, 502, 503, 504}`) and retryable git transport failures. The blocked sweeper retries on the existing 1/5/15-minute ladder; 401/403/404 still go straight to blocked and get no backoff.
- Retries reuse the existing `evolution_retry` and job-lease semantics without a new scheduler; the prepare savepoint preserves completed session/potential/attribution/cluster results.
- Reuse the git egress proxy (`HE_GIT_PROXY`) for `ensure_fork`'s HTTP client, or fall back to the proxy and retry with a bound when the direct call fails; the proxy remains loopback-only and the token never enters the URL.

### 3. Observability and UI

- The blocked card and log panel in the run detail show the full `pushError`/`error.message`; when `nextRetryAt` exists, show the next automatic retry time.
- Map provider statuses to human-readable guidance: `401` → "the git push token expired or was revoked; update HE_GIT_PUSH_TOKEN and retry"; `403/429` → "insufficient permission or rate limited"; `5xx/network` → "the git host is temporarily unavailable; the system will retry".
- The `run_blocked` event keeps the failure stage and provider class but records no token, full remote URL or unsanitized stderr.

### 4. Tests and docs

- Add tests for provider failure mapping, the prepare blocked detail, the job layer not overwriting the detail, retry backoff and the UI display.
- Add fork-preparation and PAT-expiry troubleshooting to `docs/git-workspace.md`; add one Agent Note per repository rules recording the decision "auto-retry transient push-target failures, retain the cause of terminal ones".

## Implementation steps

1. Propagate detail through the push branch of `RunBlocked`, adjust `_prepare_workspace` and the job layer's `record_blocked`, and add unit tests asserting "a generic message must not overwrite the detail".
2. Add `next_retry_at` to `_prepare_workspace`'s push failure classification (reusing `backoff.next_retry_at`), cover provider network/429/5xx and git transport failures through `GitOperationError.retryable`, and add tests for the 401/403 and retryable branches.
3. Adjust the run detail and log panel rendering and add front-end unit tests; confirm both `pushError` and `nextRetryAt` render.
4. Update the docs and the Agent Note, including PAT-expiry troubleshooting.
5. Reproduce 401/403/429/network failures with a local fake provider and assert the API, event and UI outputs.
6. Verify in production: confirm the PAT's expiry and permissions; if it has expired, rotate `HE_GIT_PUSH_TOKEN` and retry; after the fix ships, retry this run and expect `workspace_prepared` and the fork branch.

## Dependencies and boundary

- Dependencies: bugfix-09 (provider and PAT injection), bugfix-11 (deploy-interruption recovery).
- Delivery boundary: change only the push-target failure diagnostics and retry path plus the corresponding API/event/UI display; do not change candidate/final push semantics, the provider abstraction or deployment secrets, and do not rotate the PAT in code.
- This issue does not fix the deploy restart cancelling in-flight jobs (the `01M8ZE9F...` attribution failure in the same window); that belongs to follow-up work for #474/#578 and can be tracked separately.

## Verification

```sh
pnpm test:api
pnpm test:web
pnpm typecheck:api
pnpm typecheck:web
pnpm test:gates
pnpm verify:flow
pnpm lint:docs
```

- provider: a fake client returns 401, 403, 429, 500 and a connection error; assert that 429/5xx/network produce `next_retry_at` and that 401/403 do not retry.
- prepare: when `ensure_fork` raises 401, the run's `error_message` contains `push fork preparation failed (HTTP 401`, and `push_error` equals the event's `error.detail`; after the job ends the detail is not overwritten by the generic message.
- UI: the run detail and log panel show the full cause; `nextRetryAt` shows the automatic retry time; no content is invented when there is no detail.
- production: confirm the PAT's expiry and permissions; if it has not expired, retry this run directly and expect `workspace_prepared` and the fork branch `evo/20261204-01M8ZE64EW3R0KTTQ490VWREQ4`.
- provider egress: assert that `ensure_fork` uses the same proxy configuration as git (or the proxy fallback after a direct failure), and cover the direct fallback when the proxy is unavailable.

## Acceptance

- On a push-stage failure, the run's `error_message`, `push_error`, event `error.detail` and UI show the same specific cause, including at least the provider status or the key git stderr information.
- 401/403/404 are not retried automatically and show actionable "update the token / permissions" guidance; network, 429, 5xx and retryable git transport failures retry with backoff instead of staying blocked forever.
- Retries do not repeat completed stages; the prepare savepoint preserves session/potential/attribution/cluster results.
- `ensure_fork` and git use the same egress path; a proxy failure or direct-egress flakiness does not push the run into a permanent blocked state.
- New tests cover error propagation, backoff classification and UI display; the docs and Agent Note land in the same PR.

## Gates and CI

- `pnpm test:api`, `pnpm test:web`, `pnpm typecheck`, `pnpm test:gates`, `pnpm verify:flow`, `pnpm lint:docs`.
- `verify:flow --diff` checks the `(#N)` in commits and the PR title and the scope coverage.
- When contract fields change, add `pnpm contract:generate` and `pnpm contract:check`.

## Non-goals

- Do not change the `GitPushProvider` abstraction or fake the fork/PR flow; do not add a second hosting platform.
- Do not write the PAT into code, logs, URLs or events, and do not rotate credentials on the server automatically.
- Do not fix the deploy-interruption recovery from #474/#578, and do not change push semantics for the candidate/final stages.
- Do not adjust evaluation, attribution or clustering logic unrelated to this failure.
