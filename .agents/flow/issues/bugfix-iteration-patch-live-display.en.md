This is by an automated agent, not a human.

# Step 6 hides a generated edit patch until evaluation finishes: patch persistence does not refresh the turn

English | [中文](bugfix-iteration-patch-live-display.md)

```yaml flow
kind: issue
id: bugfix-97
milestone: bugfix
depends:
  - bugfix-27
  - bugfix-62
priority: P2
status: ready
scope:
  - .agents/flow/issues/bugfix-iteration-patch-live-display*
  - .agents/flow/**
  - .agents/notes/**
  - apps/api/app/service/evolution/**
  - apps/api/tests/**
  - apps/web/src/pages/evolution/**
  - apps/web/src/composables/useRunEvents.ts
  - packages/contracts/**
  - plans/fullstack-design/05-api-design.md
  - plans/fullstack-design/08-frontend-implementation.md
  - plans/2026-*-pr*-review.md
adr: []
github:
  number: 762
  url: https://github.com/Shadow-Azure/harness-evolution/issues/762
```

## Background

### Request

On 2026-12-03 (+08) someone reported that during the iteration stage of self-evolution, a generated edit patch is not shown immediately; it appears only after evaluation finishes. They want the patch visible in step 6 as soon as it is generated. The report is about display timing, not wrong patch content or step 6 being unavailable.

### Symptoms and impact

- While a run is active, step 6 may already show the turn as "generating patch" or "evaluating", but the "generated patch (current → candidate)" block is absent or stuck on old content; the patch appears only after a page refresh, a step switch, or the run reaching a terminal state.
- The user cannot review what the turn changed before the evaluation is submitted, and cannot decide whether to pause or stop based on patch quality; the longer the evaluation, the longer this blind period, with evaluation resources already spent but no reviewable artifact.
- Step 6 exists to show the full chain of patch, candidate, push, evaluation and acceptance. Deferring the patch until after evaluation moves review that could happen before evaluation to after it and breaks the audit order of that chain.

### Verified facts

- The write path does not need to wait for evaluation: `EvolutionCandidateService.publish` builds the bundle at `apps/api/app/service/evolution/git_candidate.py:349` and calls `save_round_patch` at `:374` to persist the patch on the turn while the turn status is `patching`; the `candidate_committed` event is not written until `:419`, and push and evaluation come later.
- The read path already accepts this intermediate state: `_iteration` at `apps/api/app/service/evolution/stages.py:795` lists all turns without filtering by status; `_round_item` projects `patch=_round_patch(...)` at `:1282`, and `_round_patch` at `:1177` reads the persisted bundle. A new `steps/iteration` request can therefore return the patch for a `patching` turn.
- The page has no live invalidation for step 6: `useEvolutionRunStep` has no `refetchInterval`, and the default query `staleTime` is 30 seconds (`apps/web/src/api/queryClient.ts:30`); the `run.event` handler at `useRunEvents.ts:157` only appends log entries and invalidates only on pause/resume events at `:163`; run-prefix invalidation happens in the lifecycle events at `:178` and `run.progress` at `:207`. Step 6 has no `runUpdatedAt` watcher like step 5 (`RunDetail.vue:293` handles clusters only, and `:191` `onProgress` invalidates clusters only).

### Root cause

