# Agent Note: raising potential association and attribution ownership to the evolution object

Status: implemented

English | [中文](2026-12-02-evolution-object-association.md)

## Problem

Potential bad-case association was not an explicit relation on the evolution object: candidate ownership was implied by the run, and `probe_reports` carried only `probe_object`, with no evolution object id and no member id inside that object. So "the same member is a different owner under different evolution objects" could not be expressed, while the cross-object member unique constraint blocked "one member selected by several evolution objects". That constraint existed only to keep the legacy object-to-evolution-object reverse lookup single-valued, at the cost of pressing identity into the member layer. `evolution_targets` is already the evolution object table; what is missing is ownership columns on candidates and attribution rows, not another table. The design authority is [18 §1.3](../../../../plans/fullstack-design/18-multi-member-evolution-target.md); the member model is in [multiple same-repository members as one evolution target](2026-11-26-multi-member-target.en.md).

## Decision

- `evolution_targets.id` is the evolution object id directly; the `evolution_targets` / `evolution_target_members` table names stay, and no `evolution_objects` or potential-association table is added; `target_id` on the member table is the evolution object foreign key.
- `evolution_run_candidates` gains `evolution_object_id` and `member_id`, and a candidate row records case ownership under an evolution object as `(evolution_object_id, bad_case_id)` (`included` separates potential hits); `probe_reports` gains `evolution_object_id` and `member_id`, and attribution expresses ownership as `(evolution_object_id, member_id, bad_case_id)`. One case can be a candidate of several evolution objects with its own report in each, and one member can appear in several evolution objects.
- `evolution_runs.target_config_id` and `evolution_run_targets.target_config_id` are renamed to `evolution_object_id`; the binding snapshot's member items and run target items carry `member_id`, and the attribution manifest, cache key, and queries carry both the evolution object and member columns.
- The two cross-object unique constraints `uq_evolution_targets_workspace_object` and `uq_evolution_target_members_workspace_object` are dropped, while `(target_id, object_type, object_name)` and `(target_id, seq)` stay; a duplicate member inside one evolution object still returns `422 REPO_INVALID` (`reason=member_duplicated`), and `MEMBER_ALREADY_CONFIGURED` stays in the enum for one release but is no longer produced.
- The legacy object entry `enabled_objects` returns every enabled match; legacy paths that need one evolution object (`enabled_object`, the probe query, and potential previews) accept a single match only and return `409 EVOLUTION_OBJECT_AMBIGUOUS` with candidate ids, members, and workspaces in details when several match, instead of silently taking the first. New request fields use `evolutionObjectId`, with `targetId` as a one-release alias; supplying both with different values is rejected.
- The overview reads candidates and attribution per evolution object, and the same case is counted separately under different evolution objects; the potential case table shows "evolution object · member".
- Revision 0042 backfills candidate and probe ownership from the run; historical probes without a run stay null, and old cache keys are neither migrated nor collided with.

## Alternatives considered

- **Adding an `evolution_objects` table or a potential-association table**: `evolution_targets` is already the evolution object table and candidate rows already materialize potential association per run; another layer only adds joins, migration, and dual writes without a new identity.
- **Keeping cross-object member uniqueness and automatically merging or splitting evolution objects on reuse**: this treats natural reuse as an error and requires an undesigned merge flow; this issue only relaxes the constraint and does not merge.
- **Taking the default workspace or the first row when several enabled matches exist**: this silently points potential previews and launches at the wrong evolution object; an explicit 409 makes the frontend choose.
- **Rewriting historical probes and cache keys**: historical rows cannot losslessly determine member ownership, and rewriting would break caches and audit; null and old keys stay, while new rows carry both columns.

## Consequences

- The same case writes a candidate and report under each evolution object, so storage and attribution cost grow with the object count; the workspace total does not deduplicate by default.
- A legacy probe has a null `evolution_object_id` and stays visible to every evolution object matching by object name, so the UI must distinguish it from reports with ownership; migration backfills only from `created_run_id`, and rows without a run stay legacy.
- Dropping the cross-object unique constraints is irreversible; downgrading 0042 restores only column names, not the constraints, because several rows may already share one member.
- Legacy `targetId` clients still work for one release, but new code sends only `evolutionObjectId`; clients that used to receive 409 for `MEMBER_ALREADY_CONFIGURED` now save successfully.
- When one member is bound by several objects, attribution reports and caches stay isolated by object/member and do not overwrite each other; binding batches still claim per evolution object.
