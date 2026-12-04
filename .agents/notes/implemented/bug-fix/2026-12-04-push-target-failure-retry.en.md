# Agent Note: retain and retry transient push failures

Status: implemented

English | [中文](2026-12-04-push-target-failure-retry.md)

## Problem

On 2026-12-04 the production run `01M8ZE64EW3R0KTTQ490VWREQ4` entered `blocked(push)` after `_resolve_push_url` → `ensure_fork` failed during prepare, but the run detail and events kept only `run branch publication failed`: the `push fork preparation failed (HTTP ...)` written by `_prepare_workspace` was overwritten by the job layer's second `mark_blocked`, and `RunBlocked.detail` only took `exc.detail` (None for provider failures). `_prepare_workspace` also blocked every `stage=push` failure immediately, without the three immediate retries from 07 §5.8.1, and set no `next_retry_at`, so `EvolutionBlockedSweeper` never picked the run up and only a manual retry could move it. Provider REST calls used to go directly to `api.github.com` while git subprocesses used `HE_GIT_PROXY`, so a direct-egress hiccup could break fork preparation on its own.

## Decision

- For `GitOperationError.retryable` push failures, `_prepare_workspace` makes three immediate attempts five seconds apart; only then does it block, with `next_retry_at = now + 1min` (attempts=0), connecting to the 1/5/15-minute backoff in §5.8.1.
- `RunBlocked.detail` carries the sanitized `exc.detail or str(exc)`; the job layer's `record_blocked` writes `error_message`/`push_error`/the event's `error.detail` from the stage message plus the detail, and the run detail and log panel keep their existing rendering.
- Provider REST calls reuse `HE_GIT_PROXY` (loopback) and fall back to a direct attempt once when the proxy transport fails; HTTP statuses keep their existing classification (401/403/404 terminal, 429/5xx/network retryable).
- No new event type, database column, contract field, or environment variable; the UI keeps the blocked banner, the log error detail, and `nextRetryAt`.

## Alternatives considered

- Keep only the detail: it locates the next occurrence but still needs a human for transient failures.
- Add only retries: 401/403 would loop pointlessly.
- Use the proxy only and never fall back direct: a proxy failure would take down fork preparation as a whole.
- Retry every push failure: non-fast-forward and authentication failures would be retried repeatedly.
- Add a separate push-failure card in the UI: the existing blocked banner and log already cover it, and a new layer would create two sources of truth.

## Consequences

- A transient failure adds at most 2×5s of preparation delay; a terminal failure blocks immediately with the provider status in the message.
- Each provider REST request makes one extra direct attempt when the proxy fails; the clients are short-lived and the process lifecycle is unchanged.
- An expired PAT or missing permission still needs a manual update and retry; credentials are not rotated automatically.
- Historical blocked runs do not get a backfilled `next_retry_at`; the behavior applies only to new failures.
