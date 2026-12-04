# Consume the evaluation platform async launch contract to avoid submission timeouts

English | [中文](bugfix-eval-launch-async.md)

```yaml flow
kind: issue
id: bugfix-108
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/app/third_party_api/eval_gateway/**
  - apps/api/app/service/evolution/**
  - apps/api/app/db/crud/evolution.py
  - apps/api/tests/**
  - .agents/**
  - plans/fullstack-design/07-backend-implementation.md
adr: [../../notes/implemented/bug-fix/2026-12-04-eval-async-launch-handle.md]
github:
  number: 791
  url: https://github.com/Shadow-Azure/harness-evolution/issues/791
```

## Background

Two production no-acceptance runs (`01M8XDKWTK8KB7GAMBFCGMVPCF` and `01M8Z3G45B3V5PYHMN7J1SZC86`) blocked at step 7/7 with `test_final evaluation submission failed: evaluation platform submission request failed`. The analysis is in [#791](https://github.com/Shadow-Azure/harness-evolution/issues/791): HE calls the platform's `POST /api/v1/eval-templates/{id}/launch` synchronously with a fixed 30-second client timeout, while the platform resolves and freezes assets, checks images and creates the run before returning 202. For a freshly created result commit the asset cache misses and the total work exceeds 30 seconds. The platform already exposes `Prefer: respond-async` plus `GET /api/v1/eval-launches/{id}` (ai-eval-platform #467, deployed 2026-12-02), but HE does not use it.

This issue adds the async consumption path so launch asset resolution is no longer bounded by the 30-second HTTP timeout. Per the design, a no-acceptance test_final still targets the empty result commit and eval failures still block at `stage=eval` for a manual `/retry`; neither semantic changes here.

## Goals

- Send `Prefer: respond-async` on every `ai-eval-platform` launch and persist the returned `launch_id` as a durable `launch:` eval handle; `eval_poller` resolves the handle and promotes the durable external id to the platform `run_id` once.
- Keep the `EvalGateway.submit` contract unchanged: callers still receive `EvalSubmission`, failures still raise `EvalGatewayError`, and the existing submission path still writes the blocked event.
- Stay compatible with old platforms/deployments: a response without `launch_id` keeps the current `run_id` handling and does not break the fake gateway or existing tests.
- Preserve the platform phase, error code, retryability and `launch_id` on every failure so blocked events and `/retry` remain diagnosable.

## Design authority

- [`plans/fullstack-design/07-backend-implementation.md` §5.7 Evaluation access and polling](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/07-backend-implementation.md): `BaseEvalGateway` owns timeouts and the error boundary; `EvalSubmission` exposes only the external id and warnings; eval failures block at `stage=eval` and are not auto-retried.
- [`plans/fullstack-design/07-backend-implementation.md` §5.8 Apply results, retry and finalization](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/07-backend-implementation.md): a no-acceptance run still uses the empty result commit as the test_final target; this issue does not change it.
- [Agent Note: blocked-run recovery](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/architecture/2026-10-28-evolution-recovery.md): eval failures do not enter automatic backoff and only accept a manual `/retry`; this issue keeps that policy.
- [ai-eval-platform #467](https://github.com/Shadow-Azure/ai-eval-platform/issues/467): the synchronous launch cost and the async 202 contract; the platform `launch_view` exposes `phase`, `run_id` and `error.code/message/retryable`.

## Implementation

- `AiEvalPlatformGateway.submit` sends `Prefer: respond-async` with the existing `Idempotency-Key`. If the 202 carries `launch_id`, return `EvalSubmission(eval_id="launch:<id>", launch_id=<id>)` immediately; do not wait in the finalize job. A legacy response without `launch_id` keeps the existing `run_id`/`asset`/`warnings` path.
  - `get_status`/`get_result` detect the `launch:` prefix, read `GET /api/v1/eval-launches/{id}`, map preparation phases to `queued`, a failed phase to `EvalStatus(status="failed", message=...)`, and a `done` phase to the `run_id` then the existing run status/results endpoints.
  - `EvalStatus` gains `resolved_eval_id`; the poller conditionally promotes `eval_external_id` from the launch handle to the run id through new repository methods, so later polls and restarts use the run id directly.
- Add an optional `launch_id` to `EvalSubmission`; include `launchId` in the run-level/turn-level `eval_submitted` payload when present. No database column or public API contract changes.
- Keep the httpx exception class name in `BaseEvalGateway._send` transport errors (for example `ReadTimeout`) so transport failures no longer collapse into one generic sentence.
- Do not implement the `base_commit` fallback or eval auto-retry recommended by #791: the former conflicts with §5.8's empty-result-commit design, and the latter was explicitly rejected by the 2026-10-28 Agent Note.

## Implementation steps

1. Extend `BaseEvalGateway` constructor parameters and add the async branch to `AiEvalPlatformGateway.submit`, keeping the synchronous fallback.
2. Add `EvalSubmission.launch_id` and surface it in `EvolutionEvalSubmitter` event payloads.
3. Update `apps/api/tests/m12-03-real-patch-eval/test_http_eval_gateway.py`: async handle return, launch status/result resolution, pending-to-queued mapping, failed envelope, legacy synchronous response and `Prefer` header.
4. Add a poller test proving the launch handle is promoted to the run id exactly once; update submission/event assertions and add `launchId` assertions.
5. Run focused tests, `pnpm lint:api`, `pnpm typecheck:api` and `pnpm verify:flow`; open the PR and wait for CI.
6. Review with the `pr-review` skill; use `pr-review-fix` for accepted findings; rerun CI as needed.

## Dependencies and boundary

- Dependencies: none. The platform async contract is already live; this change only consumes it.
- Boundary: `apps/api/app/third_party_api/eval_gateway/**`, `apps/api/app/service/evolution/eval_poller.py`, `apps/api/app/service/evolution/engine/contracts.py`, matching tests and flow/notes; no database schema, OpenAPI, frontend, platform repository or deployment changes.
- Non-goals: do not change the no-acceptance test_final target; do not add eval auto-retry; do not change evaluation gating/scoring/finalization semantics; do not add new deployment configuration for launch.

## Verification

```sh
cd apps/api && uv run pytest tests/m12-03-real-patch-eval/test_http_eval_gateway.py tests/m12-03-real-patch-eval/test_real_loop_evidence.py tests/bugfix-63-real-eval/test_submission_attempts.py -q
cd ../.. && pnpm lint:api && pnpm typecheck:api && pnpm verify:flow
```

- Gateway tests cover: launch carries `Prefer: respond-async`; an async accept returns a `launch:<id>` handle; `get_status` maps preparation to `queued`, resolves `done` to the run id with `resolved_eval_id`, and maps `failed` to the platform code; `get_result` resolves the launch before reading run results; a legacy synchronous response still succeeds.
- `test_submission_attempts` proves submission failures keep the existing blocked/manual-retry semantics and are not retried automatically.
- The async mode in `test_real_loop_evidence.py` drives candidate→final through a real HTTP stub: submit stores the launch handle, the poller resolves and promotes it to the run id, and finalization completes.
- lint/typecheck/flow gates are green.

## Acceptance

- Every real-platform (`ai-eval-platform`) launch carries `Prefer: respond-async`; an async launch can still be awaited past 30 seconds and returns `run_id` after `done`.
- When the platform launch fails or times out, the blocked event contains the phase, platform error code, `launch_id` and retryability; the run stays `blocked(stage=eval)` for a manual `/retry`.
- Legacy synchronous responses without `launch_id`, the fake gateway, and existing submission/polling tests all keep passing.
- The semantics of design §5.7/§5.8 and the 2026-10-28 Agent Note are unchanged.

## Gates and CI

- `pnpm lint:api`, `pnpm typecheck:api`, `pnpm test:api` (focused tests), `pnpm verify:flow`.
- No OpenAPI/contract field changes, so no `pnpm contract:generate`; no frontend changes, so no E2E/UI screenshots.

## Non-goals

- Do not switch the no-acceptance test_final to `base_commit`.
- Do not add eval automatic backoff or automatic `/retry`.
- Do not modify `ai-eval-platform` asset resolution, image readiness, nginx timeouts or deployment.
- Do not change the frontend run detail page; the existing blocked UI still renders this failure.
