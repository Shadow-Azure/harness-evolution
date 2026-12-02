This is by an automated agent, not a human.

# Move potential bad-case association and attribution to the evolution object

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

A potential bad-case association must hang off the **evolution object**, not off one member of that object; attribution must be able to say "member Y of evolution object X", not just "member Y" detached from any evolution object. One member being selected by multiple evolution objects is a natural consequence of that model, not the goal itself.

### Database today

There is no `evolution_objects` table in the database, and none is needed: `evolution_targets` is the evolution object table, and `evolution_targets.id` is directly the evolution object id. Members live in `evolution_target_members`, the run ownership column is `evolution_runs.target_config_id`, and the run member snapshot is `evolution_run_targets`; `EvolutionObjectType` is only the member's object type (skill / agent / knowledge), not a table. This issue therefore keeps the table names and only aligns foreign keys/columns and attribution records with the evolution object id.

### Current mechanism

`bad_cases` is workspace-level object catalog data identified by `(workspace_id, object_type, object_name)` and carries no evolution object id; evolution-object-level association happens in the binding/candidate chain — `binding_worker` queries Sessions by the evolution object's member union, `potential_cases` matches with `case.object_name ∈ members`, and candidates and probes hang off the run. The member's `(workspace_id, object_type, object_name)` unique index and `MEMBER_ALREADY_CONFIGURED` exist only so the legacy object-to-evolution-object lookup has a single answer; they press the identity down to the member layer.

### Problem

The current potential association is not an explicit evolution-object-level relation: candidate ownership is expressed indirectly through the run, and `probe_reports` only has `probe_object` with neither an evolution object id nor an in-object member id, so they cannot express "the same member under different evolution objects has different ownership". At the same time, the cross-object unique constraint blocks one member from being selected by multiple evolution objects.

### Conclusion

Use `evolution_targets.id` as the evolution object id and add `evolution_object_id` and `member_id` to the existing `evolution_run_candidates` and `probe_reports`: a candidate row expresses the potential association by `(evolution_object_id, bad_case_id)`, and attribution expresses ownership by `(evolution_object_id, member_id, bad_case_id)`; one case may be a candidate of multiple evolution objects, and one member may appear in multiple evolution objects. Add no evolution object table or association table, and do not rename `evolution_targets`.

## Goals

- Use `evolution_targets.id` as the evolution object id; keep the `evolution_targets` and `evolution_target_members` table names, and add no `evolution_objects` or association table.
- Add `evolution_object_id`, `member_id` to `evolution_run_candidates`; a candidate row expresses the potential association by `(evolution_object_id, bad_case_id)`, where `member_id` is the matched in-object member and one case may appear in multiple evolution objects.
- Add `evolution_object_id`, `member_id` to `probe_reports`; attribution manifests, cache keys, and queries carry both columns; reports show "evolution object · member" and do not overwrite reports from another evolution object.
- Unify the existing `target_config_id` column as `evolution_object_id` (keeping a one-release alias/mapping); keep `evolution_target_members.target_id` as the evolution object foreign key (its value is `evolution_targets.id`); drop the member table's cross-object unique constraint while keeping `(target_id, object_type, object_name)` and `(target_id, seq)`.
- Change legacy object-to-evolution-object entries to `evolutionObjectId`; `enabled_objects` returns all matches and returns `EVOLUTION_OBJECT_AMBIGUOUS` for multiple matches instead of taking the first row; all new frontend entries send the evolution object id.
- Binding, candidates, overview, and potential preview read per evolution object; one case in multiple evolution objects is counted per evolution object, and the workspace total is not deduplicated by default. Cover migration, service, API, contracts, frontend, and regression tests.

## Design authority

