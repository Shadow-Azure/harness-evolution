This is by an automated agent, not a human.

# Attribution runner skips bad cases whose upstream trace cannot be refetched and completes the batch

English | [中文](bugfix-attribution-skip-unavailable-trace.md)

```yaml flow
kind: issue
id: bugfix-91
milestone: bugfix
depends: []
priority: P2
status: ready
scope:
  - apps/api/**
  - apps/web/**
  - packages/contracts/**
  - tests/**
  - .agents/**
  - plans/ui-prototype-v2/**
  - docs/**
adr: []
github:
  number: 726
  url: https://github.com/Shadow-Azure/harness-evolution/issues/726
```

## Background

Since #701 and #704, `trajectory_payloads` stores only index rows and source locators, and raw text is refetched from upstream on demand (Agent Notes `implemented/feature/2026-12-01-payload-source-locator-store.md` and `implemented/feature/2026-12-02-root-streaming-replay-passthrough.md`). Attribution evidence therefore has two paths (`LocalAttribution.prepare_inputs`): a frozen case input archive is read directly as `input_badcase.json`, `session_tree.json`, and `traces.json` without touching upstream; without an archive, the runner reads the normalized Session tree and then refetches every agent transcript of that root through `UpstreamPayloadStore.get_root`.

Today a batch fails when neither path can supply evidence. `LocalAttribution._session_evidence` raises `ValueError("attribution Session tree unavailable")` when the Session tree is missing; `UpstreamPayloadStore.get_root` raises `AppError` when every agent under the root fails (a single-agent failure is already logged as `payload.refetch_skip` and skipped); `AttributionRunner.run` counts those exceptions as `failed` and, after sibling cases finish, re-raises the first error, so the run stops at the attribution stage (`RunBlocked`) and a binding batch retries as a failure until three attempts consume the binding. One bad case without an upstream trace therefore prevents every case with a trace in the same batch from completing attribution, and retries stall on the same case.

Production already produces such batches: upstream keeps traces for a limited window, so the raw text of historical bad cases may have been purged. The product needs to skip that one case, keep the attribution results of the rest, and state why it was skipped. The current prototype renders such skips as a bare "skipped" badge, still shows a report ID, category, and confidence, and gives no reason; users cannot tell whether a case was skipped or is merely unattributed.

## Goals

- Separate "evidence unavailable" from ordinary failures: a missing Session tree, or an all-agent refetch failure for the root, when no frozen input archive exists.
- Skip only that case: write no probe, no cache entry, and no attribution conclusion; keep attributing the other traced cases in the batch, complete the batch, let the run advance to the next stage, and let a binding generation finish normally.
- Record a bounded reason (reason code plus a short detail) per skipped case, and summarize it in the attribution job result/progress observation, the run event, and the logs so users can see how many cases were skipped and why.
- Show the skip count, reason, and affected cases in step 4 object attribution of self-evolution; skipped rows show no report ID, category, or confidence, and normal rows stay unchanged.
- A skip is not terminal: the case remains unattributed, and a later retry or recomputation tries it again once the trace is available.
- Keep non-evidence failures (report validation, Skill snapshot, database writes, configuration) exactly as they are: they still fail and block, and are not relaxed into skips.

## Design authority

