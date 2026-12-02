This is by an automated agent, not a human.

# Support merging existing configurations into one composite multi-member evolution target

English | [中文](bugfix-target-merge.md)

```yaml flow
kind: issue
id: bugfix-95
milestone: bugfix
depends:
  - bugfix-68
priority: P2
status: ready
scope:
  - apps/api/app/service/evolution/**
  - apps/api/app/api/**
  - apps/api/app/db/crud/**
  - apps/api/app/errors.py
  - apps/api/tests/**
  - apps/web/src/pages/evolution/targets/**
  - apps/web/src/composables/**
  - packages/contracts/**
  - tests/**
  - plans/fullstack-design/18-multi-member-evolution-target.md
  - .agents/**
adr: []
github:
  number: 748
  url: https://github.com/Shadow-Azure/harness-evolution/issues/748
```

## Background

### Symptom

Filling `agent:code-generator` and `skill:codespec-subagent-driven-development` as two members of one configuration on the "Evolution object configuration" page makes both member rows report "this member already belongs to another configuration"; at that moment both objects already belong to separate single-member configurations. The requester expects "one evolution object = multiple skill / agent members" and asks whether supporting such a composite object is feasible.

### Composite objects are already supported

The m28 multi-member model (bugfix-68 / #640) already supports one configuration with multiple skills / agents from the same repository: repository, baseline, validation/test projects, primary metric, and attribution Skill are shared, while each member freezes its own definition and associates its own bad cases; launches use the configuration `targetId`, and patch/evaluation cover every member directory. The member rows in the screenshot already use that model. The error is not "composite objects unsupported"; it is that those members are already owned by other configurations.

### Why members cannot be copied

Member uniqueness is not a pointless check: a bad case belongs to an object by `(workspace_id, object_type, object_name)`, and legacy launch, probe, potential preview, and binding attribution all resolve the configuration from that object. If one object belonged to two configurations, that resolution would lose its single answer and attribution and evolution would run twice. The `(workspace_id, object_type, object_name)` unique index on the member table fixes that rule.

### The gap

There is currently no "combine existing configurations" operation: to reuse members, one must delete the original configuration and rebuild a multi-member configuration, losing the original shared fields, candidate rules, and binding. That is the dead end in the screenshot.

## Feasibility conclusion

It is feasible, provided members are moved rather than copied: merge the members of several existing configurations into one surviving configuration, so members transfer between configurations and the uniqueness constraint stays intact. This needs a transactional merge operation, a new API, contracts, and a frontend entry, with no schema change or migration. Letting one member belong to multiple configurations (copying) would require changing object identity, bad-case ownership, and launch resolution, which is a design redo; cross-repository composition would need a multi-repository run model and is not feasible today.

## Goals

- Provide "merge other configurations into this configuration": select source configurations, move all their members into the target configuration, and delete the sources on success.
- Keep the target's shared fields (repository, baseline, validation/test projects, primary metric, attribution Skill, candidate rules); discard the sources' shared fields and candidate rules after confirmation.
- Validate before merging: target and sources are in the same workspace and distinct; neither target nor any source has an active run; every moved member resolves to a definition under the target repository/baseline; any failure returns a clear error with no partial write.
- After merging, reset the target's attribution binding generation so moved members' bad cases are re-attributed under the target; historical runs stay readable through `run_targets` snapshots with `target_config_id` set to null.
- Provide a frontend merge entry that shows shared-field differences and the member union, and states that sources will be deleted.

## Design authority

- [18 §1.3 Decision](../../../plans/fullstack-design/18-multi-member-evolution-target.md#13-决策): one configuration holds multiple members from the same repository, and one member belongs to exactly one configuration.
- [18 §3.1 New tables](../../../plans/fullstack-design/18-multi-member-evolution-target.md#31-新表): the member table and its `(workspace_id, object_type, object_name)` unique index.
- [18 §5.1 Saving configurations](../../../plans/fullstack-design/18-multi-member-evolution-target.md#51-保存配置): the existing per-member definition freeze and save validation path.
- [Agent Note: multiple members in one repository as one evolution target](../../notes/implemented/architecture/2026-11-26-multi-member-target.en.md): the implementation decision for members, uniqueness, binding generations, and run snapshots.
- [#746](https://github.com/Shadow-Azure/harness-evolution/issues/746): the analysis of why the member uniqueness check exists and how conflicts are surfaced.

## Option comparison

### A Merge/move (recommended)

Member rows move to the target configuration and the sources are deleted; the unique constraint stays intact; inside one transaction the source members are removed before the target members are written; the target's shared fields win. The cost is active-run checks, per-member definition validation, binding reset, and frontend confirmation; no schema change.

### B Allow one member in multiple configurations (not adopted)

Copying would make one object's bad cases belong to several configurations, remove the single answer from object-based launch resolution, and duplicate attribution and candidates. Supporting it would require scoping object identity to the configuration or introducing a primary-configuration priority, affecting bad cases, launch, attribution, and the overview; it is not a small change.

### C Cross-repository composition (not feasible today)

One run has exactly one `base_commit` and one evaluation template; cross-repository members would need multiple clones, multiple baseline commits, and cross-repository patch and asset paths. m28 explicitly excludes cross-repository members, and this issue does not change that boundary.

## Implementation

### Backend

- `EvolutionTargetService.merge(target_id, source_ids, workspace_ids)`: read and lock the target and sources; validate the same workspace, distinctness, and no active runs; re-resolve each member's `sub_dir` definition under the target repository/baseline, reporting failures at `members[i]`; build the target member union with target members first and source members appended in configuration order.
- Add a repository merge transaction: in one transaction, delete the source configurations (cascading members), delete the target's old members, insert the union in order, update the target's legacy first-member columns, and reset the target's attribution binding generation; roll back everything on any failure. Reuse the existing `_prepare_write` shared-field and definition-freeze logic.
- Reuse `TARGET_IN_USE` for the active-run block; keep `TARGET_CONTENT_UNRESOLVED` for an unresolvable member definition, anchored at the member.

### API and contracts

- Add `POST /api/evolution/targets/{targetId}/merge` with body `{ "sourceTargetIds": ["..."] }`, returning the merged target configuration with its members.
- Update the request/response types in `packages/contracts` and run `pnpm contract:generate`; FastAPI generates OpenAPI and generated artifacts must not be edited by hand.
- Error semantics: missing target/source 404 `TARGET_NOT_FOUND`; active run 409 `TARGET_IN_USE`; unresolvable definition 422 `TARGET_CONTENT_UNRESOLVED`; member field paths keep the `members[i].objectName` shape.

### Frontend

- Add a "merge other configurations" entry to each configuration row; the dialog selects source configurations (excluding the target), shows shared-field differences and the member union, and states that sources will be deleted.
- Submit to the merge endpoint; on success refresh the list and overview so the target shows the union and the sources disappear; on failure show field/member errors.
- Confirm shared-field differences before merging; do not add a "create a new configuration from existing configurations" entry (this phase only merges into an existing configuration).

### Compatibility and history

- After a source is deleted, historical runs have `target_config_id` set to null and keep their `run_targets` snapshots; detail and overview read from the snapshots.
- After the target binding generation is reset, moved members' bad cases use the target attribution; attribution reports and caches already produced for a source remain as history, are not migrated, and are not deleted.
- No database migration; old configuration and old run read semantics are unchanged.

## Implementation steps

1. Add the merge transaction to `EvolutionTargetRepository`, the validation and orchestration to `EvolutionTargetService`, and the API route and error mapping.
2. Update contracts and generate OpenAPI/types, and add backend service and HTTP tests (success, active run, cross-repository/missing definition, empty sources, uniqueness rollback).
3. Add the frontend merge entry, confirmation dialog, and error display, with component/page tests.
4. Update design document §5.1/§6.1 and the Agent Note, run the gates, and attach Before/After screenshots.

## Dependencies and boundary

- Depends on bugfix-68 (#640): the multi-member model, unique index, and binding generation.
- Boundary: only configurations whose members resolve under the target repository/baseline can merge; no cross-repository members, no member in multiple configurations, no history rewrite.
- Target and sources may differ in validation/test projects, primary metric, attribution Skill, and candidate rules; the target wins and the source values are discarded after confirmation, which the frontend must state first.
- Reject the merge when the target or any source has an active run; retry after the runs finish.

## Verification

```sh
pnpm test:api:serial -- tests/m28-01-multi-member
pnpm --filter @harness/web exec vitest run src/pages/evolution/targets --coverage=false
pnpm typecheck:web
pnpm contract:check
node scripts/verify-md-wrap.mjs
node scripts/verify-md-links.mjs
```

- Backend cases cover: two single-member configurations merge into a two-member target with the sources deleted and the unique constraint intact; an active run is rejected with no partial write; a member missing from the target repository/baseline returns 422 with target and sources unchanged; an empty `sourceTargetIds` is rejected.
- Frontend cases cover: the merge entry, shared-field difference hints, successful refresh, and failure messages; `typecheck:web`, `contract:check`, and the md gates pass.

## Acceptance

- The screenshot scenario works end to end: two single-member configurations merge into one same-repository two-member configuration, the target shows both members, the sources disappear, and no delete-and-retype step is needed.
- The target's shared fields and candidate rules are kept; the sources' shared fields/candidate rules are discarded after confirmation, while historical runs and attribution reports remain readable.
- Active runs, cross-repository/missing definitions, and an empty source list return clear errors with no partial write; the member uniqueness constraint still holds.
- After merging, the target binding generation is reset and moved members' bad cases can be re-attributed under the target; tests, type checking, contract checks, and documentation gates pass, and the PR provides Before/After UI screenshots.

## Gates and CI

- `pnpm test:api:serial`, `pnpm test:web`, `pnpm typecheck`, `pnpm contract:check`, `pnpm verify:flow`.
- UI changes attach Before/After evidence; contract changes are generated by `pnpm contract:generate`, and generated artifacts must not be edited by hand.
- Implementation commits and the PR title reference this issue (`(#NNN)`), and the diff stays inside the scope.

## Non-goals

- Do not remove the cross-configuration uniqueness constraint; do not allow one member in multiple configurations.
- Do not support cross-repository members, multi-repository runs, or multiple baseline commits.
- Do not add a "create a new configuration by importing existing members" entry; this phase only merges into an existing configuration.
- Do not migrate or rewrite historical runs or attribution reports; do not add a database migration.
