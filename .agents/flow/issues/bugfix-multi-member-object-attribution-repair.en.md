# Object-level attribution for multi-member objects and legacy report repair

English | [中文](bugfix-multi-member-object-attribution-repair.md)

```yaml flow
kind: issue
id: bugfix-106
milestone: bugfix
depends: []
priority: P2
status: ready
scope:
  - apps/api/app/service/evolution/**
  - apps/api/app/db/**
  - apps/api/app/api/**
  - apps/api/tests/**
  - apps/web/src/pages/evolution/**
  - packages/contracts/**
  - tests/e2e/**
  - plans/**
  - .agents/**
adr: []
github:
  number: 783
  url: https://github.com/Shadow-Azure/harness-evolution/issues/783
```

## Background

The production evolution object `01M8WRB9Y7RMGKPYJE1345VADE` has two members:

- `agent:code-generator` (`agents/code-generator`, member `01M8WRB9YN3X4YKDDEHAY4DWMJ`)
- `skill:codespec-subagent-driven-development` (`skills/codespec-subagent-driven-development`, member `01M8WRB9YNFXV7DB4PAX7MV86E`)

The reporter saw a run-list card that showed only `agent:code-generator`, and object attribution that landed entirely on `code-generator`. Checking the two live runs shows two distinct problems:

1. **New run `01M8Z3G45B3V5PYHMN7J1SZC86` (2026-12-04 07:23):** `range`, `sessions` and `potential` all expose both members. Step 3 returns all 4 candidates with `objectLevel=true` and `memberId=null`; `hitMembers` contains `code-generator` and/or `codespec-subagent-driven-development`. Step 4 however projects all 4 as `source=skipped`, `objectLevel=true`, `memberId=null`; `summary.objectLevel=4` and `fresh=0`. Step 5 has 0 clusters and step 6 has 0 rounds. The new logic stopped the wrong first-member fallback but produced no attribution conclusion for object-level cases.
2. **Old run `01M8XDKWTK8KB7GAMBFCGMVPCF` (2026-12-03 15:41):** all 4 cases carry `memberId=code-generator` (1 `prompt`, 3 `non_target`), `summary.objectLevel=0`; step 4 shows one member and step 5 has one `code-generator` cluster. These are persisted reports written by the old `_target_for` first-member fallback. The deployed projection is fixed, but it does not rewrite existing `probe_reports`/candidate pointers, so the page keeps the old result.

Both runs block in step 7 with the same error: `error.stage=eval`, `test_final evaluation submission failed: evaluation platform submission request failed` (new run 83%, old run 86%). This is an evaluation-platform submission failure, not a multi-member attribution defect; it explains the screenshot's "operation failed, try again" toast and blocked status and must be handled separately.

The run-list card showing one member is a **frontend defect**: `EvolutionRunCard.targets[]` already contains both members, but `RunCard.vue`'s `targetLabel` reads only `run.target` (the backend always puts `targets[0]` there). Step 4 showing one member or all object-level rows is not a frontend issue: the API's `StepAttributionRow` already reflects stored data. The old run has stale reports; the new run has no object-level report.

## Goals

- Produce an **object-level attribution report** for object-level bad cases that cannot be assigned to one member (`member_id=null`, visible as object-level, with category and conclusion), instead of only skipping them.
- Provide a re-entrant, auditable **repair path for existing multi-member runs**, so historical first-member fallback reports are no longer displayed as member attribution.
- Show object-level and member-level results consistently in the run list, step 4 and steps 5/6; the list card must show all members (agent + skill).
- Keep evaluation submission failures separate; this issue does not change the evaluation platform.

## Design authority

- `plans/fullstack-design/18-multi-member-evolution-target.md` §5.2 already states that potential association is object-level and members are only attribution conclusions; the current "explicit skip" is a degradation until the multi-member executor exists, not the final shape.
- The previous implementation `bugfix-102` / PR #777 Agent Note `.agents/notes/implemented/feature/2026-12-03-multi-member-object-level-attribution.md` records that existing reports are not rewritten and a full multi-member executor is follow-up work.
- Existing contract already has `StepAttributionRow.objectLevel`, `memberId=null` and `StepClusterCase.objectLevel`; the gap is an object-level report plus legacy-data repair.

## Implementation

### 1. Object-level attribution report (root fix)

- Add an **object scope** to the attribution runner. For a candidate with `member_id=null`, stop skipping before `_build_input`; build an object-level `AttributionInput`:
  - Include the evolution object id/name, a manifest of all members (`type:name@version`), each member's subDir and definition summary;
  - Use the object-level identity (`evolution_object_id`) as the target; never pretend the case belongs to one member;
  - Let the attribution Skill emit an object-level conclusion with `member_id=null`; if the evidence clearly names a member, it may emit that member id only with verifiable member-level evidence.
