# MySQL 5.7 cannot run: 8.0-only SQL such as window functions and 0900 collations is not guarded

English | [中文](bugfix-mysql57-window-function-compat.md)

```yaml flow
kind: issue
id: bugfix-112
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
adr: [../../notes/implemented/bug-fix/2026-12-04-mysql-minimum-version.md]
github:
  number: 801
  url: https://github.com/Shadow-Azure/harness-evolution/issues/801
```

## Background

### Symptom and conclusion

A user reported that queries fail when the service is connected to MySQL 5.7 because 5.7 does not support window functions. This issue starts with a code-level check and does not assume that 5.7 is inside the supported matrix.

Conclusion: **the problem exists on MySQL 5.7, and it is not a one-off failure in a single statement.** Three runtime queries use `ROW_NUMBER() OVER`, and two other queries force the `utf8mb4_0900_bin` collation; both are MySQL 8.0 capabilities. The repository currently declares MySQL 8 as the production dialect (`docs/deployment.md:5,12`, `docs/architecture.md:35`, `plans/fullstack-design/04-backend-architecture.md:126`) and CI only runs MySQL 8.4 (`.github/workflows/ci.yml:355`), so 5.7 is outside the declared matrix. However, the code has no minimum-version guard, so 5.7 fails at startup, list and attribution paths with 1064/1273. Strictly speaking this is not a regression inside the MySQL 8 matrix; it is a **version-contract gap**: the code implicitly requires MySQL 8.0.17+ while the documentation only says “MySQL 8” and runtime does not check it.

### Analysis

1. A global search for `row_number|rank|dense_rank|lag|lead|ntile|percent_rank|nth_value|first_value|last_value|over (`, excluding tests, found three production queries:
   - `apps/api/app/db/crud/jobs.py:438-465`, `JobRepository.latest_interrupted`; window function at `:448`.
   - `apps/api/app/db/crud/bad_cases.py:303-398`, `BadCaseRepository.analysis_progress`; window function at `:337`.
   - `apps/api/app/db/crud/attributions.py:454-521`, `AttributionRepository.latest_reports`; window function at `:495`.
2. Compiling these three queries with the SQLAlchemy MySQL dialect confirmed that the generated SQL contains window functions directly, for example:
   - `row_number() OVER (PARTITION BY job_runs.kind, job_runs.ref_id ORDER BY job_runs.created_at DESC, job_runs.id DESC) AS recency`
   - `row_number() OVER (PARTITION BY anon_2.bad_case_id ORDER BY CASE ... IS NULL, bad_case_analysis.updated_at DESC, bad_case_analysis.id DESC) AS rank`
   - `row_number() OVER (PARTITION BY bad_case_analysis.bad_case_id ORDER BY coalesce(probe_reports.analyzed_at, probe_reports.created_at) DESC, probe_reports.probe_id DESC) AS rank`
3. Call paths:
   - `latest_interrupted` is called by `JobsService.recover` (`apps/api/app/service/jobs.py:199-202`), which runs in the `job-recovery` phase of the `main.py` lifespan (`:734-737`). The query has no local exception guard, so the exception reaches the generic lifespan `except`, sets `database_start_error` to `"startup or migration failed"` (`:770`), and `/api/health` returns 503 (`apps/api/app/api/health.py:74-83`). The remaining schedulers, pollers and dispatch never start. Deployment health checks therefore roll back.
   - `analysis_progress` is called by `ProblemService.analysis_progress` / `BadCaseService.analysis_progress` (`apps/api/app/service/problems/service.py:58`, `apps/api/app/service/bad_cases/service.py:193`). It catches `DBAPIError`, logs a warning and returns an all-zero `AnalysisProgress` (`apps/api/app/db/crud/bad_cases.py:368-397`); on 5.7 it does not crash, but disguises a syntax error as “no data”.
   - `latest_reports` is called by `EvolutionAttributionService` and `latest_candidate_reports` (`apps/api/app/service/evolution/attribution.py:1167,1181`, `apps/api/app/service/evolution/potential.py:713`). The exception propagates, so the potential/attribution phase fails and the run becomes blocked/failed.
