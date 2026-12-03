# Fix multi-member attribution falling back to the first member (potential association stays object-level)

English | [中文](bugfix-multi-member-attribution-ownership.md)

```yaml flow
kind: issue
id: bugfix-102
milestone: bugfix
depends: []
priority: P2
status: done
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
adr:
  - ../../notes/implemented/feature/2026-12-03-multi-member-object-level-attribution.md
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

### Clarification: potential association is already object-level

The requester pointed out that potential bad-case matching should be at the **evolution-object** level, not the member level. Production data and code confirm that the candidate association is already object-level, and `member_id=null` is **not a defect**:

- `binding_worker` queries Sessions by the union of the evolution object's members; any member appearing associates the Session;
- candidate rows express association via `(evolution_object_id, bad_case_id)`; `member_id` is recorded only when the case's own object is one of the members;
- all 4 cases in this run have `objectType=agent`, `objectName=claude-code`, `badCaseType=discovery`, `anchor.kind=post_process`; `claude-code` is not a member, so all 4 candidate rows have `memberId=null`. That is the design from [#746](https://github.com/Shadow-Azure/harness-evolution/issues/746), not lost candidate ownership.

The real defect is in **step 4 attribution**: an object-level candidate reaches `_target_for`, finds no member, and silently falls back to `targets[0]`; the attribution executor therefore only sees the first member `code-generator`, and the second member never participates. Step 3's UI then shows the case's own object `claude-code` as a member, which makes the user see "only one member was matched".

### Analysis and evidence

Reading `GET /api/evolution/runs/{run_id}` and each of the seven `steps/*` endpoints shows:

1. **Configuration, launch and selection are correct.** `run.targets[]` returns both members and `run.workspace.subDirs[]` contains both `agents/code-generator` and `skills/codespec-subagent-driven-development`; step 1 also returns both members in `condition.targets[]`. The run card and step 1 render both member chips.
2. **Session association works by member union, i.e. object-level.** All 4 Sessions are associated; step 2 returns the hit members in `members[]` (for example `["codespec-subagent-driven-development", "code-generator", "code-generator"]`), but the current frontend does not render that field.
3. **Step 3 candidates are object-level, not member-level.** All 4 `potential` rows have `memberId: null` and `objectName: "claude-code"`. That matches "associate when any member appears; attribute by the case's own object"; `member_id` only has a value when the case object is a member. The current UI puts `objectName` directly into the "member" column, conflating "case object" with "evolution object member".
4. **Step 4 turns "no member" into "the first member"; this is the root cause.** All 4 `attribution` rows have `memberId: null`; `objectName` is `code-generator`, the target actually used by the probe, while `memberName` is the candidate's `claude-code`. The production report text itself contains "selected_target=code-generator" and "被评估对象 code-generator", proving the attribution executor received the first member instead of judging the whole evolution object.
5. **The iteration patch already covers both members.** Turn 1 of step 6 modifies both `agents/code-generator/AGENT.md` and `skills/codespec-subagent-driven-development/SKILL.md`, so the member-union patch logic itself works; only the turn and case rows lack attribution-member labels.

### Seven-step conclusion

| Step | Current state | Conclusion |
|---|---|---|
| 1 Selection scope | `targets[]` and `subDirs[]` contain both members; the UI shows members and subdirectories | Multi-member support is correct |
| 2 Session association | The backend associates by member union and returns `members[]`; the frontend table does not render it | Display gap |
| 3 Potential bad cases | Candidate association is object-level; `member_id=null` follows the design; the UI treats the case object as a member | Association logic is correct; display semantics are wrong |
| 4 Object attribution | Object-level candidates fall back to the first member via `targets[0]`; the subtitle is still single-target | Root cause, plus a display gap |
| 5 Clustering and severity | Clusters are run-level by attribution conclusion; source case rows have no attribution-member field | Clusters may span members, but display/audit lacks members |
| 6 Iteration | The patch covers both member directories; turns and case rows do not label members | Works, display gap |
| 7 Final test evaluation | By design the whole run has one score; the changes list does not label members | By design, display gap |

### Prototype before/after (V2 frontend)

This issue involves frontend changes: steps 2/3/4/5/6 need to show "object-level association + attribution member" correctly; step 3 must not treat the case object as a member, and step 4 must not show only the first member. The V2 prototype (`plans/ui-prototype-v2/harness-evolution.html`) has been redesigned in that direction, and the before/after captures use the same demo run `EV-20261109-01` (members `deep-research` and `code-review`), the same 1440x900 viewport and the same demo data. "Before" is the `HEAD` prototype before the change; "after" is the prototype in this issue. The screenshots and `capture.mjs` live in `plans/ui-prototype-v2/evidence/multi-member-attribution/`.

| Step | Before (HEAD prototype) | After (this issue prototype) |
|---|---|---|
| 2 - Session association | ![Before - Session association](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/523ede06cd749b0024bad829215a1284c160d7d4/plans/ui-prototype-v2/evidence/multi-member-attribution/before-step2-sessions.png) | ![After - Session association](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/523ede06cd749b0024bad829215a1284c160d7d4/plans/ui-prototype-v2/evidence/multi-member-attribution/after-step2-sessions.png) |
| 3 - Potential bad cases | ![Before - Potential bad cases](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/523ede06cd749b0024bad829215a1284c160d7d4/plans/ui-prototype-v2/evidence/multi-member-attribution/before-step3-potential.png) | ![After - Potential bad cases](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/523ede06cd749b0024bad829215a1284c160d7d4/plans/ui-prototype-v2/evidence/multi-member-attribution/after-step3-potential.png) |
| 4 - Object attribution | ![Before - Object attribution](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/523ede06cd749b0024bad829215a1284c160d7d4/plans/ui-prototype-v2/evidence/multi-member-attribution/before-step4-attribution.png) | ![After - Object attribution](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/523ede06cd749b0024bad829215a1284c160d7d4/plans/ui-prototype-v2/evidence/multi-member-attribution/after-step4-attribution.png) |

Before: step 3 treats the case's own `object_name` as a member; step 4's subtitle only says "attribution per member", the table has no attribution-member column, the report ID only shows `deep-research` as a small sub-label, and the `code-review` candidates are invisible. After: step 3 explicitly shows "evolution object = agent-skills" and "potential association - object-level", with the case object and Session hit members separated; step 4 shows "evolution object / attribution member" from the attribution conclusion, and the member distribution includes `deep-research`, `code-review` and "object-level", no longer treating the case object as a member or falling back to the first member.

Note: in the after step 4 screenshot `code-review` shows `0 reports` because this demo's cache hit skipped those 3 candidates, not because attribution fell back; `deep-research` and the non-member `Explore`/`workflow` cases show member-level and object-level respectively. The prototype uses synthetic demo data and contains no production Session content or production screenshots.

### Root cause

This is not a frontend-only problem, and it is not "the candidate forgot to write a member". The root cause is:

1. **Potential association is object-level and correct; do not force a member at candidate time.** In `apps/api/app/service/evolution/potential.py`, `potential_cases_from` uses `target = targets_by_key.get((case.object_type, case.object_name))` (around line 1077) to record `member_id` only when the case's own object is a member (around line 1158); for `claude-code` it stays null. The candidate is associated with the run via `(evolution_object_id, bad_case_id)`, matching [#746](https://github.com/Shadow-Azure/harness-evolution/issues/746)'s "members are selectors and do not carry association identity". Changing null to an entry member would wrongly make an object-level case member-level.
2. **Attribution silently falls back to the first member when the member is unknown.** `_target_for` in `apps/api/app/service/evolution/attribution.py` (lines 769-781) returns `targets[0]` when no member matches; that result feeds the attribution input (around line 1295) and the `probe_reports.member_id` write (around line 1374). An object-level case therefore becomes a first-member case: all 4 are attributed to `code-generator`, and the second member never reaches attribution.
3. **The projection uses the case object as the member name.** `_v2_attribution_rows` in `apps/api/app/service/evolution/stages.py` sets `member_name=candidate.object_name or record.probe_object` (around line 1120), while `StepPotentialRow` has only `member_id` and no member name/object-level marker. With a null candidate `member_id`, the frontend can only display `claude-code` as the member.
4. **The frontend renders steps 3 and 4 as a single target.** `StepAttribution.vue` builds the subtitle from `run.evolutionObjectName@run.target.version` (around lines 62-66 and 162) and uses `row.memberName ?? "—"` for the member cell (around lines 331-332); `StepPotential.vue` uses `row.objectName` directly as the member (around lines 114-115); `StepSessions.vue` ignores the backend `members[]`; `StepCaseTable.vue` only has `object_name`, so cluster and iteration source cases have no attribution-member column.

## Goals

- **Keep potential association at evolution-object level**: candidates continue to express association via `(evolution_object_id, bad_case_id)`; `member_id` is recorded only when the case's own object is a member, and stays null for non-member objects; do not force a member onto a candidate for display purposes.
- For object-level candidates, attribution must use an explicit object-level path (carrying all of the evolution object's member definitions/context) or skip with a closed reason; remove the `targets[0]` fallback and never silently use the first member's definition or prompt.
- An attribution report writes `member_id`/member name only when its conclusion identifies a member; otherwise it records object-level/unresolved, and the UI shows "object-level" without borrowing another member.
- Steps 2/3/4/5/6 clearly distinguish "evolution object / case object / Session hit members / attribution member"; step 3 no longer treats the case object as a member, and step 4 no longer shows only the first member.
- Preserve single-member historical runs and cache keys; step 7 keeps one score per run by design.

## Design authority

- [18 §5.2 Binding and attribution](../../../plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因): Session association by member union, candidate ownership via `(evolution_object_id, member_id)`, attribution by the case's own object.
- [18 §5.4 Patch and evaluation](../../../plans/fullstack-design/18-multi-member-evolution-target.md#54-patch-与评测): the member-directory union and single evaluation submission, confirming the current multi-member patch behavior in step 6.
- [18 §6.4 Run detail](../../../plans/fullstack-design/18-multi-member-evolution-target.md#64-run-详情): steps 2/3 show hit members and the run detail shows members and change scope.
- [#640 Same-repository multiple skills/agents as one evolution object](https://github.com/Shadow-Azure/harness-evolution/issues/640): source of the member model, member snapshots and member union.
- [#746 Promote potential bad-case association and attribution to the evolution object](https://github.com/Shadow-Azure/harness-evolution/issues/746): candidates use the evolution object as association identity, `member_id` is the hit member, and "members are selectors"; this issue corrects the attribution-stage fallback, not the candidate stage.
- [Agent Note: multiple members in one repository as one evolution object](../../notes/implemented/architecture/2026-11-26-multi-member-target.en.md): member snapshots, binding generations and single-member cache compatibility.

## Implementation

### 1. Candidate association (`potential.py`) - keep object-level, do not change member ownership

- Keep the object-level semantics: `evolution_object_id` is the association identity; `member_id` is written only when the case's own object is a member; non-member objects such as `claude-code` stay null.
- Make the "object-level trigger point" explicit: multi-member ordering uses the earliest member entry (or the existing equivalent rule) as the object-level baseline, not as a per-case member choice.
- Do not add "assign discovery cases to the entry member" logic; when a member is needed, the attribution conclusion decides it.

### 2. Attribution target (`attribution.py`) - object-level cases go through object-level attribution

- `_target_for` matches `candidate.member_id`/object identity first; delete the `return targets[0]` fallback.
- When the member is unknown, do not borrow another member: build an explicit object-level attribution target (carrying all of the run's member definitions/versions/context, with `member_id=null` in the manifest), or skip with a closed reason recorded in progress/events. Pick one during implementation and put it into the contract and UI copy.
- The attribution executor for object-level cases must be able to access all members' definitions and entry points, not just the first member; the report writes `member_id` only when the conclusion identifies one.
- Keep single-member and historical runs unchanged: with one member the existing path still resolves to that member, and cache keys/manifests stay byte-compatible; object-level and member-level cache keys are separate.

### 3. Projection and contracts (`stages.py`, `runs.py`, `packages/contracts`)

- Do not add "candidate member ownership" to `StepPotentialRow`; keep the case's own object and add an explicit object-level marker (for example `objectLevel: true`). `StepAttributionRow.member_name` comes only from the attribution report's `member_id`, never from `candidate.object_name`; add object-level/unresolved markers.
- Add attribution-member fields to `StepClusterCase` (at least `member_id`, `member_name`, `object_level`) so step 5/6 source cases can show "attribution member / object-level"; add the per-turn attribution-member list to `StepRound`/`StepFinalChange` where needed.
- Regenerate OpenAPI and frontend types; do not change `targets[]`, `subDirs[]` or the single-member compatibility fields.

### 4. Frontend (`apps/web/src/pages/evolution`)

- `StepPotential.vue`: change "evolution object · member" to "evolution object / case object / Session hit members (context)"; mark the candidate as object-level and do not treat the case object as a member.
- `StepAttribution.vue`: list all members in the subtitle; change the column to "evolution object · attribution member", showing a member when the report identifies one and "object-level" otherwise; compute the member distribution from reports (member-level + object-level), not from forced candidate ownership.
- `StepSessions.vue`: render the backend `members[]` (deduplicated, with type) so users can see which members a Session hit; this is context for object-level association.
- `StepCaseTable.vue`, `StepClusters.vue`, `StepIterations.vue`, `StepFinal.vue`: show the attribution member or "object-level" on source cases, turns and changes; step 7 keeps one score per run.
- Keep `runDetail.ts` as the single member-snapshot helper; avoid substituting `run.target` for `run.targets[]` inside components.

### 5. Tests and documentation

- API unit tests: two members plus a `claude-code` discovery case; assert the candidate `member_id` stays null (object-level), the attribution target is object-level (containing both members) or explicitly skipped, and never falls to `code-generator`; a case whose own object is a member still resolves to that member.
- Projection tests: `StepAttributionRow.member_name` comes from the report, not the candidate object; `StepClusterCase` member/object-level markers; single-member historical fields unchanged.
- Web component tests: step 3 shows "evolution object / object-level" and does not treat the case object as a member; step 4 shows all members and the object-level bucket; step 2 shows hit members; steps 5/6 show attribution member or object-level.
- E2E: add "one two-member configuration + one discovery case whose object is not a member" and verify the association stays object-level and attribution does not fall back to the first member.
- Add or update an Agent Note in the implementation PR recording the "candidate object-level, attribution member optional" boundary; sync design doc 18 §5.2 and the #746 explanation if needed.

## Implementation steps

1. Keep object-level candidates and `member_id=null` semantics in `potential.py`, with an API test that a discovery case is not forced to a member.
2. Resolve attribution targets by `member_id`/object in `attribution.py`, add the object-level target or explicit skip, remove the `targets[0]` fallback, and add its contract/event.
3. Add attribution-member/object-level projection in `stages.py`, update `StepClusterCase` and other DTOs, and regenerate contracts.
4. Update step 2/3/4/5/6 frontend components and copy, with Web component tests.
5. Add API and E2E regressions using the shape of this production run and verify both "object-level candidate" and "attribution member/object-level" appear.
6. Run the gates and open a PR; include before/after attribution-member distribution evidence in the PR description without Session content.

## Dependencies and boundary

- Dependencies: no new prerequisite issue; `#640` and `#746` already provide member snapshots, the `evolution_object_id` / `member_id` ownership columns and the binding union.
- Boundary: fix only attribution target selection, object-level/member-level projection and display; do not change candidate association to member level, the run's single-baseline/single-evaluation model, the clustering algorithm, or per-member independent evaluation/scores.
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

- API unit test: in a fixture with two members and a `claude-code` discovery case, the candidate `member_id` stays null (object-level); the attribution target is the object-level target containing both members or an explicit skip, never `targets[0]`; a case whose own object is a member resolves to that member.
- Projection test: step 3 does not project `claude-code` as a member; step 4's `memberName` comes from the report and non-member cases show object-level; single-member historical fields and copy are unchanged.
- Web test: with two members, step 3 shows "evolution object / object-level / case object"; step 4 shows both members and the "object-level" bucket; step 2 shows member chips; the step 4 subtitle no longer says it applies to the first member only.
- E2E: a two-member configuration reaches step 4 with object-level cases shown as object-level and member cases shown as their member; nothing falls entirely to the first member.
- Production-shape read-only check: after the fix, the 4 candidates in this run still have `memberId=null` (the correct result of object-level association); attribution reports are object-level or evidence-identified members, not all `code-generator`. The implemented fixture assertion is the source of truth.

## Acceptance

- Potential association stays object-level: in a run with two members and discovery cases, a candidate `member_id` may be null and is never consumed as the first member; no candidate is forced to a member for display.
- Step 4 shows the attribution member or "object-level"; a second member with zero reports is still visible in the member summary; the subtitle no longer uses single-member wording.
- Attribution report targets match the candidate's object-level/member-level semantics: member cases use their member, non-member cases use object-level or an explicit skip, without overwriting each other.
- Steps 2/3/5/6 distinguish "object-level association / Session hit members / attribution member"; step 7 still has one run score.
- Single-member historical runs, V1 read endpoints and existing cache keys do not regress.
- Regression tests cover the production run's "discovery case whose object is not a member" shape and fail before the fix.

## Gates and CI

- `pnpm lint:api`, `pnpm typecheck:api`, `pnpm test:api`, `pnpm test:web`, `pnpm typecheck:web`, `pnpm contract:check`, `pnpm test:e2e`.
- `pnpm verify:flow`, `pnpm verify:docs`, `pnpm test:gates`; commit and PR titles carry `(#N)` and the diff stays within this issue's scope.
- API unit tests and Web component tests must explicitly cover "two members + non-member case", not only single-member compatibility.

## Non-goals

- Do not change candidate association to member level, or force a member onto discovery cases for display.
- Do not change evaluation to per-member submission or per-member scores; step 7 keeps one score per run.
- Do not redesign clustering or split each cluster per member; only add attribution-member/object-level labels to source cases.
- Do not add database tables/columns or migrations; reuse the `evolution_object_id` / `member_id` ownership columns.
- Do not change the binding worker's member union or candidate rules, or the attribution Skill prompt protocol and executor selection.
- Do not change the semantics of V1 six-step read endpoints or how historical runs render.


## Delivery

- Implementation PR [#777](https://github.com/Shadow-Azure/harness-evolution/pull/777) is merged into main with green CI: explicit object-level skip, step 3/4 projection and UI, historical-report compatibility, Agent Note, design doc 18 §5.2, V2 prototype and real-browser E2E are all in place.
- Smoke evidence is in the PR #777 description and release `smoke-777-20261203` (the same synthetic run before/after; not committed to the repo).
- Known limitation: existing wrong reports from an already-run production run are not rewritten; correcting that run needs a follow-up re-attribution/pointer-clear path. A full multi-member executor remains a follow-up issue.
