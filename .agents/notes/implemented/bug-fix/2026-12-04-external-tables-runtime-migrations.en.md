# Agent Note: Runtime migrations tolerate absent external tables

Status: implemented

English | [中文](2026-12-04-external-tables-runtime-migrations.md)

## Problem

`bad_cases`, `probe_reports`, and `bad_case_analysis` are created by their external owner or an explicit fixture bootstrap. Application-startup migrations run with `bootstrap_external_tables=False`, so those tables do not exist yet on an empty MySQL database. Revision 0006 creates `probe_cluster_probes` with an unconditional `probe_reports.probe_id` foreign key, and revision 0034 creates `workspace_bad_cases` with an unconditional `bad_cases.bad_case_id` foreign key. MySQL validates referenced tables at CREATE TABLE time, so the upgrade fails. SQLite does not validate DDL foreign keys, so development and unit tests stayed green; the release script runs bare Alembic with the default True and creates the external tables, which hid the runtime-path gap.

## Decision

Every cross-external-table foreign key in runtime migrations is created conditionally with `inspect(connection).has_table(...)`: when the external table exists the foreign key is kept; when it is absent only the membership/association table, columns, and indexes are created, and the chain still reaches head. Revisions 0006 and 0034 follow this pattern, matching revision 0020's existing candidate-table foreign keys. The MySQL empty-database gate in `test:db:mysql` runs the `bootstrap_external_tables=False` and default/True migration paths in separate processes and asserts the head revision, external-table presence, and foreign-key presence.

## Alternatives considered

Creating the three external tables automatically at runtime: this violates external-table ownership and makes this service the owner of an external schema. Requiring the external tables to exist before migrations: it couples fresh MySQL initialization to the external system's provisioning order, so an empty database cannot bootstrap itself. Fixing only revision 0006: the gate immediately surfaced revision 0034 as the next failure, so fixing one foreign key is insufficient. Adding assertions only on SQLite: SQLite does not validate DDL foreign keys and cannot guard the MySQL failure mode.

## Consequences

- When the external tables are absent, `probe_cluster_probes` and `workspace_bad_cases` carry no corresponding foreign keys, and those foreign keys are never added later; the external table owner becomes responsible for referential integrity once data is connected, and external reads already degrade on contract drift.
- Behavior is unchanged when the external tables exist and existing databases need no backfill; only fresh databases that have not yet applied these revisions are affected.
- Any migration that references an external table unconditionally again is stopped by the `test:db:mysql` empty-database gate.
- The release script still creates the three external tables; whether the release path should also pass False is a separate decision outside this note.
- Migration entry points (application startup/fixture False and the release script's default True) and recovery after a MySQL failure halfway through 0006 are in [Deployment · external-table migration entry points and recovery](../../../../docs/deployment.en.md#external-table-migration-entry-points-and-recovery).
