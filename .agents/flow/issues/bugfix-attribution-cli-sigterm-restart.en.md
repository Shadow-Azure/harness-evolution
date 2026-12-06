# Deploy restart kills in-flight attribution CLI with -15, leaving four permanent case failures

English | [中文](bugfix-attribution-cli-sigterm-restart.md)

```yaml flow
kind: issue
id: bugfix-122
milestone: bugfix
depends:
  - bugfix-11
  - bugfix-49
priority: P2
status: backlog
scope:
  - apps/api/app/third_party_api/ai_agent/**
  - apps/api/app/service/evolution/**
  - apps/api/tests/**
  - deploy/**
  - docs/**
  - tests/**
  - plans/**
  - .agents/**
adr: []
github:
  number: 849
  url: https://github.com/Shadow-Azure/harness-evolution/issues/849
```

## Background

### Incident

At 2026-12-06 14:20:36 (+08) a production run, `01M9505VJYFV991JVCQ5JDHQ6G` (workspace `01M7KJ05ENF9784GPBDV544VB0`, `mode=cluster_only`, target `agent:code-generator` + `skill:codespec-subagent-driven-development`, window 2026-11-30 to 2026-12-06), started. Cluster-only mode skips only the later iteration and final steps; attribution and clustering still run. The run found 10 potential bad cases at step 4, ended with `attributed=6` and `failed=4`, then clustered the six reports into three clusters (caseCount 3/2/1) and was marked `completed`.

The four failed cases are `swe-b18574840eb2e6326939`, `swe-ba7af8b8c52626e231f9`, `swe-d348ed547fc3c292d962`, and `swe-e64ad5d6a4c4c86f6664`. All four share the same failure detail: `errorType=RuntimeError`, `detail=RuntimeError: claude attribution exited with status -15`, and `reason=unknown`, and all belong to the same attribution batch job, `01M9505VZE3YFMGE514YDBAN12`. Their `startedAt` values are 14:24:55.59, 14:27:09.04, 14:30:12.56, and 14:30:48.97, while their `finishedAt` values cluster at 14:32:29.94–14:32:30.27 (a 0.33-second spread) with durations of 101–455 seconds. This is not four independent analysis failures; four in-flight child processes were terminated at the same instant.

### Deployment timeline

