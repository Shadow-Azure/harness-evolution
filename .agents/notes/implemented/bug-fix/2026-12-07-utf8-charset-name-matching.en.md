# Agent Note: Charset-independent exact object-name matching

Status: implemented

English | [中文](2026-12-07-utf8-charset-name-matching.md)

## Problem

Production MySQL 5.7 stores data in `utf8` (utf8mb3) databases and tables while the test environment uses utf8mb4. Three runtime queries pin the object-name column to an utf8mb4 binary collation (two in `candidate_sources.py`, one in `potential.py`): a utf8mb3 column cannot take a collation of another character set, so MySQL fails with 1253 and candidate-source counts and reports, source validation when saving candidate rules, bad-case source filtering, and potential-case plus attribution event matching all return 500. Table charsets come from the database default and external tables are not owned by this service, so migrating databases or tables is not a fix. #801 only swapped the 0900 collation for `utf8mb4_bin`: it did not remove the charset binding, and it downgraded `counts`/`validate_sources` equality from NO PAD to PAD SPACE, so trailing spaces started collapsing, untested.

## Decision

- Compare bytes with `CAST(column AS BINARY)`: available on MySQL 5.7, valid for every character set, and naturally separates case, accents and trailing spaces; SQLite keeps the plain column because TEXT already compares as BINARY.
- Cast both sides of an equality: casting only the column binds the value as BLOB and the driver receives a string, which raises TypeError; `CAST(%s AS BINARY)` keeps the bind as text and lets the server convert.
- Grouping and ordering use the same byte expression, while the returned column is `MIN(object_name)` so rows stay strings and no bytes leak into DTOs; `validate_sources` still compares exact sets in Python after grouping by bytes.
- Two gate layers: a case-insensitive static scan over `app/` and `alembic/` rejects charset-bound collations, and a compile-time assertion requires `CAST(... AS BINARY)` in the generated SQL, a non-BLOB value bind, and an unchanged SQLite path.
- CI runs the same semantic cases on utf8mb3 and utf8mb4 temporary databases under MySQL 5.7 and 8.4; the docs state the support matrix and the utf8mb3 4-byte limit.

## Alternatives considered

- **Keep `utf8mb4_bin` with the `CHAR_LENGTH` guard**: rejected. It only works on utf8mb4 columns and still raises 1253 on utf8mb3; the #801 guard did not cover grouping or IN.
- **`CONVERT(col USING utf8mb4) COLLATE utf8mb4_bin`**: rejected. It runs on 5.7 but transcodes every row, and `utf8mb4_bin` is still PAD SPACE, so trailing-space semantics keep collapsing.
- **Cast only the column side**: rejected. SQLAlchemy binds the value as BLOB and asyncmy raises `string argument without an encoding`.
- **Require utf8mb4 everywhere**: rejected. Production is an existing 5.7 utf8mb3 database and external tables belong to another system; shifting the cost onto operators and external owners contradicts the no-database-change goal.

## Consequences

- All four entry points run on utf8mb3 and utf8mb4, case, accents and trailing spaces stay exact, and results stay strings.
- The byte expressions cannot use the `object_name` index, as was already true with the collation; `counts` and `validate_sources` remain grouped scans inside one workspace.
- The PAD SPACE regression from #801 is gone: `a` and `a ` are separate groups and match separately again.
- One known inconsistency remains: `overview_targets.py` and `evolution_targets.py` keep the table collation for object names (case- and accent-insensitive under `utf8mb4_unicode_ci`). Changing them would also change unique-key semantics, which is outside this issue and needs its own decision. Related: [issue #810](../../../flow/issues/bugfix-utf8-charset-object-name.en.md), [deployment docs](../../../../docs/deployment.en.md).
