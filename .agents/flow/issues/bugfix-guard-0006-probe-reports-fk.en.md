# Revision 0006 unconditionally references external probe_reports, blocking empty MySQL upgrades

English | [中文](bugfix-guard-0006-probe-reports-fk.md)

```yaml flow
kind: issue
id: bugfix-109
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/**
  - tests/**
  - scripts/**
  - docs/**
  - plans/**
  - deploy/**
  - .agents/**
adr: []
github:
  number: 797
  url: https://github.com/Shadow-Azure/harness-evolution/issues/797
```

## Background

### Problem

On a fresh MySQL database, when migrations run through application startup or fixture seed, `bootstrap_external_tables=False` makes revision 0004 skip the three externally owned tables `bad_cases`, `probe_reports`, and `bad_case_analysis`. Revision 0006, however, still creates `probe_cluster_probes` with an unconditional `probe_id -> probe_reports.probe_id` foreign key. MySQL validates the referenced table at `CREATE TABLE` time and fails with `(1824, "Failed to open the referenced table 'probe_reports'")` (some versions or cases report errno 150); the upgrade stops at `0005 -> 0006`, and the last revision in the log is 0005.

MySQL DDL is not transactional: before the failure, 0006 has already created `evolution_runs` and `probe_clusters`, `alembic_version` remains 0005, and neither `probe_reports` nor `probe_cluster_probes` exists. Rerunning `alembic upgrade head` hits `(1050, "Table 'evolution_runs' already exists")` first and does not recover.

The same `bootstrap_external_tables=False` path succeeds on SQLite: SQLite does not validate foreign-key targets at `CREATE TABLE` time, so 0006 creates `probe_cluster_probes` with a dangling foreign key, and fixture seeding creates the three external tables afterwards. Development and seed default to SQLite, so the local suite never exposed the mismatch.

Production releases run `deploy/release.sh`, which invokes `alembic upgrade head` directly without setting `bootstrap_external_tables`; 0004 therefore uses its default value True and still creates the external tables. Production databases initialized through release.sh never hit the 0006 failure. In other words, the assumption that "production mode does not create external tables" only holds for the application-startup path; the release path has always created them, masking 0006's dependency on their presence.

### Impact

- Any fresh MySQL database initialized through the application-startup migration (`main.py` lifespan) or fixture seed fails at 0006 and cannot start the service.
- The failure is not retryable: the half-migrated state requires recreating the database or manually dropping the partial 0006 tables and provisioning the external tables before the upgrade can continue.
- The external-table ownership contract is inconsistent: runtime startup does not create these tables, the release script does, and 0006 assumes they always exist.
- The SQLite test lane and the MySQL production path diverge, so SQLite-only migration tests cannot catch cross-external-table foreign keys.

### Analysis

- Revision 0004 introduced the `bootstrap_external_tables` switch in `5d810ddb` (2026-10-26); the three external tables moved from unconditional to conditional creation (`apps/api/alembic/versions/0004_domain_fixtures.py:240`).
- Revision 0006 landed in `d0631a59` (2026-10-27) without an existence check on the `probe_cluster_probes` foreign key (`apps/api/alembic/versions/0006_evolution_state.py:172-176`).
- The production release script landed in `9cc6cd3e` (2026-11-09); its migration step is a bare `alembic` invocation (`deploy/release.sh:150`) that does not pass the switch, so 0004 defaults to True.
- Only the caller of `upgrade_database()` sets the switch (`apps/api/app/db/migrate.py:24,33`): application startup passes False (`apps/api/app/main.py:718-721`), fixture seed passes False (`apps/api/app/db/crud/fixtures.py:546`).
- Later revision 0020 guards every change to `probe_reports` with `_has_table`, confirming that absent external tables are an accepted runtime state. A static audit before implementation found only 0006; once the fresh-database gate continued past it, 0034's unconditional `workspace_bad_cases -> bad_cases` foreign key became the next failure, so this issue fixes both.
- The remaining audit of 0010/0014/0017/0020/0021/0022/0028a/0029/0032/0042 shows that their external-table column, index, and backfill work is guarded by `has_table`; 0006 and 0034 are the only unguarded cross-external-table foreign keys.
- Local reproduction on MySQL 8.4:
  - Empty database with `bootstrap_external_tables=False`: 0004 to 0005 succeed; 0005 to 0006 fails with 1824.
  - Empty database with a bare `alembic` invocation (no switch): succeeds through 0043; 0004 creates `probe_reports`.
  - Empty SQLite with False: succeeds through 0043; external tables are absent and `probe_cluster_probes` has a dangling foreign key.
  - Retrying the failed database: the revision stays at 0005 and the run fails with 1050 because `evolution_runs` already exists.

