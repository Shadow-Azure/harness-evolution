# Signed report sessionUrlTemplate rejected by the locator, breaking new trace syncs

English | [中文](bugfix-report-url-locator-signed-query.md)

```yaml flow
kind: issue
id: bugfix-94
milestone: bugfix
depends:
  - bugfix-86
priority: P2
status: backlog
scope:
  - apps/api/**
  - .agents/**
  - plans/**
adr:
  - ../../notes/implemented/feature/2026-12-01-payload-source-locator-store.md
github:
  number: 749
  url: https://github.com/Shadow-Azure/harness-evolution/issues/749
```

## Background

On 2026-12-02 21:40:04 (+08:00), production bad case `swe-31d26398caa9f2cc7fde` (session `b6940864-5473-40af-8480-45453d34ceb4`, title `[SWE-bench] astropy__astropy-14369 · unresolved`) entered `syncStatus=failed` with `lastError=BAD_CASE_SYNC_FAILED`; its last attempt was 23:02:30, the next retry is 00:02:30, `retryable=true`, and the Session is still unreadable.

The root cause is an incompatibility between `ReportUrlLocator`, introduced by #709 (deployed 12-02 01:38 +08:00), and the eval platform's signed `sessionUrlTemplate`:

- The eval platform (`Shadow-Azure/ai-eval-platform`, `backend/app/services/self_evolution.py#build_session_url_template`) always builds `{publicBase}/api/v1/self-evolution/sessions/{sessionId}?run=...&exp=...&sig=...`; the `sig` query parameter is the download grant and is valid for 7 days. The harness ingest (`BadCaseSessionSource`) rejects only userinfo and fragments, so a query-bearing template is stored successfully.
- On the root's first claim, `latest_report_source` selects the report source and freezes `source_snapshot`; `_sync_root` fetches the envelope successfully, then calls `_locator_for` in the `_payload_from_info` argument list to build a `ReportUrlLocator`. `_require_template` in `payload_store.py` rejects `urlsplit(rendered).query` and raises `pydantic.ValidationError`.
- `bad_case_sync.py#_stable_error` maps only `AppError` / `UnsupportedTraceRuntime` to stable codes; every other exception falls back to `BAD_CASE_SYNC_FAILED`, which is not in `_NON_RETRYABLE_ERRORS`, so the root retries hourly forever. The exception happens before `write_local_payloads`, so no payload row is written and no replay error is recorded.
- The deployed global session-query / bad-case provider is not configured: 21 `not_scored` cases remain `SESSION_QUERY_UNAVAILABLE` across several restarts that day. This root can only use the report source, so after #709 every new report carrying a signed `sessionSource` fails deterministically; this case is the first new report after deployment and the only `failed` one.

A local reproduction with uv + pydantic on the same template returns `ValidationError: Value error, template must be a credential-free http(s) URL`.

The requester decided to use Plan A first: relax `ReportUrlLocator` to accept the query so report-sourced roots from the platform sync again. Plan B (write no row-level locator for report templates and fall back to `bad_case_root_sync.source_snapshot` on refetch) is a larger change and is deferred.

## Goals

- `ReportUrlLocator` accepts the eval platform's signed template (`.../{sessionId}?run=&exp=&sig=`) while still rejecting userinfo, `token`/`authorization`/`headers` fields, and non-http(s) templates.
- New report-sourced bad cases (root plus every subagent) finish syncing and become `ready`; after this issue deploys, `swe-31d26398caa9f2cc7fde` recovers.
- Model and parsing tests cover query-bearing signed templates to prevent regressions; `source_locator` read/write round-trips preserve the query.
- Update the #709 Agent Note (both languages) and any design text that states "locators never contain a signed query string", recording this trade-off.

## Design authority