- The release log of Deploy run `47618260384`, which shipped `6d664006` (#847), prints `[release] 重启 harness-api` at 14:32:29.345, starts health checks at 14:32:55.821, and completes at 14:33:02.
- The four `-15` `finishedAt` values fall in the same second as `systemctl restart harness-api`; at 14:32:31 the run events record `attribution_created` (12 reports) and `attribution_partial` (4 failures, keep the other reports and continue).
- At 14:32:56 the run events record `run_interrupted` (`job interrupted during shutdown`, prepare job `01M9505VJX47WDKKAQT2AMCXSH`), at 14:33:02 `job_recovered`, and at 14:34:11 `clusters_created` (`draftCount=6`).

Conclusion: the direct cause of the four failures is the deploy restart: it sent SIGTERM to the in-flight CLI processes during attribution (exit -15). The attribution batch recorded them as case failures and finished normally, so the later-interrupted prepare job was recovered by #578, but the four cases had no retry path. Clustering used only six of the ten reports.

### Why a case failure in a completed batch is never retried

- `claude_skill.run` maps only the cancellation that the runner itself observes (`cli.cancelled`, from a timeout or task cancel) to `TimeoutError`/`ClaudeCliCancelled`. A SIGTERM sent directly to the CLI by an external supervisor surfaces as the negative return code `-15`, which becomes `RuntimeError("claude attribution exited with status -15")`.
- The fallback `except Exception` in `AttributionRunner.attribute_one` classifies that as `case_failure(reason="unknown")` (the fallback in `apps/api/app/service/evolution/attribution.py`); the batch continues, returns a summary successfully, and the job writes `completed`.
- Startup recovery only adopts `interrupted` jobs or `running` rows left by a crash; a `completed` batch carrying case failures has no retry entrypoint. Case failures are meant for genuine timeouts, provider failures, and report validation failures (#828/#111), not for executions interrupted by shutdown.

### Installed unit to confirm

The repository's `deploy/harness-api.service` already declares `KillMode=mixed` + `TimeoutStopSec=45` (#474), and `docs/deployment.md` describes restart draining under that configuration. However, Deploy only rsyncs `deploy/` to `/opt/harness/shared/config/`; `/etc/systemd/system/harness-api.service` is installed only by `deploy/bootstrap-server.sh`, and the release path never runs `install` or `daemon-reload`. If the production host has not reinstalled the unit since the last bootstrap, it still runs systemd's default `KillMode=control-group`, so a restart SIGTERMs the CLI processes before the application's drain even starts.

The four CLIs died within 0.6 seconds of the restart while the application drained for about 25 seconds before interrupting the prepare job, which matches `control-group` behavior. Confirm the production value with `systemctl show -p KillMode --value harness-api` before implementing; this issue did not have SSH access and did not read `journalctl`.

The same pattern appeared in the #578 incident: its attribution batch recorded six failures during shutdown, but that batch ultimately became `interrupted` and was recovered, leaving the failure annotations on the candidates.

## Goals

- When a deploy or supervisor terminates an attribution CLI with SIGTERM/SIGINT, treat the batch as interrupted: the job writes `interrupted`, no permanent candidate failure is written, and after restart the #578 recovery path requeues it, reuses completed reports, and fills only the missing cases.
- Make the release path confirm that the installed unit matches the repository (`KillMode=mixed`); when it does not, fail with a clear, actionable error instead of silently letting child processes receive SIGTERM.
- Add regression coverage for signal termination, ordinary non-zero exits, and interrupted-batch recovery; after the fix, a new run over the same window no longer loses cases to a restart, or reports only genuine content-level failures.

## Design authority

- [07 §5.5.1 AI Agent Provider outbound adapter](../../../plans/fullstack-design/07-backend-implementation.md#551-ai-agent-provider-出站适配层third_party_apiai_agent): session/process groups, timeout's SIGINT→SIGKILL, and the 143 cancellation semantics.
- [07 §5.13.2 case-level attribution failure](../../../plans/fullstack-design/07-backend-implementation.md#5132-case-级归因失败serviceevolutionattribution_failurepy): timeouts, providers, report validation, and evidence reads are case-level; cancellation and shutdown interruption are not case failures.
- [07 §6.1 executor and lanes](../../../plans/fullstack-design/07-backend-implementation.md#61-执行器与车道): drain, `interrupted` writes, and startup recovery.
- [06 §3.9 job_runs](../../../plans/fullstack-design/06-database-design.md#39-job_runs--统一任务表): the job state machine and lease columns.
- [Deployment §release and rollback](https://github.com/Shadow-Azure/harness-evolution/blob/main/docs/deployment.md#发布与回滚): `KillMode=mixed` + `TimeoutStopSec=45` and the 25-second drain.
- #474 (bugfix-11) and #578 (bugfix-49): the existing drain/lease and interrupted recovery; this issue covers signal failures in a completed batch and unit drift.
- #828 (bugfix-117) and #111: case-failure annotation and non-blocking semantics; this issue does not change retry semantics for genuine failures.

## Implementation

1. Add supervisor-signal classification to `apps/api/app/third_party_api/ai_agent/claude_skill.py`: when `cli.returncode` is a negative `SIGINT`/`SIGTERM` code, or the CLI's own `130`/`143`, raise `ClaudeCliCancelled(cli)` instead of `RuntimeError`, preserving `exitCode`/`stderrTail` diagnostics. Ordinary non-zero exits (for example 1) still raise `RuntimeError` and remain case failures; the runner's own timeout still raises `TimeoutError` (keeping the `reason=timeout` semantics from #111).
2. Re-check the exception boundary in `AttributionRunner.attribute_one`: `asyncio.CancelledError` is not caught by `except Exception`, so classifying in the skill layer is sufficient; if the implementation introduces a custom exception, it must propagate explicitly and must not fall into `case_failure(reason="unknown")`.
3. Converge the deployed unit (choose one by security surface):
   - Read `systemctl show -p KillMode --value harness-api` before release and abort with a clear error when it is not `mixed`, telling operators to re-run bootstrap as root or to install the unit and run `daemon-reload`. This is a read-only check and needs no sudoers change.
   - Alternatively, have the release path idempotently install `deploy/harness-api.service` and run `daemon-reload`; that needs broader sudoers permissions and should be adopted only after maintainer approval.
4. Documentation: state in `docs/deployment.md` / `docs/deployment.en.md` that unit changes require root convergence, and document the pre-release check as the current flow.
5. Tests:
   - `claude_skill` unit tests: a fake runner returning -15, -2, 130, or 143 yields `ClaudeCliCancelled`; returning 1 yields `RuntimeError`; returning 0 parses normally.
   - Batch/recovery regression: when one case raises `ClaudeCliCancelled`, the job writes `interrupted` and writes no `attribution_failure`; after restart recovery the retry fills only cases without reports and reuses the written reports.
   - Deployment contract test: `apps/api/tests/deploy/test_provisioning_contract.py` or `scripts/gates.spec.mjs` covers the pre-release KillMode check and its error text.
6. Observability: keep a redacted "supervisor signal" clue in the `interrupted` event's error detail; no new page fields are needed.

## Implementation steps

1. On the production host, read `systemctl show -p KillMode harness-api` and the latest `journalctl -u harness-api` shutdown records to confirm the unit's actual value.
2. Add the `claude_skill` unit test that reproduces -15 → `RuntimeError`, then change it to cancellation; run `pnpm test:api`.
3. Add the interrupted-batch/recovery regression and confirm that only missing cases are retried after restart.
4. Add the pre-release unit check and contract test, and update the Chinese and English deployment docs.
5. Re-run attribution in a new run over the same window, or run a controlled restart drill during a new run's attribution phase, and attach the before/after events and report counts.

## Dependencies and boundary

- Dependencies: bugfix-11 (#474) drain/lease, bugfix-49 (#578) interrupted recovery, and bugfix-117 (#828) case-failure annotation.
- Boundary: change only signal-termination classification, deployed-unit convergence, tests, and documentation; do not change attribution prompts, models, timeout budgets, clustering algorithms, or cache semantics.
- Do not make genuine timeouts, provider errors, or report-validation failures retryable; do not add a generic manual retry entrypoint for `completed` batches (open a separate issue if needed).

## Verification

Reproduce (read-only, admin required):

```sh
TOKEN=$(curl -s -X POST http://8.149.232.63/api/auth/login \
  -H 'Content-Type: application/json' \
  -d "{\"username\":\"admin\",\"password\":\"$AI_EVAL_PASSWORD\"}" | jq -r .accessToken)
curl -s -H "Authorization: Bearer $TOKEN" \
  "http://8.149.232.63/api/evolution/runs/01M9505VJYFV991JVCQ5JDHQ6G/steps/attribution" | jq '.payload.summary.failedCases'
curl -s -H "Authorization: Bearer $TOKEN" \
  "http://8.149.232.63/api/evolution/runs/01M9505VJYFV991JVCQ5JDHQ6G/attribution-jobs" | jq '.items[0].observation.failedCases'
```

- Current state: all four failedCases have `detail` set to `RuntimeError: claude attribution exited with status -15`, with `finishedAt` clustered at 14:32:29.94–14:32:30.27.
- Deployment evidence: `gh run view 47618260384 --repo Shadow-Azure/harness-evolution --log | grep '重启 harness-api'`; the time should be 14:32:29.345.

After the fix:

```sh
systemctl show -p KillMode --value harness-api   # expect mixed
pnpm test:api -- tests/...                        # new signal/recovery tests
pnpm test:gates
pnpm verify:flow
pnpm typecheck:api
pnpm lint:api
```

- Expected: fake -15/-2/130/143 raises `ClaudeCliCancelled`, the batch job becomes `interrupted`, no new `attribution_failure` is written, and a simulated restart retries only cases without reports.
- Production acceptance: a new run over the same window no longer loses cases to a restart, or a controlled restart during a new run's attribution phase shows `run_interrupted` followed by `job_recovered` and no shutdown-caused failures in the final counts.

## Acceptance

- [ ] When an attribution CLI is terminated by SIGTERM/SIGINT, the job writes `interrupted` and no `attribution_failure`; after restart `job_recovered` appears and only unfinished cases are retried.
- [ ] A new run over the same window survives a controlled restart without losing cases, or every remaining failure carries a genuine content-level reason (no more `-15`).
- [ ] Production `systemctl show -p KillMode --value harness-api` reports `mixed`, and the pre-release check prevents unit drift.
- [ ] Unit tests cover -15, -2, 130, 143, and an ordinary 1; batch recovery fills only missing cases.
- [ ] The Chinese and English deployment docs match the actual install path.

## Gates and CI

- `pnpm test:api`, `pnpm test:gates`, `pnpm verify:flow`, `pnpm typecheck:api`, `pnpm lint:api`
- If the deployment contract changes, CI's `deploy-contract` and `verify:flow-online` must pass.
- CI must run tests and coverage must not fall below 80%.

## Non-goals

- Do not change attribution prompts, model selection, `attribution_timeout_seconds`, or clustering algorithms.
- Do not make genuine timeouts, provider errors, or report-validation failures retryable.
- Do not migrate historical `completed` batches; this run's four failure annotations stay as they are, and a successful retry clears them through the existing cleanup path.
- Do not refactor `JobRunner` or introduce a new queue/worker type.