## Goals

- A fresh MySQL database upgrades to head with `bootstrap_external_tables=False` without requiring `probe_reports` to exist first.
- When the external tables exist, 0006 and 0034 still create the `probe_cluster_probes -> probe_reports` and `workspace_bad_cases -> bad_cases` foreign keys, preserving integrity for existing databases.
- Add a MySQL fresh-database migration gate so the "False plus empty database" combination runs in CI instead of being hidden by SQLite.
- Document external-table ownership, the difference between the two migration entry points, and recovery for already-failed environments.

## Design authority

- [04 §4.4 Switching steps](../../../plans/fullstack-design/04-backend-architecture.md#44-切换步骤调试--上线): startup `alembic upgrade head`, a single dual-dialect migration tree, and the MySQL CI lane.
- [06 §1.2 Switching and data migration](../../../plans/fullstack-design/06-database-design.md#12-切换与数据迁移): problem-side data is reloaded by an external system; migrations only maintain this service's structure.
- [06 §5.4 probe_cluster_probes](../../../plans/fullstack-design/06-database-design.md#54-probe_cluster_probes--簇--归因明细): the existing design links cluster members to `probe_reports.probe_id`.
- [06 §9 V2 migrations and backfill](../../../plans/fullstack-design/06-database-design.md#9-v2-迁移与回填): the boundary between historical migrations and fresh-database initialization.
- [docs/deployment.md Release and rollback](https://github.com/Shadow-Azure/harness-evolution/blob/main/docs/deployment.md#发布与回滚): the current release script runs `alembic upgrade head`.
- [External read-model boundary Agent Note](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/architecture/2026-10-26-external-read-models.md): the three external tables are created by their external owner or by an explicit fixture bootstrap; application startup migrations do not write them.

## Implementation

### 1. Conditional foreign keys in 0006 and 0034

- In 0006's `upgrade()`, use `sa.inspect(op.get_bind()).has_table("probe_reports")` to detect the external table, mirroring 0020's `_has_table` pattern.
- Append `fk_probe_cluster_probes_probe` to `probe_cluster_probes` only when `probe_reports` exists; otherwise create the table without that foreign key and keep the `ix_probe_cluster_probes_probe` index.
- Comment that a missing external table means the environment has not connected problem-side data yet; the membership table can still store probe ids, and referential integrity remains the external table owner's responsibility. This matches 0020's treatment of `evolution_run_candidates.probe_id`.
- Revision 0034's `workspace_bad_cases` follows the same `inspector.has_table("bad_cases")` pattern for its `bad_case_id -> bad_cases.bad_case_id` foreign key; the `workspace_id` foreign key, membership columns, and indexes stay unchanged.
- Editing a historical migration only affects databases that have not applied the corresponding revision; databases that already applied 0006/0034 keep the existing foreign keys and need no backfill or rerun.

### 2. MySQL fresh-database migration gate

- Add a `@pytest.mark.mysql` case in `apps/api/tests/test_database.py` (already collected by `test:db:mysql`):
  - Derive the same MySQL instance from `HE_DB_URL` and create a uniquely named temporary database (requires CREATE/DROP privileges; CI's root account has them, and local runs without privileges fail under `HE_REQUIRE_MYSQL=1` instead of skipping silently).
  - Run the real Alembic `upgrade head` in a separate process (the same migration chain as application startup and release; the separate process avoids asyncmy/event-loop differences inside the test process) with `bootstrap_external_tables=False`; assert `alembic_version = 0043`, the three external tables are absent, and `probe_cluster_probes` and `workspace_bad_cases` exist without foreign keys to the external tables.
  - On a second temporary database, run the default path (no switch, equivalent to the release script's bare alembic); assert the three external tables exist and both `probe_cluster_probes` and `workspace_bad_cases` have their foreign keys.
  - Drop the temporary databases, including on failure.
- The case must be red before the fix (0006 reports 1824) and green after; verify the gate by temporarily removing 0006's guard and seeing the test fail.
- Extend the existing SQLite case: the False path asserts `probe_cluster_probes` has no such foreign key, and the True path asserts it exists, preventing SQLite regressions.

### 3. Documentation and Agent Note

- Update `docs/deployment.md` and its English side with external-table ownership, the two migration entry points (release script versus application startup/fixture), fresh-database initialization guidance, and recovery for failed environments (recreate the database; do not bootstrap the external tables through the current ORM `create_all` before migrations).
- Add an Agent Note recording the decision that runtime migrations skip cross-external-table foreign keys when the external table is absent, and that a MySQL fresh-database gate guards this.
- Do not change the current behavior of `deploy/release.sh`; whether the release script should also pass False and leave table creation to the external owner is a separate decision.

## Implementation steps

1. Change `0006_evolution_state.py` and `0034_workspace_bad_case_labels.py` to build the foreign keys conditionally with `has_table`; keep the tables, indexes, and other constraints unchanged.
2. Add the MySQL fresh-database two-path migration test in `test_database.py` and ensure `test:db:mysql` runs it in CI.
3. Extend the SQLite migration test to cover both the present and absent foreign-key schemas.
4. Update `docs/deployment.md` and its English side plus an Agent Note; re-record i18n following the documentation rules.
5. Reproduce on MySQL 8.4 and SQLite locally, then rerun the focused gates.

## Dependencies and boundary

- Dependencies: none; reuse the existing `test:db:mysql` CI lane and MySQL service container.
- Boundary: only the 0006/0034 foreign-key guards, the migration gate, and documentation; do not change external-table schemas, external-table write boundaries, or release-script semantics.
- Already-failed databases are not repaired automatically; recovery steps go into the documentation for ops to apply per fresh or existing environment.
- The historical migration change only affects databases that have not applied 0006; upgraded databases need no backfill.

## Verification

```sh
pnpm test:db
pnpm test:db:mysql
pnpm test:api -- tests/test_database.py
pnpm verify:docs
pnpm verify:flow
```

- Empty MySQL with False: upgrades to 0043; the three external tables are absent; `probe_cluster_probes` and `workspace_bad_cases` exist without foreign keys to the external tables.
- Empty MySQL with default/True: upgrades to 0043; the three external tables exist; both the `probe_cluster_probes` and `workspace_bad_cases` foreign keys exist.
- Empty SQLite with False: upgrades to 0043; no external tables; no such foreign key; the existing fixture seed still creates the external tables after migrations.
- Negative gate check: temporarily remove 0006's or 0034's `has_table` guard; `pnpm test:db:mysql` must fail at the corresponding revision.
- A database that already applied 0006/0034: `alembic upgrade head` is a no-op and the foreign keys remain.

## Acceptance

- A fresh MySQL database upgrades to head through the application-startup path (False) without manual intervention.
- When the external tables exist, 0006 and 0034 still create their foreign keys; when they do not, the foreign keys are skipped but the membership/association tables and indexes remain.
- CI's MySQL lane covers the empty database plus False, and the case fails when the 0006 or 0034 guard is missing.
- The SQLite path and existing tests do not regress; fixture seed ordering is unchanged.
- Documentation explains the two migration entry points, external-table ownership, and failed-environment recovery without production credentials or data.

## Gates and CI

- `pnpm test:db` (SQLite migration and foreign-key assertions), `pnpm test:db:mysql` (empty-MySQL gate), `pnpm test:api` (migration-related regressions).
- `pnpm verify:docs` (bilingual pairing and links), `pnpm verify:flow` (issue triple and status).
- The CI `mysql` job already exists; no new service is needed. Add the case and ensure it does not skip under `HE_REQUIRE_MYSQL=1`.
- The gate is PR-level: any change that makes 0006 unconditionally reference external tables again turns the MySQL lane red.

## Non-goals

- Do not create `bad_cases`, `probe_reports`, or `bad_case_analysis` automatically at runtime; external tables remain owned by their external owner or explicit fixture bootstrap.
- Do not change external-table schemas, write boundaries, or contract checks.
- Do not automatically repair databases stuck at the half-migrated 0005 state; ops follows the documented recovery.
- Do not change in this issue whether `deploy/release.sh` creates external tables; that is a separate decision.
- Do not add a migration that backfills the foreign keys skipped by 0006/0034; open a separate issue if that becomes necessary.
