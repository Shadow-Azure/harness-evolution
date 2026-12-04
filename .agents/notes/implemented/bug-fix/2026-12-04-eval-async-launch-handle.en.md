# Agent Note: Evaluation async launch handles are resolved by eval_poller

Status: implemented

English | [中文](2026-12-04-eval-async-launch-handle.md)

## Problem

The production no-acceptance test_final submission failed at 30 seconds: HE calls the evaluation platform's launch endpoint synchronously with a fixed 30-second client timeout, while the platform freezes assets, checks images and creates the run before returning 202. The result commit is a fresh empty commit created at finalization, so the platform asset cache misses and the total work exceeds 30 seconds. The platform already exposes `Prefer: respond-async` and `GET /api/v1/eval-launches/{id}`, but HE still uses the synchronous path.

The design constraints pull against each other: design §5.7 forbids waiting for evaluations inside a JobRunner handler; §5.8 requires a no-acceptance test_final to use the empty result commit and forbids falling back to base_commit; the 2026-10-28 blocked-run recovery Note explicitly rejects automatic eval retries. Waiting longer in finalize, switching to base_commit, or retrying automatically are all outside the design.

## Decision

- `AiEvalPlatformGateway.submit` sends `Prefer: respond-async`. If the 202 carries a `launch_id`, it immediately returns `EvalSubmission(eval_id="launch:<uuid>", launch_id=<uuid>)` instead of waiting in the finalize job; a legacy response without `launch_id` keeps the `run_id` path.
- `get_status` / `get_result` recognize the `launch:` prefix, read `GET /api/v1/eval-launches/{id}`, map preparation phases to `queued` (the existing six-hour queue budget still applies), map a failed phase to `EvalStatus(status="failed", message=...)`, and after `done` use the platform `run_id` with the existing run status/results endpoints.
- `EvalStatus` gains `resolved_eval_id`. After a status poll, `eval_poller` conditionally replaces `eval_external_id` with the run id through the new `promote_round_eval_external_id` / `promote_run_eval_external_id` repository methods. Later polls and restarts use the run id directly and no longer depend on the launch record being retained.
- `EvalSubmission` gains an optional `launch_id`; the `eval_submitted` event payload carries `launchId` when present. `BaseEvalGateway._send` keeps the httpx exception class name in transport errors so read timeouts and connection failures remain distinguishable.
- The no-acceptance target, evaluation gating/finalization semantics and the eval failure path are unchanged; failures still block at `stage=eval` and only a manual `/retry` resumes them.

## Alternatives considered

- **Poll the launch to done inside `submit`**: simplest, but it holds the finalize worker for minutes and directly violates §5.7; test_baseline and test_final are submitted sequentially, so the worst-case wait would stack.
- **Just raise the 30-second timeout**: it covers this 31-second case, but the synchronous launch is still bounded by the platform ingress's 60-second read timeout, and the wait remains in the worker; the problem returns with a longer delay.
- **Add an `eval_launch_id` column and a `launching` state**: the cleanest state model, but it needs a migration, due-query and poller branches, adding a second state machine for a handle that can be reused; the chosen approach gets the same durability without a column.
- **Keep polling the launch id forever**: smaller, but correctness would depend on the platform retaining launch records for the whole evaluation (up to six hours), an unverified retention policy. Promoting to the run id limits that dependency to the first resolution.
- **Try the launch endpoint first and fall back on 404**: no `launch:` prefix, but every legacy run-id poll pays an extra 404, and "launch was pruned" is indistinguishable from "this is a run id"; the prefix keeps the type decision inside HE.
- **Automatic eval retry / base_commit fallback**: rejected by the 2026-10-28 Note and §5.8 respectively; out of scope here.

## Consequences

- `evolution_rounds.eval_external_id` / `evolution_evaluations.eval_external_id` may briefly look like `launch:<uuid>` before the first successful resolution; events and debugging output show this internal handle until it becomes the platform run id. No database schema, OpenAPI or frontend contract changes.
- The first launch status poll follows the existing five-minute poll cadence; if the platform fails within its 600-second launch budget, HE sees `failed` at the next poll and enters the existing blocked path. Launch preparation is charged to the queue budget, not the execution budget.
- If the platform deletes a launch record before the first poll, `get_status` gets a 404 and takes the existing non-retryable failure path; this is the only new dependency before the external id is promoted. The platform does not expose a launch-retention policy yet, so this remains an unverified risk.
- Legacy synchronous responses and the fake gateway need no migration; old platforms ignore `Prefer` and still return `run_id`.
- An async 202 may not carry warnings yet, and `EvalStatus` does not expose them after `done`, so the async path does not write platform warnings into the `eval_completed` event. Synchronous responses and a finished replay still keep them; add a field to `EvalStatus` later if warnings are needed as evidence for diagnosis.
- Rollback only needs to remove `Prefer` and the `launch:` branches; historical rows already holding a `launch:` handle must be resolved before rollback, so confirm there are no in-flight runs first.