1. **Patch persistence has no live notification.** `save_round_patch` only writes the database; it records no event and publishes no `run.progress` or equivalent notification. The following `candidate_committed` does arrive over `run.event`, but the client does not invalidate the step 6 query because of it. The patch is readable, yet nothing tells the page to read it.
2. **The iteration stage emits no `run.progress`.** `update_progress` at `apps/api/app/service/jobs.py:406` publishes `run.progress`, but currently only the attribution batch calls it (`attribution_jobs.py:296`); the advancement, evaluation poll, apply and finalize jobs do not. During step 6 there is therefore none of the progress invalidation fallback the design expects.
3. **The step 6 query keeps its first snapshot.** The step query key sits under the run key prefix, so invalidating the run prefix does refresh the step; but iteration emits no `run.progress`, `run.event` frames such as `candidate_committed`/`eval_*` do not invalidate queries, and REST polling refreshes only the run shell, not the step. The page keeps showing the turns from the first time step 6 was opened. Only a lifecycle event such as `blocked`/`completed`/`failed`/`interrupted`, or a manual refresh/step remount, replaces that snapshot.
4. **The active turn does not expand automatically.** The `expanded` set at `StepIterations.vue:18` is initialized once at mount by `initialExpanded`; it does not expand a later turn that enters execution after a data refresh. In a multi-turn run, a new turn’s patch can be present in the page data but remain collapsed, which makes "the patch did not appear" feel worse.

**Conclusion**: patch generation is not slow, and evaluation does not block patch persistence; the patch is already persisted while the turn is `patching`, and the read endpoint supports returning it. The real root cause is that **step 6 has no turn-level live invalidation signal**, so the page can only wait for a lifecycle event or a manual refresh. The user-visible "wait for evaluation" is just when the stale snapshot is eventually replaced.

## Goals

- Step 6 shows the current turn’s patch immediately after it is persisted, without waiting for evaluation, a manual refresh or a step switch.
- When the turn moves through push, evaluation, decision and acceptance/rejection, the candidate, push, eval and accepted fields in step 6 also follow the facts, so the whole turn card stays live.
- A newly active turn expands by default so the user sees its patch directly; a manual collapse by the user is not forced open again.
- Keep the existing contract that SSE only notifies and REST remains the sole source of truth; do not introduce fixed polling or fabricated state for step 6.
- Do not change patch generation, diff rendering, the evaluation platform, the turn state machine, or the semantics of existing historical data.

## Design authority

