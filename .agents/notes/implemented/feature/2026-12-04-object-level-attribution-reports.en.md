# Agent Note: Object-level attribution reports and legacy repair

Status: implemented

English | [中文](2026-12-04-object-level-attribution-reports.md)

## Problem

PR #777 replaced the multi-member run's first-member fallback with an explicit object-level skip. That removed wrong member attribution, but produced no conclusion: step 4 showed `OBJECT_LEVEL_UNATTRIBUTED` for every object-level case and step 5 had no source to cluster. Legacy runs kept their persisted first-member reports with no repair path, and the run card read only `run.target`, so a multi-member run still showed one member.

## Decision

- Add an object scope to the attribution executor. `AttributionInput` uses the evolution-object id as `probe_object` and the canonical hash of the full member manifest as its version, carrying each member's `type:name@version`, `subDir`, frozen revision and definition digest. The report manifest and payload write `scope=object`, `probe_reports.member_id` stays null, and `evolution_object_id` records object ownership.
- Write object-level conclusions into the same `probe_reports` table: `StepAttributionRow.objectLevel=true` keeps category, conclusion, confidence and description, and clustering consumes the same report. If the executor returns a report that matches one member, persist it as that member and mark the report member-level.
- An object-level report failure records an explicit `OBJECT_LEVEL_ATTRIBUTION_FAILED` skip without blocking sibling member-level reports; existing evidence-unavailable skips keep their semantics.
- Add `pnpm attribution:repair -- --run <id> [--dry-run]`: only multi-member runs, identify legacy fallback pointers where the candidate has `member_id=null`, the report `member_id` equals the first member's id, and the case object is not that member; clear candidate `probe_id` in one transaction and re-run attribution. Report bodies are never rewritten. The CLI writes run id, cleanup count, report ids and actor to `data_dir/attribution_repair/`.
- `RunCard` renders every member chip from `run.targets[]`; the object-scope cache key appends `evolution_object_id + "object"`, while historical member-level keys stay unchanged.

## Alternatives considered

- **Keep the explicit skip**: it cannot satisfy "object-level cases have a report and enter clustering" and leaves the conclusion empty; rejected.
- **Assign object-level cases to the first member**: it reintroduces the wrong ownership this issue removes; rejected.
- **Fan out one report per member**: candidates have one probe pointer and would need extra modeling; this issue requires one object-level conclusion, so not adopted.
- **Rewrite historical report bodies**: not auditable and loses the original evidence; clear the candidate pointer and recompute instead, leaving the old report readable.

## Consequences

Multi-member object-level cases now produce `member_id=null`, `scope=object` reports and may enter clustering by category; step 4 shows "object-level · category" and steps 5/6 never treat the case's own object as a member. The repair CLI defaults to dry-run, is validated per run, and does not batch-rewrite history. The cost is that object scope reads every member definition, so execution cost grows with member count; member localization depends on the executor returning a verifiable member identity. Evaluation-platform submission failures remain a separate error chain and are not handled here.

Implementation and tests: `apps/api/tests/attribution/test_object_level_attribution.py`, `apps/api/tests/attribution/test_attribution_repair.py`, `apps/web/src/pages/evolution/components/StepContent.test.ts`, `apps/web/src/pages/evolution/components/RunCard.test.ts`, `tests/e2e/issue-783-object-level-attribution.test.mjs`; design authority `plans/fullstack-design/18-multi-member-evolution-target.md` §5.2/§6.4.
