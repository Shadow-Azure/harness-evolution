# Zero-finding joint attribution does not block the attribution batch

English | [中文](bugfix-joint-attribution-zero-finding.md)

```yaml flow
kind: issue
id: bugfix-121
milestone: bugfix
depends:
  - bugfix-117
  - bugfix-118
priority: P2
status: in-progress
scope:
  - apps/api/**
  - plans/**
  - .agents/**
adr: []
github:
  number: 846
  url: https://github.com/Shadow-Azure/harness-evolution/issues/846
```

## Background

On 2026-12-06 the production cluster-only run `01M94CA44YEDKZGXZ332H5XF8R` blocked at step 4: job `01M94CA4FRZBM5DS07GZ0EGYC2` failed with `attributed conclusions require category model, prompt, or error` and the run became `blocked`. The joint case `swe-b76c10f48f32c2aa9fd7` returned `conclusion=attributed` with a category but no member finding. `persist_joint` rebuilt the joint row with `replace(result, category=None)`, which re-triggered the `AttributionResult.__post_init__` attributed-without-category check. The ValueError sat outside the case-level `try` in `attribute_one`, entered the batch `errors`, and the batch tail re-raised it as a run-level fatal error ([#846](https://github.com/Shadow-Azure/harness-evolution/issues/846)).

The already-classified timeout of `swe-ba7af8b8c52626e231f9` disappeared with it: the `#828` durable failure annotation is written by `handle` only after `AttributionRunner.run` returns normally. Separately, a zero-finding `non_target` joint result was persisted as `inconclusive` by `_joint_conclusion([])`, disagreeing with the Skill's case-level verdict.

## Goals

- Persist a zero-member-finding joint row from its case-level verdict: keep `non_target` as `non_target`, keep `inconclusive` as `inconclusive`, and normalize legacy `attributed` without a member finding to `non_target` with an `ATTRIBUTION_WITHOUT_MEMBER` warning. All three write `outcome=unattributed` and enter neither member nor object clusters.
- Treat joint report construction/validation errors as case-level `report_invalid` without blocking sibling cases; database writes, `ConfigError`, `RunBlocked`, and pause/cancel remain run-level fatal.
- When the batch aborts on a run-level error, persist the already-classified case failures first; keep successful reports untouched instead of rolling them back or deleting them.
- Keep the existing timeout / provider_error / report_invalid / evidence_unavailable behavior, `attribution_partial` events, and retry window unchanged.

## Design authority

- [`plans/fullstack-design/18-multi-member-evolution-target.md` §5.2 Bound attribution](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因): zero findings write a case-level `outcome="unattributed"` result; a joint row without member results enters neither member nor object clusters; member-level failures are persisted per case.
- [`plans/fullstack-design/07-backend-implementation.md` §5.11 V2 pipeline](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/07-backend-implementation.md#511-v2-流程重排七步与-prepare-管线): per-case timeout, Provider, report-validation, and evidence-read errors become case failures and the batch continues; only run-level fatal errors block.
- [#829](https://github.com/Shadow-Azure/harness-evolution/issues/829): split multi-member joint attribution per object and allow a valid zero-finding empty conclusion.
- [#828](https://github.com/Shadow-Azure/harness-evolution/issues/828): annotate attribution failures per case without blocking the run.

## Implementation

- Add joint result normalization in `apps/api/app/service/evolution/attribution.py`: for zero findings with `conclusion="attributed"`, switch to `non_target`, clear the category, and append the `ATTRIBUTION_WITHOUT_MEMBER` warning; keep zero-finding `non_target`/`inconclusive` verdicts and force `outcome=unattributed`.
- Build the joint report and joint write before any member row write in `persist_joint`; derive the joint row conclusion from the normalized case-level verdict instead of `_joint_conclusion([])` always returning `inconclusive`; count warnings from the normalized result.
- Convert `ValueError`/`AttributionReportInvalid` from `persist_joint` into a `report_invalid` case failure in `attribute_one`; database writes and other run-level errors keep propagating.
- When `AttributionRunner.run` raises for batch errors, attach the collected `failures` to the exception; `AttributionJobService.handle` records the durable failure annotations before re-raising so sibling timeout failures are not lost.
- Regression coverage: zero findings + attributed writes a `non_target` joint row with the warning; zero findings + inconclusive stays `inconclusive`; a joint report construction failure records only that case's `report_invalid`; a batch exception still persists the timeout annotation.

## Implementation steps

1. Add the joint-attribution and job-handler regression assertions first and confirm they fail against the current code on the zero-finding attributed and exception paths.
2. Implement joint result normalization, joint-row construction order, and the case-level exception boundary.
3. Persist failure annotations when the batch raises.
4. Update 18 §5.2, 07 §5.11, and the Agent Note, then run the focused tests and gates.

## Dependencies and boundary

- Dependencies: bugfix-117 (the per-case failure model from #828) and bugfix-118 (joint attribution splitting from #829).
- Boundary: only the attribution runner, the attribution job handler, their tests, and design docs; do not change the report JSON contract, database schema, clustering algorithm, frontend rendering, API routes, or run state machine.
- Non-goals: do not auto-unblock historical blocked runs, backfill runs that already left step 4, change the 1200-second timeout, or disguise a zero-finding result as a member report.

## Verification

```sh
pnpm test:api -- tests/attribution/test_joint_attribution.py tests/attribution_jobs/test_partial_retry.py
pnpm lint:api
pnpm typecheck:api
pnpm verify:flow
pnpm lint:docs
```

- Joint attribution: a zero-finding attributed case writes exactly one `targetScope=joint`, `conclusion=non_target`, `outcome=unattributed` joint row whose `report_payload.warnings` contains `ATTRIBUTION_WITHOUT_MEMBER`; `list_clusterable_probes` stays empty.
- Exception path: an exception raised by the batch carries its classified failures; the job handler writes candidate `attribution_failure` before failing, so the failure row is readable and successful reports are not overwritten.
- Existing 0/1/N finding, timeout, provider_error, report_invalid, and evidence-skip cases keep passing.

## Acceptance

- Zero-finding joint attribution no longer triggers the attributed-without-category ValueError, and the batch does not fail because of that case.
- The three zero-finding semantics `attributed` (without members), `non_target`, and `inconclusive` persist as `non_target`/`non_target`/`inconclusive`; the warning appears only for the legacy attributed normalization; none enter clusters.
- With a sibling timeout and a joint anomaly in the same batch, the run is not blocked by the joint case; both the timeout failure and the joint conclusion are readable.
- Even when the batch eventually raises, classified case failures are persisted; existing successful reports, statistics, and retry behavior stay unchanged.
- Changed files stay inside this issue's scope, and `pnpm verify:flow` plus the focused API gates pass.

## Gates and CI

- `pnpm test:api -- tests/attribution/test_joint_attribution.py tests/attribution_jobs/test_partial_retry.py`
- `pnpm lint:api`, `pnpm typecheck:api`
- `pnpm verify:flow`, `pnpm lint:docs`
- The PR CI API static and test lanes.

## Non-goals

- Do not change the frontend step-4 structure or statistics-card semantics; this fix only guarantees the backend facts are readable.
- Do not add a failure-reason enum, database migration, or report schema version.
- Do not write zero-finding results as member findings or promote object-level skips to case failures.
