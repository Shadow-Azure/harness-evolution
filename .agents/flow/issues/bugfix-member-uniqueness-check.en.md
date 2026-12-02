This is by an automated agent, not a human.

# Allow one member in multiple evolution targets: make the target the unit of ownership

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

One member (a skill / agent object in the same workspace) must be able to appear in multiple evolution-target configurations, for example the same skill evolved with different baselines, test projects, or candidate rules. Saving is currently rejected with `409 MEMBER_ALREADY_CONFIGURED`; this cross-configuration uniqueness constraint must be removed.

### Current mechanism

Yes, bad-case association is "the configuration associates Sessions, and Sessions then match potential bad cases": `bad_cases` is workspace-level object catalog data identified by `(workspace_id, object_type, object_name)` and carries no configuration id; configuration-level association happens in the binding/candidate/attribution chain — `binding_worker` looks up Sessions through the configuration's member union, `potential_cases` matches with `case.object_name ∈ members`, and run candidates and probe reports hang off the run. Member uniqueness mainly serves the legacy object-to-configuration lookup (`enabled_config` / `find`) and the assumption that one object belongs to one configuration.

### Why it is currently forbidden

m28 lists "one member belongs to exactly one configuration" as a hard constraint because bad cases and attribution reports would be ambiguous; the service-level `_ensure_members_free` and the member table's `(workspace_id, object_type, object_name)` unique index enforce it. That assumption is unnecessary on the new targetId-based launch path: the configuration is already the unit of binding, candidates, and attribution, while members are selectors.

### Conclusion

Support one member in multiple configurations, but move ownership from the member to the configuration: remove the cross-configuration unique constraints; change legacy object-to-configuration lookups to targetId or an explicit ambiguity error; add configuration ownership to probes and attribution records; the same bad case may become a candidate for multiple configurations, decided independently by each configuration's binding and candidate rules. This is not just deleting a constraint: launch resolution, report ownership, and cache keys must change together.

## Goals

- Allow the same `(workspace_id, object_type, object_name)` in multiple configurations; keep rejecting duplicate members inside one configuration.
- Drop the cross-configuration unique constraints on the member table and the legacy target columns; keep `(target_id, object_type, object_name)` and `(target_id, seq)`.
- Make the configuration the owner of session/bad-case association and attribution reports: probes, cache keys, and queries carry `target_config_id`; `bad_cases` remains workspace catalog data and is not copied.
- Prefer targetId in every object-based entry; keep legacy `targetType/targetName` compatible only for a unique match, and return an explicit ambiguity error for multiple matches.
- Allow one bad case to be selected by multiple configurations at once; each configuration gets its own candidates, attribution, and run, and the overview counts per configuration.
- Cover migration, service, API, contracts, frontend, and regression tests.

## Design authority