- Add an object-level report marker to the data model (for example `object_scope=true`, or reuse `member_id=null` plus a new `target_scope` column). `StepAttributionRow.objectLevel` must be true for a **report-bearing** object-level row and keep `category/conclusion/description`; the UI shows "object-level · category", not only "unattributed".
- Split `AttributionRunSummary` into `objectLevelAttributed` and `objectLevelSkipped`; under the strict policy a failed object-level report still writes an explicit skip and does not block member reports.
- Steps 5/6: `StepClusterCase` already has `objectLevel`; object-level reports keep object-level provenance in clustering instead of clustering under the first member.

### 2. Existing-run repair

- Add an idempotent `pnpm attribution:repair -- --run <runId> [--dry-run]` command (or an equivalent admin API; prefer the CLI to avoid expanding the HTTP surface):
  - Only process multi-member runs;
  - Detect legacy first-member fallback reports: candidate `member_id=null`, report `member_id` equals `run.targets[0].member_id`, and the case object is not that member;
  - In one transaction clear the candidate `probe_id`/report link (or mark it stale), preserving legitimate self reports/member reports;
  - Re-enqueue attribution; the new executor writes object-level reports; repeated runs do not clear twice.
- The command records an audit log (run id, cleared count, report ids, operator) and supports dry-run. After repair, the old run's step 4 no longer shows "all code-generator"; it shows a mix of object-level and member-level rows.
- Do not rewrite historical report bodies; clear pointers and regenerate.

### 3. Frontend

- `RunCard.vue` renders every `run.targets[]` chip (`type:name@version`), falling back to `run.target` when `targets` is empty; add a `RunCard` test with agent+skill.
- Step 4 rows with an object-level report show category, conclusion and an "object-level" marker; no-report skips keep "object-level · unattributed"; steps 5/6 source cases show no member name for object-level rows.
- Do not change step 3's object-level association semantics and do not treat the case object as a member.

## Steps

1. Add the object-level report contract, migration and unit tests to the API projection/runner; keep the current skip as the fallback when object-level input is unavailable.
2. Implement the repair CLI with dry-run and audit; cover legacy first-member report cleanup on a synthetic multi-member fixture.
3. Update `StepAttribution`/`RunCard`/`StepCaseTable` and generated contracts; add frontend tests.
4. Add a real-browser E2E: a two-member run's object-level case has a report in step 4, enters clustering in step 5, and the list card shows both members; run the repair on legacy data and verify again.
5. Update the Agent Note and design doc 18 §5.2/§6.4 with verification and limitations.

## Dependencies and boundary

- Depends on `bugfix-102` (#772)'s multi-member candidates and object-level projection, and `bugfix-68`'s multi-member object model.
- Non-goals: fixing the evaluation-platform submission failure (separate issue); visual redesign; per-member full attribution fan-out (if the object-level manifest input is not feasible, it can be a follow-up, but this issue must land object-level reports).
- Do not rewrite production data in this issue; the repair CLI is run explicitly by a maintainer, dry-run by default.

## Verification

```sh
pnpm test:api -- tests/attribution tests/evolution
pnpm test:web -- src/pages/evolution
pnpm contract:check
pnpm test:e2e -- --pattern "multi-member|object-attribution"
pnpm verify:flow
```

- Expected: object-level report has `member_id=null`, `objectLevel=true`, non-empty `category`; repaired legacy reports no longer appear; a two-member run's list card shows agent+skill; E2E passes.
- Live-run checks read only API fields; never write Session bodies or report bodies into issues/PRs.

## Acceptance

- A new multi-member run's 4 object-level cases are no longer all `skipped`: at least one object-level report appears, step 4 shows category/conclusion, and step 5 can cluster it; when a report cannot be produced, record the skip reason explicitly and never fall back to the first member.
- After the repair CLI, old run `01M8XDKWTK8KB7GAMBFCGMVPCF` no longer shows "all code-generator" in step 4; legitimate member reports are preserved and legacy first-member fallback reports are cleared/regenerated.
- The run-list card for that run shows both `agent:code-generator` and `skill:codespec-subagent-driven-development`.
- The step-7 evaluation submission failure remains a separate error; this issue does not swallow or mislabel it as an attribution failure.

## Gates and CI

- `pnpm verify:flow`, `pnpm verify:docs`, `pnpm contract:check`
- `pnpm test:api`, `pnpm test:web`, `pnpm test:e2e`
- Coverage at least 80%; add/update an Agent Note and keep i18n pairs in sync.

## Non-goals

- Do not modify the evaluation platform or final-evaluation submission protocol.
- Do not attribute object-level cases back to the first member.
- Do not promise a one-PR batch repair of every historical run; start with an auditable CLI and per-run acceptance.
