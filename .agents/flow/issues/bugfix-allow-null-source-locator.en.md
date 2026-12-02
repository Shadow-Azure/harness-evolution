# Allow NULL source_locator in migration 0041 without blocking the column drop

English | [中文](bugfix-allow-null-source-locator.md)

```yaml flow
kind: issue
id: bugfix-93
milestone: bugfix
depends:
  - bugfix-88
priority: P2
status: in-progress
scope:
  - apps/api/**
  - .agents/**
  - docs/**
adr:
  - ../../notes/implemented/architecture/2026-12-02-payload-column-offload.md
github:
  number: 718
  url: https://github.com/Shadow-Azure/harness-evolution/issues/718
```

## Background

#701's `0041_drop_trajectory_payload` required the whole table to have `source_locator IS NOT NULL` before dropping `trajectory_payloads.payload`, otherwise it raised `RuntimeError("run backfill-locators first")`. Historical data does contain rows that backfill cannot cover or cannot reach (source records that do not satisfy the derivation, or a backfill that was never or cannot be run), leaving `source_locator` NULL. Those rows make the migration fail forever, leaving the database on 0040 and the `payload` column in place.

The requester confirmed that `source_locator` may stay NULL and that the migration must not be blocked by such rows; those rows give up payload refetching and reads fall back to the existing `unresolved` semantics, raising `PAYLOAD_LOCATOR_UNRESOLVED`.

## Goals

- 0041 still drops the `payload` column when `source_locator IS NULL` rows exist, and no longer raises.
- NULL rows stay NULL; the migration writes no fabricated locator and performs no backfill.
- Tests, the Agent Note and the deployment-order wording match the new behavior.
- The idempotent short-circuits for a missing table/column and the downgrade path stay unchanged.

## Design authority

- [06 §3.0 `trajectory_payloads`](../../../plans/fullstack-design/06-database-design.md): index-table boundary; raw payloads are refetched from upstream by locator.
- Agent Note [`2026-12-02-payload-column-offload`](../../notes/implemented/architecture/2026-12-02-payload-column-offload.en.md): the drop decision and rollback path.
- GitHub issue [#701](https://github.com/Shadow-Azure/harness-evolution/issues/701): the original implementation scope for the drop and the backfill order.

## Implementation

**Migration `apps/api/alembic/versions/0041_drop_trajectory_payload.py`**: remove the `SELECT COUNT(*) … WHERE source_locator IS NULL` check and its `RuntimeError`; keep the idempotent short-circuits for a missing table and an already-dropped `payload` column, and leave the dual-dialect drop unchanged.

**Test `apps/api/tests/test_database.py`**: replace `test_drop_payload_migration_requires_backfilled_locators` with a case that proves the migration succeeds with a NULL locator — insert one NULL-locator row and one backfilled row, upgrade to 0041, then assert the `payload` column is gone, the NULL row is still NULL, and the version is `0041`.

**Agent Note `2026-12-02-payload-column-offload` (both languages as a pair)**: drop the precondition from the Decision section and record the NULL boundary and its cost; move the precondition into Alternatives considered with the reason it was rejected; change Consequences from "backfill is mandatory before upgrading" to "backfill only decides whether historical rows keep refetching".

**Other**: find and fix comments such as the one in `test_runtime_migration.py` that still describe "backfill, then migrate" as a hard order.

## Implementation steps

1. Create this issue's three-file set and backfill the GitHub number through `pnpm flow:sync`.
2. Change migration 0041 and the `test_database.py` case.
3. Update the Agent Note on both sides and the related comments.
4. Run the migration test, API lint/typecheck, `pnpm verify:flow`, and `pnpm lint:docs`.

## Dependencies and boundary

- Depends on: bugfix-88 (the drop implementation from #701).
- Only the admission condition and its wording change; the 0040 column definition and the `backfill_source_locators` semantics stay the same.
- Non-goals: restore payloads for rows that cannot be backfilled; run a backfill inside the migration.

## Verification

```sh
cd apps/api && .venv/bin/python -m pytest tests/test_database.py -k drop_payload_migration -m "not mysql"
pnpm lint:api
pnpm typecheck:api
pnpm verify:flow
pnpm lint:docs
```

- The migration test passes: 0041 upgrades successfully with NULL-locator rows present, drops `payload`, and leaves `source_locator` NULL.
- Lint, typecheck and the flow/doc gates report no errors.

## Acceptance

- A database containing `source_locator IS NULL` rows upgrades from 0040 to 0041 normally; the migration no longer raises `RuntimeError`.
- After the migration NULL rows are still NULL; the read path uses the existing `unresolved` semantics and no fabricated locator appears.
- The missing-table/missing-column short-circuits and the downgrade path behave as before, and the version assertion stays `0041`.
- The Agent Note matches the new behavior on both sides and passes the pairing gate.

## Gates and CI

- `pnpm verify:flow`: issue number, dependency, body contract and the PR `(#N)` linkage.
- `pnpm lint:api` / `pnpm typecheck:api`: static checks for the migration and test.
- `pnpm test:db` (SQLite `not mysql`): the 0041 migration case.
- `pnpm lint:docs`: Agent Note skeleton, bilingual pairing and word budget.

## Non-goals

- Do not backfill underivable historical locators, and do not fetch data inside the migration.
- Do not keep the `payload` column or store a local raw copy for NULL rows.
- Do not change the backfill endpoint's auth, response shape or `unresolved` semantics.
