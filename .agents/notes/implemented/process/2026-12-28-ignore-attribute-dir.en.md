# Agent Note: Ignore the attribute runtime directory by default

Status: implemented

English | [中文](2026-12-28-ignore-attribute-dir.md)

## Problem

Attribution runtime data in development defaults to the repository-root `attribute/` directory, where three README documents were kept tracked through a whitelist. The user asked to add the whole `attribute` directory to `.gitignore`. Deleting the documents would lose the only description of attribution inputs, batches and report tracing; ignoring everything would leave the documents without a home.

## Decision

`.gitignore` keeps only `attribute/`, dropping the directory exceptions and README whitelist, so runtime data and documentation no longer share a directory. Move the three documents to `docs/attribution-workspace.{md,en.md,i18n.yaml}` and register them in the documentation map, word budget and bilingual pairing; point the attribution-workspace link in `docs/architecture.md` at the new page.

## Alternatives considered

Keeping the README whitelist (the previous state) leaves the `attribute` directory in the repository tree and does not match “add the whole directory to .gitignore”. Dropping only the whitelist while keeping `attribute/README*.md` tracked leaves the directory in the repository because ignore rules do not affect tracked files; it also silently ignores new documentation and forces `git add -f` for later maintenance. Deleting the three documents would ignore the directory completely but lose the description of attribution inputs, batches and report tracing, which is unacceptable.

## Consequences

Runtime data and temporary files under `attribute/` are ignored by default, and the repository no longer tracks any file in that directory. The documents move under `docs/` and remain protected by the documentation index, budget and pairing gates; future attribution-workspace documents belong under `docs/`, not back in the runtime directory. The attribution runtime path, environment variables and historical data stay unchanged.
