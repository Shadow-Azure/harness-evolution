# Agent Note: multiple same-repository members as one evolution target

Status: implemented

English | [中文](2026-11-26-multi-member-target.md)

## Problem

One repository often ships several skills/agents that share the repository, baseline, test projects, and attribution Skill, and whose bad cases come from the same Sessions. Before this change one `evolution_targets` row carried one object, with a unique `(workspace_id, object_type, object_name)` rule, while scope, test projects, and the binding lived on that row. Configuring a group together therefore required N rows: shared fields were duplicated, bad-case ownership was split, one run could target only one object, and patch and evaluation covered one directory. The obvious shortcut—storing members in a JSON column—cannot enforce member uniqueness or join per member. Ownership of candidates and attribution reports by evolution object/member is recorded in [raising potential association and attribution ownership to the evolution object](2026-12-02-evolution-object-association.en.md); this Note records the member model itself.

## Decision

- Add `evolution_target_members` (`target_id`, `seq`, object identity, `sub_dir`, frozen definition) and `evolution_run_targets` (the run's member snapshot); add `object_type/object_name/object_revision` to `evolution_run_candidates`. Shared fields stay on `evolution_targets`, and the legacy object columns keep writing the first member for one compatibility window.
- On save the service validates every member's name and subdirectory and rejects duplicates inside one evolution object; a `(target_id, object_type, object_name)` unique index on the member table guarantees object-level uniqueness and returns `422 REPO_INVALID` (`reason=member_duplicated`) on conflict. One member may be selected by several evolution objects: the cross-object unique constraints are removed, and `MEMBER_ALREADY_CONFIGURED` remains in the enum for one release but is no longer produced.
- Saving an evolution object validates the repository with one `git ls-remote` and freezes each member's `{sub_dir}/SKILL.md` or `AGENT.md`. The binding snapshot stores `members[]`; the matcher condition carries `targets[]`, so any member occurrence associates a Session, each case compares against its own object's entry point, and reports store `(evolution_object_id, member_id)` ownership. Legacy probes without ownership keep a byte-identical cache key; new probes append the evolution object and member to the key.
- The launch wizard selects an evolution object and sends `evolutionObjectId` (`targetId` is a one-release alias). Creating a run writes `run_targets` in the same transaction; prepare checks every member directory with `git cat-file` and fails with `stage="subdirectory"` when one is missing; patch `allowed_paths` and evaluation `asset_paths` cover all members, and commit subjects and prompts list them.
- Projections become two-level "evolution object + members": the catalog gains `targets[]`, run cards/detail gain `targets[]` and `workspace.subDirs`, steps 1/2/3 show members, the overview renders one row per evolution object with merged member rows, and the case table shows the hit member as "evolution object · member".

## Alternatives considered

- **One row per member plus a multi-select wizard**: rejected by the user; it duplicates configuration, splits bad-case ownership, and forces a "primary object".
- **Batch form only, run stays single-object**: does not solve "evolve them together".
- **Members in a JSON column**: cannot enforce uniqueness or join per member, and both binding and overview would have to unpack JSON.
- **Cross-repository members**: one run has one `base_commit`; multiple repositories need a multi-repository run model outside this issue.
- **Per-member test projects or evaluations**: the evaluation platform accepts one template and one metric per launch; multiple assets are path overrides under that template.

## Consequences

- The legacy columns keep writing the first member for V1 reads and historical runs; revision 0035 backfills historical configurations as single-member configurations and historical runs into `run_targets`. Historical probes without a run keep null ownership columns and stay visible to every matching evolution object by object name; revision 0042's downgrade does not restore cross-object uniqueness.
- Each member's definition is frozen independently, and changing the evolution object resets the binding generation; legacy probe cache keys are unchanged, while new probe keys carry the evolution object and member.
- The overview aggregates per evolution object; the same case is counted separately under different evolution objects, and members appear as chips and a case-table column.
- A failed background binding still records the whole batch and retries within the same generation; completed cases are not repeated.
- Tightening or dropping the legacy columns, cross-repository members, and per-member evaluation projects are left to a later version.
