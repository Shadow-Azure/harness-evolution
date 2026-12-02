This is by an automated agent, not a human.

# Confirm evolution-target member uniqueness and make cross-target conflicts locatable

English | [中文](bugfix-member-uniqueness-check.md)

```yaml flow
kind: issue
id: bugfix-94
milestone: bugfix
depends:
  - bugfix-68
priority: P2
status: ready
scope:
  - apps/web/src/pages/evolution/targets/**
  - plans/fullstack-design/18-multi-member-evolution-target.md
  - .agents/**
adr: []
github:
  number: 746
  url: https://github.com/Shadow-Azure/harness-evolution/issues/746
```

## Background

### Symptom

In "Evolution object configuration → New evolution object", filling `agent:code-generator` and `skill:codespec-subagent-driven-development` as two members of one configuration makes both member rows report "this member already belongs to another configuration" on submit, so the configuration cannot be saved; at that moment both objects already belong to separate single-member configurations on the left. The question is why one member cannot appear in two configurations, and whether this check has any meaning.

### Two layers of checks

- Duplicates inside one configuration: `_normalize_write` deduplicates by `(objectType, objectName)` and returns 422 `member_duplicated` anchored at `members[i].objectName` (`apps/api/app/service/evolution/targets.py:498-510`); the member table also carries `uq_evolution_target_members_target_object` (`apps/api/app/db/models/domain.py:604-609`).
- Cross-configuration ownership: `EvolutionTargetService._ensure_members_free` looks up each member through `find_all` inside the workspace and returns 409 `MEMBER_ALREADY_CONFIGURED` when the object belongs to another configuration, with `field`, `member`, and `targetId` in details (`apps/api/app/service/evolution/targets.py:809-836`); the final guarantee is `uq_evolution_target_members_workspace_object` on the member table (`apps/api/app/db/models/domain.py:611-616`), with `_member_conflict()` handling raced writes (`apps/api/app/service/evolution/targets.py:840-847`).

### Why it exists

This is not a check left over from a migration; it follows directly from the object-identity model: a bad case belongs to an object by `(workspace_id, object_type, object_name)`, while the configuration has to be resolved from that object. The m28 design lists "one member belongs to exactly one configuration" as one of two hard constraints, because otherwise bad cases and attribution reports would be ambiguous.

### Is it meaningful

It is meaningful: if one object could belong to two configurations at once, every entry that resolves a configuration from an object would lose its single answer.

- The legacy launch, probe, and potential-preview paths that resolve by `targetType/targetName` still exist: when several enabled configurations match, `EvolutionTargetService.enabled_config` picks a row in the default workspace and otherwise returns 409 `TARGET_NOT_CONFIGURED`, while the repository-level `find` silently returns the first row (`apps/api/app/service/evolution/targets.py:742-783`, `apps/api/app/db/crud/evolution_targets.py:327-340`); callers include `apps/api/app/api/evolution_launch.py:60`, `apps/api/app/api/evolution_runs.py:195`, `apps/api/app/service/evolution/potential.py:1341`, and `apps/api/app/service/evolution/probe_query.py:295`.
- Binding attribution runs one batch per configuration, snapshots `members[]`, and produces a report for each case from its own object or owning member (`apps/api/app/service/evolution/attribution.py:757-768`); a case shared by two configurations would be attributed twice, enter candidate selection twice, and be evolved twice.
- The run member snapshot identifies an object by `UNIQUE (run_id, object_type, object_name)` (`apps/api/app/db/models/evolution.py:165-180`), so member objects are unique inside one run; allowing cross-configuration reuse would break the same identity rule one layer up.

Relaxing the constraint is therefore not deleting an `if`: either object identity must be scoped to the configuration, which also changes bad-case ownership, launch resolution, attribution, and overview counts, or a primary-configuration or precedence rule must be introduced. Both are design changes, outside this bug.

### Interaction gap

The check itself is right; the guidance is not: the server already returns `targetId`, but `targetErrors.ts` parses only `field`, `reason`, `command`, and `output` and drops `targetId`, so the user sees "another configuration" without knowing which one and has no direct way to open it; the current suggestion "adjust the member name or remove the original configuration first" leaves the search to the user. That is the "blocked with no way forward" experience in the screenshot.

## Goals

- Keep the cross-configuration uniqueness constraint and the 409 semantics, with no schema, API, or migration change.
- On conflict, show the owning configuration name on the member row and in the summary; open that configuration directly when possible, and fall back to the current copy when it cannot be found.
- Explain "one object belongs to one configuration" and the "remove or delete the original configuration" regrouping path in the member help text.
- Cover the behaviour with unit tests, including fallbacks and raced writes without a wrong name.