- [18 §1.3 Decision](../../../plans/fullstack-design/18-multi-member-evolution-target.md#13-决策): one evolution object holds multiple same-repository members; the evolution object is the evolution unit and members are selectors.
- [18 §3.1 New tables](../../../plans/fullstack-design/18-multi-member-evolution-target.md#31-新表): the member table, legacy columns, and existing unique indexes.
- [18 §5.2 Binding attribution](../../../plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因): the current per-evolution-object claim and member-union matching of Sessions and potential cases.
- [Agent Note: multiple members in one repository as one evolution target](../../notes/implemented/architecture/2026-11-26-multi-member-target.en.md): the implementation decision for members, uniqueness, binding generations, and run snapshots.
- [#640](https://github.com/Shadow-Azure/harness-evolution/issues/640): the original issue that introduced the member table and cross-object validation.

## Implementation

### 1 Data model and migration

- Add no table and rename no table: `evolution_targets.id` is the evolution object id; `evolution_run_candidates` gains `evolution_object_id`, `member_id`, and `probe_reports` gains `evolution_object_id`, `member_id` plus indexes; the `target_config_id` column on `evolution_runs` and `evolution_run_targets` is unified as `evolution_object_id` (keeping a one-release database alias/compatibility mapping); `evolution_target_members.target_id` stays as the evolution object foreign key whose value is `evolution_targets.id`; table names unchanged.
- Drop the two cross-object unique constraints `uq_evolution_target_members_workspace_object` and `uq_evolution_targets_workspace_object`; keep the member table's `(target_id, object_type, object_name)` and `(target_id, seq)`. The `target_id` value is `evolution_targets.id` and no longer implies "configuration".
- Backfill: `probe_reports.evolution_object_id` from `created_run_id → evolution_runs.evolution_object_id`, `member_id` from the corresponding run's candidate/snapshot member; legacy probes without a run stay null; old `cache_key` values are neither migrated nor colliding. Backfill `evolution_run_candidates.evolution_object_id` from the run.
- Add no `evolution_object_cases`-style association table: the potential association is expressed by candidate rows, computed per evolution object during binding and materialized when a run is created; cover SQLite and MySQL.

### 2 Binding and potential association

- `binding_worker` already claims per evolution object and queries Sessions by the member union; when writing candidates it carries `evolution_object_id` and the matched `member_id`, and a candidate row expresses the potential association by `(evolution_object_id, bad_case_id)`; one case may be written as a candidate for multiple evolution objects, which is intended.
- Potential preview/overview compute and read candidates/attribution per evolution object; members are only selectors for filtering and comparison and no longer carry the association identity; one case gets one candidate under each of two evolution objects, without deduplication or overwriting.
- Candidates are independent per run/evolution object; run creation materializes the current candidates, and historical run candidate snapshots are not changed by later binding refreshes.
- Binding-generation/candidate-rule changes reset the evolution object's candidates; cache keys carry the evolution object id, so retries of the same configuration reuse while different evolution objects do not share candidate ownership.

### 3 Attribution and reports

- The attribution target becomes "evolution object + member": `AttributionTarget`/manifest/cache key carry `evolution_object_id` and `member_id`; `probe_reports` writes both columns, and queries plus `bad_case_analysis` filter by evolution object/member; one case produces separately owned reports under two evolution objects.
- The per-case comparison still uses the matched member's entry point and definition (comparison unit = in-object member), while report/cache/candidate ownership is the evolution object (ownership unit = evolution object); the contract and UI state the distinction.
- Legacy probes (no evolution object/member) are read through the workspace/object view; new probes always carry evolution object and member; caches are isolated per evolution object+member, while retries of the same evolution object still reuse.
- Overview and problem cards show potential counts and attribution per evolution object; one case in multiple evolution objects is counted per evolution object, and the workspace total is not deduplicated by default.

### 4 Evolution-object resolution and frontend

- `enabled_objects` (currently `enabled_config`) returns all enabled matches; with multiple matches it raises the new `EVOLUTION_OBJECT_AMBIGUOUS` error (409, details carrying candidate ids/names) instead of defaulting to the default row or first row; legacy object paths in `find`/`probe_query`/preview work for a unique match and report ambiguity otherwise.
- Remove the service-level `_ensure_members_free` and the `MEMBER_ALREADY_CONFIGURED` mapping; keep `ErrorCode.MEMBER_ALREADY_CONFIGURED` for one release but never emit it; the in-object `member_duplicated` 422 stays.
- The frontend domain term becomes evolution object; new/changed fields use `evolutionObjectId`, with legacy `targetId` kept as an alias for one release; drop the "this member already belongs to another configuration" error and allow new evolution objects to reuse members; potential/attribution views show "evolution object · member".
- The launch wizard already uses the evolution object id; audit `ClusterPreview`, problem cards, potential preview, and other legacy entries to send `evolutionObjectId`; on `EVOLUTION_OBJECT_AMBIGUOUS`, ask the user to pick an evolution object instead of silently taking the first. Contracts add the error and regenerate.

### 5 Compatibility, migration, and rollback

- The migration only adds/renames columns and drops two cross-object unique constraints; it adds no table, renames no table, and adds no association table; existing single- and multi-member evolution objects are unaffected; constraint drops are irreversible, and the migration does not offer automatic rollback.
- Old runs/candidates/probes read from snapshots and legacy columns; old `cache_key` values stay, while new keys carry evolution object+member; old column names keep a one-release database alias/mapping.
- Legacy API fields `targetId`/`targetType`/`targetName` remain as aliases mapped to the evolution object id/member for one release; new fields use `evolutionObjectId`. `MEMBER_ALREADY_CONFIGURED` client behavior changes: a previous 409 now succeeds; that is the target behavior.
- Legacy object-to-evolution-object paths return 409 `EVOLUTION_OBJECT_AMBIGUOUS` for multiple matches; unique-match behavior is unchanged. Code/contracts/UI surfaces stop using "configuration id" as the entity name.

## Risks and trade-offs

- Column renames/additions touch migrations, repositories, contracts, and the frontend; they need a repository-wide search and both-dialect migration tests, and old column aliases need a one-release compatibility window.
- The same case is duplicated across evolution objects for candidates and attribution, so cost and storage grow with the number of evolution objects; that is the price of "ownership by evolution object", and the product should show each object's potential count and shared members.
- The potential association is materialized only on candidate rows; the pre-run preview is computed. If persistent pre-run potential associations are needed later, design an association table separately; this issue adds none.
- Old probes can only be backfilled with evolution object/member from their run; historical data without a run stays null, and the UI must distinguish legacy rows.
- Same-name objects in different repositories/subdirectories are still treated as one object directory by `(workspace, type, name)`; this issue does not introduce repository-scoped object identity, and cross-repository composition remains unsupported.

## Implementation steps

1. Migration: add `evolution_object_id`/`member_id` and indexes to `evolution_run_candidates`/`probe_reports`, change `target_config_id` to `evolution_object_id` (keeping aliases) while keeping the member table's `target_id`, drop the two cross-object unique constraints, and add backfills plus both-dialect tests.
2. Repository/service: write candidates with evolution object/member; `enabled_objects` list plus `EVOLUTION_OBJECT_AMBIGUOUS`; remove the member-freedom validation; mechanically rename classes/fields.
3. Attribution: manifests/cache keys/probe writes and queries carry evolution object+member; problem cards and overview read per evolution object.
4. Frontend/contracts: remove the uniqueness error, allow member reuse, show evolution object+member, add `evolutionObjectId` entries and ambiguity prompts; generate OpenAPI/types.
5. Update the design document and Agent Note, run migration/full gates, and attach Before/After screenshots for one member under multiple evolution objects.

## Dependencies and boundary

- Depends on bugfix-68 (#640): the multi-member model, binding generations, and run snapshots.
- Boundary: potential association and attribution use the evolution object as the unit; members are in-object identities; one workspace object may be selected by multiple evolution objects. Cross-repository members, repository-scoped object identity, and evolution object merge/move are out of scope.
- The migration adds/renames columns and relaxes constraints; it adds no table and renames no table; it does not rewrite historical runs or delete historical probes.
- Legacy API fields keep aliases; legacy object paths work only for a unique match, and multiple matches must report ambiguity explicitly.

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

- Backend: one member enters two evolution objects; each evolution object writes its own candidates and probes with distinct evolution object/member columns that do not overwrite; one case can belong to two evolution objects; the legacy `targetId` alias and the new `evolutionObjectId` both work, with multiple matches returning 409 `EVOLUTION_OBJECT_AMBIGUOUS`; the column migration and backfill pass on SQLite and MySQL.
- Frontend: reusing a member no longer errors; potential/attribution show evolution object+member; ambiguity choice and `evolutionObjectId` launch paths are covered; type, contract, and md gates pass.

## Acceptance

- Potential bad-case association lands on `evolution_run_candidates` keyed by `(evolution_object_id, bad_case_id)`; one case can belong to multiple evolution objects, with `member_id` identifying the in-object member.
- Attribution reports and caches carry `evolution_object_id` + `member_id`; one case has separate ownership under two evolution objects, neither overwrites the other, and the UI shows "evolution object · member".
- One member can appear in multiple evolution objects, and every evolution object can be saved, enabled, launched, bound, and attributed; duplicate members inside one evolution object are still rejected; `MEMBER_ALREADY_CONFIGURED` no longer appears.
- No table is added or renamed; `evolution_targets.id` is directly the evolution object id; the legacy `targetId` alias and old configurations/runs/probes stay readable; legacy object entries behave unchanged for a unique match and return 409 `EVOLUTION_OBJECT_AMBIGUOUS` with candidates for multiple matches; the migration passes on SQLite and MySQL.
- Backend/frontend tests, type checking, contract checks, and documentation gates pass; the PR provides Before/After screenshots of one member in multiple evolution objects and the evolution-object-level potential association.

## Gates and CI

- `pnpm test:api:serial`, `pnpm test:db` / `pnpm test:db:mysql`, `pnpm test:web`, `pnpm typecheck`, `pnpm contract:check`, `pnpm verify:flow`.
- Column migration/both-dialect migration, candidate backfill, and binding-generation refresh tests; UI changes attach Before/After evidence; generated contract artifacts must not be edited by hand.
- Implementation commits and the PR title reference this issue (`(#NNN)`), and the diff stays inside the scope.

## Non-goals

- Do not add an `evolution_objects` table, rename `evolution_targets`, or add a potential-association table.
- Do not add cross-repository members, multi-repository runs, or multiple baseline commits; do not introduce repository/subdirectory-scoped object identity.
- Do not add evolution object merging, member moving, or one-click regrouping; selecting one member from multiple evolution objects is naturally supported by the candidate/attribution columns.
- Do not rewrite historical runs, delete historical probes, or migrate old cache keys.
