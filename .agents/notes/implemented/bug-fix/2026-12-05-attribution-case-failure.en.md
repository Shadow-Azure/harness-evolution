# Agent Note: annotate member-level attribution failures per case without blocking the run

Status: implemented

English | [中文](2026-12-05-attribution-case-failure.md)

## Problem

On 2026-12-05, production run `01M9297ZSHMEHCKZR4WB0AEXG7` (an evolution object containing `code-generator` and `codespec-subagent-driven-development`) blocked at step 4: six of seven member-level attribution tasks had written reports, while one for `codespec-subagent-driven-development` timed out at the 1200-second cap. `AttributionRunner.run` re-raised the first non-config exception, `prepare` wrapped it as `RunBlocked("attribution failed")`, the job was marked `failed` and the run `blocked`, so the six durable reports could not enter clustering and the page showed only the generic `attribution failed` ([GitHub #828](https://github.com/Shadow-Azure/harness-evolution/issues/828)).

The root cause was failure granularity: a member-level exception failed the whole batch, while only object-level reports had a non-blocking skip precedent. Users need the durable fact of why one case failed, not a batch rerun; at the same time the failure must not be disguised as a successful report or silently disappear.

## Decision

- Model the failure as a case fact: store nullable camelCase JSON in `evolution_run_candidates.attribution_failure`, using `memberId` for a single member and `memberIds` + `members[]` for joint attribution, without adding a `probe_reports` row or fabricating a report; the reason set is `timeout` / `provider_error` / `report_invalid` / `evidence_unavailable` / `unknown`, and detail is sanitized and capped at 200 characters.
- Separate run-level fatal errors from case-level failures: `ConfigError`, `RunBlocked`, pause/cancel, and cache/report write failures still propagate; a single case's timeout, provider runtime error, report validation error, other input-preparation read error, and unknown exception become failure annotations (explicit evidence unavailability still follows the existing skip). An object-level failure keeps the existing `OBJECT_LEVEL_ATTRIBUTION_FAILED` skip.
- The batch no longer fails on case failures: with failures present the job stays `completed` with `error=null`, and the observation carries bounded `failedCases` (at most 20) and `failureReasons`; prepare writes `stats.failed`, records an `attribution_partial` warn, and keeps advancing, and even an all-failed batch (with `created+reused==0` for this attempt) is not blocked but reports `source=empty` because there is no clusterable source.
- Retry fills only the failed tail: a `completed` job with `failed>0` is admitted while the run is still `running`, at `progress_unit=4`, and with no open/frozen/empty attribution review; the new job carries `source=retry`, the runner uses linked report keys to skip successful `(case, member)` pairs, and success clears the failure annotation.
- Read paths treat the failure as an independent fact: step 4 appends a `source=failed` row with its reason, stats show "归因失败 N", bad case detail reads `latestFailure`, the run log reads `attribution_partial`, and the run list is not blocked by a single case failure; historical runs without annotations read as having no failure.

## Alternatives considered

- Fabricate a failed `probe_reports` row: this would push the failure into cache and clustering semantics and require inventing report fields; a failure is not an attribution conclusion. Rejected.
- Mark the job `failed` and retry automatically: the retry grain is too coarse, repeats successful calls, and replays the 1200-second timeout; this issue provides only an explicit, failed-only retry. Rejected.
- Keep blocking the run on member-level failure: that is the #828 defect, and it withholds already successful reports. Rejected.
- Rerun every case: successful reports are already durable, and a rerun adds cost and may change conclusions. Rejected.
- Reuse object-level `evidence_skips` to carry member failures: a skip means "explicitly not attributed" and has no failure reason or statistics, which would blur the semantics. Rejected.
- Add a separate failure table: the candidate-to-failure relation is one-to-one and needs no independent query, so a JSON column suffices. Rejected.

## Consequences

- The annotation is the latest per-case state: several failed members on one case are listed under `members[]`, mixed reasons degrade to `unknown`, and the failure count is distinct cases rather than members.
- Job/step failure details are bounded (20 rows, with only a truncated count beyond that), so the full record is only in the candidate column; detail may still be insufficient to locate the root cause and may need the job log.
- The retry window is tied to the attribution input set: once the run has left step 4, or the review is open/frozen or ended as an empty list, failed cases are not filled back automatically; after an all-failed batch, confirming an empty review ends the run as `empty`, and historical blocked runs are also neither unlocked nor backfilled and need a separate repair entry.
- Affected files: `apps/api/app/service/evolution/attribution_failure.py`, `attribution.py`, `attribution_jobs.py`, `prepare.py`, `stages.py`, `local_attribution.py`, `apps/api/app/service/bad_cases/attribution.py`, `apps/api/app/db/crud/attributions.py`, `apps/api/app/db/models/evolution.py`, migration `0045_attribution_case_failure.py`, and the generated `packages/contracts` types; design anchors are [18 §5.2/§6.4](../../../../plans/fullstack-design/18-multi-member-evolution-target.md), [06 §5.9](../../../../plans/fullstack-design/06-database-design.md), [07 §5.13.2](../../../../plans/fullstack-design/07-backend-implementation.md), and [08 §10](../../../../plans/fullstack-design/08-frontend-implementation.md).
- The 1200-second default, provider selection, and clustering algorithm are unchanged; the object-level skip and successful-report read paths stay compatible.
