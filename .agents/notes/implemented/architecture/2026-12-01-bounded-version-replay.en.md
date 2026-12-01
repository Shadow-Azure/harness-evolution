# Agent Note: Bounded parser version replay

Status: implemented

English | [中文](2026-12-01-bounded-version-replay.md)

## Problem

`source_records.parser_version` is compared with the runtime's current parser version on every replay check. The parser version is a class constant, so any upgrade puts every historical payload for that runtime into pending. Under the "fetch the original from upstream on demand" direction, a whole-database reread becomes a whole-database redownload: at concurrency 5 and about one second per request, 10k rows take about 33 minutes and 100k rows take about 5.6 hours and 75 GB. An upgrade changes only a few parsing rules and does not justify that cost for all history, but silently skipping makes the overview and Session views disagree without anyone being able to see it.

## Decision

A version upgrade replays only the newest 200 bad-case roots per workspace, unions them, and truncates the union to the newest 1000 globally by start time. Every other stale row gets a separate `source_records.version_waived = new version` field while `parser_version` keeps its old value. The pending version branch becomes `parser_version < current AND COALESCE(version_waived, 0) < current`, so a waiver neither pretends the row was processed nor suppresses a replay caused by a changed content hash.

The waiver runs once when a version rise is detected: `parser_version_state` stores the last version each runtime saw, and a first start only records the baseline. `replay_scope = recent | all | none` lets a parser declare whether its upgrade deserves a replay (`recent` by default). Three paths unwaive and recompute on the next replay: a bad case reported or catalog-synced into a workspace, a bad-case root-sync claim, and attribution reading evidence. An administrator can also call `POST /api/acquisition/replay {rootIds}`. A plain `POST /api/acquisition/sync` does not unwaive, so a routine action cannot restart the whole database.

A workspace knowledge-root change (D3) follows the same trade-off: only the newest `per_workspace` reported roots have their `parser_version` cleared, and the other stale roots record `version_waived`. A reported root with no normalized family has no `started_at` to rank, but also no derived tree to preserve, so its cursor is cleared directly and it replays when it normalizes. The status contract exposes `waived` and `parserVersions`, and Session detail exposes `parserVersion`; the web UI labels old sessions "派生口径 vN" so the disagreement is visible instead of silent.

## Alternatives considered

- Counting 200 payloads instead of roots: replay is root-atomic, so 200 payloads make only about 12 whole sessions and distribute unfairly across workspaces.
- A global 200 cap: older workspaces would hold the quota permanently and newer workspaces would get almost no replay.
- A background slow backfill for waived old sessions: it would occupy upstream bandwidth and scheduling for a long time while the views still disagree; this decision chooses not to backfill and to surface the disagreement.
- Writing `parser_version` to the new version when skipping: the cursor would lie, and a later bad case on that root would never recompute it; the separate `version_waived` field avoids this.
- Unwaiving on a manual sync: one routine administrator action would trigger a whole-database redownload and break the cost bound.

## Consequences

Waived roots stay on the old parser version until touched. The overview and Session views keep disagreeing, but `parserVersion` / `waived` make the difference observable. The cap is a cost guard, not a completeness guarantee: the oldest bad case in a hot workspace may never enter the frontier and needs an explicit administrator replay. `parser_version_state` assumes a single scheduler process; a multi-instance deployment still needs exactly one scheduler to detect and apply waivers. A future need for real cross-instance coordination or a slow backfill should be re-evaluated in a new Note rather than added as a hidden branch to this service.
