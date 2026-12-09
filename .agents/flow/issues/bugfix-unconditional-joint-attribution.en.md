# Attribute every multi-member case jointly: drop pre-binding, hit gates, and object fallback

English | [中文](bugfix-unconditional-joint-attribution.md)

```yaml flow
kind: issue
id: bugfix-129
milestone: bugfix
depends:
  - bugfix-118
  - bugfix-121
priority: P2
status: in-progress
scope:
  - apps/api/app/service/evolution/**
  - apps/api/app/third_party_api/**
  - apps/api/app/api/**
  - apps/api/app/db/**
  - apps/api/tests/**
  - apps/web/src/pages/evolution/**
  - packages/contracts/**
  - tests/e2e/**
  - tests/support/**
  - plans/**
  - .agents/**
  - attribute-badcases/**
  - docs/**
adr: []
github:
  number: 867
  url: https://github.com/Shadow-Azure/harness-evolution/issues/867
```

## Background

#829 (bugfix-118) shipped multi-member joint attribution but kept three rules that let the platform pre-decide ownership: `_candidate_scope` (`apps/api/app/service/evolution/attribution.py`) short-circuits any case whose declared object matches a frozen member to member scope — a self case's reported object is always one of the members, so every self case is bound to its reporting member before attribution with `object_members=()` in the input, and the Skill physically cannot see the other members; discovery cases whose declared object happens to be a member name are pre-bound the same way. Joint scope only opens for discovery cases of multi-member `EvolutionRunRecord`s whose Session row has member hits. BindingBatch and no-hit cases fall back to object scope.

The requester confirmed that attribution for a multi-member evolution object must not be pre-decided by the platform. The reporting member of a self case and the Session hit list are evidence and hints, not verdicts; cross-member root causes (an agent-reported self case whose real cause lives in a skill member it invoked) are structurally invisible under member-scope input, and that information channel must not be switched off by bad case type. Multi-member scenarios therefore need one rule for self and discovery: always run one unconditional joint analysis across the whole object; pre-binding, hit gates, and the object fallback all retire. This issue explicitly amends the #829 non-goal "self cases keep the reporting member".

The no-hit branch is unreachable with healthy data: candidates only come from associated Sessions that contain at least one frozen-member occurrence (`associated_sessions_from` in `potential.py` only keeps Sessions with member events), so `run.stats.sessionRows[].members` is never empty. No-hit remains only for missing historical snapshots, member-name drift, BindingBatch, and malformed stats; keeping the object fallback for those shapes would file the cases that carry the strongest clue (the reporting member) into the coarsest object bucket.

## Goals

- For multi-member scenarios (≥2 frozen members), self and discovery cases always run one unconditional joint attribution: no pre-binding by declared object or `member_id`, no Session-hit requirement, and BindingBatch joins too; each case executes exactly one Skill call whose input carries every frozen member.
- The reporting member and Session hits degrade into hints: `candidate.member_id` keeps being written at candidate time by declared-object match, but it only travels into the input as a reporting hint (from_bad_cases preserves the reporter), and `hit_members` stays a Session-hit hint; neither is an output whitelist, and the Skill may attribute to any frozen member or to none.
- Joint output reuses the #829/#121 contract: 0..N findings plus a case-level conclusion; zero member findings write a case-level `unattributed` row (`member_id=null`, no clustering), one writes a member row, several write N member rows plus a joint row; the Skill's evidence decides among the three.
- Single-member runs and batches keep the member path with byte-identical cache keys; object scope stops producing new reports, historical object reports stay readable, and the object bucket keeps serving legacy data.
- Step 3 candidate display and step 4 attribution projection follow: self rows of multi-member runs render the joint shapes (joint row, per-object rows, unattributed row) instead of a pre-bound member, and joint counters include self.

## Design authority

