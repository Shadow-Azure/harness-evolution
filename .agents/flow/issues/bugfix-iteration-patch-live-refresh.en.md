# Step 6 shows each turn patch as soon as it is persisted

English | [中文](bugfix-iteration-patch-live-refresh.md)

```yaml flow
kind: issue
id: bugfix-101
milestone: bugfix
depends:
  - bugfix-27
  - bugfix-62
priority: P2
status: in-progress
scope:
  - apps/api/app/service/evolution/**
  - apps/api/tests/**
  - apps/web/src/pages/evolution/**
  - packages/contracts/**
  - plans/**
  - .agents/**
adr:
  - ../../notes/implemented/bug-fix/2026-12-03-iteration-patch-live-refresh.md
github:
  number: 762
  url: https://github.com/Shadow-Azure/harness-evolution/issues/762
```

## Background

### User report

On 2026-12-03 (+08) someone reported that a generated edit patch in the iteration stage is not shown immediately: it appears only after evaluation finishes. The request is to show it in step 6 as soon as the patch is generated. The report is about display timing, not wrong patch content, and not step 6 being unusable.

### Symptom and impact

- While a run is active, step 6 may already show a turn as "generating patch" or "evaluating" while the "generated patch (current → candidate)" block is missing or stale; refreshing the page, switching steps, or waiting for the run to reach a terminal state eventually makes the patch appear.
- Users therefore cannot review what the turn changed before evaluation is submitted, nor decide whether to pause or stop the run based on patch quality; the longer evaluation takes, the longer this blind window lasts.
- Step 6 exists to show the full patch → candidate → push → eval → accept chain; delaying the patch until after evaluation pushes an audit that could happen before evaluation to after it.

### Established facts

- The write side does not wait for evaluation: `EvolutionCandidateService.publish` builds the bundle at `apps/api/app/service/evolution/git_candidate.py:349` and persists it to the turn through `save_round_patch` at `:374` while the turn is still `patching`; `candidate_committed` is written only at `:419`, followed by push and evaluation.
- The read side already accepts that intermediate state: `_iteration` at `apps/api/app/service/evolution/stages.py:795` lists every turn without filtering by status; `_round_item` at `:1282` projects `patch=_round_patch(...)`, and `_round_patch` at `:1177` reads the persisted bundle. A `patching` turn therefore returns its patch whenever the front end requests `steps/iteration` again.
- The page has no live invalidation for step 6: `useEvolutionRunStep` has no `refetchInterval`, the default query `staleTime` is 30 seconds (`apps/web/src/api/queryClient.ts:30`), and the `run.event` handler in `useRunEvents.ts:157` only appends to the log; only pause/continue events invalidate at `:163`. The run prefix is invalidated by lifecycle events at `:178` and by `run.progress` at `:207`. Step 6 has no `runUpdatedAt` watch like step 5 (`RunDetail.vue:293` handles clusters only).

### Root cause

1. **Patch persistence emits no live notification.** `save_round_patch` only writes the database; it records no event and publishes no `run.progress` or equivalent. The following `candidate_committed` reaches the browser through `run.event`, but the front end does not invalidate the step-6 query for it.
2. **The iteration stage has no `run.progress`.** `update_progress` in `apps/api/app/service/jobs.py:406` publishes `run.progress`, but only attribution batches call it today; advance, eval poll, apply and finalize never do, so the progress-based fallback does not exist while step 6 runs.
3. **The step-6 query keeps its first snapshot.** The step key sits under the run key prefix, so invalidating the run prefix does refresh the step; but during iteration there is neither `run.progress` nor a `run.event`-driven invalidation, and REST polling only refreshes the run shell.
4. **The active turn does not auto-expand.** `expanded` in `StepIterations.vue:18` is initialized from `initialExpanded` only at mount; a later refresh that puts a new turn into execution does not expand it, so a multi-turn patch can stay hidden behind a collapsed card.

Conclusion: patch generation is not slow and evaluation does not block persistence; the patch is already readable in `patching`. The real root cause is the missing turn-level live invalidation signal for step 6.

## Goals

- Step 6 shows the turn patch immediately after persistence, without evaluation completion, a manual refresh, or a step switch.
- Candidate, push, eval and accepted states also follow the facts when a turn enters push, eval, decision, or accept/reject.
- A newly active turn expands by default; a turn the user explicitly collapsed is not forced open again.
- Keep the existing contract where SSE only notifies and REST remains the single source of truth; add no fixed polling for step 6 and fake no state.
- Do not change patch generation, diff rendering, the evaluation platform, the turn state machine, or existing historical data semantics.

## Design authority

- [05 §3.6 step read contract](../../../plans/fullstack-design/05-api-design.md): `steps/iteration` `rounds[]` already carries `patch`; reads project persisted facts and do not trim by evaluation status.
- [08 §10.2 interaction and live updates](../../../plans/fullstack-design/08-frontend-implementation.md): `run.progress`/lifecycle events invalidate the run prefix; SSE only notifies and REST is authoritative.
- [08 §10.3 step 6 iteration](../../../plans/fullstack-design/08-frontend-implementation.md): step 6 keeps the turn card and renders patch, candidate, push, eval and acceptance in order.
- [06 §5.7 event enumeration](../../../plans/fullstack-design/06-database-design.md): the closed set of `evolution_run_events.event_type` values and where events are recorded.
- [`bugfix-27`](bugfix-iteration-patch-read.en.md) and [`bugfix-62`](bugfix-62-iteration-patch-diff.en.md): the established patch read model and diff projection; this issue rebuilds neither.

