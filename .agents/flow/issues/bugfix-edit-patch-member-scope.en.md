# Attribution member and edit patch scope diverge: patch generation lacks a member scope

English | [中文](bugfix-edit-patch-member-scope.md)

```yaml flow
kind: issue
id: bugfix-114
milestone: bugfix
depends:
  - bugfix-102
  - bugfix-106
priority: P2
status: ready
scope:
  - apps/api/app/**
  - apps/api/tests/**
  - apps/web/src/**
  - packages/contracts/**
  - tests/e2e/**
  - plans/**
  - .agents/**
adr: []
github:
  number: 814
  url: https://github.com/Shadow-Azure/harness-evolution/issues/814
```

## Background

At 15:43 (+08) on 2026-12-04, production workspace `01M7KJ05ENF9784GPBDV544VB0` started full run [`01M9004SE7E4ZNS1SA1RV5K6M2`](http://8.149.232.63/workspaces/01M7KJ05ENF9784GPBDV544VB0/evolution/runs/01M9004SE7E4ZNS1SA1RV5K6M2). The evolution object `01M8WRB9Y7RMGKPYJE1345VADE` (`code-generator`) has two members: `agent:code-generator` (`agents/code-generator`, member `01M8WRB9YN3X4YKDDEHAY4DWMJ`) and `skill:codespec-subagent-driven-development` (`skills/codespec-subagent-driven-development`, member `01M8WRB9YNFXV7DB4PAX7MV86E`).

Of the four attribution conclusions in step 4, three point at `codespec-subagent-driven-development` and one at `code-generator`; step 5 forms three clusters. The first turn in step 6 (cluster `01M901ECX67QDKKSS8QGHYWZ8G`) has source case `swe-31d26398caa9f2cc7fde`; the step-4 row attributes it to `codespec-subagent-driven-development` (`objectLevel=false`, `objectVersion=digest:422aa583…`), yet the turn patch contains both `agents/code-generator/AGENT.md` and `skills/codespec-subagent-driven-development/SKILL.md`, and path ordering puts `agents/code-generator/AGENT.md` in the first block. That is why the reporter saw “attribution says codespec but the edit patch modifies code-generator”.

### Production evidence

| Layer | Production value | Meaning |
|---|---|---|
| Step-4 attribution row | `badCaseId=swe-31d26398caa9f2cc7fde`, `memberName=codespec-subagent-driven-development`, `objectLevel=false`, `attributionId=01M90194RSVZ1BCJ6RAJRNV22W` | Attribution correctly points at the skill member |
| Step-6 turn 1 | `roundId=01M901ENC2HYP3TS6PFA5S3SEC`, turn case `memberName=codespec-subagent-driven-development` | The turn's source case is also labelled codespec |
| Generated patch | `files=[agents/code-generator/AGENT.md, skills/codespec-subagent-driven-development/SKILL.md]`, `Harness-Patch-Hash: sha256:513bff…` | It does not only change code-generator; the skill file is included |
| Patch note | “complete the per-task review convergence criteria, iteration cap and time-budget guardrails for the codespec-subagent-driven-development skill, and add one-shot batch handling and closure-evidence reporting discipline to code-generator” | The model explicitly declared the cross-member extension |
| Candidate commit body | The “## 问题” section says “the cluster of `code-generator@openspec-cn-main-copy-ar-a7ec200-claude-core` … contains source issue swe-31d26398caa9f2cc7fde” | The commit message names the first member as the cluster's object |
| Page rendering | `DiffView` renders files in path order without member labels; `StepCaseTable` has an “attribution member” column | The two surfaces disagree within one turn |

The run is currently blocked after an evaluation-stage timeout (`stage=eval`, `asset_source_validation_timeout`); it is unrelated to this issue, and turns 2 and 3 have no patch yet.

### Why this is neither a bad attribution binding nor an out-of-scope patch

- The step-4 row's `memberId`, `objectName` and `objectVersion` all belong to `codespec-subagent-driven-development` and `digest:422aa583…`, matching the run's member snapshot; the case was not bound to another member.
- Both patch files fall inside the member union returned by `_run_allowed_paths()`, and the applier rejected no edit; `SKILL.md` really does receive the root-cause fix (“审查循环的收敛与停止策略” and related sections). The patch neither only changes code-generator nor writes outside the object.
- The real problem is that attribution is member-level while patch generation is object-level, and the two are not connected in data, prompt or page. The model freely picks files from the prompt's object union and writes the “add convergence discipline to code-generator” mitigation as a cross-member change; the file list and commit body do not state that ownership either.

### Root cause

1. **The attributed member never enters the patch-generation path.** `build_candidate_trace()` builds `CandidateSource` from `ProbeHitRow` and keeps only `probe_id`, `bad_case_ids`, `session_id`, `description` and `analysis`, dropping `probe_object`/`attribute_type`; `CandidateTrace` has no member set. `ProbeHitRow` already carries `probe_object` when `list_rows_by_ids()` reads it, so the information is lost at the patch boundary; `probe_reports.member_id` is not selected either, so member-level and object-level reports cannot be distinguished.
2. **Patch generation is allowed across the object union.** `AgentEditPatchSource.build_bundle()` calls `_run_allowed_paths(run)` to take the union of every member directory, and `_edit_prompt()` writes only “对象：code-generator@…、codespec@…” plus the allowed globs. It never says which member(s) the cluster's conclusion points at, nor asks for a cross-member reason. The model can therefore write both the root-cause fix and a mitigation into any member; design document 18 §5.4 describes exactly this object-level behavior, and member-level patch semantics were never defined.
3. **The commit message names the cluster after the first member.** The “## 问题” section in `_message_sections()` always uses `run.target_name` (the first member, `code-generator`) instead of the cluster's attributed member, so the same candidate body says “the cluster of code-generator@…” while steps 4 and 6 say codespec.
4. **Only cases carry a member label; patch files do not.** `StepIterations.vue` renders source cases through `StepCaseTable` (which has the attribution-member column) and patch files through `DiffView`; `DiffView` only splits on `diff --git` and never labels a file's member or a cross-member change. Path ordering puts `agents/…` first, which amplifies the “only code-generator changed” impression.

### Impact

- Reviewers cannot distinguish an intentional cross-member mitigation from a wrong-object or scope leak; the two look identical on the page today.
- The commit body is an immutable audit record, yet it assigns the cluster to the first member; later per-member statistics for acceptance, cost and rollback scope are wrong.
- Member-level conclusions and object-level actions have no contract, so any future multi-member object can raise the same question; if patch generation later becomes member-scoped, no ownership data is available to support it.

## Goals

- Make patch generation carry the cluster's attributed member set explicitly: a member-level cluster declares the member(s), an object-level cluster declares “object-level”, and that ownership is passed into the `EditPlan` prompt and the persisted patch.
- Make the commit message and step-6 UI describe the cluster and patch by attributed member: label every file with its member and mark files outside the attributed set as “cross-member”.
- Keep legitimate cross-member changes possible: a cross-member edit is not an error, but it must be visible and auditable; the prompt requires the plan to state the cross-member reason in its rationale.
- Keep single-member runs, object-level clusters and historical patch reads compatible; do not rewrite historical commits or patch ownership.
- Update design document 18 §5.4 and add an Agent Note.

## Design authority

- [`plans/fullstack-design/18-multi-member-evolution-target.md` §5.2](../../../plans/fullstack-design/18-multi-member-evolution-target.md): attribution conclusions are expressed as `(evolution_object_id, member_id)`; a member-level report's `probe_object` is the member name, and an object-level report has `member_id=null`.
- [`plans/fullstack-design/18-multi-member-evolution-target.md` §5.4](../../../plans/fullstack-design/18-multi-member-evolution-target.md): it currently only says `_allowed_paths(sub_dirs)` returns multiple globs and `_edit_prompt` lists members; this issue adds the missing “attributed member → patch scope” contract.
- [`plans/fullstack-design/07-backend-implementation.md` §5.5.4](../../../plans/fullstack-design/07-backend-implementation.md): the EditPlan `allowed_paths`, per-edit status and `PatchBundle` contracts.

## Implementation

- Feed attribution into the trace: add `probe_reports.member_id` to `ProbeHitRow`/`_hit_selection()`; add member fields (`object_type`, `object_name`, `member_id`, `sub_dir`) to `CandidateSource`; expose an ordered, de-duplicated `members` tuple and `objectLevel` on `CandidateTrace`; `build_candidate_trace()` fills them from probe rows instead of dropping `probe_object`.
- Declare scope in the prompt: `_edit_prompt()` gains an “attributed members” section (member-level lists each `type:name` and subdirectory; object-level says “object-level conclusion, no single member”) and adds a contract rule: “put the root-cause fix in the attributed member; if another member must change, state the cross-member reason in that edit's rationale”. `_run_allowed_paths()` keeps the object union and does not hard-block cross-member fixes.
- Persist and project patch ownership: `PatchSource`/`PatchBundle` computes each file's member (longest `run.targets[].sub_dir` prefix match) and `crossMember` (not in the cluster's attributed member set); the persisted patch payload gains `files[].member` and `files[].crossMember`, with read-side compatibility for old rows (default `null`).
- Commit message: the “## 问题” section uses the cluster's attributed member(s) instead of `run.target_name` (list all for multi-member clusters; write “object-level” for object-level clusters); “## 改动” lists each file with its member and cross-member marker.
- Frontend: `StepIterations.vue` shows attributed-member chips in the cluster header (“object-level” for object-level clusters); `DiffView.vue` shows a member chip per file and a “cross-member” tag when `crossMember` is true; the member column in `StepCaseTable` uses the same wording.
- Contracts and tests: add patch-file ownership fields (and a turn attributed-members field if adopted) to `packages/contracts` and run `pnpm contract:generate`; API unit tests cover the prompt, commit message and member matching; Web component tests and a two-member E2E case cover “attribution codespec, patch contains code-generator” rendering and labels.
- Documentation: update the patch part of 18 §5.4 and add or update an Agent Note recording the “member-level attribution + object-level patch with explicit scope” decision.

