# Attribution, clustering and edit patches are not member-isolated: one bad case needs per-member reports, member clusters and member patches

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

The reporter further clarified the expected model: attribution should resolve to members; one bad case in one attribution can belong to multiple members of the evolution object, and each member gets its own attribution analysis report; clustering must not merge problems from different members; the final edit patch must modify only that cluster's member. The production run violates all three stages:

| Stage | Current production behaviour | Expected |
|---|---|---|
| Attribution | Four potential cases produce four reports: three for codespec and one for code-generator; no case has reports for multiple members | One case can produce one report per related member |
| Clustering | Three clusters; cluster `01M901ECX6X2NE767M4YQ4XFGF` contains both code-generator case `swe-ba7af8b8c52626e231f9` and codespec case `swe-d348ed547fc3c292d962` | The cluster key carries the member; different members do not merge |
| edit patch | The first turn's patch contains both `agents/code-generator/AGENT.md` and `skills/codespec-subagent-driven-development/SKILL.md`; the commit is named after the first member `code-generator` | The patch only touches the cluster member's directory and the commit names that member |

### Production evidence

| Layer | Production value | Meaning |
|---|---|---|
| Step-4 attribution row | `badCaseId=swe-31d26398caa9f2cc7fde`, `memberName=codespec-subagent-driven-development`, `objectLevel=false`, `attributionId=01M90194RSVZ1BCJ6RAJRNV22W` | Attribution correctly points at the skill member, but it is the only report |
| Other step-4 rows | `swe-ba7af8…` maps to code-generator, `swe-d348ed…` to codespec, `swe-b76c10…` to codespec | One report per case; no case has multiple members |
| Step-5 mixed cluster | `01M901ECX6X2NE767M4YQ4XFGF`: `swe-ba7af8…` (code-generator) and `swe-d348ed…` (codespec) | Cases from different members are merged into one cluster |
| Step-6 first turn | `roundId=01M901ENC2HYP3TS6PFA5S3SEC`, `files=[agents/code-generator/AGENT.md, skills/codespec-subagent-driven-development/SKILL.md]`, `Harness-Patch-Hash: sha256:513bff…` | One turn changes two members |
| Patch note | “complete the per-task review convergence criteria, iteration cap and time-budget guardrails for the codespec-subagent-driven-development skill, and add one-shot batch handling and closure-evidence reporting discipline to code-generator” | The model writes a cross-member mitigation into one candidate |
| Candidate commit body | The “## 问题” section says “the cluster of `code-generator@openspec-cn-main-copy-ar-a7ec200-claude-core` … contains source issue swe-31d26398caa9f2cc7fde” | The commit message names the first member as the cluster's object |
| Page rendering | Step 4 is one row per case; step 5 cluster headers can show two member chips; step 6 patch and commit carry no member scope | The three identities are not aligned |

The run is currently blocked after an evaluation-stage timeout (`stage=eval`, `asset_source_validation_timeout`); it is unrelated to this issue, and turns 2 and 3 have no patch yet.

### Why this is neither a bad attribution binding nor an out-of-scope patch

- The step-4 row's `memberId`, `objectName` and `objectVersion` all belong to `codespec-subagent-driven-development` and `digest:422aa583…`, matching the run's member snapshot; the case was not bound to another member.
- Both patch files fall inside the member union returned by `_run_allowed_paths()`, and the applier rejected no edit; `SKILL.md` really does receive the root-cause fix (“审查循环的收敛与停止策略” and related sections). The patch neither only changes code-generator nor writes outside the object.
- The real problem is that attribution, clustering and the patch do not share one member identity. Attribution is member-level, clustering may merge across members, and patch generation is object-level; the model freely chooses files from the prompt's object union and writes the “add convergence discipline to code-generator” mitigation as a cross-member change.

### Current root cause

1. **Attribution resolves one member and does not fan out per member.** `_member_target()` returns a single member or `None` (object-level); `_build_input()` builds one `AttributionInput` per case and the executor returns one conclusion; `probe_reports` has `member_id`, but the runner never produces one report per member, and `AttributionRunSummary` counts cases. In fact `cache_key`/`execution_manifest` already include `member_id`, so the data layer can hold multiple reports for one case across members; the gap is in the attribution runner and the API projection.
2. **The cluster key has no member.** `ProbeForCluster` only carries `probe_id/attribute_type/text`; `cluster_probes()` groups by category and lexical similarity, and `build_attribution_drafts()` sends one draft per report to an LLM review that merges by root cause; `probe_clusters` has no `member_id`. Reports from different members can therefore be pulled into one cluster, as the production step-5 second cluster shows. Once a cluster is cross-member, the later patch has no single member owner.
3. **The patch is generated over the object union.** `AgentEditPatchSource.build_bundle()` takes the union of every member directory via `_run_allowed_paths(run)`, and `_edit_prompt()` writes only “对象：<all members>” without the cluster member; the “## 问题” section in `_message_sections()` always uses `run.target_name` (the first member); `PatchBundle` and the turn payload have no member field. Design document 18 §5.4 currently defines only the object-level allowed range and never defined member-level patch semantics.
4. **The frontend is organised by case, not member.** Step 4 renders one row per case with that case's single report; step 5 derives member chips from the source case set and allows several chips per cluster; step 6 has no member label or change scope for the patch/commit. The three pages each derive members independently, so their accounts cannot be cross-checked.

