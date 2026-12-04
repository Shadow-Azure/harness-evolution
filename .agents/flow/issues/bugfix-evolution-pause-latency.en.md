This is by an automated agent, not a human.

# Evolution pause waits for the in-flight AI call: make long operations uniformly cancellable

English | [中文](bugfix-evolution-pause-latency.md)

```yaml flow
kind: issue
id: bugfix-92
milestone: bugfix
depends:
  - bugfix-02
  - bugfix-11
priority: P2
status: done
scope:
  - .agents/flow/issues/bugfix-evolution-pause-latency*
  - .agents/notes/**
  - apps/api/app/service/jobs.py
  - apps/api/app/service/evolution/**
  - apps/api/app/db/crud/evolution_control.py
  - apps/api/app/api/evolution_workspace.py
  - apps/api/app/third_party_api/ai_agent/**
  - apps/api/app/third_party_api/git/**
  - apps/api/tests/**
  - apps/web/src/pages/evolution/**
  - packages/contracts/openapi.json
  - packages/contracts/src/generated/api.d.ts
  - plans/fullstack-design/05-api-design.md
  - plans/fullstack-design/07-backend-implementation.md
  - plans/fullstack-design/08-frontend-implementation.md
  - plans/ui-prototype-v2/harness-evolution.html
  - plans/2026-12-*-pr*-review.md
adr: []
github:
  number: 727
  url: https://github.com/Shadow-Azure/harness-evolution/issues/727
```

## Background

### Symptom

On 2026-12-02 (+08) a user reported that when a turn in step 6, "Iterate", is in "generating patch" and they click "Pause", the page immediately changes to "Pausing · waiting for the current operation to finish" but takes a long time to become "Paused". During the wait the run has `control_state=pause_requested` and the turn is `status=patching`; the log only has `run_pause_requested`, not `run_paused`. The reporter's reading was that "pause only takes effect after the AI agent finishes".

That reading is correct, and this is not an intermittent stall. Pause is currently **cooperative `checkpoint`s**: `pause()` only persists the intent on the run row; a running job observes it only when it reaches an explicit `checkpoint()`. The patch-generating AI call is a single `await` from the previous `checkpoint` to the CLI returning, with no `checkpoint` in between, so pause confirmation is deferred until that AI call finishes. The call has a 1800-second timeout; when the submission is judged invalid, `edit_workspace` performs one feedback retry with the same 1800-second budget, so the worst case is about 3600 seconds.

### Reproduction path and confirmation

This issue only performs static tracing inside the repository. It starts or pauses no production or test run and reads no production Session content. The confirmation comes from code paths, existing tests and the #436 design contract. A runtime reproduction should use a fake Provider that never returns in a test environment and follow the path below.

1. The user clicks "Pause": `POST /api/workspaces/{wid}/evolution/runs/{rid}/pause` enters `EvolutionControlService.pause` (`apps/api/app/service/evolution/control.py`) and then `EvolutionControlRepository.pause` (`apps/api/app/db/crud/evolution_control.py`). That transaction does only three things: writes `control_state=pause_requested`; retires not-yet-started queued jobs as `completed`/`yielded`; appends a `run_pause_requested` event. It does not cancel the running handler task and does not signal the AI child process (`evolution_control.py:220-243`).
2. Inside a running job the only pause observation point is `checkpoint()`: it reads the run row and raises `PauseAtCheckpoint` when `control_state != "running"` (`control.py:39-46`). `JobRunner._run` calls `checkpoint` only once before the handler starts (`apps/api/app/service/jobs.py:535-536`); after that, only the handler decides when to check again.
3. The patch path is `EvolutionAdvanceService.handle` → `EvolutionCandidateService.publish`: `publish` checks once at `apps/api/app/service/evolution/git_candidate.py:336`, marks the turn `patching`, calls `patch_source.build_bundle` at `git_candidate.py:349`, and finally calls `edit_workspace` at `apps/api/app/service/evolution/patch_source.py:414`. The next `checkpoint` is not reached until after the AI returns, at `git_candidate.py:379`. There is no pause observation point during the wait.
4. `edit_workspace` has `EDIT_TIMEOUT_SECONDS = 1800` (`apps/api/app/third_party_api/ai_agent/base.py:33`); when the first submission is invalid, the same method performs another `_call` retry (`claude_code.py:487-517`), each with the 1800-second cap. `claude_cli` already knows how to kill the whole process group on timeout or task cancellation (`claude_cli.py:126-152`), but the pause path never cancels the task, so that cleanup capability is unused.
5. Only after the AI returns does `publish` reach the next `checkpoint`, `PauseAtCheckpoint` bubbles to `JobRunner._run`, and the job completes with `{"runId": ..., "yielded": true}` (`jobs.py:539-542`); the terminal hook then calls `acknowledge`, which finally writes `paused` (`evolution_control.py:245-263`). While `pause_requested`, the frontend `RunControl.vue` shows "Pausing · waiting for the current operation to finish" without naming the operation.

