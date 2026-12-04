# Support MySQL 5.7: remove window functions and 0900 collation dependencies

English | [中文](bugfix-mysql57-window-function-compat.md)

```yaml flow
kind: issue
id: bugfix-113
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/**
  - .github/workflows/**
  - deploy/**
  - docs/**
  - .agents/**
  - plans/**
  - scripts/**
  - tests/**
adr: [../../notes/implemented/bug-fix/2026-12-04-mysql57-support.md]
github:
  number: 801
  url: https://github.com/Shadow-Azure/harness-evolution/issues/801
```

## Background

The requester needs the service to run on MySQL 5.7. Code-level verification confirms the problem: three runtime queries use `ROW_NUMBER() OVER` (`jobs.latest_interrupted`, `bad_cases.analysis_progress`, `attributions.latest_reports`), and two queries force `utf8mb4_0900_bin` on object names (`candidate_sources.py`, `potential.py`). Window functions fail directly on 5.7 with 1064; the 0900 collation does not exist on 5.7 (1273), so rewriting only the window functions would still break candidate-source and potential-case matching.

Impact: on 5.7 startup recovery fails and `/api/health` becomes 503; `analysis_progress` swallows the error as all zeros; potential-case and attribution-cache reads fail. The repository previously documented MySQL 8 as the production dialect and CI ran only 8.4, but the maintainer now explicitly chooses **MySQL 5.7 support**, so the “require 8.0.17+ and reject 5.7” Option B is not acceptable.

Root cause: runtime SQL used 8.0-only capabilities while the support matrix existed only in docs; SQLite tests and the 8.4 lane could not expose the 5.7 parse failure.

## Goals

- On MySQL 5.7, startup recovery, bad-case progress and attribution-cache reads no longer fail because of window functions or the 0900 collation.
- Preserve result ordering and semantics: latest-row selection, nulls, equal-timestamp tie-breaks, and workspace/object/version filters.
- Run CI on both MySQL 5.7 (positive path) and 8.4 (regression); document the minimum as 5.7+.
- Add a static gate so `ROW_NUMBER` or `utf8mb4_0900` cannot return.

## Design authority