### Impact

- When a bad case involves several members, only one conclusion survives today and the other members' evidence is lost; clustering mixes root causes across members, so the cluster title cannot say whose problem it is.
- A patch candidate couples two members: evaluation gives one score for the whole run, so it cannot tell which member's change produced the gain; acceptance/rejection cannot be attributed per member, and rolling back one member takes the other with it.
- The commit body is an immutable audit record, yet it assigns the cluster to the first member; per-member report, cost, acceptance and rollback statistics become wrong.
- The UI does not show which members a turn changes, so a reviewer cannot distinguish an intentional cross-member mitigation from a scope leak.

## Frontend prototype before/after

The prototype uses the existing demo run `EV-20261109-01` in `plans/ui-prototype-v2/harness-evolution.html` (members `deep-research` and `code-review`) as the same input, at a 1440×900 viewport, default theme, and the same simulated “attribution review complete, every potential case has a fresh report” state. Baseline is the `HEAD` prototype at commit `da6396ea`; after is the prototype at commit `245c4f30`; the capture script is [`plans/ui-prototype-v2/evidence/member-scope/capture.mjs`](../../../plans/ui-prototype-v2/evidence/member-scope/capture.mjs).

**Step 4 · object attribution: one case can have several member reports**

| Before (`da6396ea`) | After (`245c4f30`) |
|---|---|
| <img src="https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/245c4f309ab51368e7ce7dd04b08f8e33b2bfa0c/plans/ui-prototype-v2/evidence/member-scope/before-step4-attribution.png" alt="attribution before" width="880"> | <img src="https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/245c4f309ab51368e7ce7dd04b08f8e33b2bfa0c/plans/ui-prototype-v2/evidence/member-scope/after-step4-attribution.png" alt="attribution after" width="880"> |

Before: 10 potential cases and 10 reports, one report per row (`deep-research` 4, `code-review` 3, object-level 3). After: 10 potential cases and 11 reports; `BC-HC-016` produces both a `deep-research` and a `code-review` report, merged with rowspan and labelled “2 份成员报告”; the summary counts per member.

**Step 5 · clustering: different members do not merge**

| Before (`da6396ea`) | After (`245c4f30`) |
|---|---|
| <img src="https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/245c4f309ab51368e7ce7dd04b08f8e33b2bfa0c/plans/ui-prototype-v2/evidence/member-scope/before-step5-clusters.png" alt="clusters before" width="880"> | <img src="https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/245c4f309ab51368e7ce7dd04b08f8e33b2bfa0c/plans/ui-prototype-v2/evidence/member-scope/after-step5-clusters.png" alt="clusters after" width="880"> |

Before: `C1` contains four source reports from both `deep-research` and `code-review`, and the cluster header shows two member chips side by side. After: clusters are grouped by member, with 3 clusters for `deep-research` and 3 for `code-review`; every cluster header has one member chip, the summary shows “0 跨成员簇”, and case `BC-HC-016` appears once in each member's clusters.

**Step 6 · edit patch: only the cluster member changes**

| Before (`da6396ea`) | After (`245c4f30`) |
|---|---|
| <img src="https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/245c4f309ab51368e7ce7dd04b08f8e33b2bfa0c/plans/ui-prototype-v2/evidence/member-scope/before-step6-iteration.png" alt="iteration before" width="880"> | <img src="https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/245c4f309ab51368e7ce7dd04b08f8e33b2bfa0c/plans/ui-prototype-v2/evidence/member-scope/after-step6-iteration.png" alt="iteration after" width="880"> |