### Root-cause investigation and conclusion

1. **Rule out "the pause API failed"**: the pause transaction returns `pause_requested` successfully, and the event and `pause_requested_at` are persisted; the page does enter "Pausing". The problem is not auth, routing or the transaction, but when confirmation happens.
2. **Confirm how pause is observed**: searching every read of `control_state`/`pause_requested` shows that `JobRunner` checks only once, before the handler, and everything else is an explicit `checkpoint` call in a service; `checkpoint` only reads the database and raises an exception, and cannot cancel any await. Therefore "pause latency" equals "the remaining time of the current indivisible await".
3. **Confirm the specific await in the report**: from the `checkpoint` positions in `publish`, the AI edit call spans everything after `git_candidate.py:336` until `git_candidate.py:379`, with no `checkpoint` in between; `edit_workspace` is capped at 1800 seconds per attempt and may retry once, which matches the reported "wait until the AI finishes".
4. **Confirm this is not a single call site**: checking prepare/advance/apply/finalize/retry and the attribution batch shows that cluster analysis, one attribution case (Skill CLI), workspace git preparation, candidate push retries and evaluation submission are all "one large await with a `checkpoint` only outside it". They share the same protocol problem and differ only in their upper bounds.
5. **Confirm the existing machinery can be reused**: `JobRunner.cancel` already calls `task.cancel()` and waits for the task to exit (`jobs.py:439-451`), and `_drain_and_cancel` uses task cancellation during shutdown (`jobs.py:488-508`); the `CancelledError` branch in `_run` currently always marks the job `interrupted` and writes `job interrupted during shutdown` (`jobs.py:543-561`). In other words, cancellation, child-process cleanup and recovery all exist; what is missing is "wiring pause to cancellation and distinguishing pause cancellation from shutdown cancellation".
6. **Confirm the UI amplifies the perception**: `RunControl.vue` only shows "waiting for the current operation to finish", with no operation name and no expected bound; a 30-minute edit looks indistinguishable from a permanent hang.

**Conclusion**: the problem exists and is determined by the protocol; any long await reproduces it. The root cause is not a slow AI call, but that pause only persists intent and relies on `checkpoint` polling, while a `checkpoint` cannot interrupt an await that is already running. The existing cancellation machinery in `JobRunner` is not wired to pause, and its cancellation branch has only one meaning — a shutdown interruption — so it cannot express "pause and keep progress".

### Similar problems

The "upper bound" column below is a code constant or configuration cap, not a measured value; the actual wait depends on how much of the operation remains when the user presses pause.

