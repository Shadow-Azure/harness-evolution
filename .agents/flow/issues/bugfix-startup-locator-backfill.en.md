This is by an automated agent, not a human.

# Backfill missing trace source locators on startup so legacy bad cases attribute again

English | [中文](bugfix-startup-locator-backfill.md)

```yaml flow
kind: issue
id: bugfix-101
milestone: bugfix
depends:
  - bugfix-86
  - bugfix-93
priority: P2
status: in-progress
scope:
  - apps/api/app/main.py
  - apps/api/tests/**
  - .agents/flow/**
  - .agents/notes/**
  - docs/**
  - plans/**
adr: []
github:
  number: 769
  url: https://github.com/Shadow-Azure/harness-evolution/issues/769
```

## Background

After the 0040/0041 upgrades (#701/#718), `trajectory_payloads` keeps only index rows plus `source_locator`; raw bytes are always refetched through the locator. 0040 adds a nullable column and 0041 drops the payload column while tolerating NULL locators, and the deploy-order note labels the backfill "optional": after the production upgrade nobody called the administrator endpoint `POST /api/acquisition/backfill-locators`. Every bad case synced before the upgrade therefore keeps a NULL row locator, the read path parses it as `unresolved`, `get_root` raises `PAYLOAD_LOCATOR_UNRESOLVED`, and attribution skips the case via `AttributionEvidenceUnavailable` — the reporter's symptom is "after the 0040/0041 database upgrade, old bad cases cannot be attributed because the trace acquisition method is NULL".

The backfill capability itself already exists and is idempotent (`backfill_source_locators`): for `http_api` rows whose locator is NULL, a global sync origin (`bad_case_root_sync.source_snapshot` NULL or `{"kind":"global"}`, `bad_cases.session_source` empty) automatically yields a `session_query{baseUrl, sessionId}` locator once `HE_SESSION_QUERY_BASE_URL` derives a bare origin (`payload_store._locator_for_backfill`). What is missing is the trigger: an endpoint that only fires when an administrator remembers it is exactly the failure mode that happened — the upgrade window left legacy rows unhealed and attribution permanently skipped.

## Analysis and root cause

1. Read path: `UpstreamPayloadStore._row_locator` parses NULL into `UnresolvedLocator` and `_refetch` raises `PAYLOAD_LOCATOR_UNRESOLVED` (`apps/api/app/service/acquisition/payload_store.py:412`); the code is in `local_attribution.EVIDENCE_UNAVAILABLE_CODES`, so attribution records a skip and retries later — but the retry never heals until the locator is backfilled.
2. Write path: the `backfill_source_locators` selection covers `source_locator IS NULL OR source_type='http_api'`; global or empty snapshots fall into the origin branch and write `session_query` locators; reruns are idempotent and upgrade earlier `unresolved` rows once configuration lands.
3. Trigger path: the administrator endpoint is the only caller — neither the migration, nor startup, nor any scheduler triggers it (`apps/api/tests/m9-06-runtime-parser-factory/test_runtime_migration.py:115` labels the backfill optional in the deploy order); the 2026-12-01 Agent Note rejected startup automation citing "silent wrong-source writes under config drift".
4. Root cause: the only backfill entry point is manual, while the gap it fixes is created precisely when nobody operates during an upgrade; an optional step that nobody performs leaves legacy rows unattributable forever.

## Goals

- Deployments with `HE_SESSION_QUERY_BASE_URL` configured complete one idempotent backfill pass at application startup: legacy NULL-locator `http_api` rows become `session_query` without anyone remembering the endpoint.
- A backfill failure must not block startup or set `database_start_error`; it logs a structured warning only, and success logs the `{updated, unresolved, skipped}` counts to keep the operation auditable.
- With the URL unset or not derivable to a bare origin, startup writes nothing; the manual endpoint keeps its semantics as the `unresolved→session_query` upgrade channel.

## Design authority

- [11 bad-case session sync](../../../plans/fullstack-design/11-bad-case-session-sync.md): root source selection, frozen snapshots, and the "report first, global fallback" source semantics.
- [16 bad-case sync source factory](../../../plans/fullstack-design/16-bad-case-sync-source-factory.md): the global line switch and `_locator_for` locator derivation.
- [payload locator and PayloadStore Agent Note](../../notes/implemented/feature/2026-12-01-payload-source-locator-store.en.md): locator kinds, backfill idempotency, and the previously rejected "no startup automation" decision — this issue overturns that rejection and records the new rationale.
- Upstream: #701/#713 (locators and on-demand refetch), #718 (0041 tolerates NULL locators), #759 (report_url refetch dispatch; this issue only handles legacy NULL rows).

## Implementation

- `main.py` adds a startup phase `locator-backfill` right after migrations: when `http_origin(HE_SESSION_QUERY_BASE_URL)` derives an origin it calls `backfill_source_locators` once, logging `locator.backfill` (with `{updated, unresolved, skipped}`) on success and a warning (event `locator.backfill_failed`) before continuing startup on failure.
- The guard lives only at application composition (`main.py`); service-layer derivation rules, locator format, and the manual endpoint stay untouched.
- Tests (`apps/api/tests/bugfix-101-startup-locator-backfill/`), three composition cases: seeded NULL-locator `http_api` rows plus a configured URL → rows become `session_query` after entering the lifespan; without the URL → rows stay NULL; a monkeypatched raising backfill → startup completes with `database_start_error is None`.
- Agent Note update for the payload locator entry: rewrite the rejected "no startup automation" alternative into the current decision (startup tick trigger plus the retained manual endpoint), in both languages with the pairing re-recorded; `architecture.md` stays within budget and the note carries the status quo.

## Implementation steps

1. Add the startup phase, origin guard, and non-blocking error handling in `main.py`.
2. Add the three composition tests and keep the existing backfill/migration cases green.
3. Update the Agent Note (overturn the rejected alternative, record the deployment facts and new rationale), in both languages with the pairing re-recorded.
4. Re-record affected translation pairs with `pnpm record:i18n`.
5. Run local gates, submit the PR, and wait for CI to pass.

## Dependencies and boundary

- Depends on: bugfix-86 (locator store and idempotent backfill), bugfix-93 (0041 tolerates NULL locators).
- Only the startup trigger and its guard are added; `backfill_source_locators` derivation rules, the locator union, and the 0040/0041 migrations stay unchanged.
- Non-goals: routing `session_query` refetch around the bad-case sync source factory (the `HE_BAD_CASE_SYNC_PROVIDER` dependency is a separate issue); rebuilding lost payload index rows; changing attribution error codes or UI.

## Verification

```sh
pnpm test:api -- tests/bugfix-101-startup-locator-backfill
pnpm test:api -- tests/bugfix-86-payload-source-locator-store
pnpm lint:api
pnpm typecheck:api
pnpm verify:flow
pnpm lint:docs
```

- The three composition tests prove "NULL→session_query", "no URL writes nothing", and "backfill failure does not block startup".
- Existing `tests/bugfix-86-payload-source-locator-store` cases stay green, proving the endpoint semantics are unchanged.
- After deployment, trigger attribution for any legacy bad case; `evidenceSkipReasons` no longer contains `PAYLOAD_LOCATOR_UNRESOLVED`.

## Acceptance

- [ ] With `HE_SESSION_QUERY_BASE_URL` configured, one application startup completes the legacy backfill and a second startup is idempotent (`updated=0`).
- [ ] Without the URL configured, startup rewrites no rows.
- [ ] A backfill failure produces only a warning log and the application still becomes ready.
- [ ] Legacy bad case attribution no longer shows `PAYLOAD_LOCATOR_UNRESOLVED`; the issue closes after the reporter confirms.

## Gates and CI

- `pnpm test:api -- tests/bugfix-101-startup-locator-backfill tests/bugfix-86-payload-source-locator-store`, `pnpm lint:api`, `pnpm typecheck:api`
- `pnpm verify:flow`, `pnpm lint:docs`
- CI must run the tests and keep coverage at 80% or above.

## Non-goals

- No changes to locator derivation rules, storage format, the 0040/0041 migrations, or the manual endpoint contract.
- No handling of the `session_query` refetch availability dependency on `HE_BAD_CASE_SYNC_PROVIDER` (separate issue).
- No data recovery for lost payload index rows.
- No new or adjusted UI copy or error-code display.