- [`plans/fullstack-design/18-multi-member-evolution-target.md` §5.2 Binding attribution](../../../plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因): the current description of member ownership and the object-level fallback; after this issue lands that section must drop the "self keeps the reporting member" wording.
- [`plans/fullstack-design/18-multi-member-evolution-target.md` §6.4 Run details](../../../plans/fullstack-design/18-multi-member-evolution-target.md#64-run-详情): the display contract for joint, member, and unattributed rows in step 4.
- [`plans/fullstack-design/07-backend-implementation.md`](../../../plans/fullstack-design/07-backend-implementation.md): layering of the attribution runner, executor, and report persistence.
- [Agent Note: joint member attribution split per object](../../notes/implemented/feature/2026-12-05-joint-member-attribution.en.md): the #829 landing record with the joint input and report contracts.
- [Agent Note: object-level attribution reports for multi-member objects](../../notes/implemented/feature/2026-12-04-object-level-attribution-reports.en.md): the existing object scope implementation and object-bucket semantics.
- Flow issues: bugfix-118 (#829 joint attribution split), bugfix-121 (zero-finding empty conclusions), bugfix-117 (#828 per-case failure).

## Implementation

### 1. Routing: multi-member is always joint

- Rewrite `_candidate_scope` to: `len(_batch_targets(run)) <= 1` returns `member`, everything else returns `joint`; delete the `_target_for` short-circuit, the `bad_case_type == "discovery"` condition, and the `_session_hit_targets` gate, and update the docstring to "multi-member is always joint, self and discovery share one rule".
- `_candidate_targets` returns every frozen member for multi-member scenarios; `_member_target` keeps only the single-member fallback (`targets[0] if len(targets) == 1`) and is no longer consumed by the multi-member path.
- BindingBatch with multiple members also returns joint: drop the `isinstance(run, EvolutionRunRecord)` restriction; `_session_hit_targets` becomes a hint assembler (a batch without a Session snapshot carries empty hints and never blocks joint).
- `required_keys`/`missing`/the work-item loop use the joint key `(bad_case_id, None)` to judge whole-group completion; audit the BindingBatch `linked_probe_ids` gap (the batch currently skips the junction table) and close the batch-level retry semantics or document its reuse rule.
- The `object` scope branch and the `object_cases` channel retire: multi-member scenarios stop producing new `scope="object"` reports; keep the joint side of the shared object/joint branch in `_build_input`, remove the object dead code and new object-bucket writes, and keep the read path for historical rows.

### 2. Input and hint semantics

- The member branch of `_build_input` remains only for single-member runs; the joint branch applies uniformly to runs and batches with `probe_object=evolution_object_id`, `object_version=member-manifest hash`, and `object_members=every member`.
- `AttributionInput`/`input_badcase.json`/the manifest gain a reporting-member hint (reuse `candidate.member_id` or add a `reported_by` field; change `packages/contracts` first) and keep the `hit_members` hint; both fields are documented as "hint, not whitelist".
- The platform `INSTRUCTIONS` in `local_attribution.py` drop "A self case keeps the reporting member" in favor of "self cases analyze jointly across every member definition and the case evidence exactly like discovery; 0/1/N findings are all legal; the reporting member and Session hits are hints"; additive/neutral holds — the legacy `--conclusion` single-report path and v2 normalization stay untouched.
- The default `attribute-badcases/SKILL.md` self steps switch to joint analysis (read every member definition, emit findings or a case-level unattributed verdict) while noting the reporting-member hint can be verified first; the writer and `make_probe_report.py` need no schema change (v3 findings already support 0/1/N).

### 3. Candidates and step-3 display

- Candidate evaluation in `potential.py` keeps writing `candidate.member_id` by declared-object match as the reporting hint but no longer routes with it; step 3 `_v2_potential_rows` renders every row of a multi-member run with the joint wording (`object_level` retires to legacy-run display only) and keeps hit_members hints.

### 4. Step-4 projection, clustering, and counters

- Step 4 expands self cases exactly like discovery: joint row plus per-object finding rows, or an unattributed row; the `joint_cases`/`unattributed_cases` counters include self, and `AttributionRunSummary` plus job observation fields follow.
- Clustering consumes only member-owned finding rows; unattributed stays out of clusters; the object bucket only reads historical object reports; patch allowlists still use each finding member's `subDir`.

### 5. Tests and contracts

- `tests/attribution/`: self joint persistence for 0/1/N findings, discovery with a member-named declared object still joint, joint without Session hits or with a missing snapshot, BindingBatch with two members joint and a single-member batch member, byte-identical cache keys for single-member runs, whole-group retry.
- `packages/contracts`: the hint fields (reported_by/hit_members) cross-stack contract and OpenAPI regeneration via `pnpm contract:generate`.
- Web: step 3/4 component tests cover self joint rows, unattributed rows, and legacy member/object row compatibility.

## Implementation steps

1. Write the failing tests first: self case 0/1/N findings on a two-member run, BindingBatch with two members joint, single-member unchanged, joint without hits.
2. Change `_candidate_scope`/`_candidate_targets`/`_build_input`/`required_keys` routing and the batch path, retire the object report channel; update `INSTRUCTIONS` and the default `SKILL.md`; add the contracts hint fields and run `contract:generate`.
3. Update step 3/4 projections, clustering, and counters; add web component tests.
4. Revise plans/fullstack-design/18 §5.2/§6.4, add a bilingual Agent Note, and re-record i18n with `pnpm record:i18n`.
5. Run the gates plus the multi-member E2E (fake provider asserts one execution, per-object problems, identical self/discovery shapes) and compare browser screenshots (never committed).

## Dependencies and boundary

- Dependencies: bugfix-118 (#829 joint input/report contract, split persistence, and cache keys) and bugfix-121 (zero-finding empty conclusions).
- E2E runtime infrastructure: the Windows fixes in `tests/support/runtime.mjs` (shell gating for pnpm.cmd spawns, taskkill tree termination, rm retry guard) are a required companion of this issue's standalone E2E verification and ship with it.
- Custom Skills: the self-case input shape changes from member to joint; legacy v2 single reports are normalized by the runner, with no forced migration, v3 upload, or schema picker.
- Cache: self cases move from member keys to joint keys; historical self reports are not reused by new runs — expected, with no compatibility backfill.
- No historical runs are re-run or backfilled; historical member/object reports keep rendering in steps 3/4 and the object bucket.
- No changes to the clustering algorithm itself, report schema v3, patch allowlist unions, eval platform asset contracts, or attribution Skill model/provider selection.
- No production Sessions, screenshots, or credentials enter the repository.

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

- Self case on a two-member run: the fake provider is invoked exactly once with `scope="joint"`, the input carries every member plus the reporting hint; 0/1/N findings persist as an unattributed row, a single member row, and two member rows plus a joint row respectively.
- Discovery case whose declared object is a member name: still joint, never pre-bound.
- `run.stats` without `sessionRows`, or with drifted member names: still joint with empty hints and no object report.
- BindingBatch with two members: joint; single-member batch: member; a single-member run's self cache key stays byte-for-byte identical.
- Step 4: self renders the joint row with per-object problems; clustering sees only member finding rows; unattributed stays out of clusters; historical object reports remain readable in the object bucket.
- All commands pass; browser screenshots cover the self joint row, the unattributed row, and a single-member run row (screenshots not committed).

## Acceptance

- Self and discovery share one routing rule in multi-member scenarios: always one joint execution, and the platform performs no pre-attribution member binding anywhere.
- The shared input, `INSTRUCTIONS`, and default `SKILL.md` no longer contain the "self attributes to its reporting member" mandate; the reporting member and Session hints are hints only.
- Object scope produces no new reports; BindingBatch and no-hit cases all go joint; the single-member member path and cache keys are unchanged.
- All three Skill outcomes (0/1/N) are legal for self and persist, display, and cluster separately (unattributed outside clusters).
- API/Web/contract tests and gates all pass; multi-member E2E evidence covers self joint rows.

## Gates and CI

- `pnpm test:api`, `pnpm test:web`, `pnpm typecheck:api`, `pnpm typecheck:web`, `pnpm lint:api`, `pnpm lint:web`, `pnpm test:gates`, `pnpm verify:flow`, `pnpm contract:check`.
- Coverage stays at or above 80%; add a bilingual Agent Note in the same PR and re-record this issue's i18n pair with `pnpm record:i18n`.

## Non-goals

- No change to the single-member run/batch member path, cache keys, or display semantics.
- No change to report schema v3, the joint cache-key structure, the clustering algorithm, or patch allowlist unions; the self key change gets no compatibility backfill.
- No historical runs are migrated or re-run; historical object report read paths and object-bucket display stay.
- No rewrite or forced upgrade of custom Skill packages; no v3 upload or admin schema picker; v2 single reports keep normalizing.
- No change to #117's case-level failure semantics; joint execution failures still record per case without findings.
- No changes to evolution object configuration, eval platform asset contracts, or attribution Skill model/provider selection.
- No production Sessions, screenshots, or credentials enter the repository.