- [16 bad-case sync source factory](../../../plans/fullstack-design/16-bad-case-sync-source-factory.md): report sources freeze the snapshot on first claim; `_locator_for` derives the locator by kind.
- [11 bad-case session sync](../../../plans/fullstack-design/11-bad-case-session-sync.md): report source selection, retry ladder, and root-sync state.
- [05 API design §sessionSource](../../../plans/fullstack-design/05-api-design.md): `sessionSource` authorization is the template's own short-lived signature; the body accepts no headers/token.
- Agent Note [`2026-12-01-payload-source-locator-store`](../../notes/implemented/feature/2026-12-01-payload-source-locator-store.en.md): this issue changes its "locators never contain a signed query string" decision.
- External writer: `Shadow-Azure/ai-eval-platform` `backend/app/services/self_evolution.py#build_session_url_template`.
- Upstream issues: [#703](https://github.com/Shadow-Azure/harness-evolution/issues/703) (locator and PayloadStore), [#709](https://github.com/Shadow-Azure/harness-evolution/pull/709) (implementation).

## Implementation

- `apps/api/app/service/acquisition/payload_store.py`: remove the `urlsplit(rendered).query` rejection from `ReportUrlLocator._require_template`; keep the `http_origin`, userinfo, exactly-one-`{sessionId}`, and ≤2048 checks. Preserve the query verbatim without decoding or rewriting it.
- `apps/api/tests/bugfix-86-payload-source-locator-store/test_source_locator.py`: replace the "report_url with a query is rejected" assertion with "the eval platform's signed template is accepted", and assert that `parse_source_locator(locator.model_dump(...))` round-trips the full query; keep the rejection cases for token/headers, userinfo, non-http(s), and a missing placeholder.
- `apps/api/tests/m9-07-report-session-source/` (or `m6-15-bad-case-session-sync/`): add a sync case whose report snapshot carries a signed query, asserting `_locator_for` returns a `ReportUrlLocator`, the payload row's `source_locator.template` matches the frozen snapshot, and the root no longer raises `BAD_CASE_SYNC_FAILED`.
- Agent Note `2026-12-01-payload-source-locator-store`, both languages: record in Decision that `report_url` may carry a signed query while token/headers stay rejected; mark "reject every signed query string" in Alternatives as the old decision this issue overturns; note in Consequences that the signature is stored per payload row, expires after 7 days, and that Plan B remains to be evaluated.
- If `plans/fullstack-design/16` or `05` still contains a hard "locators contain no query" statement, change it to "report_url may carry the template's own short-lived signature; other locators still reject query strings".

## Implementation steps

1. Add the three issue files and run `pnpm flow:sync` to backfill the GitHub number.
2. Change `ReportUrlLocator` validation and its tests; make the model/parsing cases pass first.
3. Add the report-source sync case with a signed query, covering `_locator_for` and the payload write.
4. Update the Agent Note in both languages and the related design docs; run `pnpm record:i18n`.
5. Run the API, flow, and docs gates; after release, re-verify this case and one new report.

## Dependencies and boundary

- Depends on: bugfix-86 (#709's locator and PayloadStore implementation).
- Only relax the `report_url` query check and add tests/docs; do not change the constraints of `SessionQueryLocator`, `TrajectoryApiLocator`, or `LocalFileLocator`.
- Do not change the platform signature format, TTL, or report fetch protocol; do not change the root-sync retry ladder or stable-code mapping.
- Non-goals for this issue: Plan B, mapping locator validation errors to a stable code, and backfilling historical failed rows.

## Verification

```sh
pnpm test:api -- tests/bugfix-86-payload-source-locator-store/test_source_locator.py tests/m9-07-report-session-source tests/m6-15-bad-case-session-sync
pnpm lint:api
pnpm typecheck:api
pnpm verify:flow
pnpm lint:docs
```

- The new signed-template cases pass; the old "reject query" case is replaced or removed; existing locator/sync cases stay green.
- `pnpm verify:flow` passes and the Note's bilingual pair hash matches.
- After production deploy: `GET /api/bad-cases/swe-31d26398caa9f2cc7fde` returns ready/sessionReady=true (or ready after one sync trigger); `GET /api/sessions/b6940864-5473-40af-8480-45453d34ceb4/tree` returns 200; a new report-sourced bad case no longer shows `BAD_CASE_SYNC_FAILED`.

## Acceptance

- [ ] `ReportUrlLocator` accepts the eval platform's template and round-trips `?run=&exp=&sig=`.
- [ ] userinfo, token/headers, non-http(s), and a missing `{sessionId}` are still rejected.
- [ ] The report-source sync case with a signed query covers `_locator_for` and the payload write, and no longer raises `BAD_CASE_SYNC_FAILED`.
- [ ] Production `swe-31d26398caa9f2cc7fde` is readable and `badCaseSync` no longer reports that case as failed; one new report also succeeds.
- [ ] The Agent Note and related design docs are updated, the bilingual pair passes, and the flow gates are green.

## Gates and CI

- `pnpm test:api -- ...`, `pnpm lint:api`, `pnpm typecheck:api`
- `pnpm verify:flow`, `pnpm lint:docs`, `pnpm record:i18n -- ...`
- CI must run the tests; coverage must stay at or above 80%.

## Non-goals

- Do not implement Plan B (root-snapshot fallback) or change the locator storage granularity in this issue.
- Do not change the signature TTL, the platform download protocol, ingest validation, or the retry ladder.
- Do not repair historical failed rows; the existing retry or a re-report recovers them after deployment.
- Do not add UI or error-code presentation changes.
