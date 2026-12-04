# Agent Note: raise attribution Skill timeout to 1200s and distinguish object-level skip reasons

Status: implemented

English | [中文](2026-12-04-attribution-timeout-1200.md)

## Problem

On 2026-12-04 10:29:58 (+08), production workspace `01M7KJ05ENF9784GPBDV544VB0` started full run `01M8ZE64EW3R0KTTQ490VWREQ4` with four object-level potential bad cases. In step 4, two object-level reports resolved to members and produced `prompt` reports; the other two object-level Skill calls hit the 600-second `attribution_timeout_seconds` cap and the job recorded `OBJECT_LEVEL_ATTRIBUTION_FAILED` with detail `TimeoutError: Claude Skill execution timed out` ([GitHub #802](https://github.com/Shadow-Azure/harness-evolution/issues/802)). The job ran from 10:30:00 to 10:40:28; the two successful cases averaged about 432 seconds, so the slow tail was already close to the cap.

The page merged `OBJECT_LEVEL_UNATTRIBUTED` and `OBJECT_LEVEL_ATTRIBUTION_FAILED` into "对象级未归因 2 个" and explained it only as "未定位到单一成员", presenting an execution timeout as missing candidate ownership; operators could not see the timeout detail already present in the job observation. The page also mixed scopes: the stats tile "对象级已归因" read `summary.objectLevelAttributed` (0 for this run, counting only reports that remained object-level), while the runtime panel "对象级" read the job's `objectLevelAttributed` (2 for this run, counting object-level inputs that produced reports, including reports later resolved to a member). Both values are correct, but side by side they suggested the two object-level successes never happened.

After #783, new runs no longer produce `OBJECT_LEVEL_UNATTRIBUTED` and `_object_level_skip` has no call sites; historical jobs can still carry that reason, so old observations and the page must stay readable.

## Decision

Raise the `attribution_timeout_seconds` default in `apps/api/app/config.py` from 600 to 1200 seconds, keep the `HE_ATTRIBUTION_TIMEOUT_SECONDS` override and the 1–3600 bounds, and change only the attribution Skill timeout; do not touch `ANALYZE_TIMEOUT_SECONDS`, the sync budget, or other stage timeouts.

The frontend changes only `StepAttribution.vue`: split `OBJECT_LEVEL_UNATTRIBUTED` from `OBJECT_LEVEL_ATTRIBUTION_FAILED`, keep the historical sentence verbatim, and make the failure sentence say "attribution execution did not finish (including timeout)"; show up to five redacted details from `latestJob.observation.evidenceSkips`; rename the runtime "对象级" metric to "对象级输入" with an explanation while keeping the stats tile "对象级已归因". Delete the unused `_object_level_skip` and keep the `OBJECT_LEVEL_UNATTRIBUTED` constant with a historical-only comment. No API, contract, or database change.

## Alternatives considered

- **Keep 600s and rely on retry**: attribution job retry requires the run to remain at `control_state=running` and `progress_unit=3` (`attribution_jobs.py`); this run had already left attribution and blocked at push, so it could not be retried in place. Rejected.
- **Per-run timeout override**: requires a new run-level setting and contract for a single known value. Rejected.
- **Delete historical `OBJECT_LEVEL_UNATTRIBUTED`**: old job observations and pages still carry it; removing it would strip labels from historical data. Delete only the dead helper and keep the constant. Rejected.
- **Unify the backend object-level counts**: the job and step definitions differ and are already published; changing job semantics would alter historical observations and contracts. This change only distinguishes the frontend labels. Rejected.
- **Automatically retry timed-out cases or backfill skipped ones**: repeats already-paid model calls and has no auditable recovery path; track it as a separate issue. Rejected.

## Consequences

- A single case waits at most 1200 seconds; four concurrent cases make a batch worst case about 20 minutes plus overhead. `binding_worker` derives the claim lease from `timeout + 180`, so the window grows from 780 to 1380 seconds and stale claims may last longer.
- A timeout remains an explicit `OBJECT_LEVEL_ATTRIBUTION_FAILED` skip: it does not block sibling cases and writes no probe. The two skipped cases in this run are not backfilled; they need a new run or a future repair entry.
- 1200 seconds is still a cap; a slow tail can still time out. Raising the cap only widens the success window and does not change failure semantics.
- Step 4 now distinguishes historical unattributed cases from report failures/timeouts; historical jobs without `evidenceSkips` show only the count and no detail list.
- No API, contract, database, or deployment-config change; `.env.example`, tests, the flow document, and this Note move with the default.