| Stage/entry | Long operation in flight | Upper bound | Where pause is observed | Maximum wait after pause |
|---|---|---|---|---|
| advance · patch generation (this report) | Claude CLI in `edit_workspace`; one more retry when invalid | 1800s per call, up to 2 calls | No `checkpoint` after `git_candidate.py:336` and before `379` | about 30 minutes, worst case about 60 minutes |
| prepare · clustering (step 5) | Three sequential `analyze` calls: `cluster.review`, `cluster.score`, `severity.score` | 600s each; above 200 drafts the review is additionally batched by category, 600s per batch | No `checkpoint` after `prepare.py:369` and before `416` | at least 30 minutes, longer with batches |
| prepare · attribution batch | One Skill CLI per bad case; the parent prepare waits on the batch via `jobs.wait` | `attribution_timeout_seconds`, default 1200s | `before_case` before each case (`attribution_jobs.py:268-269`); none inside one case | a single case takes up to about 20 minutes; individual cases in the production-equivalent batch in #578 averaged about 262s with p95 about 312s |
| prepare · workspace | clone/fetch, cat-file, remote setup, run-branch push and other git processes | 60s per git process; one retry when fetch hits a lock | `workspace.py:330` (before pushing the run branch) and `prepare.py:421/431` | several minutes |
| advance · candidate push | `git push` plus 3 retries | 60s per attempt, 5s between retries | `git_candidate.py:427/438`, before each attempt | about 3 minutes |
| retry · regenerate patch | `edit_workspace` again | same as edit: 1800s × up to 2 | none after `retry.py:238` inside `_regenerate_round` | about 30 minutes, worst case about 60 minutes |
| apply/finalize · merge and publish | git operations in `accept_candidate`/`publish_run_branch` | 60s per git process, several in sequence | `apply_final.py:137`/`308`/`316` | several minutes |
| advance/finalize · evaluation submit | one or two sequential `httpx` submits | 30s each | `eval_poller.py:98` before submit; no `checkpoint` after submit, but the job ends soon after | about 30–60 seconds |
| prepare · association/potential matching | Session/bad-case queries with pagination | 20–60s per HTTP request | step boundaries such as `prepare.py:229/281` | tens of seconds to minutes |

The shared pattern is that pause is observed only at a "safe boundary", and every wait inside a boundary is uninterruptible. Adding a `checkpoint` to edit alone does not solve this class of problems, and any future AI/HTTP/git call reintroduces the same latency; that is why this issue asks for a uniform fix rather than a point patch.

### Solution research

Mature systems do not make a long operation poll a pause flag on its own; they **deliver cancellation to the running unit and guarantee that the unit can clean up and resume**, while durable `checkpoint`s make recovery safe.