## Implementation steps

1. Add failing tests first: `_edit_prompt()` contains the attributed member, `build_candidate_trace()` retains members, `_message_sections()` uses the attributed member, and patch-file ownership/`crossMember` is computed.
2. Add `probe_reports.member_id` selection and the `CandidateSource`/`CandidateTrace` fields; run API unit tests.
3. Change `_edit_prompt()` and `_message_sections()`, adding single-member and object-level compatibility assertions.
4. After patch generation, map each file to a member by `run.targets[].sub_dir`; extend `PatchBundle`, the persisted payload and read compatibility.
5. Update contracts and the `StepIterations`/`DiffView` components; add Web tests.
6. Add a two-member E2E case: both the attributed member and patch-file ownership are shown, and cross-member files carry a label.
7. Update the design document and Agent Note, then run the gates.

## Dependencies and boundary

- Depends on: bugfix-102 (member-level attribution and `probe_reports.member_id`), bugfix-106 (object-level reports and `objectLevel` projection).
- Do not rewrite historical commits or historical patch ownership; old patches read with `member`/`crossMember` as null and the page falls back to file paths only.
- Do not change the evaluation platform or the run's member selection in this issue; do not force an object-level cluster onto one member.
- Delivery boundary: only scope declaration, ownership projection and presentation; do not change the object-union semantics of `allowed_paths`.