4. Continuing the audit for MySQL 8.0-only syntax found a second class that also blocks 5.7:
   - `apps/api/app/db/crud/candidate_sources.py:19-22` sets the object-name expression to `COLLATE utf8mb4_0900_bin` on MySQL.
   - `apps/api/app/db/crud/potential.py:224-228` does the same for `agent_events.name`.
   - `utf8mb4_0900_bin` was added in MySQL 8.0.17 (see [8.0 Unicode Character Sets](https://dev.mysql.com/doc/refman/8.0/en/charset-unicode-sets.html)); 5.7 only has older collations such as `utf8mb4_bin`, so execution fails with 1273 `Unknown collation`. Rewriting only the three window queries would therefore still leave 5.7 broken in candidate sources and potential-case matching.
5. Runtime matrix and gates:
   - `deploy/bootstrap-server.sh` runs `apt install mysql-server` on Ubuntu 22.04/24.04, which installs MySQL 8.0; its account uses `caching_sha2_password` (`:80`), another 8.0 capability.
   - The CI MySQL lane is pinned to `mysql:8.4` (`.github/workflows/ci.yml:355`), and SQLite unit tests also support window functions, so neither 8.0-only construct is visible to existing tests.
   - The design and deployment docs only say “MySQL 8”, not the `8.0.17+` lower bound implied by `utf8mb4_0900_bin`.
6. Reproduction limit: this execution environment only has MySQL 8.4 and no usable 5.7 instance (the Docker daemon is not running), so no real 5.7 end-to-end reproduction was performed. Window functions and `0900` collations are nevertheless capabilities that 5.7 clearly lacks, and the compiled SQL is enough to establish the parse failure; the implementation must add a real 5.7 gate.

### Impact

- A 5.7 environment enters `database_start_error` at startup, `/api/health` returns 503, and deployment health checks fail. Even if the process stays up, job recovery and sync/attribution scheduling do not start.
- Bad-case attribution progress silently becomes zero on 5.7, so users see “no data” instead of “the database is unsupported”.
- Potential-case and attribution-cache reads fail, so evolution runs cannot progress.
- Object-name filters in candidate sources and potential-event matching fail with 1273 because the collation is unknown.
- MySQL 8.0.0–8.0.16 also lack `utf8mb4_0900_bin`; the documentation’s “MySQL 8” does not cover that patch boundary.

### Root cause

The root cause is not a single miswritten statement; it is that the code uses 8.0-only SQL capabilities without making the minimum version an executable contract:

1. Window functions and `utf8mb4_0900_bin` were introduced by #417/#578/#625 and were only exercised against SQLite and MySQL 8.4.
2. The support matrix exists only in documentation and in the deployment script’s defaults; startup, CI and migrations have no minimum-version assertion.
3. SQLite supports window functions and does not validate collations, while the MySQL lane is 8.4, so the compatibility gap is invisible in tests.
4. When the environment is actually 5.7, the code translates “environment outside the contract” into hard-to-diagnose 1064/1273 instead of a clear startup error; `analysis_progress` also swallows the exception and hides the root cause further.

## Goals

- Decide whether MySQL 5.7 is in the support matrix, and make the outcome predictable in either case instead of exposing random 1064/1273.
- If 5.7 must be supported: remove the three window functions and the two `utf8mb4_0900_bin` usages, preserve existing results and ordering, and verify startup, progress, potential-case and attribution-cache paths on 5.7.
- If 5.7 is not supported: add a startup minimum-version check requiring MySQL 8.0.17+, so 5.7 fails at startup with an actionable error instead of entering a half-started state.
- Add CI/unit gates for the minimum-version boundary so later changes cannot reintroduce 8.0-only SQL.
- Update deployment docs and the Agent Note with the support matrix, the 5.7 recovery path and the `utf8mb4_0900_bin` patch lower bound.

## Design authority

- [06 §1.2 Switching and data migration](../../../plans/fullstack-design/06-database-design.md#12-切换与数据迁移): MySQL 8 (utf8mb4) is the production primary and SQLite is test/local only; dialect differences belong behind the `Database` adapter.
- [04 §3 Layers and directories](../../../plans/fullstack-design/04-backend-architecture.md#3-分层与目录): business code depends only on `db/crud/` and `Database`; SQL compatibility is a repository-boundary concern.
- [01 §6 Deployment architecture](../../../plans/fullstack-design/01-architecture.md): production runs a single MySQL 8 node; the minimum version and deployment prerequisites must agree.
- [docs/deployment.md](https://github.com/Shadow-Azure/harness-evolution/blob/main/docs/deployment.md): the deployment prerequisite currently says MySQL 8 and bootstrap installs MySQL 8.
- [MySQL 8.0 Window Functions](https://dev.mysql.com/doc/refman/8.0/en/window-functions.html): window functions are a MySQL 8.0 feature; the 5.7 function list has no `ROW_NUMBER` / `OVER`.
- [MySQL 8.0 Unicode Character Sets](https://dev.mysql.com/doc/refman/8.0/en/charset-unicode-sets.html): `utf8mb4_0900_bin` is available from 8.0.17; older versions only have `utf8mb4_bin` and friends.
- [docs/review.md](https://github.com/Shadow-Azure/harness-evolution/blob/main/docs/review.md): database behavior changes must be verified under both dialects, not SQLite alone.

## Implementation

This implementation chooses Option B from the design docs: 01 §6, 04 §4.1 and 06 §1 make MySQL 8 the only production primary, so 5.7 is outside the support matrix. No 5.7 resource is purchased and the 8.0-only SQL stays; Option A remains a reference if 5.7 becomes an explicit requirement.

### Option A: support MySQL 5.7 (recommended when 5.7 is a required target)

1. **Rewrite `JobRepository.latest_interrupted` (`apps/api/app/db/crud/jobs.py:438`)**
   - Use an anti-join to select the newest row per `(kind, ref_id)`: `NOT EXISTS (SELECT 1 FROM job_runs newer WHERE newer.kind = job.kind AND <null-safe ref_id equality> AND (newer.created_at > job.created_at OR (newer.created_at = job.created_at AND newer.id > job.id)))`.
   - Preserve the `status='interrupted'`, `cancel_requested=false` and `attempt < max_attempts` filters; `ref_id` is nullable, so use an IS NULL/equality combination that works on both dialects rather than a bare `=`.
   - Keep the existing `created_at`, `id` descending semantics; add tests for multiple rows with the same `(kind, ref_id)` and for `ref_id IS NULL`.
2. **Rewrite `AttributionRepository.latest_reports` (`apps/api/app/db/crud/attributions.py:454`)**
   - Use the same anti-join with `bad_case_analysis.bad_case_id` as the partition key and `coalesce(probe_reports.analyzed_at, probe_reports.created_at) DESC, probe_reports.probe_id DESC` as the ordering; preserve the workspace, probe_type/object/version, conclusion, generation, evolution_object_id and member_id filters.
   - Keep the existing `_QUERY_CHUNK=500` `IN` chunking; if the 5.7 plan for the anti-join is unacceptable, fetch candidate rows per case and fold them in Python by the same ordering, but keep the result dictionary and tie-break identical.
   - Add tests for null `analyzed_at`, equal timestamps and shared probe prefixes.
3. **Rewrite `BadCaseRepository.analysis_progress` (`apps/api/app/db/crud/bad_cases.py:303`)**
   - Use an anti-join to select the newest row per `bad_case_id`, with the ordering `verdict IS NULL, bad_case_analysis.updated_at DESC, bad_case_analysis.id DESC`; then group by `verdict` and count.
   - Preserve the workspace association filter, the `probe_reports` workspace filter and the legacy status mapping.
   - Do not degrade every `ProgrammingError` to zero; a 5.7 syntax error should surface as an incompatibility (or fail earlier in the version guard), and only explicit external-read failures should degrade.
4. **Remove the hard dependency on `utf8mb4_0900_bin`**
   - In `candidate_sources.py:19-22` and `potential.py:224-228`, use `utf8mb4_bin` (or an equivalent `BINARY` comparison) on MySQL 5.7 while preserving exact-name matching.
   - `utf8mb4_0900_bin` is NO PAD and `utf8mb4_bin` is PAD SPACE, so this is not a simple string replacement. Lock case, accent and trailing-space behavior with tests; if NO PAD is required, use `BINARY`/`TRIM` or normalize on write instead of relying on the 0900 collation.
5. **Version guard and deployment**
   - After startup, run `SELECT VERSION()` on `MySqlDatabase` and parse the major/minor version; the 5.7 route requires `>= 5.7` and must raise a clear startup error when unmet, not enter a half-started state.
   - Keep `deploy/bootstrap-server.sh` installing MySQL 8; for external 5.7 instances, document the `utf8mb4`, account-auth plugin (5.7 has no `caching_sha2_password`; use `mysql_native_password`/`sha256_password`), time zone and connection prerequisites.
   - State the exact lower bound in `docs/deployment.md` / `.en.md` (A: 5.7+; B: 8.0.17+) and describe the upgrade/downgrade boundary.

### Option B: do not support 5.7; require MySQL 8.0.17+

1. Read `VERSION()` in `MySqlDatabase.start()` or a shared startup check; raise a clear error with an `ErrorCode` below `8.0.17`. `/api/health` returns 503 with a message naming the minimum version instead of letting queries fail with 1064/1273.
2. Keep the existing window functions and `utf8mb4_0900_bin`; change “MySQL 8” in the docs to “MySQL 8.0.17+”, and update bootstrap account creation, deployment prerequisites and troubleshooting.
3. Add unit tests for the version check (mock `SELECT VERSION()` returning 5.7, 8.0.16 and 8.0.17) covering startup failure and health; give 5.7 operators an upgrade/migration path in the deployment docs.
4. If 5.7 must be kept briefly, implement this guard first and schedule Option A separately; do not leave 5.7 failing with 1064 in the meantime.

### Recommendation

If the reporter’s 5.7 instance is a required production/delivery environment, implement Option A. If the product confirms that 5.7 is out of support, implement Option B. In either case, **the version guard and CI coverage must land together**, otherwise the same class of failure returns with the next 8.0-only SQL.

## Implementation steps

1. Confirm the support matrix in the issue/PR: 5.7 required (A) or 8.0.17+ only (B); record the decision in `docs/deployment.md` and `.en.md`.
2. Rewrite/keep the three window-function queries according to the chosen option; preserve result shape, ordering and null semantics.
3. Handle `utf8mb4_0900_bin` in `candidate_sources.py` and `potential.py`; add cross-dialect exact-name matching tests.
4. Add the minimum-version check (5.7 for A, 8.0.17 for B) so unsupported servers fail at startup with a readable error.
5. Add the corresponding MySQL version lane in CI (A adds `mysql:5.7`; B keeps 8.4 and adds version-boundary tests); add a compile-time compatibility test asserting that the four query builders’ MySQL SQL has no `OVER (` or `utf8mb4_0900` (A) or that the version guard works (B).
6. Update deployment docs, migration notes and the Agent Note; record the 5.7/8.0.17 boundary, recovery path and test evidence.
7. Run the 5.7 (or B’s 8.4) and SQLite regression locally, then run the gates.

## Dependencies and boundary

- Dependencies: Option A needs a usable MySQL 5.7 test instance (CI service container or external instance); Option B does not. No other prerequisite issue.
- Boundary: only the three queries and name filtering under `db/crud/`, the minimum-version check, corresponding tests, the CI version lane, deployment docs and the Agent Note. No schema change, no API/OpenAPI change, no frontend change, no external-table ownership change and no production data migration.
- Changing historical migrations only affects databases that have not upgraded; this issue does not require rewriting already-applied migrations.
- Non-goals: no promise for MySQL 5.6/MariaDB; no attribution/candidate algorithm refactor; no production database upgrade inside code; no change to the public `analysis_progress` DTO.

## Verification

```sh
# A: verify startup and the three query paths against a 5.7 instance
# (example; credentials come from the environment)
HE_DB_DIALECT=mysql \
HE_DB_URL='mysql+asyncmy://harness:${HE_DB_PASSWORD}@127.0.0.1:3306/harness_evolution?charset=utf8mb4' \
pnpm dev:api
curl -fsS http://127.0.0.1:8787/api/health

# A: MySQL 5.7 database tests (CI service container)
HE_DB_DIALECT=mysql \
HE_DB_URL='mysql+asyncmy://root:harness-test@127.0.0.1:3306/harness_evolution_test?charset=utf8mb4' \
HE_REQUIRE_MYSQL=1 \
pnpm test:db:mysql

# B: version-guard tests (5.7/8.0.16 must fail startup, 8.0.17 passes)
cd apps/api && uv run pytest tests/bugfix-112-mysql57/test_mysql_version.py tests/test_database.py -q

# General regression
pnpm test:api
pnpm verify:flow
pnpm verify:docs
pnpm test:gates
```

- Option A expectation: on 5.7 startup reaches `job-dispatch` and `/api/health` returns 200; bad-case progress returns real counts; potential-case/attribution-cache paths no longer fail with `ROW_NUMBER`/`0900`; the MySQL 8.4 lane is unchanged.
- Option B expectation: 5.7 and 8.0.16 fail at the version check with a message naming the minimum version; 8.0.17+ and the existing MySQL 8.4 lane pass; no more 1064/1273.
- Compile-time assertion: under A, the MySQL-compiled SQL for the four query builders has no `OVER (` or `utf8mb4_0900`; under B, the version check covers all three boundary values.
- Ordering/null assertions: `latest_reports` covers null `analyzed_at`, equal timestamps and shared probe prefixes; `analysis_progress` covers `verdict IS NULL` and legacy statuses; `latest_interrupted` covers `ref_id IS NULL`.

## Acceptance

- The 5.7 (A) or 8.0.17+ (B) support matrix agrees across docs, the startup check and CI; the “docs say 8, runtime raises a 5.7 syntax error” state no longer exists.
- A: the service is healthy on 5.7 and the three queries return the same results as MySQL 8.4/SQLite; `analysis_progress` no longer turns a syntax error into zeros.
- B: 5.7/8.0.16 fail at startup with a clear error and never enter a half-started state; 8.0.17+ behavior is unchanged.
- Existing MySQL 8.4 and SQLite tests do not regress; exact-name matching has tests for case, accent and trailing-space semantics.
- New/updated gates turn red when the required version is absent or 8.0-only SQL is introduced.
- Docs contain the support matrix, the 5.7 handling path and the 8.0.17 lower bound for `utf8mb4_0900_bin`; the Agent Note records the decision.

## Gates and CI

- `pnpm test:db:mysql` (A needs a new `mysql:5.7` lane; B keeps 8.4 and adds version-boundary tests).
- `pnpm test:api`, `pnpm test:db`, `pnpm test:gates`.
- `pnpm verify:flow`, `pnpm verify:docs` (paired deployment docs and links).
- If a new Agent Note is added, register it per `.agents/notes/README.md` and run the matching documentation gates.

## Non-goals

- No promise of MySQL 5.6, MariaDB or Percona branch compatibility.
- No attribution/candidate algorithm refactor, schema change, API contract change or frontend change in this issue.
- No automating production database upgrade/downgrade in code; Option B’s database upgrade is an operator action per the deployment guide.
- No deleting or rewriting already-applied historical migrations; migration compatibility is only checked in the new 5.7/8.0.17 gate.
- Do not hide version incompatibility behind “catch the exception and return empty data”; `analysis_progress` degradation remains limited to explicit external-read failures.
