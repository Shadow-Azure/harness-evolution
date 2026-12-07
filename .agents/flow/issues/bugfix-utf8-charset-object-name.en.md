# Charset-independent exact object-name matching and MySQL charset gates

English | [中文](bugfix-utf8-charset-object-name.md)

```yaml flow
kind: issue
id: bugfix-124
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/**
  - scripts/**
  - docs/**
  - plans/**
  - .agents/**
adr: [../../notes/implemented/bug-fix/2026-12-07-utf8-charset-name-matching.md]
github:
  number: 810
  url: https://github.com/Shadow-Azure/harness-evolution/issues/810
```

## Background

The production MySQL 5.7 uses `utf8` (utf8mb3) databases and tables while the test environment uses utf8mb4, and the same object-name queries must run on both character sets. `candidate_sources.py` and `potential.py` pin the object-name column to an utf8mb4 binary collation: a utf8mb3 column cannot take a collation of another character set, so MySQL fails with 1253 on candidate-source counts and reports, source validation when saving candidate rules, bad-case source filtering, and potential-case plus attribution event matching. Migrations do not declare a table charset, so tables inherit the database default; the `charset=utf8mb4` in the connection URL is only the client charset, not a database requirement. #801 removed the 0900 collation but did not address the charset binding.

## Goals

- Object-name queries run on utf8mb3 and utf8mb4 tables without 1253/1273.
- Exact semantics are unchanged: case, accents and trailing spaces stay distinct, and results stay strings.
- No database or table migration, no change to external table ownership, no schema or API change.
- utf8mb3 joins the MySQL 5.7/8.4 CI cases plus static and compile-time gates.
- Documentation states the charset support matrix and the utf8mb3 4-byte limit.

## Design authority

- [06 §1 Storage strategy and cross-dialect rules](../../../plans/fullstack-design/06-database-design.md#1-存储策略与跨库约定): MySQL primary, SQLite test, dialect differences stay in repositories.
- [04 §4.1 Goals and boundary](../../../plans/fullstack-design/04-backend-architecture.md#41-目标与边界): business code depends only on `db/crud/` and `Database`.
- [09 §R8 Test strategy](../../../plans/fullstack-design/09-review-guide.md): SQLite/MySQL dual-dialect gates.
- [docs/deployment.md](https://github.com/Shadow-Azure/harness-evolution/blob/main/docs/deployment.md): deployment prerequisites and troubleshooting need the charset matrix.

## Implementation

1. Add `db/crud/name_match.py`: `binary_key` turns the column into a grouping and ordering key, `name_equals` compares both the column and the value as bytes; SQLite keeps the plain column.
2. `candidate_sources.py`: the source filter uses `name_equals`; `validate_sources` groups by bytes, takes `MIN` and compares exact sets in Python; `counts` uses `MIN(object_name)` with the same byte grouping and ordering.
3. `potential.py`: `exact_name` uses `name_equals` instead of a collation on the bare column.
4. Tests: create temporary utf8mb3 and utf8mb4 databases on MySQL, migrate them and cover the four entry points plus case, accents, trailing spaces, Chinese and the return type.
5. Gates: extend the static scan to `app/` and `alembic/` (case-insensitive) and reject charset-bound collations; add a compile-time assertion that the generated SQL contains `CAST(... AS BINARY)` and binds the value as text.
6. CI and docs: `test:db:mysql` collects the new cases; the deployment and design docs gain the charset support matrix.

## Implementation steps

1. Write the helper and the compile-time assertions.
2. Replace the four entry points while keeping return types and ordering.
3. Write the dual-charset integration tests.
4. Extend the static gate and the `test:db:mysql` collection surface.
5. Update the docs and the Agent Note.
6. Run `pnpm test:api`, `pnpm test:db`, `pnpm test:db:mysql`, `pnpm verify:docs`, `pnpm verify:flow`, `pnpm test:gates`.
7. Open the PR and verify on the 5.7/8.4 lanes.

## Dependencies and boundary

- Dependencies: none; #801 already provides the 5.7 window-function and 0900 fixes.
- Boundary: the name-matching expressions in `db/crud/`, their tests, the CI collection surface, docs and the Agent Note; no schema, migration, API/OpenAPI, frontend or external-table ownership change.
- Non-goals: no MySQL 5.6 or MariaDB support; no automatic charset migration of production; no promise that utf8mb3 stores 4-byte characters.

## Verification

```sh
HE_DB_DIALECT=mysql HE_DB_URL='mysql+asyncmy://root:harness-test@127.0.0.1:3306/harness_evolution_test?charset=utf8mb4' HE_REQUIRE_MYSQL=1 pnpm test:db:mysql
cd apps/api && uv run pytest tests/bugfix-810-utf8-charset -q
pnpm test:api && pnpm verify:flow && pnpm verify:docs
```

- Expected: neither charset reports 1253/1273; `Foo`/`foo`, `café`/`cafe` and `a`/`a ` match separately; results are strings; SQLite and 8.4 do not regress.

## Acceptance

- The 5.7 utf8mb3 and utf8mb4 temporary databases both migrate and pass the four entry points.
- The exact semantics are locked by tests; they fail when the byte comparison is removed.
- The static and compile gates are green here and red when a charset-bound collation returns.
- Docs state the support matrix, the 4-byte limit and the current-state check commands.

## Gates and CI

- `pnpm test:db:mysql` (5.7 + 8.4 with the dual-charset cases), `pnpm test:api`, `pnpm test:gates`.
- `pnpm verify:flow`, `pnpm verify:docs`, `pnpm lint:api`, `pnpm typecheck:api`.

## Non-goals

- No conversion of the production database or external tables, and no data migration script.
- No change to API fields, pagination or ordering semantics.