- [Python asyncio task cancellation](https://docs.python.org/3/library/asyncio-task.html#task-cancellation): `Task.cancel()` raises `CancelledError` at the next `await`; cleanup belongs in `finally` or an explicit handler; `asyncio.shield` protects critical sections, and `TaskGroup`/`asyncio.timeout` provide structured propagation. Conclusion: Python natively supports "cancel a running await", but each await point must be cancellation-safe and must clean up.
- [AnyIO cancellation and cancel scopes](https://anyio.readthedocs.io/en/stable/cancellation.html): cancellation propagates through nestable cancel scopes, and a task inside a cancelled scope receives cancellation every time it reaches a yield point; the documentation distinguishes edge cancellation (asyncio) from level cancellation (Trio/AnyIO). Conclusion: a "pause scope" is harder to miss than scattered boolean checks; this repository can implement the equivalent semantics with the standard library `asyncio` and does not need a new dependency.
- [Temporal cancellation and termination](https://docs.temporal.io/encyclopedia/workflow/cancellation-and-termination): Cancellation is cooperative, is delivered to the running unit, and allows cleanup; Termination is forceful and runs no cleanup, and should be preferred only when Cancellation cannot be processed. The documentation also notes that a long Activity must Heartbeat to receive cancellation, otherwise it runs to completion or times out. Conclusion: making pause a database marker alone is equivalent to a long Activity that never heartbeats, so it inevitably waits for the operation; the right move is to deliver cancellation to the unit instead of waiting for it to check.
- This repository already provides that infrastructure: `JobRunner.cancel`/`_drain_and_cancel` use task cancellation; `claude_cli` sends SIGINT to the CLI process group on `CancelledError`, waits 5 seconds, then sends SIGKILL; `_run_process` in `git/workspace.py` terminates and reaps the git process group on `CancelledError`; `httpx` requests close their connection when the task is cancelled. Pause does not need a new concurrency model; it needs to connect the existing cancellation and add one "pause cancellation" meaning.
- Counterexample: directly SIGKILLing the service process or a worker thread (Python threads cannot be cancelled by force) can leave half-written artifacts, unknown pushes and unreclaimed temporary resources; #436 already rejected "forceful immediate stop" for this reason, and this issue does not adopt it either.

**Options**:

- **Option A (recommended, the single primary approach): structured cancellation plus durable `checkpoint`s**. After the pause transaction commits, cancel the run's in-flight stage job (and the `attribution_batch` child job of the same run); cancellation unwinds through awaits and each I/O adapter cleans up; `_run` maps "pause cancellation" to a normal `yielded` completion, `acknowledge` confirms `paused`, and resume reuses the existing turn/unit/commit/externalId facts. Keep `checkpoint` as a cooperative compatibility path.
- **Option B (a possible supplement to A): pause-aware await wrappers**. For the few calls whose side effects must complete, race the control state with `asyncio.wait`, or wait with a timeout for a shielded push task to finish after cancellation. It is finer-grained but must be wrapped explicitly at every call site and is easy to miss; only use it for irreversible side effects such as push, not as the primary mechanism.
- **Option C (rejected): keep adding `checkpoint`s**. It only adds boundaries between calls; it cannot shorten the upper bound of a single 30-minute await and cannot cover future calls.
- **Option D (rejected): force-kill the process or thread**. It cannot guarantee cleanup or idempotency and would break the recovery contract established by #474/#578.

## Goals

- With a fake long-running call in a test environment, clicking pause no longer waits for the AI/cluster/attribution/push to finish: the target is to confirm `paused` within seconds (event-loop cancellation is immediate; CLI process-group cleanup keeps the existing 5-second SIGINT grace, so the worst case is about 6 seconds).
- Pause cancellation only stops waiting; it does not mark the run/job `failed` or `interrupted` and does not record `job interrupted during shutdown`. The job completes as `yielded`, and the run events append only `run_pause_requested` and `run_paused`, never `run_interrupted`/`run_failed`.
- All long operations in this report — edit, cluster analysis, an attribution case, workspace git, candidate push, evaluation submit and retry regeneration — use the same mechanism; future awaits do not need a `checkpoint` added one by one.
- Resume relies on existing durable facts: a completed patch, candidate commit, remote tag, evaluation externalId, and unit/turn state are not redone; an unfinished unit may be redone once, without repeating a confirmed side effect.
- Preserve current semantics: already-submitted external evaluations keep running and reporting; pause is not blocked or cancel; blocked retry, process-restart recovery and `interrupted` semantics are unchanged; another run is not held up by a paused run's worker.
- The page names the operation being interrupted while pausing, and shows "Paused" once confirmed instead of an unbounded "waiting for the current operation".

## Design authority

- [07 §5.1.1 cancellable pause](../../../plans/fullstack-design/07-backend-implementation.md#511-可取消暂停): the pre-implementation contract explicitly allowed "the current indivisible model call, Git operation or submission to finish; the worker saves artifacts at stage and batch boundaries and exits". This issue revises the second half: only an external side effect that has already been submitted and cannot be withdrawn (a remote evaluation) may continue; every other in-flight wait should be cancellable rather than allowed to finish.
- [05 §4.10 user pause and resume](../../../plans/fullstack-design/05-api-design.md#用户暂停与继续): the pause/resume endpoints, the `pause_requested`/`paused` states and the current "confirm after the current indivisible operation ends and the worker is released" wording; the implementation updates this to the cancellation semantics while keeping duplicate requests idempotent.
- [07 §6.1 executor and lanes](../../../plans/fullstack-design/07-backend-implementation.md#61-执行器与车道): the single-process `JobRunner`, lease/heartbeat, shutdown drain and `interrupted` recovery; this issue reuses the same task lifecycle and adds no queue or worker type.
- [06 §5.2 evolution_runs](../../../plans/fullstack-design/06-database-design.md#52-evolution_runs): the existing `control_state`, `pause_requested_at/paused_at/resumed_at` and `eval_paused_seconds` fields; this issue adds no schema and only changes when confirmation happens.
- Implemented baselines: bugfix-02 ([#436](https://github.com/Shadow-Azure/harness-evolution/issues/436)) provides pause/resume and the safe `checkpoint`s; bugfix-11 ([#474](https://github.com/Shadow-Azure/harness-evolution/issues/474)) provides lease/heartbeat/drain; bugfix-49 ([#578](https://github.com/Shadow-Azure/harness-evolution/issues/578)) provides startup recovery for interrupted rows. Those recovery paths are what make safe cancellation possible.
- Related open issues: [#583](https://github.com/Shadow-Azure/harness-evolution/issues/583) records systemd killing an edit child process during a deploy restart and the result being misclassified as terminal; [#691](https://github.com/Shadow-Azure/harness-evolution/issues/691) records the missing cancel entry for blocked runs. This issue resolves neither, but pause cancellation must remain distinct from their cancel/cancel-classification semantics and must not regress them.
- Solution references: [Python asyncio task cancellation](https://docs.python.org/3/library/asyncio-task.html#task-cancellation), [AnyIO cancellation](https://anyio.readthedocs.io/en/stable/cancellation.html), [Temporal cancellation](https://docs.temporal.io/encyclopedia/workflow/cancellation-and-termination); see "Solution research" above for the trade-offs.

## Implementation

### 1. Connect pause to structured cancellation

1. Extend the pause transaction's return value: when committing `pause_requested`, `EvolutionControlRepository.pause` also returns the run's currently active job information (at least the stage job id/kind, and the `attribution_batch` child job of the same run). `_active` currently queries only `EVOLUTION_JOB_KINDS` (which excludes `attribution_batch`), so the attribution child must be added to the pause-cancellation set separately; otherwise cancelling the parent prepare would leave the batch to finish its current case.
2. Add a pause entry point to `JobRunner` (for example `request_pause(run_id)`): cancel only the local tasks whose `ref_id` equals the run and whose kind is an evolution stage or `attribution_batch`; a run without an active task is a no-op. `EvolutionControlService` calls it after the pause transaction commits and keeps the existing `checkpoint` as a fallback. Repeated pauses are idempotent.
3. Distinguish cancellation reasons in the `CancelledError` branch of `_run`: read the run's `control_state` and the job's `cancel_requested`. When the run is `pause_requested`/`paused` and this is not an explicit cancel, complete as `yielded` (reuse the existing `PauseAtCheckpoint` completion path), do not call `interrupt`, and do not write `job interrupted during shutdown`; shutdown, lease loss and explicit job cancellation keep the existing `interrupted` branch. Ignore a late cancellation when the job is already terminal.
4. Terminal bookkeeping (`repository.complete`, `_notify_terminal`, `acknowledge`) must survive the cancellation: pause confirmation itself must not be swallowed by a second cancellation; if shutdown does cancel during bookkeeping, keep the existing startup fallback (`pending_acknowledgements` turns `pause_requested` into `paused`).
5. Keep `checkpoint`s: `checkpoint()` remains for the few boundaries where cancellation is too coarse or a critical section has already begun, but it is no longer the only pause entry point.

### 2. Cancellation safety and recovery

1. Verify and test cancellation cleanup for every existing await: `claude_cli` (SIGINT → 5s grace → SIGKILL process group), git `_run_process` (terminate and reap the process group), `httpx` (cancel the request), `asyncio.sleep`/`wait_for`, and `asyncio.to_thread` (a thread cannot be interrupted, but the await cancels immediately; output from a thread after cancellation must not be treated as a committed fact).
2. Database writes: a cancellation inside a transaction is rolled back by the context manager; a committed unit/turn/patch/candidate/externalId is a recovery fact. Do not write new business facts in the cancellation handler; write only the job's `yielded` terminal state and the necessary pause event.
3. Reuse the existing resume paths without adding a state machine:
   - patch: when a turn is `patching` without a candidate commit, `advance.py:117-136` regenerates it; a patch already saved is not paid for again.
   - push: when a candidate commit is persisted, reconcile through `repush_existing`/`push_candidate`; after a push is cancelled mid-flight, verify the remote tag before deciding to push again.
   - evaluation: reuse the externalId and idempotency key; if the submission reached the remote platform but was not recorded locally, resume re-submits with the same attempt key and does not create a duplicate evaluation.
   - accept/finalize: `accept_candidate` declares idempotency; `publish_run_branch` only publishes a fast-forward, so replay them on resume and verify the trailer/expected run id.
   - attribution: completed cases reuse the cache/existing result, and resume only fills in unfinished cases.
4. Keep non-cancellable side effects as they are: an already-submitted external evaluation is not withdrawn, only observed; an unknown push result is resolved by reconciliation, not by rollback or by assuming success.
5. `ClaudeCliCancelled` must keep its `CancelledError` subclass meaning: an in-process pause cancellation must be recognized by `_run` as a pause, not normalized by the provider into a non-retryable `AgentProviderError`. The terminal classification of external SIGTERM (143) keeps the #583 status quo; this issue does not change deployment behavior.

### 3. Observability and frontend

1. Add the job kind and stage being interrupted (for example `edit`/`cluster.review`/`attribution.case`/`push`) to the `run_pause_requested` event payload, without Session content, prompts or credentials.
2. Change the "Pausing" copy in `RunControl.vue` to name the current operation (for example "Interrupting: generating patch…"); after confirmation keep showing "Paused · progress preserved"; keep the current fallback text when no operation name is available.
3. Do not change pause/resume API contract fields; the operation name comes from existing run-detail or event data, with no new contract field and no hand-edited generated files.

### 4. Tests

1. `JobRunner` unit tests: when a handler never returns, pause completes the job as `yielded` within the bound, the run becomes `paused`, and there is no `run_interrupted`/`interrupted`; shutdown, lease loss and explicit attribution cancellation still take the original branches.
2. Provider/git unit tests: cancelling `claude_cli` and a git subprocess reaps the process groups; `ClaudeCliCancelled` is not converted by the provider into an ordinary failure; replay counts after resume match expectations.
3. Cross-stack integration tests (fake provider/git/gateway): pause at patch, cluster, an attribution case, push, evaluation submit and retry regeneration; assert the confirmation bound, pause events, and the turn/unit/commit/externalId and side-effect counts after resume.
4. Race tests: pause versus completion, pause versus shutdown, duplicate pause, pause followed immediately by resume, pause when a queued job exists, and pausing an attribution batch while the parent prepare exits concurrently.
5. Frontend/E2E: pause while "generating patch" and the page shows "Paused" within the bound; resume completes the same run without creating a new run.

### 5. Documentation

- Update 07 §5.1.1 and 05 §4.10: replace "the current indivisible operation may finish" with "in-flight waits are cancellable, while external irreversible side effects may continue"; document cancellation cleanup, recovery facts and `paused` confirmation semantics.
- Update the alternatives and consequences in `.agents/notes/implemented/feature/2026-11-20-evolution-pause-resume.md`: the earlier concern that "force-killing the coroutine/process could leave half-written artifacts" is addressed by durable `checkpoint`s plus I/O cleanup plus recovery reconciliation; force-killing the process is still rejected.
- No deployment documentation or `.env` change is needed; if the implementation introduces a tunable confirmation bound, register it under the configuration rules.

## Implementation steps

1. Add failing tests first: use a fake handler that never returns to prove that pause currently waits for the handler; this is the pre-fix baseline.
2. Extend the pause transaction return value and `JobRunner.request_pause`, covering the stage job and `attribution_batch`; confirm duplicate pause, no-active-job and queued-job behavior.
3. Distinguish pause cancellation from shutdown/explicit cancellation in `_run`, reuse the `yielded` completion path and `acknowledge`, and add race tests.
4. Verify cancellation cleanup and recovery path by path (edit, cluster, attribution, git push, evaluation submit, retry), add cross-stack tests and record the replay count for each.
5. Update the UI copy and event payload, and run frontend unit tests/E2E.
6. Revise 07 §5.1.1, 05 §4.10 and the Agent Note, and run the documentation and flow gates.
7. Perform one end-to-end acceptance in a test environment with a fake provider; do not use a production run as the test object.

## Dependencies and boundary

- Dependencies: bugfix-02 (pause/resume and `checkpoint`s) and bugfix-11 (lease/heartbeat/drain); the startup recovery path from bugfix-49 is the fallback after cancellation. All three are done.
- Related but not dependencies: #583 (classification of a child process killed by deploy) and #691 (run-level cancel entry). This issue changes only when pause is confirmed; it does not implement cancel and does not change the deployment unit.
- Delivery boundary: `service/jobs.py`, `service/evolution/**`, `db/crud/evolution_control.py`, `third_party_api/ai_agent/**`, `third_party_api/git/**`, the corresponding tests, the pause copy in `apps/web/src/pages/evolution/**`, the 05/07/08 design, the pause endpoint description and regenerated contract, the pause copy in the UI prototype, and the Agent Note; the review document lands in `plans/` per [docs/review.md](../../../docs/review.en.md).
- No database schema, frozen-input, evaluation-platform, deployment-pipeline or external-evaluation pause changes; no new anyio/trio dependency; use the standard library `asyncio`.
- The current executor is a single-process local worker, so pause cancellation can be an in-process task notification. If the executor later becomes multi-process or CI-based, cancellation must become a durable cross-process signal with polling fallback; that is out of scope here.

## Verification

```sh
pnpm test:api -- tests/bugfix-92-pause-cancel
pnpm test:api -- tests/m5-11-evolution-recovery
pnpm test:db
pnpm typecheck:api
pnpm test:web
pnpm test:e2e -- --pattern evolution-pause
pnpm verify:flow
pnpm lint:docs
```

- Failing baseline: with a fake handler that never returns, `run_paused` does not appear after the pause request (or appears only after the handler returns), proving the current behavior.
- After the fix: with the same fake handler, `run_paused` appears within the bound after the pause request; the job is `completed` with `result.yielded=true`; no `run_interrupted` event exists and the run is neither `failed` nor `interrupted`.
- Edit case: after resume the fake Provider reruns only the interrupted edit; a turn with a saved patch does not call the Provider again.
- Push/evaluation case: after resume the same candidate tag is not pushed twice and the same evaluation is not submitted twice; a failed remote reconciliation enters the existing blocked path rather than silently succeeding.
- Race cases: pause versus completion, pause versus shutdown, duplicate pause and pause followed immediately by resume each produce exactly one effective result; another run's worker is not held up.
- This issue only registers the analysis; the commands above are for the implementation stage. Publishing this issue does not claim that future functional tests already pass.

## Acceptance

- With a fake long-running call (never returns), clicking pause shows `run_paused` within the target of ≤5 seconds; the CLI process group takes at most about 6 seconds (the existing 5-second SIGINT grace).
- Pause no longer produces `interrupted`/`failed`/`job interrupted during shutdown`; the job completes as `yielded` and the run appends only `run_pause_requested` and `run_paused`.
- The seven kinds of wait — edit, cluster analysis, one attribution case, workspace git, candidate push, evaluation submit and retry regeneration — are all covered by the same mechanism; new tests prove each.
- Resume continues from durable facts: completed units are not redone and an unfinished unit is redone at most once; duplicate push and evaluation-submit side effects are zero; the existing #474/#578 recovery tests do not regress.
- The existing classifications for blocked retry, process-restart recovery, explicit attribution cancellation and deploy SIGTERM are unchanged; another run is not blocked by a paused run.
- The UI names the operation being interrupted during pause and shows Paused promptly after confirmation; there is no "unbounded wait" copy.
- The 05/07 designs, Agent Note and implementation agree, and event payloads contain no Session content, prompts or credentials.

## Gates and CI

- `pnpm test:api` (including the new focused tests and the m5-11 recovery regression), `pnpm test:db`, `pnpm typecheck:api`, `pnpm test:web`, `pnpm test:e2e -- --pattern evolution-pause`.
- If the API contract changes, run `pnpm contract:generate` / `pnpm contract:check`; if frontend types change, run `pnpm typecheck:web`.
- Documentation and flow: `pnpm verify:flow` and `pnpm lint:docs`; the Agent Note follows `.agents/notes/README.md`.
- Coverage stays at or above 80%; tests must not start a real Claude CLI, a real evaluation platform or access production Sessions.

## Non-goals

- Do not pause or roll back an already-submitted external evaluation; external computation may continue.
- Do not implement token-level continuation, mid-stream resumption or freezing inside the CLI process.
- Do not implement the run-level cancel entry from #691, and do not change the blocked/retry/interrupted state machine.
- Do not SIGKILL the API process, threads or worker threads; do not force-kill the service to "pause immediately".
- Do not change frozen inputs, version/object matching, evaluation gating or the deployment systemd unit.
- Do not introduce a new queue, distributed worker or cross-process executor; single-process task cancellation is the boundary here.