## Design authority

- [18 §1.3 Decision](../../../plans/fullstack-design/18-multi-member-evolution-target.md#13-决策): one member belongs to exactly one configuration, otherwise bad cases and attribution reports are ambiguous.
- [18 §3.1 New tables](../../../plans/fullstack-design/18-multi-member-evolution-target.md#31-新表): the `(workspace_id, object_type, object_name)` unique index on the member table.
- [Agent Note: multiple members in one repository as one evolution target](../../notes/implemented/architecture/2026-11-26-multi-member-target.en.md): the implementation decision for uniqueness, the 409 code, and per-member attribution.
- [#640](https://github.com/Shadow-Azure/harness-evolution/issues/640): the original issue that introduced the member table and cross-configuration validation.

## Implementation

### Frontend guidance

- Add an optional `targetId` to `TargetServerError`; parse it from `details.targetId` in `targetServerError` while keeping the existing field mapping.
- In `Index.vue`, resolve the owning configuration from the loaded `targets` by id and pass its name to `TargetFormDialog`; keep the current "this member already belongs to another configuration" copy when the name is unavailable (deleted, not visible, or a raced write).
- In `TargetFormDialog`, show "this member already belongs to configuration《name》" on the member row and in the summary, and offer an "open that configuration" action that closes the create dialog and switches to editing that configuration; show only the name when the action is unavailable.
- Extend the member help text with the uniqueness rule and the "remove or delete the original configuration" regrouping path.

### Unchanged

- The backend `_ensure_members_free` 409, its `details` shape, and the raced-write fallback stay unchanged; the in-configuration `member_duplicated` 422 stays unchanged.
- No new API, field, or migration; the data model and unique indexes stay unchanged.

## Implementation steps

1. Extend parsing in `targetErrors.ts` and its unit tests for present and absent `targetId` and for an unknown id fallback.
2. Assemble the "member conflict → owning configuration" view data in `Index.vue` and extend `Index.test.ts` with rendering and open-action assertions.
3. Adjust error display and help copy in `TargetFormDialog.vue` and extend the component tests.
4. Run frontend tests, type checking, and docs gates, and attach Before/After screenshots as required for UI changes.

## Dependencies and boundary

- Depends on bugfix-68 (#640): the member table, unique index, and 409 code are already in place.
- Only `apps/web/src/pages/evolution/targets/**` and its tests change; the backend, contracts, and migrations stay untouched.
- Do not implement configuration merging or member moving; if the product decision is to allow one member in multiple configurations, open a separate design issue that first changes object identity, bad-case ownership, and launch resolution.

## Verification

```sh
pnpm --filter @harness/web exec vitest run src/pages/evolution/targets/targetErrors.test.ts src/pages/evolution/targets/Index.test.ts --coverage=false
pnpm typecheck:web
node scripts/verify-md-wrap.mjs
node scripts/verify-md-links.mjs
```

- Unit tests pass, with new cases covering: `details.targetId` is parsed; a known owning configuration shows its name; an unknown one falls back to the current copy; the open action switches to editing that configuration.
- `typecheck:web` and both md gates pass.

## Acceptance

- Reproduce the screenshot scenario: after submit, the member row and summary show the owning configuration name; clicking "open that configuration" enters its edit state.
- When the owning configuration is invisible, deleted, or coming from the raced-write fallback, the current copy is shown and no wrong name appears.
- The 409 and 422 codes, `details` fields, unique indexes, and API contracts are unchanged.
- Frontend unit tests, type checking, and lint pass; the PR includes Before/After screenshots of the same scenario (screenshots stay in the PR and are not committed).

## Gates and CI

- `pnpm test:web`, `pnpm typecheck:web`, `pnpm lint:web`.
- `pnpm lint:docs` and documentation gates; the implementation PR attaches Before/After evidence for the UI change.
- Implementation commits and the PR title reference this issue (`(#NNN)`), and the diff stays inside the scope.

## Non-goals

- Do not remove or relax the cross-configuration uniqueness constraint; do not allow one member in multiple configurations.
- Do not add or change tables, migrations, indexes, API contracts, or error codes.
- Do not implement configuration merging, member moving, or one-click regrouping; open a separate design issue if needed.
- Do not change in-configuration duplicate validation, bad-case ownership, or historical data.