- [06 §1 Storage strategy and cross-dialect rules](../../../plans/fullstack-design/06-database-design.md#1-存储策略与跨库约定): MySQL primary and SQLite test; this issue extends the production minimum to 5.7.
- [04 §4.1 Goals and boundaries](../../../plans/fullstack-design/04-backend-architecture.md#41-目标与边界): business code depends only on `db/crud/` and `Database`; SQL compatibility belongs to repositories.
- [01 §6 Deployment shape](../../../plans/fullstack-design/01-architecture.md#6-部署形态与扩展路径): single-instance MySQL deployment; the minimum version and CI must agree.
- [docs/deployment.md](https://github.com/Shadow-Azure/harness-evolution/blob/main/docs/deployment.md): deployment prerequisites and troubleshooting must say 5.7+.
- [09 §R8 Test strategy](../../../plans/fullstack-design/09-review-guide.md): SQLite/MySQL dual-dialect gates; extend the MySQL lane to a 5.7+8.4 matrix.
- Requester clarification on 2026-12-04: the target environment is MySQL 5.7 and must run, not be rejected at startup.

## Implementation

1. **`jobs.latest_interrupted` (`apps/api/app/db/crud/jobs.py`)**: replace `ROW_NUMBER` with a correlated `NOT EXISTS` anti-join selecting the newest row by `kind`, null-safe `ref_id` and `(created_at, id)`; keep the `status='interrupted'`, `cancel_requested=false` and `attempt < max_attempts` filters outside. This runs on SQLite and MySQL 5.7.
2. **`attributions.latest_reports` (`apps/api/app/db/crud/attributions.py`)**: query candidate rows inside the existing 500-case chunks and fold in Python by `coalesce(analyzed_at, created_at)` and `probe_id`; keep the result dictionary, Skill fallback text and conclusion unchanged.
3. **`bad_cases.analysis_progress` (`apps/api/app/db/crud/bad_cases.py`)**: run one JOIN query for case/verdict/updated_at/id and fold in Python by `verdict IS NULL`, `updated_at` and `id`, then count; keep workspace filters, legacy status mapping and the degradation boundary.
4. **Exact name matching (`candidate_sources.py`, `potential.py`)**: switch MySQL from `utf8mb4_0900_bin` to `utf8mb4_bin` and add a `CHAR_LENGTH` guard so 5.7's PAD SPACE cannot equate trailing spaces. `_name` remains for SELECT/GROUP/IN; SQLite is unchanged.
5. **CI and docs**: make the MySQL lane a `mysql:5.7` + `mysql:8.4` matrix; change the minimum in `docs/deployment.md`, `docs/architecture.md` and `plans/fullstack-design/01/04/06` to 5.7+; add an Agent Note for the decision and trade-offs.
6. **Static gate**: add a test scanning `app/` and rejecting `row_number(` and `utf8mb4_0900`.

## Implementation steps

1. Rewrite `latest_interrupted` as an anti-join.
2. Rewrite `latest_reports` and `analysis_progress` ordering as Python folds.
3. Replace both 0900 collation uses and add the length guard.
4. Add a MySQL 5.7 CI lane while keeping 8.4.
5. Update deployment/architecture/design docs and the Agent Note.
6. Run SQLite full tests, the 5.7/8.4 MySQL lanes, and `verify:flow`/`verify:docs`/`test:gates`.
7. Open the PR, run CI, pr-review and smoke test.

## Dependencies and boundary

- Dependency: the CI `mysql:5.7` service container; no external database purchase. No other prerequisite issue.
- Boundary: only the three queries, two name-matching expressions, the CI MySQL lane, docs/Note and the static gate. No schema, API/OpenAPI, frontend or external-table ownership changes.
- Non-goals: no MySQL 5.6, MariaDB or Aurora support; no attribution/candidate algorithm changes; no frontend UI changes; no 8.0.17 runtime guard.

## Verification

```sh
# SQLite and focused repository behavior
cd apps/api && uv run pytest tests/bugfix-113-mysql57 tests/attribution/test_binding_retries.py tests/workspaces/test_scope_associations.py tests/m6-16-bad-case-catalog-sync/test_catalog_sync_repository.py tests/bugfix-49-shutdown-recovery/test_startup_recovery.py -q

# Full API regression
pnpm test:api

# MySQL 5.7 and 8.4 lanes (CI matrix; set HE_DB_URL locally)
HE_DB_DIALECT=mysql HE_DB_URL='mysql+asyncmy://root:harness-test@127.0.0.1:3306/harness_evolution_test?charset=utf8mb4' HE_REQUIRE_MYSQL=1 pnpm test:db:mysql

# Process and docs gates
pnpm verify:flow
pnpm verify:docs
pnpm test:gates
```

- Expected: on 5.7 the three queries return the same results as 8.4/SQLite; startup recovery no longer returns 503; `analysis_progress` returns real counts; candidate-source/potential name filters work.
- Static gate: `app/` contains no `row_number(` or `utf8mb4_0900`.
- The 8.4 lane and SQLite suite do not regress; the 5.7 lane passes.

## Acceptance

- The service starts on MySQL 5.7 with `/api/health` 200; all three query paths execute.
- Latest-row selection, null/equal-timestamp tie-breaks and name case/accent/trailing-space semantics have tests or explicit evidence.
- CI runs both MySQL 5.7 and 8.4; 8.4 and SQLite do not regress.
- Docs and design docs agree on 5.7+; the Agent Note records the “support 5.7, remove 0900/window functions” decision and rejected alternatives.
- The static gate turns red if 8.0-only SQL is reintroduced.

## Gates and CI

- `pnpm test:api`, `pnpm test:db`, `pnpm test:db:mysql` (5.7 + 8.4).
- `pnpm verify:flow`, `pnpm verify:docs`, `pnpm test:gates`.
- PR diff gate; CI evidence for the new 5.7 lane goes into the PR.

## Non-goals

- No MySQL 5.6, MariaDB, Aurora or other MySQL-compatible fork support.
- No schema/migration/OpenAPI/frontend changes or attribution/candidate algorithm changes.
- No new runtime version guard; versions below 5.7 are outside support and expressed by docs plus the CI matrix.
- Do not hide MySQL 5.7's EOL risk behind “supported by default”; the Note records that this is an explicit maintainer requirement.
