This is by an automated agent, not a human.

# Attribution evidence refetch routes report_url to an unconfigured global source

English | [中文](bugfix-attribution-report-locator-refetch.md)

```yaml flow
kind: issue
id: bugfix-97
milestone: bugfix
depends:
  - bugfix-86
priority: P2
status: in-progress
scope:
  - apps/api/app/main.py
  - apps/api/app/service/acquisition/**
  - apps/api/tests/**
  - .agents/flow/**
  - .agents/notes/**
  - docs/**
  - plans/**
  - reports/**
adr:
  - ../../notes/implemented/feature/2026-12-01-payload-source-locator-store.md
github:
  number: 759
  url: https://github.com/Shadow-Azure/harness-evolution/issues/759
```

## Background

The run `01M8WVAZ2NQ08FX77S6W0Q4VVM` (workspace `01M7KJ05ENF9784GPBDV544VB0`) started at 2026-12-03 10:22 (+08:00) shows "evidence unavailable (Session query unavailable 2)" at attribution step 4: both potential bad cases were skipped, no attribution report was produced, and nothing entered clustering. The observation of attribution job `01M8WVAZC0CADAGF4B15VZ8R2T` (source=prepare, status=completed, progress=1.0) is:

```json
{
  "total": 2,
  "completed": 2,
  "failed": 0,
  "evidenceSkipped": 2,
  "evidenceSkipReasons": {"SESSION_QUERY_UNAVAILABLE": 2},
  "evidenceSkips": [
    {
      "badCaseId": "swe-ba7af8b8c52626e231f9",
      "reason": "SESSION_QUERY_UNAVAILABLE",
      "detail": "bad-case sync source is not configured"
    },
    {
      "badCaseId": "swe-31d26398caa9f2cc7fde",
      "reason": "SESSION_QUERY_UNAVAILABLE",
      "detail": "bad-case sync source is not configured"
    }
  ]
}
```

Both sessions (`bd909e9a-80d3-4a69-bf60-c7563cfdd38f` and `b6940864-5473-40af-8480-45453d34ceb4`) were reported after the #749 fix: root sync succeeded and `GET /api/sessions/{id}/tree` is readable; only the attribution-time payload refetch fails. The deployment has no `HE_BAD_CASE_SYNC_PROVIDER`, yet these roots synced successfully, which means they came from the report source shipped with the report (a signed `sessionUrlTemplate`), not from the global source.

## Analysis and root cause

1. Reading the run, `/attribution-jobs`, `/steps/sessions` and `/steps/potential` from the production admin shows both skips with `reason=SESSION_QUERY_UNAVAILABLE` and `detail=bad-case sync source is not configured`; both Session trees exist with status `partial`, ruling out "sync did not finish" and "normalized tree is missing".
2. The message comes from `GlobalSessionFetcher.fetch` (`apps/api/app/service/acquisition/bad_case_sync.py:103`), which raises `SESSION_QUERY_UNAVAILABLE` + `bad-case sync source is not configured` when `source is None`. That code is in `local_attribution.EVIDENCE_UNAVAILABLE_CODES` (`apps/api/app/service/evolution/local_attribution.py:65`), so it is recorded as a skip and rendered by `StepAttribution.vue:64` as "Session query unavailable".
3. The refetch path is `_session_evidence` → `PayloadStore.get_root` (`local_attribution.py:367`) → `UpstreamPayloadStore._refetch_session` (`apps/api/app/service/acquisition/payload_store.py:457`). The `ReportUrlLocator` branch passes `snapshot.kind="report"` and the template to `self._session_fetcher.fetch`; production wires it to `GlobalSessionFetcher(resolved_bad_case_sync_source)` (`apps/api/app/main.py:295`). `GlobalSessionFetcher` ignores `snapshot.kind` and only depends on the global source; with a `None` global source it fails immediately and the report template is never used.
4. Why the row locator is `report_url`: without a global source, `BadCaseRootSyncService._select_source` can only choose `report` for roots that have a report source, and `_locator_for` then writes `ReportUrlLocator` (`bad_case_sync.py:387`). The two sessions synced successfully and their trees are readable, proving they came from report sources whose row locator is the signed report URL.
5. Why tests missed it: `apps/api/tests/bugfix-86-payload-source-locator-store/test_upstream_payload_store.py:246` uses a test-only `_FallbackRecordingFetcher` that dispatches on `snapshot.kind`, covering the store's report branch; production `create_app` has no matching dispatcher, and no composition test asserts that the production store can refetch a report template while the global source is absent. PR #709 introduced the report/global dispatch contract in `_refetch_session`; PR #711 assembled the production store with only `GlobalSessionFetcher`, so #711 introduced the bug.

