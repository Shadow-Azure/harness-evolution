# Object-level attribution reports and legacy repair for multi-member objects

English | [中文](bugfix-object-level-attribution-reports.md)

```yaml flow
kind: issue
id: bugfix-106
milestone: bugfix
depends:
  - bugfix-102
  - bugfix-68
priority: P2
status: in-progress
scope:
  - apps/api/app/**
  - apps/api/tests/**
  - apps/api/alembic/**
  - apps/api/scripts/**
  - apps/web/src/**
  - packages/contracts/**
  - tests/e2e/**
  - scripts/**
  - plans/**
  - .agents/**
  - package.json
adr: []
github:
  number: 783
  url: https://github.com/Shadow-Azure/harness-evolution/issues/783
```

## Background

The production evolution object `01M8WRB9Y7RMGKPYJE1345VADE` has two members: `agent:code-generator` and `skill:codespec-subagent-driven-development`. In a new run, all four potential cases in step 3 are object-level (`member_id=null`), yet step 4 projects every one of them as `source=skipped` and produces no attribution conclusion. In a legacy run, the previous `_target_for` first-member fallback persisted all four cases as `code-generator`; the current deployment does not rewrite existing reports or candidate pointers, so the page keeps showing the old ownership.

The run list card showing only one member is a separate frontend defect: `EvolutionRunCard.targets[]` already returns both members, while `RunCard.vue` reads only `run.target`. The evaluation-platform submission failure in step 7 is another independent error chain and is outside this issue.

The design authority is `plans/fullstack-design/18-multi-member-evolution-target.md` §5.2/§6.4: potential association is object-level and members are attribution conclusions. PR #777 landed the "object-level candidates + explicit skip" degradation; this issue adds object-level reports and legacy repair without reassigning object-level cases to the first member.

## Goals

- Generate one object-level attribution report, with category, conclusion and description, for object-level candidates that cannot be assigned to a single member, and let it enter step-5 clustering.
- Provide a reentrant, auditable legacy-repair path for existing multi-member runs: clear first-member fallback pointers and re-run attribution.
- Show object-level and member-level results consistently in the run list, step 4 and steps 5/6; show every member on the list card.
- Keep evaluation-platform submission failures independent and never swallow or mislabel them.

## Design authority

- [`plans/fullstack-design/18-multi-member-evolution-target.md` §5.2](../../../plans/fullstack-design/18-multi-member-evolution-target.md): object-level potential association, member-level conclusions, object-level reports and the executor contract.
- [`plans/fullstack-design/18-multi-member-evolution-target.md` §6.4](../../../plans/fullstack-design/18-multi-member-evolution-target.md): four-layer run-detail presentation.
- Previous implementation and limits: `.agents/notes/implemented/feature/2026-12-03-multi-member-object-level-attribution.md`.

## Implementation

- Add an object scope to the attribution executor: object-level candidates build an input with the evolution-object id/name and the full member manifest instead of being skipped before `_build_input`; `AttributionInput`, the executor contract and the report manifest carry `scope=object`.
- Persist object-level reports with `member_id=null` and a non-null `evolution_object_id`; `StepAttributionRow.objectLevel=true` keeps `category/conclusion/description`; `AttributionRunSummary` separates object-level created/reused from object-level skipped.
- Add `pnpm attribution:repair -- --run <runId> [--dry-run]`: detect the legacy first-member fallback where the candidate has `member_id=null` and the report `member_id` equals `run.targets[0].member_id`, clear the candidate `probe_id` in one transaction and re-enqueue; emit an audit log and a dry-run list.
- Render every member chip from `run.targets[]` in `RunCard.vue`, falling back to `run.target`; show "object-level · category" for object-level reports in step 4 and no member name for object-level source cases in steps 5/6.
- Update contracts, frontend tests, API unit tests and real-browser E2E; update the Agent Note and the design document.

## Implementation steps

1. Add the object scope and member manifest to `AttributionInput` / executor / report manifest, writing failing tests before the implementation.
2. Change the attribution runner: route object-level candidates through `_build_input` and the executor; a failure still records an explicit skip and never blocks member-level reports.
3. Change `stages.py` projections, `AttributionRunSummary`, contracts and `RunCard`/`StepAttribution`/`StepCaseTable`.
4. Implement the repair CLI, dry-run and audit; cover legacy first-member pointer cleanup and idempotency on a synthetic multi-member fixture.
5. Add E2E coverage, an Agent Note, design-document §5.2/§6.4 updates and explicit limits.

## Dependencies and boundary

- Dependencies: bugfix-102 (the multi-member candidates and object-level projection from #772) and bugfix-68 (the multi-member object model).
- Non-goals: changing the evaluation-platform submission protocol; rewriting historical report bodies in bulk in this PR; fanning out attribution per member.

## Verification

```sh
pnpm test:api -- tests/attribution tests/evolution
pnpm test:web -- src/pages/evolution
pnpm contract:check
pnpm test:e2e -- --pattern "multi-member|object-attribution"
pnpm attribution:repair -- --run <runId> --dry-run
pnpm verify:flow
```

- Object-level reports have `member_id=null`, `objectLevel=true` and a non-empty `category`; legacy first-member pointers disappear after repair; the list card shows both members; E2E passes.

## Acceptance

- Object-level cases in a new multi-member run are no longer all `skipped`: at least one object-level report is generated, step 4 shows its category/conclusion and step 5 can cluster it.
- After the repair CLI, the legacy run no longer shows `code-generator` for every case in step 4; legitimate member reports remain and first-member fallback pointers are cleared.
- The run list card shows every member chip for the same run.
- The step-7 evaluation submission failure still appears as an independent error.

## Gates and CI

- `pnpm verify:flow`, `pnpm verify:docs`, `pnpm contract:check`, `pnpm test:api`, `pnpm test:web`, `pnpm test:e2e`.
- Coverage of at least 80%; add or update the Agent Note and i18n pairs.

## Non-goals

- Do not change the evaluation platform or the final evaluation submission protocol.
- Do not reassign object-level cases to the first member.
- Do not promise a bulk repair of every historical run in one PR; deliver the auditable CLI and single-run acceptance first.