## Verification

```sh
pnpm test:api -- tests/evolution
pnpm test:web -- src/pages/evolution
pnpm contract:check
pnpm test:e2e -- --pattern "multi-member|member-scope"
pnpm verify:flow
```

- `_edit_prompt` unit tests assert the “attributed members” section contains `codespec-subagent-driven-development`; an object-level input asserts no single member name appears.
- Production-shape replay (two members, case attributed to codespec): `build_candidate_message`'s “## 问题” mentions codespec and no longer says “the cluster of code-generator@…”; in patch-file ownership, `agents/code-generator/AGENT.md` is marked `crossMember=true` and `skills/codespec-subagent-driven-development/SKILL.md` is marked with the attributed member.
- Web tests assert both the cluster header and file blocks show codespec; a cross-member file shows “cross-member”; an object-level cluster shows “object-level”.
- E2E passes on the two-member fixture and existing single-member cases do not regress.

## Acceptance

- A member-level cluster's patch prompt explicitly names the attributed member; an object-level cluster says “object-level” and never borrows the first member.
- The commit message “## 问题” uses the cluster's attributed member instead of always using `run.target_name`; object-level clusters say so.
- Every patch file in step 6 has a member label (or the old-data fallback), and cross-member files have a visible tag; the “attribution member” and patch-file ownership views agree.
- Cross-member changes are neither silently dropped nor treated as errors; the requirement to explain them in the plan rationale is in the prompt.
- Single-member runs and historical patch reads stay compatible; `pnpm verify:flow`, `pnpm contract:check`, API/Web/E2E tests pass.

## Gates and CI

- `pnpm verify:flow` (new issue trio and numbering), `pnpm contract:check` (contract changes), `pnpm test:api`, `pnpm test:web`, `pnpm test:e2e`, `pnpm lint:docs`/`pnpm verify:docs` (docs and i18n pairing).
- Coverage at or above 80%; a new or updated Agent Note and design document 18 §5.4.

## Non-goals

- Do not reassign object-level clusters to the first member, and do not change the attribution executor's member decision.
- Do not hard-block cross-member patches; this issue only adds explicit declaration, ownership and presentation.
- Do not rewrite the member ownership of historical patches or the commit bodies already produced.