Root cause: the production `UpstreamPayloadStore` receives only the global `SessionFetcher`, while `_refetch_session`'s report branch expects a fetcher that dispatches on `snapshot.kind`. A `report_url` locator is therefore routed to the unconfigured global source, the attribution evidence fetch fails on its first hop, and every bad case from the newly reported sessions is skipped.

Reproduced locally with the real classes (`UpstreamPayloadStore(session_fetcher=GlobalSessionFetcher(None))` + `ReportUrlLocator`):

```text
PROD_WIRING_ERROR: SESSION_QUERY_UNAVAILABLE | bad-case sync source is not configured
FIXED_REPORT_PATH: {"ok":true} | report_calls: [('.../{sessionId}?run=r&exp=e&sig=s', 'bd909e9a-...', 'claude-code')]
GLOBAL_PATH_UNCHANGED: SESSION_QUERY_UNAVAILABLE | bad-case sync source is not configured
```

## Goals

- A newly reported report-source session can refetch its raw payload through `ReportUrlLocator.template` at attribution time and produce an attribution report, instead of being skipped because the global source is unconfigured.
- While the global source stays unconfigured, `SessionQueryLocator` keeps its existing `SESSION_QUERY_UNAVAILABLE` semantics and does not affect report sources.
- Production assembly and root sync share one snapshot-dispatch implementation, so test doubles and production wiring cannot drift apart again.

## Design authority

- [11 bad-case session sync](../../../plans/fullstack-design/11-bad-case-session-sync.md): per-root report source selection, frozen snapshots and the retry ladder.
- [16 bad-case sync source factory](../../../plans/fullstack-design/16-bad-case-sync-source-factory.md): `_select_source` / `_locator_for` and the global-line switch.
- [05 API design](../../../plans/fullstack-design/05-api-design.md): `sessionSource.sessionUrlTemplate` authorization comes from the template's short-lived signature.
- [payload locator and PayloadStore Agent Note](../../notes/implemented/feature/2026-12-01-payload-source-locator-store.en.md): locator kinds, refetch through PayloadStore and the #749 signed-query relaxation.
- Upstream: #703/#709 (locator and PayloadStore), #704/#711 (attribution evidence through PayloadStore), #749/#750 (signed report template).

## Implementation

- Add a `SessionFetcher` implementation in `bad_case_sync.py` (for example `FrozenSnapshotSessionFetcher`) that dispatches on `snapshot.kind`: `report` → `ReportSessionFetcher(report_source, snapshot.session_url_template)` (keeping the current error codes when the client or template is missing); anything else → `GlobalSessionFetcher(global_source)`.
- Switch `BadCaseRootSyncService._fetcher_for` to the same dispatcher; root-sync behavior is unchanged.
- In `main.py`, construct `UpstreamPayloadStore` with that dispatcher: `report_source=session_source_fetcher` (the always-constructed report client) and `global_source=resolved_bad_case_sync_source` (may be `None`).
- Tests: replace `_FallbackRecordingFetcher` in `test_upstream_payload_store.py` with the production dispatcher, and add a composition-level case: with `bad_case_sync_source=None` plus a report source, a `report_url` locator refetches successfully; in the same composition a `session_query` locator still returns `SESSION_QUERY_UNAVAILABLE`.
- Update the payload-locator Agent Note (both languages) to record that report_url refetch dispatches on the snapshot and does not depend on the global source.

