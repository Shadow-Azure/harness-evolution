# Edit submission validation failure: complete the model-facing contract, add one feedback retry, and retain the failure reason

English | [中文](bugfix-edit-submission-contract-closure.md)

This is by an automated agent, not a human.

```yaml flow
kind: issue
id: bugfix-80
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/app/third_party_api/ai_agent/**
  - apps/api/app/service/evolution/**
  - apps/api/tests/**
  - docs/**
  - plans/**
  - .agents/**
adr:
  - ../../notes/implemented/bug-fix/2026-11-30-edit-submission-contract-closure.md
github:
  number: 687
  url: https://github.com/Shadow-Azure/harness-evolution/issues/687
```

## Background

At 2026-11-29T22:25:26+08:00, full run [01M8KNMEK805Z1MDF2J3AYGF6X](http://8.149.232.63/workspaces/01M7KJ05ENF9784GPBDV544VB0/evolution/runs/01M8KNMEK805Z1MDF2J3AYGF6X) in production workspace `01M7KJ05ENF9784GPBDV544VB0` failed at step 6/7 "iteration" turn 3/7 in the patch phase, with terminal `stage=patch` and progress 54%; the run event and job carry only one generic error line:

```text
claude-code edit submission failed validation
```

The `agent.edit` call event of the failed turn (`ai_agent_call`, seq 48) records that the submission file was parsed successfully and the failure happened during `EditPlan` semantic validation:

```text
task=agent.edit model=MiniMax-M3.1-Flash[1m] outcome=error
attempts=1 submissionRounds=1 feedbackRetries=0
submissionParsedBy=repair submissionRepaired=true
submissionParseFailures=0 submissionValidationFailures=1
latencyMs=255590 inputTokens=46496 outputTokens=25379 costUsd=1.0571525
```

- Validation ran exactly once: `attempts=1`, `submissionRounds=1`, `feedbackRetries=0`; there was no second `collect()` or feedback call, and one failure went straight to the terminal state.
- The call took 255.590s, far below `EDIT_TIMEOUT_SECONDS=1800`; there is no cancelled, signal-killed or missing-tool record, so timeout, cancellation, CLI tool surface and model network failure are all excluded.
- The run event and job `01M8KTWSGXSX208SCHPGFCGHVV` only store `str(error)`; the `edits[i]`-level reason in `AgentProviderError.detail` is dropped when converting to `ConfigError`, so this incident cannot name the field.
- The same failure shape occurred on 2026-11-25: run [01M885592456VVK5B68DSMRKTE](http://8.149.232.63/workspaces/01M7KJ05ENF9784GPBDV544VB0/evolution/runs/01M885592456VVK5B68DSMRKTE) failed in turn 3/10 because an `insert_after` anchor was rejected by a single-line rule that existed only in the validator (#599); that Agent Note concluded that conditional constraints not expressible in the schema must be published in the prompt, and explicitly recorded the `ConfigError` detail loss as outstanding observability debt.

The requester confirmed that the edit failure belongs to this repository and asked to register an issue that states the problem, the analysis process, the root cause and a root-cause fix.

## Analysis

1. Event evidence: read the run's 50 events and located the `ai_agent_call` (outcome=error) at seq 48 and `run_failed` at seq 50; read the job row and confirmed `kind=evolution_advance`, `attempt=1` and the same error, with the run's `error.stage=patch`, excluding the prepare, eval and push phases and any job retry state.
2. Submission path evidence: `claude_code.edit_workspace()` (`apps/api/app/third_party_api/ai_agent/claude_code.py:437`) calls `SubmissionChannel.collect()` exactly once (same file :476) and raises at :491 on failure; by contrast `analyze()` (same file :251, retry block :300 to :375) appends one stateless retry with `feedback_prompt()` when collection fails, and edit has no such path.
3. Model-facing surface evidence: `SubmissionChannel.prepare()` (`apps/api/app/third_party_api/ai_agent/submission.py:215`) inlines `EditPlan.model_json_schema()`, which expresses only field types and nullability; `_edit_prompt()` (`apps/api/app/service/evolution/patch_source.py:528`) states only the allowed range, the unique and multi-line anchor rule, the 8-edit cap, the 400-line content cap and the submission format.
4. Validation surface evidence: reading `edits.py` rule by rule shows that constraints invisible to the model include at least the canonical relative POSIX path for `file` (no leading or trailing whitespace, no backslash, no drive prefix, no `.`/`..`/empty segment, no `.git` or `.harness-evolution` segment, `_safe_relative_path()` :88), non-blank `rationale` and `summary` (:143, :194), `append` forbidding `target` and `delete` forbidding `content`, all three anchored ops requiring `target` and every op except delete requiring `content` (`_validate_op_fields()` :158), and the 8-edit cap (:201).
5. Root-cause location: JSON parsed successfully while `EditPlan` validation failed, so the violation can only come from those validators; neither the current prompt nor the inlined schema covers any conditional constraint, and the exact violation of this incident cannot be named because the detail was lost. The full root-cause chain is in the next section.
6. Design contract check: section 5.5.3 of `plans/fullstack-design/07-backend-implementation.md` requires the six-layer defense to feed a failed submission back through `feedback_prompt()` and retry the subclass at most once; the "edit is a single call with no feedback" phrase in section 5.5.4 only describes no retry for application-phase ambiguity and does not cover submission validation, so the current edit implementation disagrees with section 5.5.3.

## Root causes

- Contract gap (root cause): the semantic constraints of `EditPlan` live only in Pydantic validators; the inlined JSON Schema expresses only types and nullability, and the edit prompt does not publish the per-op conditions, path rules or blank rules, so the model can produce a plan that is schema-legal but validator-illegal.
- Recovery gap (amplifier): edit calls `collect()` only once and has no bounded feedback retry as required by section 5.5.3, so one validation failure goes straight to a non-retryable terminal state.
- Observability gap (undiagnosable): `_fail_patch_generation()` drops `AgentProviderError.detail` through `ConfigError(str(error))`, so the field-level reason reaches neither the run event nor the job.

## Goals

- Make every `EditPlan` semantic constraint visible to the model (in the inlined schema or the edit prompt) and lock "a validator rule must update the visible contract" with regression tests.
- Give edit submission the same bounded feedback retry as analyze, only for correctable parse and validation failures, with a total of two calls.
- Persist the field-level validation reason into the `run_failed` event and the job on failure, so the root cause is locatable without the residual submission file.
- Change neither the evaluation flow, the frontend, `EDIT_TIMEOUT_SECONDS` nor the turn state machine.

## Design authority

- [07 §5.5.3 structured submission channel and six-layer defense](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/07-backend-implementation.md): a failed `collect()` is fed back through `feedback_prompt()` and the subclass retries at most once; this issue brings edit back to that contract.
- [07 §5.5.4 instruction-style Edit patch](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/07-backend-implementation.md): `EditPlan` is the Pydantic single source of truth and cross-field semantics stay in validators rather than the schema; this issue keeps that layering and only requires validator rules to be published in the model-facing surface.
- [Agent Note: edit insert_after anchor contract unified as a multi-line text block](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/bug-fix/2026-11-25-edit-insert-anchor-multiline.md): the root-cause conclusion of the same-shaped incident and the detail-loss debt.
- [#599 edit submission validation rejects a legal multi-line insert_after anchor](https://github.com/Shadow-Azure/harness-evolution/issues/599): the handling record of the previous same-shaped production failure.

## Implementation

### Contract closure

- In `edits.py`, split `EditOp` into four immutable models discriminated by `op` (`append` has no `target`; `replace` and `insert_after` require `target` plus `content`; `delete` has `target` and no `content`) so that `model_json_schema()` expresses required and forbidden fields directly; the applier keeps dispatching by `op` and preserves the existing per-edit status semantics.
- Move schema-expressible constraints into the field definitions (`min_length` for `summary`/`rationale`, `pattern` for the first layer of path shape) and write the rules the schema cannot express, such as anchor uniqueness, protected directories and the budget, into `_edit_prompt()` as positive contract lines that correspond one-to-one with the validator constraints.

### Bounded feedback retry

- Replicate the analyze recovery shape in `edit_workspace()`: when `collect()` is not ok, build the feedback text with `feedback_prompt(outcome)` and make one more stateless call (`--no-session-persistence`, never resuming the session); only a second failure raises `AgentProviderError`.
- Retry only parse and validation failures; do not retry `missing`, a missing tool surface, timeout, cancellation or non-zero process exit; each call still obeys `EDIT_TIMEOUT_SECONDS=1800`.
- Record the two calls truthfully in `AgentCallTrace` `attempts` and `submission_rounds`, derive `feedback_retries` as 1, and keep feeding `feedbackRetries` into the `ai_agent_call` event.

### Observable failure reason

- Stop dropping the detail with `ConfigError(str(error))` in `_handle_provider_failure()` (`apps/api/app/service/evolution/git_candidate.py:878`) and `_fail_patch_generation()` (same file :778): write `AgentProviderError.detail` through `sanitize_detail` and a length cap into the `run_failed` event's `error_detail` and the job error, while keeping `str(error)` as the message.
- Persist only the field-level constraint text, never the prompt, the model output, the submission file content or absolute paths.

### Regression tests

- Contract tests: for each op's required and forbidden fields, the path rules, the blank rules and the budget, assert both that the violating plan is rejected and that the model-facing contract contains the matching line.
- Retry tests: when the first plan is invalid and the second is valid, `edit_workspace()` returns ok with `attempts=2` and `feedbackRetries=1`; when both are invalid it raises with the detail retained; timeout and a missing tool surface do not retry.
- Observability tests: the patch failure event carries the field-level `error_detail` and the same reason is visible in the job error.

## Implementation steps

1. Refactor the op models in `edits.py` into four immutable models discriminated by `op`, keep the per-edit status, anchor uniqueness and atomic write behavior of `apply_edit_plan()`, and update the related unit tests and `EditPlan` serialization assertions.
2. Extend the constraint list in `_edit_prompt()` and the model-facing contract wording in `07 §5.5.4`, and add the contract-consistency test.
3. Add one feedback retry to `edit_workspace()`, reusing `feedback_prompt()` and `_call_trace()`, and carry the retry counters into `ai_agent_call`.
4. Retain the detail on the patch failure path of `git_candidate.py` in the event and the job, and add event-assertion tests.
5. Run the gates and API tests, and add an Agent Note recording the production evidence, the contract list and the 2×1800s worst case.

## Dependencies and boundary

- Dependencies: none outside the repository; the change builds on the current `EditPlan`, `SubmissionChannel` and `git_candidate` failure path.
- Delivery boundary: changes are limited to `third_party_api/ai_agent/**`, `service/evolution/**`, `apps/api/tests/**`, `plans/**`, `docs/**` and `.agents/**`; the evaluation platform, the frontend and deployment configuration are untouched.
- Trigger: any parse or validation failure of an edit submission; this issue uses the 2026-11-29 production run and the 2026-11-25 same-shaped incident as acceptance samples.

## Verification

```sh
pnpm verify:flow
pnpm lint:api
pnpm typecheck:api
pnpm test:api
```

- The new contract, retry and observability tests pass, and the existing `test_ai_agent_claude_code`, `test_ai_agent_submission` and `test_edit_plan_applier` do not regress.
- A synthesized submission that is invalid first and valid second makes `edit_workspace()` add exactly one call, with the event recording `attempts=2` and `feedbackRetries=1`.
- `pnpm verify:flow`, `pnpm lint:api` and `pnpm typecheck:api` are green, and the event fields can be asserted in a local fixture.

## Acceptance

- Every `EditPlan` validator constraint has a matching line or schema constraint in the model-facing contract, with contract tests covering all ops plus the path, blank and budget rules.
- An edit submission failure retries at most once and only for parse and validation failures; `ai_agent_call` records the real attempts and feedbackRetries.
- The `run_failed` event and the job error carry the field-level detail (sanitized and length-capped), not only a generic message.
- Existing edit, apply, patch source and turn outcomes are unchanged, and non-edit call paths have no behavior change.
- A new Agent Note explains the evidence, the contract list, the decision and the worst case.

## Gates and CI

- `pnpm verify:flow`, `pnpm lint:api`, `pnpm typecheck:api` and `pnpm test:api` run through the regular CI lanes.
- No OpenAPI contract or frontend change is involved, so `contract:generate` and `typecheck:web` are not needed.
- If resident documentation changes, the bilingual pairing and word-budget gates apply.

## Non-goals

- Do not change the evaluation platform, the evaluation datasets or the score semantics.
- Do not change `EDIT_TIMEOUT_SECONDS`, `EDIT_MAX_TURNS` or `ANALYZE_TIMEOUT_SECONDS`.
- Do not add turn-level retry or a rejected-edit buffer for evaluation rejects.
- Do not persist the raw prompt, model output or submission file content.
- Do not refactor the `edits.py` applier semantics (anchor uniqueness, per-edit status and atomic write stay unchanged).
