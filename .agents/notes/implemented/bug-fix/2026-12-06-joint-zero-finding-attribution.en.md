# Agent Note: Zero-finding joint attribution persists as non-target

Status: implemented

English | [中文](2026-12-06-joint-zero-finding-attribution.md)

## Problem

On 2026-12-06 the production run `01M94CA44YEDKZGXZ332H5XF8R` blocked at step 4: the joint-attribution Skill returned `attributed` with a category but no member finding. `persist_joint` rebuilt the joint row with `replace(result, category=None)`, re-ran the `AttributionResult.__post_init__` attributed-without-category check, and raised ValueError. The error sat outside the case-level `try` in `attribute_one`, entered the batch `errors`, and was treated as a run-level fatal error. The sibling timeout failure classified in the same batch was also lost because the job handler's persistence step never ran ([GitHub #846](https://github.com/Shadow-Azure/harness-evolution/issues/846)).

Zero findings is a legal conclusion allowed by `#829`. The defect was treating "no member finding" as "unconstructable report", plus persisting failure annotations later than the `runner.run` return.

## Decision

- Derive a zero-finding joint row from the case-level verdict: keep `non_target` and `inconclusive` as-is; normalize a legacy `attributed` emission without a member finding to `non_target`, clear the category, and append the `ATTRIBUTION_WITHOUT_MEMBER` warning. All three write `outcome=unattributed`, enter neither member nor object clusters, and produce no case failure.
- Build the joint report and joint write before any member row write; turn a construction/validation `ValueError` into that case's `report_invalid` failure without blocking siblings. Database writes, `ConfigError`, `RunBlocked`, and pause/cancel stay run-level fatal.
- When the batch raises a run-level error, attach the collected `failures` to the exception; `AttributionJobService.handle` writes candidate `attribution_failure` rows on the exception path before re-raising. Successful reports keep their existing links.
- Do not change the report JSON contract, database schema, failure-reason enum, clustering algorithm, or frontend rendering.

## Alternatives considered

- Keep `attributed` + category on the joint row: violates the closed attributed-without-category contract and makes a case without members look attributed; rejected.
- Normalize every zero-finding result to `inconclusive`: mislabels a Skill's explicit `non_target` or external attribution as insufficient evidence; rejected.
- Write a fabricated member finding for a zero-finding result: enters member clusters and pollutes the cache and clustering; rejected.
- Catch every exception in `handle` and persist regardless: would downgrade database write failures into case failures; rejected.
- Write candidate failures directly inside `run`: the runner does not own the candidate repository and that would blur the runner/job-handler persistence boundary; attach to the exception and let the handler persist instead.

## Consequences

- The joint row now carries all three zero-finding semantics; a legacy `attributed` external conclusion shows as "not this object" with a warning instead of blocking the batch.
- A joint report construction failure only affects its case; database errors after member writes are still run-level fatal, and already-written member rows may remain because this change adds no compensation transaction.
- The exception path records only classified failures and does not clear old annotations; a later successful retry still clears them through the existing `clear_attribution_failures`.
- A zero-finding `non_target` joint case counts in both the "non-target" and "unattributed to member" statistics; this issue does not change the frontend counters.
- Affected files: `apps/api/app/service/evolution/attribution.py`, `apps/api/app/service/evolution/attribution_jobs.py`, the corresponding API tests, [18 §5.2](../../../../plans/fullstack-design/18-multi-member-evolution-target.md), and [07 §5.11](../../../../plans/fullstack-design/07-backend-implementation.md).
