# Agent Note: object-level potential association and object-level attribution skip for multi-member runs

Status: implemented

English | [中文](2026-12-03-multi-member-object-level-attribution.md)

## Problem

Potential bad-case association for a multi-member evolution object is already object-level: a candidate is associated with the run via `(evolution_object_id, bad_case_id)`, and `member_id` is recorded only when the case's own object is a member. In the production run the discovery cases are about `claude-code`, which is not a member, so `member_id=null` is the correct result.

Step 4 attribution, however, called `_target_for` and silently returned `targets[0]` when no member matched. That turned an object-level case into a first-member case: all 4 cases generated reports against `code-generator`, and the second member never participated. Step 3's UI also put the case's own `object_name` into the "member" column, so the user saw "only one member was matched".

## Decision

- Keep potential association at the evolution-object level; do not force a member onto a candidate for display. `member_id=null` is a legal state.
- `_target_for` only performs "candidate member_id exact match -> case object identity match"; there is no `targets[0]` fallback.
- In a multi-member run, a candidate that cannot be bound to one member takes an explicit object-level skip: a new `OBJECT_LEVEL_UNATTRIBUTED` reason, no engine call, no probe/report/candidate pointer, only a recorded skip. A single-member run still falls back to its sole member so historical cache keys and probe identities stay byte-compatible.
- Step 3 shows "evolution object / case object / Session hit members (context)" and marks the candidate object-level; step 4 shows "evolution object / attribution member", with object-level rows shown as "object-level / unattributed"; step 5/6 source cases show attribution member or object-level.

## Alternatives considered

- **Assign an entry member to object-level candidates**: wrongly turns an object-level case into a member case and reintroduces the first-member fallback; rejected.
- **Keep `targets[0]` but null the member_id**: the report still borrows the first member's definition and prompt and only changes the UI label; rejected.
- **Full object-level executor**: let the attribution Skill read all member definitions and decide the responsible member; requires executor contract, Skill prompt and report-schema changes, beyond this issue's minimal fix; deferred to a follow-up.
- **Expand one case into multiple member reports**: the candidate table holds one probe pointer, so the current data model cannot express multiple member reports for one case; would need additional modeling; deferred.

## Consequences

Object-level cases no longer produce false first-member reports and do not enter clustering; step 4 shows object-level rows with the `OBJECT_LEVEL_UNATTRIBUTED` reason. A second member with zero reports is still visible in the member summary. Single-member and historical runs keep their old path and cache keys. New runs show the 4 `claude-code` discovery cases as object-level unattributed instead of all being attributed to `code-generator`; already-persisted historical reports keep their stored `member_id`/`probe_object` and this PR does not rewrite them. Correcting an already-wrong report requires re-attribution or clearing its candidate pointer (follow-up). This is the honest degradation while the executor cannot read multiple member definitions; making object-level cases fully attributable requires a separate multi-member executor/Skill contract.

Implementation and tests: `apps/api/tests/attribution/test_object_level_attribution.py`, `apps/api/tests/evolution/test_m10_04_stages.py`, `apps/web/src/pages/evolution/components/StepContent.test.ts`; UI baseline is the multi-member prototype at `plans/ui-prototype-v2/harness-evolution.html`.
