# Agent Note: run runtime queries on MySQL 5.7

Status: implemented

English | [中文](2026-12-04-mysql57-support.md)

## Problem

The service documented MySQL 8 as its production dialect, but the code depended on two MySQL 8.0 capabilities. `jobs.latest_interrupted`, `bad_cases.analysis_progress` and `attributions.latest_reports` use `ROW_NUMBER() OVER`, and `candidate_sources.py` / `potential.py` force `utf8mb4_0900_bin` on MySQL. On MySQL 5.7 the window functions fail with 1064; startup recovery turns `/api/health` into 503, and `analysis_progress` swallows the error as all zeros. The 0900 collation also does not exist on 5.7 (1273), so rewriting only the window functions would still break candidate-source and potential-case matching. The maintainer explicitly requires 5.7 to run, so the “require 8.0.17+” guard from the first issue draft is not acceptable.

## Decision

- Rewrite the three latest-row queries into MySQL 5.7-compatible equivalents: `latest_interrupted` uses a correlated `NOT EXISTS` anti-join for the newest `(kind, ref_id)` row; `latest_reports` folds a 500-case chunk in Python by `coalesce(analyzed_at, created_at)` and `probe_id`; `analysis_progress` folds rows by `verdict IS NULL`, `updated_at` and `id`, then counts. Ordering, null handling and tie-breaks are unchanged.
- Replace `utf8mb4_0900_bin` with `utf8mb4_bin` and add a `CHAR_LENGTH` guard on equality so 5.7's PAD SPACE cannot make trailing spaces equal; the SQLite path is unchanged.
- Make the CI MySQL lane a `mysql:5.7` + `mysql:8.4` matrix. 5.7 proves the positive compatibility path and 8.4 guards against regressions.
- Change the minimum in `docs/deployment.md`, `docs/architecture.md` and `plans/fullstack-design/01/04/06` to 5.7+.
- No runtime version guard is added; the documented matrix and CI define the supported boundary.

## Alternatives considered

- **Require MySQL 8.0.17+ and reject 5.7 at startup**: rejected. That was Option B in the first issue draft, but the requester explicitly needs 5.7 to run; failing fast would not meet the delivery goal.
- **Rewrite only the window functions and keep the 0900 collation**: rejected. 5.7 lacks `utf8mb4_0900_bin`, so candidate-source and potential-case matching would still fail with 1273.
- **Swap 0900_bin for utf8mb4_bin without a PAD guard**: rejected. 5.7's utf8mb4_bin is PAD SPACE, which would change exact-name matching for trailing spaces; `CHAR_LENGTH` preserves the NO PAD equality contract.
- **Fold every case in Python without chunk bounds**: partially adopted. `latest_reports` already chunks at 500 cases, so folding is bounded; `analysis_progress` still runs one JOIN query and folds in Python rather than building a complex self-join for 5.7.
- **Add MySQL 5.6 or MariaDB support**: out of scope; the CI matrix covers MySQL 5.7 and 8.4 only.

## Consequences

- The three queries no longer raise window-function syntax errors on MySQL 5.7; startup recovery, bad-case progress and attribution-cache reads execute.
- The 0900 collation dependency is gone; `utf8mb4_bin` plus the length guard preserves case, accent and trailing-space semantics, and SQLite is unchanged.
- `analysis_progress` and `latest_reports` move ordering to Python, bounded by the case/chunk inputs; if this becomes a hotspot, a 5.7-compatible derived-table anti-join can replace the fold with the same ordering keys.
- MySQL 5.7 is end-of-life; support is an explicit maintainer requirement, and the CI matrix keeps both 5.7 and 8.4 covered.
- Later code must not reintroduce window functions or `utf8mb4_0900`; a static test enforces that boundary.
- Related: [issue #801](../../../flow/issues/bugfix-mysql57-window-function-compat.en.md), [deployment docs](../../../../docs/deployment.en.md), [database design 06 §1](../../../../plans/fullstack-design/06-database-design.md).
