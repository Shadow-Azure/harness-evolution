# Analyze multi-member attribution jointly, then split conclusions per object

English | [中文](bugfix-joint-member-attribution.md)

```yaml flow
kind: issue
id: bugfix-118
milestone: bugfix
depends:
  - bugfix-115
priority: P2
status: in-progress
scope:
  - apps/api/app/service/evolution/**
  - attribute-badcases/**
  - apps/api/app/api/**
  - apps/api/app/db/**
  - apps/api/tests/**
  - apps/web/src/pages/evolution/**
  - packages/contracts/**
  - tests/e2e/**
  - plans/**
  - .agents/**
adr:
  - ../../notes/implemented/feature/2026-12-05-joint-member-attribution.md
github:
  number: 829
  url: https://github.com/Shadow-Azure/harness-evolution/issues/829
```

## Background

Production run `01M9297ZSHMEHCKZR4WB0AEXG7` attributed a multi-member evolution object (`code-generator` agent and `codespec-subagent-driven-development` skill). After #814 the four discovery cases fanned out by Session member into seven per-member attribution tasks. Each task built one `AttributionInput` for a single member, ran the Skill once, and wrote one `probe_reports` row. Step 4 therefore showed several rows for the same case, each seeing only one member, with no case-level conclusion saying what each member did, which one was primary, and which one was collateral.

The reporter requires one joint analysis over every member of the evolution object, producing a case-level conclusion first; if that conclusion names several objects, split it per object and describe each object's problem. The per-member fan-out from #814 does not match this goal.

The reporter also requires the Skill to decide the result from evidence: no member, one member, or several members are all legal. Session hits or preselection must not predetermine the result; the platform persists, displays, and forwards each outcome.

The reporter further points out that a custom Skill prompt can already express multi-member analysis; the real limit is the shared `INSTRUCTIONS` and the default `attribute-badcases/SKILL.md`, both of which force one `selected_target`, and an input that carries only one member. The solution must change the shared input/instructions/writer together. The default prompt changes; a custom prompt may implement 0/1/N by itself without a v3 upload or a schema selector.

The reporter chose A: the shared platform contract is additive/neutral. Keep `selected_target` and the legacy writer so old v2 prompts keep working; add all-member/findings capability for new prompts; do not force migration and do not add a v3 upload or schema selection.

### Production evidence

- Run `01M9297ZSHMEHCKZR4WB0AEXG7`: `potential=4`, member-level tasks `total=7` (`2+1+2+2`), six reports persisted between 13:05 and 13:14, one timed out at 13:21:42; the `attribution_batch` job's `p95LatencyMs=441591.6` and total 1222 s show failed tasks consumed the 1200 s budget.
- Case `swe-ba7af8b8c52626e231f9` produced two conclusions that should corroborate each other: `code-generator` reported `non_target`; the `codespec-subagent-driven-development` task timed out and wrote nothing. Independent tasks cannot give a case-level judgment when one fails, so the operator only sees a missing report.
- The same case had two independent reports in other runs before and after #814 (for example `01M8ZE64EW3R0KTTQ490VWREQ4`); every report received one member's frozen definition and no call ever saw both members.

## Analysis