Suggested implementation shape:

```python
@dataclass(frozen=True, slots=True)
class FrozenSnapshotSessionFetcher:
    report_source: SessionSourceFetcher | None
    global_source: BaseBadCaseSyncSource | None

    async def fetch(self, *, session_id, expected_parent_id, snapshot):
        if snapshot.kind == "report":
            if self.report_source is None:
                raise AppError(503, ErrorCode.SESSION_QUERY_UNAVAILABLE,
                               "session source client is not configured")
            if snapshot.session_url_template is None:
                raise AppError(502, ErrorCode.SESSION_SOURCE_INVALID_RESPONSE,
                               "root sync source snapshot has no session URL template")
            return await ReportSessionFetcher(
                self.report_source, snapshot.session_url_template
            ).fetch(session_id=session_id, expected_parent_id=expected_parent_id,
                    snapshot=snapshot)
        return await GlobalSessionFetcher(self.global_source).fetch(
            session_id=session_id, expected_parent_id=expected_parent_id, snapshot=snapshot)
```

## Implementation steps

1. Extract the snapshot-dispatching fetcher in `bad_case_sync.py` and reuse it from `BadCaseRootSyncService`.
2. Change the `UpstreamPayloadStore` assembly in `main.py` to inject the report client and the global source.
3. Update/add tests: the production dispatcher replaces the test-local dispatcher, plus a report_url refetch case with no global source.
4. Update the Agent Note and related design wording, then run `pnpm record:i18n`.
5. Run the gates; after deployment, retry attribution for `01M8WVAZ2NQ08FX77S6W0Q4VVM` or start a fresh run and confirm both cases produce reports.

## Dependencies and boundary

- Depends on bugfix-86 (locator and PayloadStore).
- Only fixes the report/global dispatch wiring and its tests; does not change locator storage, payload-column drop/backfill, or the report URL signature TTL.
- Non-goals: configuring a global provider in production as a long-term workaround (it would make report sources hit the global query service and bypass the report template); repairing historical `PAYLOAD_LOCATOR_UNRESOLVED` rows; changing UI copy.

## Verification

```sh
pnpm test:api -- tests/bugfix-86-payload-source-locator-store/test_upstream_payload_store.py tests/m9-07-report-session-source tests/m6-15-bad-case-session-sync
pnpm lint:api
pnpm typecheck:api
pnpm verify:flow
```

- The new composition case raises `SESSION_QUERY_UNAVAILABLE` / `bad-case sync source is not configured` before the fix and returns the report template's content after it.
- Existing report/global locator tests stay green; `session_query` keeps its previous error code when the global source is absent.
- Production check: `GET /api/workspaces/{wid}/evolution/runs/{runId}/attribution-jobs` no longer contains that skip, and each of the two bad cases has an attribution report.

## Acceptance

- [ ] With a `None` global source, attribution-time refetch of a `report_url` locator succeeds through `ReportUrlLocator.template`.
- [ ] Production `create_app` injects that dispatcher, and root sync and PayloadStore use the same dispatch logic.
- [ ] The test-local dispatcher is replaced by the production implementation, or a composition test covers production wiring directly.
- [ ] The `session_query` locator keeps its error code and message when the global source is absent.
- [ ] After deployment, both cases of run `01M8WVAZ2NQ08FX77S6W0Q4VVM` produce attribution reports and "Session query unavailable 2" no longer appears.

## Gates and CI

- `pnpm test:api -- ...`, `pnpm lint:api`, `pnpm typecheck:api`
- `pnpm verify:flow`, `pnpm lint:docs`
- CI must run tests and keep coverage at or above 80%.

## Non-goals

- Not changing the `trajectory_payloads` tiered storage, column drop or backfill plan (#701/#713).
- Not changing the eval platform's `sessionUrlTemplate` signature format, TTL or ingest validation.
- Not repairing the historical `PAYLOAD_LOCATOR_UNRESOLVED` rows (separate issue).
- Not adding or adjusting UI copy or error-code presentation.
