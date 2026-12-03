# Fix lost member ownership in multi-member runs (steps 3 and 4 collapse to the first member)

English | [中文](bugfix-multi-member-attribution-ownership.md)

```yaml flow
kind: issue
id: bugfix-101
milestone: bugfix
depends: []
priority: P1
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
  number: 772
  url: https://github.com/Shadow-Azure/harness-evolution/issues/772
```

## Background

### Symptom

Production run [01M8XDKWTK8KB7GAMBFCGMVPCF](http://8.149.232.63/workspaces/01M7KJ05ENF9784GPBDV544VB0/evolution/runs/01M8XDKWTK8KB7GAMBFCGMVPCF?step=attribution) has one evolution object with two members:

- `agent:code-generator` (`agents/code-generator`, member id `01M8WRB9YN3X4YKDDEHAY4DWMJ`)
- `skill:codespec-subagent-driven-development` (`skills/codespec-subagent-driven-development`, member id `01M8WRB9YNFXV7DB4PAX7MV86E`)

The run associated 4 Sessions and 4 potential bad cases. Step 4 ("object attribution") actually renders as follows:

- The subtitle says every conclusion applies only to `code-generator@openspec-cn-main-copy-ar-a7ec200-claude-core`, showing one object;
- The "evolution object · member" cell shows `code-generator · claude-code`, treating the bad case's own object `claude-code` as a member;
- All 4 attribution reports were generated against `code-generator` as the selected target (3 `non_target`, 1 `prompt`); the second member `codespec-subagent-driven-development` has no report at all.

The screenshot is in the requester's message; this analysis used raw production API responses and did not copy Session content or report bodies into this issue.

### Analysis and evidence

Reading `GET /api/evolution/runs/{run_id}` and each of the seven `steps/*` endpoints shows:

1. **Configuration, launch and selection are correct.** `run.targets[]` returns both members and `run.workspace.subDirs[]` contains both `agents/code-generator` and `skills/codespec-subagent-driven-development`; step 1 also returns both members in `condition.targets[]`. The run card and step 1 render both member chips.
2. **Session association already works across the member union.** All 4 Sessions are associated; step 2 returns the hit members in `members[]` (for example `["codespec-subagent-driven-development", "code-generator", "code-generator"]`), but the current frontend does not render that field.
3. **The candidate rows have already lost member ownership at step 3.** All 4 `potential` rows have `memberId: null` and `objectName: "claude-code"`. The source bad cases are `objectType=agent`, `objectName=claude-code`, `objectVersion=2.x`, `badCaseType=discovery`, `anchor.kind=post_process`; `claude-code` is not a member of this evolution object, so all 4 are after-object discovery cases.
4. **Step 4 turns "no member" into "the first member".** All 4 `attribution` rows also have `memberId: null`; `objectName` is `code-generator`, the target actually used by the probe, while `memberName` is the candidate's `claude-code`. The production report text itself contains "selected_target=code-generator" and "被评估对象 code-generator", proving the attribution executor received the first member instead of the member owning the entry.
5. **The iteration patch already covers both members.** Round 1 of step 6 modifies both `agents/code-generator/AGENT.md` and `skills/codespec-subagent-driven-development/SKILL.md`, so the member-union patch logic itself works; only the round and case rows lack member labels.

### Seven-step conclusion

| Step | Current state | Conclusion |
|---|---|---|
| 1 Selection scope | `targets[]` and `subDirs[]` contain both members; the UI shows members and subdirectories | Multi-member support is correct |
| 2 Session association | The backend associates by member union and returns `members[]`; the frontend table does not render it | Display gap |
| 3 Potential bad cases | Discovery cases have `member_id: null`; the member column uses the case's own object name | Ownership is lost here |
| 4 Object attribution | `member_id` is null; the target silently falls back to the first member; the subtitle is still single-target | Root cause, plus a display gap |
| 5 Clustering and severity | Clusters are run-level by attribution conclusion; source case rows have no member field | Clusters may span members, but display/audit lacks members |
| 6 Iteration | The patch covers both member directories; rounds and case rows do not label members | Works, display gap |
| 7 Final test evaluation | By design the whole run has one score; the changes list does not label members | By design, display gap |

### Prototype before/after (V2 frontend)

This issue involves frontend changes: steps 2/3/4/5/6 need to show member ownership, and step 4's copy, table header and member column must change. The V2 prototype (`plans/ui-prototype-v2/harness-evolution.html`) has been redesigned in that direction, and the before/after captures use the same demo run `EV-20261109-01` (members `deep-research` and `code-review`), the same 1440x900 viewport and the same demo data. "Before" is the `HEAD` prototype exported before this commit; "after" is the prototype in this commit. The screenshots and `capture.mjs` live in `plans/ui-prototype-v2/evidence/multi-member-attribution/`.

| Step | Before (HEAD prototype) | After (this issue prototype) |
|---|---|---|
| 2 - Session association | ![Before - Session association](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/0597b2b400196eb6fb5dc97edae245f07e5300b7/plans/ui-prototype-v2/evidence/multi-member-attribution/before-step2-sessions.png) | ![After - Session association](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/0597b2b400196eb6fb5dc97edae245f07e5300b7/plans/ui-prototype-v2/evidence/multi-member-attribution/after-step2-sessions.png) |
| 3 - Potential bad cases | ![Before - Potential bad cases](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/0597b2b400196eb6fb5dc97edae245f07e5300b7/plans/ui-prototype-v2/evidence/multi-member-attribution/before-step3-potential.png) | ![After - Potential bad cases](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/0597b2b400196eb6fb5dc97edae245f07e5300b7/plans/ui-prototype-v2/evidence/multi-member-attribution/after-step3-potential.png) |
| 4 - Object attribution | ![Before - Object attribution](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/0597b2b400196eb6fb5dc97edae245f07e5300b7/plans/ui-prototype-v2/evidence/multi-member-attribution/before-step4-attribution.png) | ![After - Object attribution](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/0597b2b400196eb6fb5dc97edae245f07e5300b7/plans/ui-prototype-v2/evidence/multi-member-attribution/after-step4-attribution.png) |

Before: the step 4 subtitle only says "attribution per member"; the table has no member column; the attribution report ID shows `deep-research` only as a small sub-label; `code-review` candidates, even when present, show only the case's own `object_name` and no member. After: the subtitle lists both members, a "member distribution" summary shows each member's report and candidate counts, and the table has an "evolution object / member" column with "case object" as the secondary label; the 3 `code-review` candidates are explicitly owned by `code-review`. Steps 2 and 3 also show hit members, member trigger points and the member column.

Note: in the after step 4 screenshot `code-review` shows `0 reports` because this demo's cache hit skipped those 3 candidates, not because attribution fell back; the member column still shows `code-review`, and a fresh run would generate reports for that member. The prototype uses synthetic demo data and contains no production Session content or production screenshots.

### Root cause

This is not a frontend-only problem. The root cause is the backend "case to member" ownership calculation and attribution fallback; the frontend only turns the missing ownership into "one member".

1. **Candidate ownership matches only exact object names and discards the already-computed member entry.** In `apps/api/app/service/evolution/potential.py`, `potential_cases_from` first resolves the member entry used for ordering via `session.entry_for(case.object_type, case.object_name)` (around line 1063); it then computes `target = targets_by_key.get((case.object_type, case.object_name))` (around line 1077), matching only the case's own object name. `claude-code` matches no member, so `member_id=target.member_id if target is not None else None` (around line 1158) becomes null. The identity of the member entry used by `compare_triggers` is thrown away.
2. **Attribution silently falls back to the first member when the member is unknown.** `_target_for` in `apps/api/app/service/evolution/attribution.py` (lines 769-781) returns `targets[0]` when no member matches. That result feeds the attribution input (around line 1295) and the `probe_reports.member_id` write (around line 1374). "No member" therefore becomes "the first member": all 4 cases are attributed to `code-generator`, and the second member never reaches attribution.
3. **The projection uses the case object as the member name.** `_v2_attribution_rows` in `apps/api/app/service/evolution/stages.py` sets `member_name=candidate.object_name or record.probe_object` (around line 1120), while `StepPotentialRow` has only `member_id` and no `memberName`. With a null candidate `member_id`, the frontend can only display `claude-code` as the member.
4. **The frontend renders steps 3 and 4 as a single target.** `StepAttribution.vue` builds the subtitle from `run.evolutionObjectName@run.target.version` (around lines 62-66 and 162) and uses `row.memberName ?? "—"` for the member cell (around lines 331-332); `StepPotential.vue` uses `row.objectName` directly as the member (around lines 114-115); `StepSessions.vue` ignores the backend `members[]`; `StepCaseTable.vue` only has `object_name`, so cluster and iteration source cases have no member column.

The "one member only" symptom is therefore two layers: the backend has no usable member ownership and falls back to the first member, and the frontend does not correct the display using the run member snapshot.

## Goals

- Give every included candidate a deterministic member: the member matching the case's own object when it is a member; otherwise the member entry actually used for ordering; if neither is available, mark it explicitly as "evolution-object level" and never fall back to the first member.
- Resolve attribution targets from the candidate `member_id`. When the member is unknown, use an explicit object-level attribution or a skipped path with a reason; never use another member's prompt, version or definition.
- Project a displayable member name for steps 3 and 4, and show the hit member or "unresolved member" in steps 2/3/4/5/6 instead of disguising the case's own object as a member.
- Preserve single-member historical runs and cache keys; step 7 keeps one score per run by design.
- Add a regression test for the shape of this production run so both members can be owned and displayed correctly.

## Design authority

- [18 §5.2 Binding and attribution](../../../plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因): Session association by member union, candidate ownership via `(evolution_object_id, member_id)`, and attribution by the case's own object.
- [18 §5.4 Patch and evaluation](../../../plans/fullstack-design/18-multi-member-evolution-target.md#54-patch-与评测): the member-directory union and single evaluation submission, confirming the current multi-member patch behavior in step 6.
- [18 §6.4 Run detail](../../../plans/fullstack-design/18-multi-member-evolution-target.md#64-run-详情): steps 2/3 show hit members and the run detail shows members and change scope.
- [#640 Same-repository multiple skills/agents as one evolution object](https://github.com/Shadow-Azure/harness-evolution/issues/640): source of the member model, member snapshots and member union.
- [#746 Promote potential bad-case association and attribution to the evolution object](https://github.com/Shadow-Azure/harness-evolution/issues/746): ownership semantics of `evolution_object_id` and `member_id`, and the boundary that "members are selectors".
- [Agent Note: multiple members in one repository as one evolution object](../../notes/implemented/architecture/2026-11-26-multi-member-target.en.md): member snapshots, binding generations and single-member cache compatibility.

## Implementation

### 1. Candidate ownership (`potential.py`)

- Make the `SessionObjectEntry` lookup return the entry itself rather than only a `TriggerPoint`, or add `entry_for_case(...)` returning `(SessionObjectEntry, TriggerPoint)`, so callers can read the entry's `object_type / object_name`.
- In `potential_cases_from`, assign a discovery case to the member entry actually used by `compare_triggers`: use the case's own member when its object matches a member; otherwise use the entry member; if neither exists, leave `member_id=None` and mark it explicitly as object-level.
- Write `PotentialCase.member_id`, `object_type`, `object_name` and `object_revision` accordingly, so candidates and `probe_reports` carry the right ownership; keep the case's own object in `source_evidence` as audit context.

### 2. Attribution target (`attribution.py`)

- `_target_for` matches `AttributionTarget.member_id` from `candidate.member_id` first, then by object identity; delete the `return targets[0]` fallback.
- When the member is unknown, do not borrow another member: either build an explicit object-level target (evolution object only, no member) or skip with a closed reason recorded in progress/events. Pick one during implementation and put it into the contract and UI copy.
- Keep single-member and historical runs unchanged: with one member the existing path still resolves to that member, and cache keys and manifests stay byte-compatible.

### 3. Projection and contracts (`stages.py`, `runs.py`, `packages/contracts`)

- Add `member_name` to `StepPotentialRow`, resolved from `run.targets` by `member_id`; resolve `StepAttributionRow.member_name` the same way, never from `candidate.object_name`.
- Add member ownership fields (at least `member_id`, `member_name`) to `StepClusterCase` so the step 5/6 source case tables can label members; add the round/final member list where needed, derived from patch file paths and cluster cases.
- Regenerate OpenAPI and frontend types; do not change `targets[]`, `subDirs[]` or the single-member compatibility fields.

### 4. Frontend (`apps/web/src/pages/evolution`)

- `StepAttribution.vue`: change the subtitle to "this run has N members: ..." and use `row.memberName` in the member cell, showing "unresolved member" when unknown; pass the resolved member to the feedback component.
- `StepPotential.vue`: use the new `memberName` for the member column instead of `objectName`; keep the case's own object as context.
- `StepSessions.vue`: render the backend `members[]` (deduplicated, with type) so users can see which members a Session hit.
- `StepCaseTable.vue`, `StepClusters.vue`, `StepIterations.vue`, `StepFinal.vue`: show members on source cases, rounds and changes; step 7 keeps one score per run and does not add per-member scores.
- Keep `runDetail.ts` as the single member-snapshot helper; avoid substituting `run.target` for `run.targets[]` inside components.

### 5. Tests and documentation

- API unit tests: two members plus a `claude-code` discovery case; assert the candidate uses the entry member, the attribution target is that member, and the first member is not used; cover the unknown-member object-level/skip path.
- Projection tests: `StepPotentialRow.memberName`, `StepAttributionRow.memberName` and `StepClusterCase.memberName` come from `run.targets` and never equal the case's own object name.
- Web component tests: with two members, the subtitle and member column show both; single-member copy is unchanged; member labels are visible in steps 2/5/6.
- E2E: add "one two-member configuration + one discovery case whose object is not a member" and verify steps 3/4 do not collapse to the first member.
- Add or update an Agent Note in the implementation PR recording the ownership priority and the "no first-member fallback" decision; sync design doc 18 §5.2 if needed.

## Implementation steps

1. Preserve the entry member identity in `potential.py`, write candidate `member_id`, and add an API test for "discovery case belongs to the entry member".
2. Resolve attribution targets by `member_id` in `attribution.py`, remove the `targets[0]` fallback, and add the object-level/skip branch with its contract and event.
3. Add member-name projection in `stages.py`, update `StepClusterCase` and other DTOs, and regenerate contracts.
4. Update step 2/3/4/5/6 frontend components and copy, with Web component tests.
5. Add API and E2E regressions using the shape of this production run and verify both members appear.
6. Run the gates and open a PR; include before/after member-distribution evidence in the PR description without Session content.

## Dependencies and boundary

- Dependencies: no new prerequisite issue; `#640` and `#746` already provide member snapshots, the `evolution_object_id` / `member_id` ownership columns and the binding union.
- Boundary: fix only member ownership resolution, attribution target selection, projection and display; do not change the run's single-baseline/single-evaluation model, the clustering algorithm, or per-member independent evaluation/scores.
- Compatibility: single-member runs, historical runs and V1 read endpoints keep current behavior; `probe_reports` column semantics do not change and cache keys are not migrated.

## Verification

```sh
pnpm test:api
pnpm test:web
pnpm typecheck
pnpm typecheck:web
pnpm contract:check
pnpm test:e2e --pattern multi-member
```

- API unit test: in a fixture with two members and a `claude-code` discovery case, candidate `member_id` equals the ordering entry member and the attribution target equals that member; a case with no entry member becomes object-level or explicitly skipped and never hits `targets[0]`.
- Projection test: `StepPotentialRow.memberName` and `StepAttributionRow.memberName` come from `run.targets` and are not `claude-code`; single-member historical runs keep their fields and copy.
- Web test: with two members, steps 3/4 show both member names; step 2 shows member chips; the step 4 subtitle no longer says it applies to the first member only.
- E2E: a two-member configuration reaches step 4 with visible ownership for both members, and unresolved items show "unresolved member".
- Production-shape read-only check: after the fix, the 4 candidates in this run no longer all have `memberId=null`; under the current entry semantics the expectation is 3 cases owned by `codespec-subagent-driven-development` and 1 by `code-generator`, with attribution targets following the member distribution instead of all `code-generator`. The implemented fixture assertion is the source of truth.

## Acceptance

- In a run with two members and discovery cases, every candidate has a definite member or an explicit "object-level" marker; no `member_id=null` is later consumed as the first member.
- Step 4 shows the real member on every row; a second member with zero reports is still visible in the member summary/filter; the subtitle no longer uses single-member wording.
- Attribution report targets match the candidate members; multiple members in one run can each get reports without overwriting each other.
- Steps 2/3/5/6 show case/round member ownership; step 7 still has one run score.
- Single-member historical runs, V1 read endpoints and existing cache keys do not regress.
- Regression tests cover the production run's "discovery case whose object is not a member" shape and fail before the fix.

## Gates and CI

- `pnpm lint:api`, `pnpm typecheck:api`, `pnpm test:api`, `pnpm test:web`, `pnpm typecheck:web`, `pnpm contract:check`, `pnpm test:e2e`.
- `pnpm verify:flow`, `pnpm verify:docs`, `pnpm test:gates`; commit and PR titles carry `(#N)` and the diff stays within this issue's scope.
- API unit tests and Web component tests must explicitly cover "two members + non-member case", not only single-member compatibility.

## Non-goals

- Do not change evaluation to per-member submission or per-member scores; step 7 keeps one score per run.
- Do not redesign clustering or split each cluster per member; only add member labels to source cases.
- Do not add database tables/columns or migrations; reuse the `evolution_object_id` / `member_id` ownership columns.
- Do not change the binding worker's member union or candidate rules, or the attribution Skill prompt protocol and executor selection.
- Do not change the semantics of V1 six-step read endpoints or how historical runs render.