- [18 §1.3 Decision](../../../plans/fullstack-design/18-multi-member-evolution-target.md#13-决策): one configuration holds multiple same-repository members; members are selectors and the configuration is the evolution unit.
- [18 §3.1 New tables](../../../plans/fullstack-design/18-multi-member-evolution-target.md#31-新表): the member table, legacy columns, and existing unique indexes.
- [18 §5.2 Binding attribution](../../../plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因): the current per-configuration claim and member-union matching of Sessions and potential cases.
- [Agent Note: multiple members in one repository as one evolution target](../../notes/implemented/architecture/2026-11-26-multi-member-target.en.md): the implementation decision for members, uniqueness, binding generations, and run snapshots.
- [#640](https://github.com/Shadow-Azure/harness-evolution/issues/640): the original issue that introduced the member table and cross-configuration validation.

## Implementation

### 1 Data model and migration

- A new migration drops `uq_evolution_target_members_workspace_object` and `uq_evolution_targets_workspace_object` (the legacy columns write the first member, and the same first member may belong to multiple configurations); keep `uq_evolution_target_members_target_object` and `uq_evolution_target_members_target_seq`; cover SQLite and MySQL.
- `probe_reports` gains a nullable `target_config_id` and an index; backfill from `created_run_id → evolution_runs.target_config_id`, leaving legacy probes without a run at null (old workspace/object views keep working).
- Attribution manifests and cache keys include `target_config_id`: both the `AttributionExecutionManifest` content hash and the legacy `attribution_cache_key` include the configuration id; new probes are therefore isolated per configuration, while old keys are neither migrated nor colliding. `ProbeWrite` and the repository persist the new column.
- `bad_case_analysis` gains no column and filters by the probe's `target_config_id`; `evolution_run_candidates` already has `run_id` and needs no change.

### 2 Configuration resolution and legacy entries

- `EvolutionTargetService.enabled_config` returns every enabled match; with more than one it raises the new `TARGET_AMBIGUOUS` error (409, details carrying candidate ids and names) instead of defaulting to the default row or the first row.
- Legacy object paths in `find` / `probe_query` / preview keep working for a unique match and return `TARGET_AMBIGUOUS` for multiple matches; new frontend calls send targetId everywhere.
- The type/name branches in `api/evolution_launch.py`, `api/evolution_runs.py`, and `service/evolution/potential.py` use the same resolution; the `enabled_config` protocol in `launch.py` follows.
- Remove the service-level `_ensure_members_free` and the `MEMBER_ALREADY_CONFIGURED` mapping in `_member_conflict`; keep the `ErrorCode.MEMBER_ALREADY_CONFIGURED` value for one release but never emit it. The in-configuration `member_duplicated` 422 stays.
- Contracts add the `TARGET_AMBIGUOUS` error and regenerate OpenAPI/types; legacy clients get a 409 instead of a silently wrong configuration.

### 3 Binding, candidates, and attribution

- `binding_worker` already claims per configuration and queries Sessions by the member union; the algorithm does not change. When one member is selected by two configurations, each configuration produces its own candidate batch; one bad case may be a candidate for both, which is intended.
- Attribution passes the run/configuration `target_config_id` into the manifest, cache key, probe write, and queries; one case produces separately owned probe reports per configuration and they do not overwrite each other.
- The per-case comparison target remains the matched member (object type/name/definition) because the comparison needs a concrete entry point; the report, cache, and candidate ownership is the configuration. State the distinction "comparison unit = member, ownership unit = configuration".
- Overview and problem cards show per-configuration dimensions; a case in multiple configurations counts per configuration, and the workspace total is not deduplicated by default.
- Attribution cache: with the configuration id in the key, different configurations no longer reuse one probe, while retries of the same configuration still reuse.

### 4 Frontend

- Remove the `MEMBER_ALREADY_CONFIGURED` mapping and the "already belongs to another configuration" copy from `targetErrors.ts`; a new configuration may reuse any member.
- The member row may show "this member is also used by N configurations" without blocking (optional, not required); configuration lists/details show shared members.
- The launch wizard already uses targetId; audit `ClusterPreview`, problem cards, potential preview, and other legacy entries so they send targetId; on `TARGET_AMBIGUOUS`, ask the user to pick a configuration instead of silently choosing the first.
- Saving no longer produces a cross-configuration conflict error; in-configuration duplicates still report `member_duplicated`.

### 5 Compatibility, migration, and rollback

- The migration only relaxes constraints and adds a nullable column and index; existing single- and multi-member configurations are unaffected. Dropping constraints is irreversible, and the migration does not offer automatic rollback.
- Old probes are backfilled with the configuration id; probes without `created_run_id` stay null and old workspace/object views keep working.
- `MEMBER_ALREADY_CONFIGURED` client behavior changes: a previous 409 now succeeds; that is the goal of this issue, and the error code remains for one release to avoid a contract break.
- Legacy `targetType/targetName` callers get 409 `TARGET_AMBIGUOUS` when multiple configurations match; unique-match behavior is unchanged.

## Risks and trade-offs

- Evolving the same object through multiple configurations increases run and attribution cost; that is the price of per-configuration independence, and the product should show each configuration's candidate count and shared members.
- Configurations that use the same object name in different repositories/subdirectories still treat it as one object directory by `(workspace, type, name)`; this issue does not introduce repository-scoped object identity, and cross-repository composition remains unsupported.
- Isolating reports/caches per configuration stops identical configurations from sharing cache entries, increasing storage and calls in exchange for configuration-level ownership.
- Dropping the constraints is irreversible; duplicates were previously disallowed, so dropping them creates no duplicate data in the current database.
- Legacy-entry ambiguity is a behavior change; the frontend must present an explicit choice and must not silently take the first row.

## Implementation steps

1. Migration: drop the two unique constraints, add `probe_reports.target_config_id` and its index, and backfill; test both dialects.
2. Model/repository: add the configuration id to `ProbeWrite`, cache keys, and manifests; turn `enabled_config` into a list plus `TARGET_AMBIGUOUS`; remove the member-freedom validation; add service/repository tests.
3. API/contracts: `TARGET_AMBIGUOUS`, targetId entries, OpenAPI/types; HTTP tests for the same member in multiple configurations and for legacy object paths.
4. Frontend: remove the uniqueness error, allow member reuse, add targetId entries and ambiguity prompts; add component/page tests.
5. Update the design document and Agent Note, run the full gates and migration tests, and attach Before/After screenshots for one member in multiple configurations.

## Dependencies and boundary

- Depends on bugfix-68 (#640): the multi-member model and binding generations.
- Boundary: the same workspace object may belong to multiple configurations; cross-repository members, repository-scoped object identity, and configuration merge/move are out of scope.
- The migration only relaxes constraints and adds a nullable column; it does not rewrite historical runs or delete historical probes.
- Legacy object paths work only for a unique match; multiple matches must report ambiguity explicitly.

## Verification

```sh
pnpm test:api:serial -- tests/m28-01-multi-member
pnpm test:db
pnpm --filter @harness/web exec vitest run src/pages/evolution/targets --coverage=false
pnpm typecheck:web
pnpm contract:check
node scripts/verify-md-wrap.mjs
node scripts/verify-md-links.mjs
```

- Backend: one member saves into two configurations; an in-configuration duplicate still returns 422; the two configurations produce their own candidate batches and probes with different `target_config_id`/cache keys; a legacy type/name match with multiple configurations returns 409 `TARGET_AMBIGUOUS` while targetId works; both migration dialects pass and the backfill is correct.
- Frontend: reusing a member no longer errors; an in-configuration duplicate still reports; ambiguity choice and targetId launch paths are covered; type, contract, and md gates pass.

## Acceptance

- One skill/agent can appear in two configurations at the same time, and both configurations can be saved, enabled, launched, bound, and attributed; `MEMBER_ALREADY_CONFIGURED` no longer appears.
- One bad case can become a candidate for two configurations; each configuration's probe report carries its own `target_config_id`, neither overwrites the other, and their cache keys differ.
- Legacy object entries behave unchanged for a unique match; multiple matches return 409 `TARGET_AMBIGUOUS` with candidates listed and do not silently take the first row.
- The migration passes on SQLite and MySQL; old configurations, runs, and probes stay readable; duplicate members inside one configuration are still rejected.
- Backend/frontend tests, type checking, contract checks, and documentation gates pass; the PR provides Before/After screenshots of one member in multiple configurations.

## Gates and CI

- `pnpm test:api:serial`, `pnpm test:db` / `pnpm test:db:mysql`, `pnpm test:web`, `pnpm typecheck`, `pnpm contract:check`, `pnpm verify:flow`.
- Migration dialect and backfill tests; UI changes attach Before/After evidence; generated contract artifacts must not be edited by hand.
- Implementation commits and the PR title reference this issue (`(#NNN)`), and the diff stays inside the scope.

## Non-goals

- Do not add cross-repository members, multi-repository runs, or multiple baseline commits.
- Do not introduce repository/subdirectory-scoped object identity; same-name objects still belong by workspace/type/name.
- Do not add configuration merging, member moving, or one-click regrouping; this issue allows a member to be reused by multiple configurations directly.
- Do not rewrite historical runs, delete historical probes, or migrate old cache keys.