## Implementation

### 1. Emit a refreshable signal after the patch is persisted

1. Add `patch_generated` to `EvolutionRunEventType` and `EVOLUTION_RUN_EVENT_TYPES`, and record one `patch_generated` event in `git_candidate.py` after `save_round_patch` succeeds and before the candidate commit. The event carries `round_id`, the turn sequence, the file list, and whether `note`/`intent` exist; it never embeds the full patch.
2. The event uses the existing `run.event` SSE channel, so no new transport is needed; the execution log also shows "patch generated", ordered before `candidate_committed`.
3. `patch_generated` only states "persisted and readable"; it does not change the turn state machine or replace `candidate_committed`.

### 2. Make step 6 follow turn events

1. In the `useRunEvents` callback in `RunDetail.vue`, when step 6 is the current, clickable step, invalidate the `steps/iteration` query for `patch_generated`, `candidate_committed`, `push_started`, `push_succeeded`, `push_failed`, `eval_submitted`, `eval_polled`, `eval_completed`, `eval_failed`, `eval_timeout`, `cluster_accepted` and `cluster_rejected`; when step 6 is not open, only mark it stale to avoid pointless requests.
2. Limit invalidation to the iteration step rather than the whole run prefix; `run.progress` and terminal lifecycle events keep their existing run-prefix invalidation as the fallback.
3. Do not use `setInterval` polling for step 6 as the primary mechanism.

### 3. Keep the active turn expanded

1. In `StepIterations.vue`, add the new active turn to `expanded` when the active turn id changes so a refreshed patch is immediately visible; preserve manual collapses, and never force open a turn the user explicitly collapsed.
2. Initial load keeps the existing rule of expanding the active turn or the first turn; an empty turn list keeps its empty state and never fabricates a placeholder patch.

## Implementation steps

1. Add the `patch_generated` event type, its record point and an ordering test proving it is persisted before `candidate_committed`.
2. Wire turn-event invalidation in the front end and add tests for "invalidate iteration only, no request from other steps".
3. Adjust active-turn expansion and add tests for auto-expanding a new turn in a multi-turn run and for a manual collapse surviving a refresh.
4. Once the event enum reaches OpenAPI, run `pnpm contract:generate` and sync the generated types and the design-doc event list.
5. Build a "patch generated, evaluation still pending" scenario with the fake Provider and confirm step 6 shows the patch while `eval.status=evaluating`.

## Dependencies and boundary

- Dependencies: the patch read model from `bugfix-27` and the diff projection from `bugfix-62`; this issue rebuilds neither.
- Delivery boundary: only the post-persistence notification, step-6 invalidation/refresh and active-turn expansion, with their tests and contracts.
- Data and compatibility: historical turns without a `patch_generated` event keep working through initial load and terminal invalidation; no bulk backfill and no rewrite of persisted patches.
- Non-goals: no change to patch generation strategy, the AI edit tool surface, `EDIT_BUDGET`/`MAX_CONTENT_LINES`, diff rendering, the evaluation platform/scheduling, the turn state machine, the database schema or historical data; no global polling for step 6, fake progress, or showing a patch before it is persisted.

## Verification

```sh
pnpm test:api tests/evolution/test_iteration_round_patch.py
pnpm test:web
pnpm typecheck:api
pnpm typecheck:web
pnpm contract:check
pnpm verify:flow
pnpm verify:docs
```

- API tests: `patch_generated` is readable immediately after persistence, `steps/iteration` already returns the patch while the turn is `patching`, and the event order is earlier than `candidate_committed`.
- Web tests: mount step 6 with no turn patch, emit `patch_generated`, observe an iteration refetch and the rendered patch before `eval_completed`/`run.completed`; other steps issue no extra iteration request.
- Expansion tests: the second turn of a multi-turn run auto-expands when it becomes active; a manual collapse is not forced open by the next refresh.

## Acceptance

- With step 6 open, the turn card shows the patch after persistence without a manual refresh, a step switch, or waiting for evaluation.
- The patch can appear while the turn is still `patching` or `evaluating`; evaluation completion only updates the eval comparison.
- Push, eval and accept/reject states also update from events, and step 6 gains no fixed polling.
- The active turn expands by default; a manual collapse is not forced open; historical turns still read normally.
- New/changed tests cover event order, invalidation scope, expansion behavior and "patch visible while evaluation is unfinished"; CI is green.

## Gates and CI

- `pnpm lint:api`, `pnpm typecheck:api`, `pnpm test:api`, `pnpm test:web`, `pnpm typecheck:web`, `pnpm contract:check`, `pnpm test:gates`, `pnpm verify:flow`, `pnpm verify:docs`.
- Commit and PR titles carry `(#762)`; event-enum and contract changes must regenerate generated files, never hand-edit them.

## Non-goals

- No change to patch generation strategy, the AI edit tool surface, `EDIT_BUDGET` or `MAX_CONTENT_LINES`.
- No change to the diff rendering completed by `bugfix-62` or the read tolerance completed by `bugfix-27`.
- No change to the evaluation platform, evaluation scheduling, turn state machine, database schema or historical data.
- No global polling for step 6, fake progress, or showing a patch before it is persisted.
