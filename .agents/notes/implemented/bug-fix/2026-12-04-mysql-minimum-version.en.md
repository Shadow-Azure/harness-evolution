# Agent Note: the MySQL minimum version is 8.0.17

Status: implemented

English | [中文](2026-12-04-mysql-minimum-version.md)

## Problem

The production dialect is MySQL 8 only, but the code actually depends on two MySQL 8.0 capabilities. `candidate_sources.py` and `potential.py` use `utf8mb4_0900_bin` on MySQL, which is available only from 8.0.17. `jobs.latest_interrupted`, `bad_cases.analysis_progress` and `attributions.latest_reports` use `ROW_NUMBER() OVER`. When the environment is actually MySQL 5.7, the window-function query in startup recovery fails with 1064 and `/api/health` becomes 503; `analysis_progress` also catches the error and returns all zeros, hiding the root cause. The docs only said “MySQL 8”, with neither the 8.0.17 lower bound nor a runtime check, so the support matrix and real behavior disagreed.

## Decision

The application minimum is **MySQL 8.0.17+**. MySQL 5.7, 8.0.0–8.0.16 and MariaDB are not supported. The `MySqlDatabase` layer provides a read-only `SELECT VERSION()` check; `main.py` calls it after `database.start()` and before Alembic migrations. The same validation is installed at the `alembic/env.py` migration entry so it also covers the bare `alembic upgrade head` that `deploy/release.sh` runs outside the application lifespan. An unsupported version raises `UnsupportedDatabaseVersionError` (`code=DATABASE_VERSION_UNSUPPORTED`); the lifespan writes the credential-free version error to `database_start_error`, `/api/health` returns 503, and schedulers, pollers and job recovery do not start. `/api/health` keeps `db.error` as a free-form string, so the OpenAPI contract does not change. The SQLite path skips the check. `docs/deployment.md`, `docs/architecture.md` and `plans/fullstack-design/01/04/06` now state the 8.0.17+ minimum.

## Alternatives considered

- **Option A: rewrite the window functions and `0900` collation to support 5.7**: rejected. The design docs make MySQL 8 the only production primary and 5.7 is out of support. Supporting it would mean rewriting three order-sensitive latest-row queries, changing `utf8mb4_bin` PAD/accent semantics, and adding a 5.7 CI lane; the risk and test surface do not match the benefit.
- **Only document 8.0.17+**: rejected. The environment would still fail at query time with 1064/1273, and `analysis_progress` would still turn the error into “no data”; without a startup boundary the problem keeps appearing in misleading forms.
- **Only add a CI version matrix**: rejected. CI can prove the versions it covers, but it cannot stop production from pointing the service at 5.7; the startup check is the runtime contract.
- **Run the version query inside `MySqlDatabase.start()`**: rejected. `start()` intentionally creates the engine without turning an unreachable database into a startup crash; the check lives in a separate lifespan phase so an unreachable database remains a health concern.

## Consequences

- MySQL 5.7/8.0.16 environments now get a clear “MySQL 8.0.17 or newer is required” at startup instead of a half-started service or silently zeroed progress; upgrading the database is an operator action.
- Each startup adds one read-only `SELECT VERSION()`. If the database is unreachable, that check fails like the later migration and the lifespan keeps the generic error message.
- MariaDB is explicitly rejected, so a 10.x version number cannot be mistaken for a supported MySQL 8.0.17. MySQL-compatible forks such as Aurora are outside this support matrix; adding one later needs its own version format or capability probe.
- The design says tables use `utf8mb4_0900_ai_ci`, while bootstrap creates the database with `utf8mb4_unicode_ci`; that is a pre-existing collation drift. This change only records the minimum-version contract and does not alter existing database collations.
- Future code may safely use 8.0.17+ SQL capabilities. If the product later restores 5.7 support, it must implement Option A in issue #801 separately instead of weakening this check.
- Related: [issue #801](../../../flow/issues/bugfix-mysql57-window-function-compat.en.md), [deployment docs](../../../../docs/deployment.en.md), [database design 06 §1](../../../../plans/fullstack-design/06-database-design.md).