- `_candidate_targets` (`apps/api/app/service/evolution/attribution.py`) expands a discovery case by `run.stats["sessionRows"].members`; every hit becomes one `target`. `AttributionRunner.run` then builds one `AttributionInput` per `(candidate, owner)`, and `_build_input` writes only that `owner` as `selected_target` into the prompt and manifest.
- Each `(case, member)` calls `provider.run_skill` independently, writes its own `probe_reports` row (different `member_id`), and counts independently; the member-level report semantics from #814 treat "one report, one member" as an invariant.
- That invariant cannot express "one case caused by several objects": member A's report cannot see member B's definition or calls, and even when both reports are sound the platform has no case-level conclusion binding them.
- The object-scope path already carries every member definition (`AttributionExecutionManifest.members[]`, `AttributionMemberRef`, object-level report), but it is only a fallback when a candidate has no single member; multi-member discovery cases never use it.
- `_candidate_targets` uses Session hits to decide the member set, and `probe_reports`/`findings` assume at least one member report per case. That mixes candidate context with the final result. The joint design must fix the input member set to all frozen members and allow 0/1/N member results.
- The platform appends `INSTRUCTIONS` to every Skill, injects the platform writer into every Skill, accepts only `probe-report/v2`, and the default `SKILL.md` says "one selected_target at a time". Even a multi-member custom prompt is pulled back to one member by the shared instructions and input. The fix is additive/neutral: keep `selected_target`/legacy, add all-member/findings, and do not force a change on old prompts.
- Step 4 projects one row per `probe_reports` row, naturally showing several rows for one case; no case-level joint report can show the involved objects, the primary/contributing roles, and each object's problem.

## Root cause

The attribution model binds "the attribution object" to "the single member of one report" and lacks a case-level joint entity and a multi-object conclusion contract. Member-level fan-out is the natural result of the current implementation, but it cannot satisfy "analyze together first, then split per object"; this is not wording or ordering in one member report. Input scope, report contract, persistence, and the UI projection are all modeled around a single-member report.

## Goals

- A multi-member run's discovery case defaults to one joint attribution: the input carries every frozen member's `type:name@version`, `subDir`, definition summary, and member list plus the case's Session evidence; one Skill call produces a case-level conclusion.
- Joint input always carries every frozen member. Session hits are case context and hints, not a whitelist. The Skill may attribute to members outside the hit list (still inside the frozen set) or decide that no member can be attributed.
- The joint conclusion supports 0..N object findings decided by the actual analysis: 0 members writes one case-level `unattributed` result (`member_id=null`, with reason and evidence), not a fabricated member report, and does not enter clustering; 1 member writes one member report; several members write one report per object plus a case-level joint conclusion. Self cases still attribute only to the reporting member and do not enter the 0/1/N split.
- The existing object-level path remains for cases with no member candidate at preselection. "Skill decided that no member fits" is a different legal result that writes a case-level `unattributed` row and does not enter clustering; the two must not be mixed.
- When several objects are involved, the platform splits findings into one clusterable attribution record per object (own `member_id`, `probe_object`, conclusion/category) while keeping one case-level joint report (`findings[]` plus the overall conclusion), so step 4 explains each object's problem and steps 5/6 still cluster and patch by member.
- Joint results use the existing cache/retry semantics: one execution per case + member set + frozen versions; a cache hit reuses the whole finding set; retry only fills missing cases.
- The shared contract is additive/neutral: the input carries all members, `selected_target`/legacy writer stay, `INSTRUCTIONS` only adds "you may use members/findings to attribute several members" without forcing either shape, the default `attribute-badcases/SKILL.md` uses the new capability, and a custom Skill may use members/findings in its own prompt. Old v2 prompts and single reports keep working and are normalized; no forced migration and no v3 upload or schema selector in the management UI.
- Historical per-member reports stay readable; new reports carry an explicit `scope=joint`/schema version; there is no silent fallback to per-member fan-out.

## Design authority