Before: mixed cluster `C1` has source reports from two members, yet the patch only lands in `skills/deep-research/SKILL.md` while the commit subject says `evolve(deep-research、code-review@v2.4.0)` and no change scope is shown. After: the cluster belongs to `deep-research`, the patch only lands in `skills/deep-research/SKILL.md`, the page shows “改动范围：skills/deep-research/**（仅 deep-research）”, and the commit is `evolve(deep-research@v2.4.0)`.

Note: the prototype uses demo data to demonstrate interaction and information hierarchy; it is not production data. Production behaviour and code evidence are above. The capture script reuses `tests/support/runtime.mjs` and adds no dependency.

## Goals

- Attribution: for a multi-member evolution object, evaluate each potential bad case against the members that may be involved and produce one member-level report per member; each report carries its member, category, conclusion and confidence, and an object-level report is only the fallback when no member can own the case.
- Clustering: the cluster key includes the attributed member, so reports from different members never share a cluster; multiple member reports of one case enter their respective member clusters; the cluster records its member for the patch and the UI.
- Patch: each turn inherits the cluster member, `allowed_paths` contains only that member's subdirectory, and patch files must stay inside it; the commit subject and “## 问题” name that member, not all members.
- Frontend: step 4 groups multiple member reports under one case; step 5 groups clusters by member and shows one member chip per cluster; step 6 shows the member, change scope and member-level commit.
- Compatibility: old reports/clusters/turns with a null `member_id` read as object-level or historical data and are not rewritten; single-member runs keep their current path and cache keys.
- Update design documents 18 §5.2/§5.4, 07 §5.5.2/§5.5.4, `plans/ui-prototype-v2/design-v2.md` §7.1.1 and an Agent Note.

## Design authority

- [`plans/fullstack-design/18-multi-member-evolution-target.md` §5.2](../../../plans/fullstack-design/18-multi-member-evolution-target.md): attribution conclusions are expressed as `(evolution_object_id, member_id)`; a member-level report's `probe_object` is the member name, and an object-level report has `member_id=null`.
- [`plans/fullstack-design/18-multi-member-evolution-target.md` §5.4](../../../plans/fullstack-design/18-multi-member-evolution-target.md): it currently only says `_allowed_paths(sub_dirs)` returns multiple globs and `_edit_prompt` lists members; this issue changes it to “member cluster → member directory” patch scope.
- [`plans/fullstack-design/07-backend-implementation.md` §5.5.2](../../../plans/fullstack-design/07-backend-implementation.md): clustering algorithms and attribution drafts; the member key must enter this layer.
- [`plans/fullstack-design/07-backend-implementation.md` §5.5.4](../../../plans/fullstack-design/07-backend-implementation.md): the EditPlan `allowed_paths`, per-edit status and `PatchBundle` contracts.
- [`plans/ui-prototype-v2/design-v2.md` §7.1.1](../../../plans/ui-prototype-v2/design-v2.md): the member-level attribution, clustering and patch interactions and screenshots of this prototype.

## Implementation

- **Attribution fan-out**: for a multi-member run, derive the candidate member set from the session's hit members ∪ the case's own member (a discovery case never borrows the first member); the executor writes one `probe_reports` row per candidate member with `evolution_object_id`, `member_id`, `probe_object`, and its own category/conclusion/confidence; `cache_key`/manifest already include `member_id`, so reuse is per member; write an object-level report only when no member can own the case. `AttributionRunSummary` adds member-report and multi-member-case counts.
- **Cluster member key**: add `member_id` to `ProbeForCluster`/`ClusterDraft`; `cluster_probes()` groups by `(member_id, attribute_type)`; the LLM review in `build_attribution_drafts()` may merge drafts only within one member; `probe_clusters` gains `member_id` (nullable for object-level/history); cluster and source-report APIs return the member; one case may be referenced by several member clusters.
- **Patch member scope**: `ClusterDraft`/the turn inherit the member; `AgentEditPatchSource` uses the member subdirectory as `allowed_paths`, and `_edit_prompt()` states “本簇归因成员：<member>，只修改该成员定义”; `PatchBundle` and the turn patch payload gain `member`; `_message_sections()` uses the member for “## 问题” and “## 改动”; cross-member changes are not silently merged and must be split into another member's cluster/turn.
- **Frontend**: step 4 expands a case into multiple report rows (grouped by rowspan) and counts the summary per member; step 5 groups clusters by member, uses one member chip per cluster and shows “0 cross-member clusters”; step 6 shows the member, change scope and member-level patch/commit; contracts add `reports[]`/`member`/`scope` fields.
- **Compatibility and migration**: `probe_clusters.member_id` and `evolution_rounds.member_id` are nullable; old rows with null read as object-level/historical, and the page falls back to the old presentation; single-member runs keep their cache keys and report identities; historical reports, clusters and commits are not rewritten.
- **Cost trade-off**: a case produces as many member reports as candidate members; use session hit members to bound candidates, cache per member, and optionally batch several member conclusions into one executor call to avoid N×M independent calls.
- **Documentation**: update 18 §5.2/§5.4, 07 §5.5.2/§5.5.4 and design-v2 §7.1.1; add an Agent Note recording the “member-level attribution → member cluster → member patch” decision and the object-level fallback.

## Implementation steps

1. Write failing tests first: one case with two candidate members produces two reports, member-level cache reuse, and the object-level fallback; reports from different members never share a cluster; a member patch only allows that member's directory.
2. Change the attribution runner and store: candidate member set, per-member reports, `AttributionRunSummary`, API projection and contracts.
3. Change clustering: `ProbeForCluster`/`ClusterDraft`/`probe_clusters` member fields, grouping and LLM review constraints, migration and read compatibility.
4. Change the patch: turn member, `_edit_prompt`, `allowed_paths`, `PatchBundle`/payload, commit message and validation.
5. Change the frontend: step 4 multiple report rows, step 5 member grouping, step 6 member scope; add Web component tests.
6. Add API/integration/E2E coverage on a two-member fixture: one case with two reports, two member clusters, two member patches.
7. Update the design documents and Agent Note; run the gates, the production-shape replay and the prototype capture.

## Dependencies and boundary

- Depends on: bugfix-102 (member-level attribution and `probe_reports.member_id`), bugfix-106 (object-level reports and `objectLevel` projection).
- Do not rewrite historical reports, clusters, turns or produced commits; old `member_id=null` reads as object-level/historical.
- Candidate association stays at the evolution-object level (steps 2/3 are unchanged); do not force a potential case onto the first member.
- Do not change the evaluation platform, the run's member selection or the member definition format in this issue; a cross-member patch is not the default and must be split into another member cluster/turn.
- Delivery boundary: complete the member-level attribution, member cluster and member patch main path first; the object-level fallback and historical compatibility must remain.

## Verification

```sh
pnpm test:api -- tests/evolution
pnpm test:web -- src/pages/evolution
pnpm contract:check
pnpm test:e2e -- --pattern "multi-member|member-scope"
pnpm verify:flow
node plans/ui-prototype-v2/evidence/member-scope/capture.mjs after
```

- Production-shape replay (run `01M9004SE7E4ZNS1SA1RV5K6M2`): `swe-31d26398caa9f2cc7fde` produces only a codespec report; mixed cluster `01M901ECX6X2NE767M4YQ4XFGF` splits into a code-generator cluster and a codespec cluster; member patches land in `agents/code-generator/**` and `skills/codespec-subagent-driven-development/**` respectively, and no patch changes two members at once.
- Two-member demo: one case produces two member reports; two member clusters; each cluster's patch stays in its member subdirectory; `0` cross-member clusters.
- API unit tests assert two `probe_reports` rows for one case with different `member_id` and independent `cache_key`; cluster tests assert different-member reports do not merge; patch tests assert an edit outside the member directory is rejected.
- Web/component tests assert steps 4/5/6 use the same member account; historical `member_id=null` reads do not fail.

## Acceptance

- One potential bad case can produce multiple member reports (one per related member), each with its own member, category, conclusion and confidence; an object-level report appears only when no member can own it.
- Every source report in a cluster belongs to the same member; the cluster records its member; different members' problems do not merge; one case may enter several member clusters.
- Every turn's patch files stay inside that cluster member's subdirectory, and the prompt and commit name the member; a cross-member change is never silently merged into the same turn.
- Step 4 groups multiple member reports under one case; step 5 groups by member with one member chip per cluster; step 6 shows the member, change scope and member-level commit; the prototype before/after screenshots agree with the production evidence.
- Single-member runs and historical reports/clusters/turns read compatibly; `pnpm verify:flow`, `pnpm contract:check`, API/Web/E2E tests pass.

## Gates and CI

- `pnpm verify:flow`, `pnpm contract:check`, `pnpm test:api`, `pnpm test:web`, `pnpm test:e2e`, `pnpm lint:docs`/`pnpm verify:docs`.
- Coverage at or above 80%; a new or updated Agent Note, design documents 18 §5.2/§5.4 and 07 §5.5.2/§5.5.4, and design-v2 §7.1.1.

## Non-goals

- Do not rewrite historical reports, clusters, turns or produced commit bodies.
- Do not change the evaluation platform protocol or score each member separately; evaluation remains one score per run.
- Do not change the object-level semantics of candidate association, and do not force an object-level case onto the first member.
- Do not make a cross-member patch a default capability; when it is truly needed, split it into an independent member cluster/turn and decide in a follow-up issue.