- [05 §3.6 step read contract](../../../plans/fullstack-design/05-api-design.md): `steps/iteration` `rounds[]` already carries `patch`; the read projects persisted facts and does not trim by evaluation status.
- [08 §10.2 interaction and live updates](../../../plans/fullstack-design/08-frontend-implementation.md): `run.progress`/lifecycle events invalidate the run prefix; SSE only notifies and REST is the source of truth.
- [08 §10.3 step 6 iteration](../../../plans/fullstack-design/08-frontend-implementation.md): step 6 keeps the turn card and presents patch, candidate, push, eval and acceptance in order.
- [bugfix-62 step 6 patch diff](https://github.com/Shadow-Azure/harness-evolution/issues/617): already projects the persisted diff into `patch.diff`; this issue changes only display timing, not diff semantics.
- [bugfix-27 step 6 patch read](https://github.com/Shadow-Azure/harness-evolution/issues/522): already makes `steps/iteration` accept the current stored shape; this issue reuses that read path.

## Implementation

### 1. Emit a refresh signal after the patch is persisted

1. Add `patch_generated` to `EvolutionRunEventType` and the event allowlist, and record it in `git_candidate.py` after `save_round_patch` succeeds and before the candidate commit; carry the `round_id`, turn sequence, file list and whether `note`/`intent` exists, without putting the full patch content into the event because the page still reads REST.
2. The event automatically uses the existing `run.event` SSE channel, so no new transport is needed; it also lets the execution log record "patch generated" before `candidate_committed`.
3. If the implementation avoids a new event type, the fallback is to publish a run-level `run.progress` notification at the same point; a dedicated event is semantically clearer and avoids disguising "patch generated" as job progress, so the dedicated event is preferred.

### 2. Make step 6 refresh on turn events

1. In the `RunDetail.vue` `useRunEvents` callback, when step 6 is the current step and clickable, invalidate the `steps/iteration` query for `patch_generated`, `candidate_committed`, `push_started`, `push_succeeded`, `push_failed`, `eval_submitted`, `eval_polled`, `eval_completed`, `eval_failed`, `eval_timeout`, `cluster_accepted` and `cluster_rejected`; when step 6 is not open, only mark it stale to avoid needless requests.
2. Limit invalidation to the iteration step rather than the whole run prefix so every turn event does not re-read heavier steps; if run-prefix invalidation is reused, verify that it adds no unnecessary requests.
3. Keep the existing behavior of `run.progress` and terminal lifecycle events; they are a fallback, not the only entry point for this issue.
4. Do not use `setInterval` polling of step 6 as the primary approach: it turns "immediate" into "at most one polling interval later" and adds fixed read load unrelated to turn activity.

### 3. Keep the active turn expanded

1. `StepIterations.vue` adds the new active turn id to `expanded` when it changes so a refreshed patch is visible immediately; preserve manual collapses, and do not force open a turn the user explicitly collapsed.
2. The first load still expands the current active turn or the first turn by the existing rule; an empty turn list keeps the existing empty state and never fabricates a placeholder patch.

## Implementation steps

1. Add the `patch_generated` event type, recording point and ordering test, and confirm it is persisted before `candidate_committed`.
2. Wire turn-event invalidation in the client and add tests for "invalidate iteration only, no request while another step is selected".
3. Adjust active-turn expansion and add tests for a new turn expanding in a multi-turn run and for a manual collapse not being overridden.
4. If the event enum enters OpenAPI, run `pnpm contract:generate` and update the generated types and the event list in the design doc.
5. Use a fake Provider to build a "patch generated, evaluation does not return for a long time" test and confirm step 6 already shows the patch while `eval.status=evaluating`, then add a terminal-state regression.

## Dependencies and boundary

- Dependencies: the patch read model established by `bugfix-27` and the diff projection established by `bugfix-62`; this issue does not redo either.
- Delivery boundary: only the notification after patch persistence, the step 6 invalidation/refresh, active-turn expansion, and their tests and contracts; do not change patch generation, diff rendering, the evaluation platform, the turn state machine or the database schema.
- Data and compatibility: historical turns without a `patch_generated` event keep the current behavior and are read through existing loading and terminal invalidation; do not backfill events or rewrite persisted patches.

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

- API test: after the patch is persisted, `patch_generated` is readable immediately and `steps/iteration` already returns the patch while the turn is `patching`; the event order is earlier than `candidate_committed`.
- Web test: mount step 6 with a turn that has no patch, deliver `patch_generated`, and assert the iteration query refetches and renders the patch before `eval_completed`/`run.completed`; other steps do not issue extra iteration requests.
- Expansion test: in a multi-turn run the second turn expands when it becomes active; a manual collapse is not forced open by the next refresh.

## Acceptance

- With step 6 open, the turn card shows the patch after it is persisted without a manual refresh, a step switch or waiting for evaluation.
- The turn may still be `patching` or `evaluating` when the patch appears; evaluation completion only updates the evaluation comparison and is no longer a precondition for the patch.
- Push, evaluation and acceptance/rejection states also update from events, and no fixed polling is added for step 6.
- The active turn expands by default; a manual collapse is not forced open; historical turns still read normally.
- New or changed tests cover event order, invalidation scope, expansion behavior and "patch visible before evaluation finishes", and CI is green.

## Gates and CI

- `pnpm lint:api`, `pnpm typecheck:api`, `pnpm test:api`, `pnpm test:web`, `pnpm typecheck:web`, `pnpm contract:check`, `pnpm test:gates`, `pnpm verify:flow`, `pnpm verify:docs`.
- Commit and PR titles carry `(#N)` (N is this issue number); event-enum and contract changes must update generated files and must not hand-edit generated types.

## Non-goals

- Do not change patch generation, the AI edit tool surface, `EDIT_BUDGET` or `MAX_CONTENT_LINES`.
- Do not change the diff rendering completed by `bugfix-62` or the read tolerance completed by `bugfix-27`.
- Do not change the evaluation platform, evaluation scheduling, the turn state machine, the database schema or historical data.
- Do not add global fixed polling, fabricated progress, or premature display of patches that have not been persisted.