- [`plans/fullstack-design/18-multi-member-evolution-target.md` §5.2](../../../plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因): candidate ownership, object-level fallback, and member report semantics for multi-member runs.
- [`plans/fullstack-design/18-multi-member-evolution-target.md` §6.4](../../../plans/fullstack-design/18-multi-member-evolution-target.md#64-run-详情): step 4 by evolution object · attribution member; steps 5/6 reuse member/object ownership.
- [`plans/fullstack-design/07-backend-implementation.md`](../../../plans/fullstack-design/07-backend-implementation.md): attribution runner, executor, and report persistence layers.
- [`plans/fullstack-design/06-database-design.md`](../../../plans/fullstack-design/06-database-design.md): `probe_reports`, `evolution_run_candidate_probes`, and migration conventions.
- [`plans/fullstack-design/08-frontend-implementation.md`](../../../plans/fullstack-design/08-frontend-implementation.md): step 4 projection and component data flow.
- [Agent Note: object-level multi-member attribution reports](../../notes/implemented/feature/2026-12-04-object-level-attribution-reports.en.md): existing object scope, `members[]`, and failed-report skip.
- [Agent Note: member-scoped attribution, clustering, and patch](../../notes/implemented/feature/2026-12-05-member-scope-attribution-clustering-patch.en.md): the #814 per-member semantics and clustering/patch constraints.
- Production analysis [#802](https://github.com/Shadow-Azure/harness-evolution/issues/802) and this run's attribution blocker analysis.

## Implementation

### 1. Input and report contract

- `AttributionInput` adds joint scope (`scope="joint"`); `targets` carries every member; `selected_target` stays the reporting member for self cases and the evolution object for discovery cases; `members[]` carries every member identity, version, subdirectory, and frozen definition summary. Joint input always lists every member; Session hits are not a whitelist.
- Add `AttributionFinding`: `member_id`, `object_type`, `object_name`, `object_version`, `role` (`primary`/`contributing`/`non_target`), `conclusion`, `category`, `problem`, `analysis`, `evidence[]`, `confidence`, `suggestion_clues[]`, `warnings[]`.
- `AttributionReportV2` adds `target_scope="joint"`, `findings[]` (0..N), and `case_summary`/`outcome`; the `probe-report` schema advances (recommended `probe-report/v3`) while v2 stays readable. Validate that every finding belongs to the run's frozen member set; 0 findings must use `outcome="unattributed"` with a reason (external cause, insufficient evidence, cannot locate member) and persist as one case-level `unattributed` row with `member_id=null`; the preselection object path keeps `scope="object"`; several `primary`/co-primary roles are allowed.
- Update the `attribute-badcases` Skill and the platform writer: the prompt reads every member definition and the case evidence, emits a case conclusion and per-object findings; `make_probe_report.py` accepts a findings list and emits a joint receipt whose body describes each object's problem, evidence, and role. The writer validates all three legal outputs: 0 members (case-level reason), 1 member, several members.

### 2. Runner and persistence

- `_candidate_targets` returns one joint work item for a multi-member discovery case instead of N member work items; `AttributionRunner.run` builds and executes one input per case and, on success, writes one report row per finding.
- `probe_reports` gains a case-level joint row (`member_id=null`, `report_payload.target_scope="joint"`, `report_payload.findings[]`); each object row (own `member_id`, `probe_object`, conclusion/category) links back through `parent_probe_id` or `report_payload.joint_probe_id`; `evolution_run_candidate_probes` records every row, and the candidate `probe_id` points at the joint row or a primary row (choose one and keep the read path consistent).
- Persistence branches by result: 0 members writes one case-level `unattributed` row (`member_id=null`, `outcome="unattributed"`, `scope="case"`) with no member row and no clustering; the preselection object path still writes `scope="object"` into the object bucket; 1 member writes one member row; several members write N member rows plus one joint row. All three results persist and are readable at step 4.
- The joint cache key covers `case + all member identities/versions + Skill + policy + context`; the joint row uses that key, child rows do not compete for `uq_probe_reports_cache_key` (null or a derived unique key); `linked_probe_reports`/`missing` judge completion by the joint key and retry only missing cases.
- `AttributionRunSummary` adds `cases`, `reports` (finding count), `member_reports`, `multi_object_cases`, `unattributed_cases`, and finding-level counts; job observation adds the matching fields; `stages.py` step 4 returns the joint row plus findings while keeping old rows compatible.

### 3. Frontend and clustering

- Step 4 groups by case: one row "evolution object · joint attribution"; expanding it shows each object's role/primary-or-contributing-or-non-target, conclusion, category, problem, analysis, and evidence; a single-object case keeps the member row; the object-level path keeps "object-level".
- Step 4 distinguishes three results: `unattributed to a member` (case-level reason/evidence, no fake member row), `single member` (member row), `several members` (joint row plus per-object rows); summary cards add "unattributed N" and "multi-object cases N".
- Keep the `memberReports` count and add "joint attributions N / multi-object cases N"; do not change the meaning of existing member chips.
- Clustering consumes only findings with a member (`member_id` + category); `unattributed` does not enter member/object clusters, while the preselection `scope="object"` report still enters the object bucket; the patch allowlist still uses that member's `subDir` and does not widen to every member because of a joint report.
- Failure handling matches #117: a joint execution failure is recorded per case (not fabricated per-member reports), the reason is attached to the case, and no findings are written.

### 4. Compatibility and migration

- Keep old per-member reports; distinguish new joint reports by schema version/`target_scope`; step 4 and clustering read both old and new rows.
- `parent_probe_id` (or an equivalent association) may need a dual-dialect Alembic migration; do not drop old columns and do not backfill historical reports.
- No automatic rerun or historical repair; old runs keep their old semantics.

### 5. Additive/neutral shared contract for default and custom Skills

- `INSTRUCTIONS` is additive/neutral: keep `selected_target` and the single-member/legacy writer, add "the input carries every member and evidence may support 0/1/N findings", keep old v2 prompts working, and let new prompts use members/findings.
- The default `attribute-badcases/SKILL.md` uses the new capability; custom `SKILL.md` files are not rewritten, and authors may update their prompts to use members/findings without a forced migration.
- `AttributionInput`/`input_badcase.json` carries all members and the member list for both kinds of Skill; `selected_target` stays compatible and is no longer the only attributable member.
- The platform writer accepts legacy `--conclusion` and v3 findings for both kinds of Skill; the legacy path synthesizes a single member/object finding and v3 consumes findings directly. The runner normalizes all of them and never forces a custom Skill into one result.
- `SUPPORTED_OUTPUT_SCHEMA` accepts v2/v3 as report/cache metadata, not as a gate for custom Skills or a branch for instructions; the management page adds no schema selector.
- `AttributionExecutionManifest`/cache keys include the report schema/contract version; v2 and v3 caches never mix and old frozen Skills are unaffected by publishing a new default prompt/writer.
- `output_schema_version` only identifies the report schema/cache; the platform has one additive/neutral `INSTRUCTIONS` and the writer accepts legacy/v3 by report shape, not by revision.
- An old custom Skill's v2 single report stays readable and normalized; a new custom Skill supports the three results as soon as its prompt uses members/findings, with no platform schema migration.

## What to change in the default and custom Skills

### Default attribution Skill (`attribute-badcases`)

| Location | Current state | Change |
| --- | --- | --- |
| `attribute-badcases/SKILL.md` | Says one call handles one bad case and one `selected_target`, then writes a single `probe_report.json` | Add a joint-analysis section: read every member definition and the case evidence, decide 0/1/N objects for a discovery case, write a case-level reason for 0, and emit findings in step 4; self cases keep `selected_target` |
| Platform writer (`apps/api/app/third_party_api/attribution/backend.py` / `writer_entrypoint.py`); `attribute-badcases/make_probe_report.py` is the runtime-replaced copy | Accepts only `--conclusion` and single-report fields | Keep the legacy arguments and add findings input (`--findings-json`); support 0/1/N, emit a joint receipt; the default Skill uses the new path |
| Skill version | `probe-report/v2` report schema | Publish the v3 report schema; update `SKILL.md`, writer usage, and manifest together; v3 is the report schema and the Skill prompt revision is recorded separately |

### Custom attribution Skill (prompt-driven additive/neutral contract)

- Do not rewrite a custom `SKILL.md`; authors may write prompts against the additive/neutral contract (all members, 0/1/N), and the platform requires no v3 upload or schema selector; old prompts keep working.
- `SUPPORTED_OUTPUT_SCHEMA` accepts v2/v3 as report/cache metadata, not as a gate for custom Skills and not as an instruction branch; old v2 reports are normalized.
- `local_attribution.freeze` uses the same additive/neutral `INSTRUCTIONS` for default and custom Skills (keeping `selected_target`/legacy); the writer accepts legacy `--conclusion` and v3 findings for both.
- The management page `AttributionSkillsTab.vue` adds no schema selector; the upload/binding path is unchanged.

### Platform shared path (both Skill kinds)

- Input and contract: `AttributionInput` adds `members[]`/member manifest; add `AttributionFinding`; `AttributionReportV2`/the new v3 report support 0..N plus `case_summary`/`outcome`; `AttributionExecutionManifest.output_schema_version` accepts v2/v3.
- Runner: `_candidate_targets` returns one joint work item; `AttributionRunner.run` executes once per case, normalizes v2 reports, and consumes v3 findings directly; summary/job/step add the three result counters.
- Persistence: joint row, findings rows, the joint association, the 0-member `unattributed` row, the preselection `scope="object"` row, and `evolution_run_candidate_probes`; a dual-dialect Alembic migration is needed only for an explicit link column.
- Frontend and clustering: step 4 distinguishes unattributed/single-member/multi-member; member findings enter member clusters, `unattributed` clusters nothing, the preselection object path enters the object bucket, and patch still uses the member `subDir`.
- Tests: default Skill v3 0/1/N, custom multi-member prompt 0/1/N, custom legacy single-report normalization, v2/v3 cache isolation, and old runs not rerun.

### Release order

1. Publish the additive/neutral platform instructions, report schema v3, v2 normalization, and the dual writer contract (both default and custom Skills work).
2. Publish the default `attribute-badcases` prompt that uses the new capability.
3. Custom Skill authors may adopt members/findings on their own schedule; old v2 prompts and single reports keep working with no forced migration.
4. Old runs are not rerun; a new run executes the schema/writer frozen at launch.

## Implementation steps

1. Write failing tests for the joint input/report contract with a fake provider: one multi-member discovery case runs once, covering 0, 1, and 2 findings; 0 writes a case-level `unattributed` result (no cluster), 1 writes one member row, 2 writes two rows plus a joint row.
2. Implement `AttributionFinding`, `target_scope=joint`, additive/neutral `INSTRUCTIONS`/writer, and the cache key; change `_candidate_targets`/`AttributionRunner` while keeping self cases, single-member runs, the preselection object path, and old v2 reports unchanged.
3. Add persistence and repository support for joint rows, findings rows, the joint association, and step/job projection.
4. Change step-4 frontend and component tests; add single-object, single-member, old-report, cache-hit, and retry cases.
5. Run a multi-member E2E with the fake provider: one execution, per-object problems, member-isolated clustering; then run the real browser screenshot comparison.
6. Update 18 §5.2/§6.4, the Agent Note, and i18n; run gates and open the PR.

## Dependencies and boundary

- Depends on `bugfix-115` (#814 member-scoped attribution, clustering/patch already merged; this issue turns it into joint input plus split persistence).
- Boundary with `bugfix-117`: this issue defines the joint result and findings; failure marking and non-blocking belong to #117. If #117 lands first, a joint execution failure here must still use the same case-level failure record, write no findings, and not block the run.
- Custom Skills use the same shared `INSTRUCTIONS`/writer contract; this issue does not rewrite custom `SKILL.md` files and does not require a v3 upload or schema selection; old v2 reports are normalized by the runner and need no migration.
- No new cross-repository members; no changes to evolution-object configuration, evaluation assets, or patch allowlist unions; no change to the attribution Skill model/provider selection.
- Needs database migration only if an explicit link column is added; does not modify production data, rerun production runs, or write production Sessions/screenshots into the repository.

## Verification

```sh
pnpm test:api -- tests/attribution tests/attribution_jobs
pnpm test:web -- src/pages/evolution/components/StepAttributionJobs.test.ts src/pages/evolution/components/StepContent.test.ts
pnpm typecheck:api
pnpm typecheck:web
pnpm lint:api
pnpm lint:web
pnpm test:gates
pnpm verify:flow
pnpm contract:check
```

- Multi-member discovery case: the fake provider is called once and returns two findings; `probe_reports` has two member rows plus one joint row, and step 4 expands to a conclusion/problem/evidence per object.
- Three results: 0 findings (even with candidate members) → case-level `unattributed`, no member row, step 4 shows unattributed and **does not cluster**; 1 finding → one member row; 2 findings → two member rows plus a joint row.
- The preselection `scope="object"` report still enters the object bucket; self cases still attribute only to the reporting member and do not enter the 0/1/N split.
- The Skill returns a member inside the frozen set but outside the Session hits → accepted and persisted; a member outside the set → case failure per #117 (report validation failed), no fabricated report.
- Custom multi-member prompt: the fake provider returns 0/1/N with a custom Skill → persisted, displayed, and clustered like the default Skill; authors need no upload metadata change.
- Custom legacy single-report prompt: still yields one member/object result; the runner normalizes it and does not fail because findings are absent.
- Default and custom Skills have different v2/v3 manifest/cache keys; old frozen Skills are unaffected by publishing additive/neutral `INSTRUCTIONS`/writer.
- Single-object case: still one member row; self case still attributes to the reporting member; object fallback unchanged.
- Cache hit: a second execution of the same case/member set does not call the provider; retry only fills missing cases.
- Old v2 per-member reports remain readable in step 4 and clustering.
- All commands pass; browser screenshots cover the expanded joint row, a single-object row, and an unattributed row (screenshots are not committed).

## Acceptance

- Discovery cases of a multi-member run no longer fan out per member; one joint execution yields a case-level conclusion and per-object findings.
- The three results (no member/one member/several members) are decided by the actual Skill analysis and persist/display separately; no-member writes case-level `unattributed` and clusters nothing, while one/many members cluster by member; the preselection object path still goes to the object bucket.
- Default and custom Skills support all three results through the additive/neutral `INSTRUCTIONS`/writer; a custom prompt may implement 0/1/N without a v3 upload or schema selector; old v2 single reports keep being normalized and need no migration; v2/v3 caches never mix.
- Self cases still attribute to the reporting member; the 0/1/N joint split applies only to discovery cases.
- With several objects, each object has one clusterable attribution record and step 4 states each object's problem; single-member/object paths keep their current semantics.
- Joint reports are cacheable and retryable; historical reports remain compatible; clustering and patch stay member-isolated.
- API/Web/contract tests and gates pass; real-browser evidence covers the joint row, the single-member row, and the unattributed row.

## Gates and CI

- `pnpm test:api`, `pnpm test:web`, `pnpm typecheck:api`, `pnpm typecheck:web`, `pnpm lint:api`, `pnpm lint:web`, `pnpm test:gates`, `pnpm verify:flow`, `pnpm contract:check`.
- Coverage at least 80%; add an Agent Note and keep the bilingual pair; run `pnpm record:i18n` for this issue and the documentation pair.

## Non-goals

- Do not change the reporting-member ownership of self cases or force self cases into multi-object splits.
- Do not put `unattributed` results into member/object clusters; keep the preselection object path in its current object bucket.
- Do not require every case to attribute to a member; `unattributed` is a legal result, not a failure, and is not decided by preselection hits.
- Do not rewrite or force-upgrade existing custom Skill packages or change the core interaction of the management/upload flow; v2 compatibility is a hard constraint.
- Do not make a v3 upload or management-page schema selector a precondition for custom Skills; they use the shared contract through their prompt.
- Do not mix v2/v3 reports in one cache key and do not silently parse a v2 report as v3 findings.
- Do not implement failure annotation/non-blocking (owned by #117), historical backfill, or automatic rerun.
- Do not change the clustering algorithm, evaluation-platform asset contract, or patch allowlist union rule.
- Do not write production Sessions, screenshots, or credentials into the repository; do not rerun this production run.
