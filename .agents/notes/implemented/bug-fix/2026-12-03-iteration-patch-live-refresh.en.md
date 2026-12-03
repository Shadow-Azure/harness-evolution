# Agent Note: Step 6 refreshes patches from turn events

Status: implemented

English | [中文](2026-12-03-iteration-patch-live-refresh.md)

## Problem

A step-6 patch is already persisted in the `patching` phase, and `steps/iteration` returns it from persisted facts, but the page re-reads the step only at mount, on lifecycle events, or after a manual refresh. Turn-level facts (patch, candidate, push, eval) have no live invalidation. Users therefore wait for evaluation or refresh the page before seeing what the turn changed, and cannot review the patch before evaluation. In multi-turn runs a newly active turn can also stay collapsed, which reinforces the "patch never appeared" impression.

## Decision

Record a new `patch_generated` event immediately after the patch is persisted, carrying the turn, sequence, file list and whether `note`/`intent` exist, without embedding the patch body. It uses the existing `run.event` SSE channel and is ordered before `candidate_committed`. In the `run.event` callback in `RunDetail.vue`, the front end recognizes turn events: when step 6 is the current clickable step it invalidates only `steps/iteration`, and when step 6 is not open it only marks the query stale. `run.progress` and terminal lifecycle events keep invalidating the run prefix under the existing contract. `StepIterations.vue` watches the active turn id and adds a newly active turn to the expanded set, while remembering turns the user manually collapsed so later refreshes do not force them open. SSE remains notification-only and REST remains the single source of truth; step 6 gains no polling.

## Alternatives considered

Adding `refetchInterval` to `useEvolutionRunStep`: this turns "immediate" into "at most one interval later" and adds fixed read pressure unrelated to turn progress. Emitting only a run-level `run.progress`: the existing SSE handler invalidates the whole run prefix and it would work, but it disguises "patch generated" as job progress and the execution log loses the fact; the issue explicitly recommends the dedicated event. Folding `patch_generated` into the `candidate_committed` payload: the patch is persisted before the candidate commit, so the blind window remains. Invalidating the whole run prefix for every turn event: that re-reads heavier steps and the run shell beyond this issue's scope.

## Consequences

- `evolution_run_events.event_type` gains `patch_generated`; the generated OpenAPI types and the event lists in 06 §5.7 and 07 §5.9 are updated. Historical runs without the event behave as before.
- With step 6 open, the patch appears through one `steps/iteration` refetch as soon as it is persisted; it can be shown while the turn is `patching` or `evaluating`, and evaluation completion is no longer a prerequisite.
- Turn events invalidate only the iteration step; the step-5 `runUpdatedAt` watch, `run.progress` invalidation and terminal lifecycle invalidation stay unchanged.
- Auto-expansion applies only to a newly active turn; turns the user manually collapsed are remembered in `manualCollapsed`, and neither refreshes nor event-driven refetches force them open.
- The new `patch_generated` event changes no turn state machine, patch generation strategy, diff rendering, evaluation or database schema; in local mode (`HE_GIT_PUSH=false`) it is also visible before `candidate_committed`.
