This is by an automated agent, not a human.

# Move potential bad-case association and attribution to the evolution target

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
  - apps/api/alembic/**
  - apps/api/app/db/**
  - apps/api/app/service/**
  - apps/api/app/api/**
  - apps/api/app/errors.py
  - apps/api/tests/**
  - apps/web/src/**
  - packages/contracts/**
  - tests/**
  - plans/fullstack-design/18-multi-member-evolution-target.md
  - .agents/**
adr: []
github:
  number: 746
  url: https://github.com/Shadow-Azure/harness-evolution/issues/746
```

## Background

### Request

A potential bad-case association must hang off the **evolution target (configuration)**, not off one member of that target; attribution must be able to say "member Y of configuration X", not just "member Y" detached from any configuration. One member being selected by multiple configurations is a natural consequence of that model, not the goal itself.

### Current mechanism

`bad_cases` is workspace-level object catalog data identified by `(workspace_id, object_type, object_name)` and carries no configuration id; configuration-level association happens in the binding/candidate chain — `binding_worker` queries Sessions by the configuration's member union, `potential_cases` matches with `case.object_name ∈ members`, and candidates and probes hang off the run. The member's `(workspace_id, object_type, object_name)` unique index and `MEMBER_ALREADY_CONFIGURED` exist only so the legacy object-to-configuration lookup has a single answer; they press the identity down to the member layer.

### Problem

The current potential association is not an explicit configuration-level relation: it is recomputed per member, and an identical member is treated as the same object. Attribution reports only have `probe_object`, with neither a configuration id nor a configuration-member id, so they cannot express "the same member under different configurations has different ownership". At the same time, the cross-configuration unique constraint blocks one member from being selected by multiple configurations.

### Conclusion

Make the potential bad-case association a first-class configuration-level relation: add `evolution_target_cases` keyed by `(target_config_id, bad_case_id)`, with the member, Session, evidence, and hit state as fields; key attribution reports and caches by `(target_config_id, member_id, bad_case_id)`; one case may belong to multiple configurations, decided by each configuration's members, candidate rules, and binding. The cross-configuration unique constraints go away and one member may appear in multiple configurations; that is a result, not the main line.

## Goals

- Add the configuration-level potential association `evolution_target_cases`: each row belongs to one configuration and one bad case and records the matched configuration member plus Session/evidence; one case may have rows for multiple configurations.
- Attribution reports, manifests, and cache keys carry `target_config_id` and `member_id`; reports show "configuration · member" and do not overwrite reports from another configuration.
- Drop the `(workspace_id, object_type, object_name)` cross-configuration unique constraint from the member table while keeping `(target_id, object_type, object_name)` and `(target_id, seq)`; one member may be selected by multiple configurations.
- Change legacy object-to-configuration entries to targetId; `enabled_config` returns all matches and returns `TARGET_AMBIGUOUS` for multiple matches instead of taking the first row; all new frontend entries send targetId.
- Binding, candidates, overview, and potential preview read `evolution_target_cases` per configuration; one case in multiple configurations is counted per configuration, and the workspace total is not deduplicated by default.
- Cover migration, service, API, contracts, frontend, and regression tests.

## Design authority

- [18 §1.3 Decision](../../../plans/fullstack-design/18-multi-member-evolution-target.md#13-决策): one configuration holds multiple same-repository members; the configuration is the evolution unit and members are selectors.
- [18 §3.1 New tables](../../../plans/fullstack-design/18-multi-member-evolution-target.md#31-新表): the member table, legacy columns, and existing unique indexes.
- [18 §5.2 Binding attribution](../../../plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因): the current per-configuration claim and member-union matching of Sessions and potential cases.
- [Agent Note: multiple members in one repository as one evolution target](../../notes/implemented/architecture/2026-11-26-multi-member-target.en.md): the implementation decision for members, uniqueness, binding generations, and run snapshots.
- [#640](https://github.com/Shadow-Azure/harness-evolution/issues/640): the original issue that introduced the member table and cross-configuration validation.

## Implementation

### 1 Data model and migration

- Add `evolution_target_cases`: `id`, `workspace_id`, `target_config_id`, `bad_case_id`, `session_id`, `member_id`, member object type/name, `object_revision`, `binding_generation`, `order_state`, `included`, `source_evidence`, `created_at`, `updated_at`; unique `(target_config_id, bad_case_id)` and indexes `(target_config_id, included)`, `(bad_case_id)`, `(workspace_id, updated_at)`. `member_id`/object fields are the matched member's in-configuration identity, not a global identity.
- `probe_reports` gains nullable `target_config_id`, `member_id`, and indexes; `evolution_run_candidates` gains `target_config_id`, `member_id` (optionally `association_id` for tracing the configuration-level relation); old runs are backfilled.
- The migration drops `uq_evolution_target_members_workspace_object` and `uq_evolution_targets_workspace_object`, keeps `uq_evolution_target_members_target_object` and `uq_evolution_target_members_target_seq`, and covers SQLite and MySQL.
- Backfill: `probe_reports.target_config_id` from `created_run_id → evolution_runs.target_config_id`, `member_id` from the corresponding run's `run_targets`/candidate member; legacy probes without a run stay null; old `cache_key` values are neither migrated nor colliding.

### 2 Binding and potential association

- After claiming per configuration and evaluating Sessions/cases, `binding_worker` writes included and excluded cases into `evolution_target_cases`: `target_config_id` is the configuration, `member_id` is the matched in-configuration member, and `order_state`/`included`/`source_evidence` reuse the existing decision; one case can be written for multiple configurations.
- Associations refresh by `binding_generation`: when a configuration's members or candidate rules change, the new generation replaces the old rows; `overview` and potential preview read the current generation's configuration-level associations instead of using the member identity as the association key.
- Run creation materializes the `included` rows into `evolution_run_candidates` (keeping the run snapshot and evidence); after a configuration's associations refresh, historical candidates are still read from the snapshot.
- When one member is selected by two configurations, each writes its own association rows and candidates; one case appearing in both configurations is intended, not deduplicated and not overwriting.

### 3 Attribution and reports

- The attribution target becomes "configuration + member": `AttributionTarget`/manifest/cache key carry `target_config_id` and `member_id`; `probe_reports` writes both columns, and queries plus `bad_case_analysis` filter by configuration/member; one case produces separately owned reports under two configurations.
- The per-case comparison still uses the matched member's entry point and definition (comparison unit = in-configuration member), while report/cache/candidate ownership is the configuration (ownership unit = configuration); the contract and UI state the distinction.
- Legacy probes (no configuration/member) are read through the workspace/object view; new probes always carry configuration and member; caches are isolated per configuration+member, while retries of the same configuration still reuse.
- Overview and problem cards show potential counts and attribution per configuration; one case in multiple configurations is counted per configuration, and the workspace total is not deduplicated by default.

### 4 Configuration resolution and frontend

- `EvolutionTargetService.enabled_config` returns all enabled matches; with multiple matches it raises the new `TARGET_AMBIGUOUS` error (409, details carrying candidate ids/names) instead of defaulting to the default row or first row; legacy object paths in `find`/`probe_query`/preview work for a unique match and report ambiguity otherwise.
- Remove the service-level `_ensure_members_free` and the `MEMBER_ALREADY_CONFIGURED` mapping; keep `ErrorCode.MEMBER_ALREADY_CONFIGURED` for one release but never emit it; the in-configuration `member_duplicated` 422 stays.
- The frontend drops the "this member already belongs to another configuration" error and allows new configurations to reuse members; potential/attribution views show "configuration · member", and configuration lists/overview group by configuration.
- The launch wizard already uses targetId; audit `ClusterPreview`, problem cards, potential preview, and other legacy entries to send targetId; on `TARGET_AMBIGUOUS`, ask the user to pick a configuration instead of silently taking the first. Contracts add `TARGET_AMBIGUOUS` and regenerate.

### 5 Compatibility, migration, and rollback

- The migration adds a table and columns and drops two unique constraints; existing single- and multi-member configurations are unaffected; dropping constraints is irreversible, and the migration does not offer automatic rollback.
- Old runs/candidates/probes read from snapshots and legacy columns; the new table only holds current configuration-level associations; old `cache_key` values stay, while new keys carry configuration+member.
- `MEMBER_ALREADY_CONFIGURED` client behavior changes: a previous 409 now succeeds; that is the target behavior, and the error code remains for one release to avoid a contract break.
- Legacy `targetType/targetName` callers get 409 `TARGET_AMBIGUOUS` when multiple configurations match; unique-match behavior is unchanged.

## Risks and trade-offs

- Configuration-level association stores and attributes the same case under multiple configurations, so cost and storage grow with the number of configurations; that is the price of "ownership by configuration", and the product should show each configuration's potential count and shared members.
- The association table refreshes by binding generation, so cleanup/replacement must follow the binding generation or the overview will read stale associations.
- Old probes can only be backfilled with configuration/member from their run; historical data without a run stays null, and the UI must distinguish legacy rows.
- Same-name objects in different repositories/subdirectories are still treated as one object directory by `(workspace, type, name)`; this issue does not introduce repository-scoped object identity, and cross-repository composition remains unsupported.
- Legacy-entry ambiguity is a behavior change; the frontend must present an explicit choice and must not silently take the first row.

## Implementation steps

1. Migration: add `evolution_target_cases`, `probe_reports.target_config_id`/`member_id`, and run-candidate configuration/member columns; drop the two unique constraints; add backfills and both-dialect tests.
2. Repository/service: binding worker writes configuration-level associations; run creation materializes candidates; `enabled_config` becomes a list plus `TARGET_AMBIGUOUS`; remove the member-freedom validation.
3. Attribution: manifests/cache keys/probe writes and queries carry configuration+member; problem cards and overview read per configuration.
4. Frontend: remove the uniqueness error, allow member reuse, show configuration+member, add targetId entries and ambiguity prompts.
5. Update the design document and Agent Note, run migration/full gates, and attach Before/After screenshots for one member under multiple configurations.

## Dependencies and boundary

- Depends on bugfix-68 (#640): the multi-member model, binding generations, and run snapshots.
- Boundary: potential association and attribution use the configuration as the unit; members are in-configuration identities; one workspace object may be selected by multiple configurations. Cross-repository members, repository-scoped object identity, and configuration merge/move are out of scope.
- The migration adds a table and columns and relaxes constraints; it does not rewrite historical runs or delete historical probes.
- Legacy object paths work only for a unique match; multiple matches must report ambiguity explicitly.

## Verification

```sh
pnpm test:api:serial -- tests/m28-01-multi-member
pnpm test:db
pnpm test:db:mysql
pnpm --filter @harness/web exec vitest run src/pages/evolution/targets --coverage=false
pnpm typecheck:web
pnpm contract:check
node scripts/verify-md-wrap.mjs
node scripts/verify-md-links.mjs
```

- Backend: one member enters two configurations; each configuration writes its own `evolution_target_cases`, candidates, and probes with distinct configuration/member columns that do not overwrite; one case can belong to two configurations; a legacy type/name match with multiple configurations returns 409 `TARGET_AMBIGUOUS` while targetId works; both migration dialects and the backfill pass.
- Frontend: reusing a member no longer errors; potential/attribution show configuration+member; ambiguity choice and targetId launch paths are covered; type, contract, and md gates pass.

## Acceptance

- Potential bad-case association lands on `evolution_target_cases` keyed by `(target_config_id, bad_case_id)`; one case can belong to multiple configurations, with the member field identifying the in-configuration member.
- Attribution reports and caches carry `target_config_id` + `member_id`; one case has separate ownership under two configurations, neither overwrites the other, and the UI shows "configuration · member".
- One member can appear in multiple configurations, and every configuration can be saved, enabled, launched, bound, and attributed; duplicate members inside one configuration are still rejected; `MEMBER_ALREADY_CONFIGURED` no longer appears.
- Legacy object entries behave unchanged for a unique match; multiple matches return 409 `TARGET_AMBIGUOUS` with candidates listed; old configurations/runs/probes stay readable; the migration passes on SQLite and MySQL.
- Backend/frontend tests, type checking, contract checks, and documentation gates pass; the PR provides Before/After screenshots of one member in multiple configurations and the configuration-level potential association.

## Gates and CI

- `pnpm test:api:serial`, `pnpm test:db` / `pnpm test:db:mysql`, `pnpm test:web`, `pnpm typecheck`, `pnpm contract:check`, `pnpm verify:flow`.
- Migration dialect, association-table backfill, and binding-generation refresh tests; UI changes attach Before/After evidence; generated contract artifacts must not be edited by hand.
- Implementation commits and the PR title reference this issue (`(#NNN)`), and the diff stays inside the scope.

## Non-goals

- Do not add cross-repository members, multi-repository runs, or multiple baseline commits.
- Do not introduce repository/subdirectory-scoped object identity; same-name objects still belong by workspace/type/name.
- Do not add configuration merging, member moving, or one-click regrouping; selecting one member from multiple configurations is naturally supported by the configuration-level association.
- Do not rewrite historical runs, delete historical probes, or migrate old cache keys.