- [07 §2 Raw trace ingestion and normalization](../../../plans/fullstack-design/07-backend-implementation.md): pending detection, root-level replay, and locator refetch; this issue only classifies evidence failures and does not change ingestion or normalization.
- [07 §5.13 Attribution generation and caching](../../../plans/fullstack-design/07-backend-implementation.md): the `AttributionRunner` per-case loop, cache reuse, and run-candidate pointer; a skip must keep the existing "no probe = not attributed" semantics.
- [07 §5.13.1 Object binding, Skill packages, and background batches](../../../plans/fullstack-design/07-backend-implementation.md): binding batches share the same runner, so both entrypoints must behave the same.
- [06 §4.2 `bad_case_analysis` / `probe_reports`](../../../plans/fullstack-design/06-database-design.md): the single source of attribution conclusions and links; this issue adds no attribution row for a skip, so "not analyzed" is not disguised as a conclusion.
- Agent Notes `implemented/feature/2026-12-01-payload-source-locator-store.md` and `implemented/feature/2026-12-02-root-streaming-replay-passthrough.md`: raw text is refetched by locator, and a single-agent failure degrades to a skip.
- GitHub issues [#701](https://github.com/Shadow-Azure/harness-evolution/issues/701), [#703](https://github.com/Shadow-Azure/harness-evolution/issues/703), and [#704](https://github.com/Shadow-Azure/harness-evolution/issues/704): the current contract of index-only payloads, locator refetch, and dropping the payload column.

## Frontend prototype comparison

The prototype covers step 4 "object attribution" of self-evolution: when some bad cases are skipped because their upstream trace cannot be refetched, the user can see the skip count, the reason, and the affected cases instead of only a table row with no report.

| Before · current prototype: a skipped row only carries a "skipped" badge and still shows a report ID, category, and confidence | After · trace-unavailable skip attribution: count, reason, and per-row state |
| --- | --- |
| ![Before · current prototype](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/evidence-726-skipped-attribution-20261202/plans/ui-prototype-v2/evidence/skipped-attribution/before-attribution.png) | ![After · trace-unavailable skip attribution](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/evidence-726-skipped-attribution-20261202/plans/ui-prototype-v2/evidence/skipped-attribution/after-attribution.png) |

- Summary: add a "skipped · trace unavailable N" stat; it appears only when skips exist, and the normal attribution stats stay unchanged.
- Explanation: a callout above the table states that the upstream trace cannot be refetched, no report is generated, the case does not enter clustering, the remaining cases continue, and a retry will attempt it again.
- Per row: a skipped row shows "— / not attributed / —" for report ID, category, and confidence, and its result source shows "skipped · trace unavailable"; normal rows keep cache/recompute and their conclusions.
- Boundary: a skip is not an attribution conclusion, writes no report, and is not disguised as "non-target".

## Implementation

- `apps/api/app/service/evolution/attribution.py`: add an `AttributionEvidenceUnavailable` exception with a closed-set `reason` and a bounded `detail`; in `AttributionRunner.run`, the per-case task catches only that exception and records a skip instead of adding it to `errors`; every other exception keeps the current behavior of raising after sibling cases finish.
- Add a skip count and a bounded skip list (`badCaseId`, `reason`, `detail`) to `AttributionRunSummary` and `AttributionRunProgress`; count skips in `_progress`'s `completed` so progress reaches 1; truncate the list at a fixed cap and record how many entries were dropped.
- `apps/api/app/service/evolution/local_attribution.py`: `_session_evidence` maps "Session tree is missing" and the locator/upstream-unavailable `AppError` codes from `UpstreamPayloadStore.get_root` (`PAYLOAD_LOCATOR_UNRESOLVED`, `UPSTREAM_NOT_AVAILABLE`, `UPSTREAM_INVALID_RESPONSE`, `SESSION_QUERY_UNAVAILABLE`, `SESSION_SOURCE_REQUEST_FAILED`, `SESSION_SOURCE_TIMEOUT`) to `AttributionEvidenceUnavailable`; archive read errors other than a missing archive, report validation errors, and write errors stay unchanged.
- `apps/api/app/service/evolution/attribution_jobs.py`: add the skip count and reason buckets to `AttributionJobObservation`; `handle` writes the runner's skip outcome into `job_runs.result`, `_view` reads it back, and `run_for_prepare` maps it into `AttributionRunSummary`.
- `apps/api/app/service/evolution/prepare.py`: `_record_attribution_batches` records one `attribution_skipped` run event whose payload holds only the skip count, reason buckets, and truncation marker, never trace text.
- `apps/web/src/pages/evolution/components/StepAttribution.vue`: follow "Frontend prototype comparison" to add the "skipped · trace unavailable N" stat, the reason callout, and the per-row "skipped · trace unavailable" state when evidence skips exist; skipped rows show no report ID, category, or confidence, and normal rows stay unchanged.
- `packages/contracts`: run `pnpm contract:generate` for the API model changes; add no conclusion enum value because a skipped case produces no probe.
- Binding batches (`apps/api/app/service/evolution/binding_worker.py`) add no target status field; skips go into the log event, the batch completes through the existing `complete` path, and a later binding generation or explicit recomputation still re-matches the case because no probe exists.

## Implementation steps

1. Write failing tests first: build one case with a missing Session tree and one whose root fails all-agent refetch, assert the current runner raises, then assert both are skipped, the remaining cases write probes, and the summary and job result carry the reasons.
2. Introduce `AttributionEvidenceUnavailable` and the narrow classification in `local_attribution`, with unit tests for the six `AppError` codes and for "non-evidence errors still raise".
3. Change the runner's per-case loop, progress, summary, and cache/pointer paths; assert a skip writes no probe and no `evolution_run_candidates.probe_id`, and that a retry processes it again.
4. Change the job observation, prepare event, and run result, with job-level integration tests.
5. Implement the web display from "Frontend prototype comparison" with tests; regenerate contracts and add one Agent Note recording the "a skip is not an attribution conclusion" trade-off.
6. Run the standalone verification and gates, and self-check that a skip happens only when evidence is unavailable.

## Dependencies and boundary

- Dependencies: none; this builds on the already-merged "refetch raw text on demand" state from #701 and #704.
- Non-goals: change upstream fetching, locator parsing, or replay; add a `probe_reports` row or a new conclusion enum for a skip; make a skip a permanent exclusion; change the retry and blocking semantics of ordinary failures; redesign the UI.

## Verification

```sh
pnpm test:api -- apps/api/tests/attribution apps/api/tests/attribution_jobs apps/api/tests/test_attribution_confidence.py
pnpm typecheck:api
pnpm typecheck:web && pnpm lint:web
pnpm contract:generate && pnpm contract:check
pnpm verify:flow && pnpm lint:docs
node plans/ui-prototype-v2/evidence/skipped-attribution/capture.mjs before
node plans/ui-prototype-v2/evidence/skipped-attribution/capture.mjs after
```

- Build three cases: one with a usable frozen archive, one whose upstream trace can be refetched, and one whose upstream trace is entirely unavailable; the batch has `created == 2` and `evidenceSkipped == 1`, and the job status is `completed`.
- The unavailable case adds nothing to `probe_reports` or `evolution_run_candidates.probe_id`; rerunning the same batch tries it again.
- A non-evidence error (for example an invalid Skill report field) still fails the batch and preserves the existing sibling-first persistence behavior.
- The run event carries the `attribution_skipped` count and reasons, and the web attribution step shows the skip notice.
- Under the same viewport, theme, and run (EV-20261109-01 step 4), the before screenshot shows only a "skipped" badge, while the after screenshot shows the skip stat, reason callout, and per-row "skipped · trace unavailable".

## Acceptance

- A single case whose upstream trace cannot be refetched no longer blocks the other cases in the batch; the batch completes and the run can advance to the next stage.
- The skip reason is readable from the job result and the run event; reason codes are bounded and contain no trace text or upstream credentials.
- A skipped case has no probe, no cache entry, and no candidate pointer, and a later retry tries it again.
- Non-evidence errors still fail under the existing semantics, and tests can distinguish the two classes.
- Step 4 of self-evolution shows the skip count, the reason callout, and the per-row state when skips exist; skipped cases show no report ID, category, or confidence.
- Contract, type, flow, and docs gates pass.

## Gates and CI

- `pnpm test:api`, `pnpm typecheck:api`, `pnpm typecheck:web`, `pnpm lint:web`, `pnpm contract:check`, `pnpm verify:flow`, and `pnpm lint:docs`; no new gate.
- If the job observation fields enter OpenAPI, rerun `pnpm contract:generate` and commit the generated artifacts.
- The prototype and screenshots are produced by `plans/ui-prototype-v2/evidence/skipped-attribution/capture.mjs`; no new gate.

## Non-goals

- No local cache or re-ingestion of upstream traces.
- No permanent exclusion, and no fabricated `inconclusive` conclusion for a skipped case.
- No change to the binding failure budget or target status fields.
- No separate handling of a corrupted frozen input archive.
- The prototype PR for this issue does not change `apps/**` runtime code; a later PR implements the prototype and does not redesign the attribution page.
