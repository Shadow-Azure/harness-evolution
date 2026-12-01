This is by an automated agent, not a human.

# Fix slow evolution-target overview when name matching is off by removing per-version repeated aggregation

English | [中文](bugfix-overview-targets-load-slow.md)

```yaml flow
kind: issue
id: bugfix-81
milestone: bugfix
depends: []
priority: P2
status: ready
scope:
  - apps/api/**
  - .agents/**
  - plans/**
adr: []
github:
  number: 692
  url: https://github.com/Shadow-Azure/harness-evolution/issues/692
```

## Background

On the afternoon of 2026-12-01, the reporter opened the production evolution-target overview, targets tab ([http://8.149.232.63/workspaces/01M7KJ05ENF9784GPBDV544VB0/overview?tab=targets&range=90&grain=week](http://8.149.232.63/workspaces/01M7KJ05ENF9784GPBDV544VB0/overview?tab=targets&range=90&grain=week)), and reported that the first paint often waits for seconds; it is more obvious when the workspace has enabled targets whose members keep name matching off (`matchByName=false`). During the re-measurement the workspace had 3 enabled targets, all with `matchByName=false`, with 17, 2, and 1 version rows respectively; the summary showed 28 Sessions, 46 potential rows, 24 attributed, 6 nonTarget, and 16 unanalyzed, with no disabled target. The page loads only this small amount of data yet consistently takes about 2 seconds, so the bottleneck is not data volume but the same data being computed repeatedly.

### Symptom and measurements

- The 4 target reads fired by the tab (list, trend, potential cases, detail) run concurrently and the whole page took 2.11-2.37 seconds wall time across 5 repeated measurements; a single request also took 2.1-2.4 seconds under concurrency.
- Sequential single-request timings: target list 0.66-0.95 seconds, trend 0.79-0.80 seconds, potential cases 0.83-1.05 seconds, detail of the 17-version target 0.69-0.73 seconds.
- Filtering the same trend endpoint by target: the 17-version target took 0.74-0.80 seconds, the 2-version target 0.13-0.27 seconds, and the 1-version target 0.10-0.12 seconds; time grows approximately linearly with version rows.
- After more than 30 seconds idle, the first request pays a fixed 2 seconds: the detail of `code-generator` (the only target using a bare ref) fell from 2.059 seconds to 0.063 seconds immediately afterwards, while the digest-only 17-version target stayed at 0.69-0.73 seconds after the same wait.
- Shrinking the window to one day with only 1 case still produced the same shape on the target list, 2.107 seconds followed by 0.103 seconds, proving the 2 seconds is independent of case count and comes from version content resolution.

### Reproduction

Log in as an administrator and request those 4 read endpoints directly, recording `time_total`; keep `range=90` and use the 17-version target for detail. Credentials are only used from local environment variables and are never written to the repository. The reproduction is read-only and changes no production configuration.

## Goals

- Bring the tab's first-paint wall time under 1 second at the current data volume and remove the fixed 2-second spike after 30 seconds idle.
- Make matcher input database queries grow with the number of targets only, not with version rows; each target loads one window snapshot per aggregation.
- Let the tab's 4 read endpoints share one aggregation instead of fully recomputing it independently.
- Route name matching on and off through the same batched path while keeping response values, filtering semantics, and three-state definitions byte-for-byte unchanged.
- Add or change no API contract, no front-end interaction, and no database structure.

## Design authority

- [05 §4.18 Overview and workspace Session lists (V2)](../../../plans/fullstack-design/05-api-design.md#418-总览与空间-session-列表v2): the existing contract for object-card version identity, `versionOptions`, `byVersion`, and folding by name matching into one `defaultRef` row; this issue keeps that response shape.
- [06 §7.5 V2 semantics](../../../plans/fullstack-design/06-database-design.md#75-v2-口径空间--触发点--潜在--归因三态): the single definition of object occurrence and entry points, potential matching, and the three attribution states; batching must not change any filter rule.
- [07 §5.12 Potential matching (service/evolution/potential.py)](../../../plans/fullstack-design/07-backend-implementation.md#512-潜在匹配serviceevolutionpotentialpy): `PotentialMatcher` owns association, potential policy, and trigger ordering; this issue only separates input loading from per-version evaluation and leaves all rules in the shared matcher.
- [Agent Note: member-level name matching switch](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/architecture/2026-11-27-member-name-match-switch.en.md): explains why `matchByName=true` folds version rows into 1 row and why off keeps one row per body hash; this is the direct basis for the version-count correlation.

## Implementation

### Localization

1. `TargetsOverview.vue` creates 4 queries when the tab mounts: the target list (`listAllOverviewTargets`, `pageSize=50`), the target trend, potential cases, and the selected target's detail; the detail target is the first list item, so the detail request is only sent after the list returns and is inherently serial.
2. The 4 endpoints are `/overview/targets`, `/overview/targets/trend`, `/overview/targets/cases`, and `/overview/targets/{targetId}/detail` in `apps/api/app/api/overview.py`.
3. All 4 endpoints eventually call `TargetOverviewService._analyses`; `_analyse_target` first loads the target's versions, runs, and attribution links, then calls `_evaluate_resolved` for each version, entering the shared matcher version by version.
4. `PotentialMatcher.associated_sessions` re-queries window cases, Session metadata, and object events on every call; `potential_cases` then re-queries Agent nodes and anchor events. Those 5 queries do not depend on the version, yet they repeat once per version; `_analyses` already fetched the window cases once at the top and never passes them down.
5. The `match_by_name` branch in `_analyse_target` decides the row count: on goes through `_name_matched_version` and produces 1 row; off goes through `_build_version_labels` and produces 17 rows from observed body hashes and historical report versions. Per-version repeated loading is therefore amplified only when name matching is off.
6. Version resolution has a second independent path: `_resolve_version` wraps each version in `OVERVIEW_RESOLVE_TIMEOUT_SECONDS=2.0`; `TargetContentResolver` caches only successes, `SubprocessGitContent._ensure_commit` still refreshes a reusable cache over the network, and `TargetOverviewService._failed_versions` only remembers a failure for 30 seconds. A bare ref is therefore retried after every 30-second expiry and reliably consumes 2 seconds; the 17 digest versions never trigger content reads, so the detail time does not change.
7. Call-count estimate: one full `_analyses` issues 3 target-level queries per target plus `5 x version count` matcher queries; the list, trend, and potential-case reads each run a full aggregation (17+2+1 = 20 versions) and detail runs another 17, about 400 SQL queries per page load, most of them repeated reads of the same window snapshot.

### Root causes

- **Root cause 1 (primary)**: every version reloads the same matcher inputs. Window cases, Sessions, object events, Agents, and anchors could be read once per aggregation and filtered per version in memory; instead the code issues `version count x 5` queries and `version count x case count` evaluations, and the `facts` already loaded by `_analyses` are not reused.
- **Root cause 2 (amplifier)**: the tab's 4 read endpoints each call a complete `_analyses` and the server has no request-level coalescing or single-flight; detail also depends on the list result and is sent serially. The same workspace and window are fully computed 4 times, and in one process those computations contend for the event loop and database connections, so the four computations pile up and the tab wall time reaches about 2-3 times a single request.
- **Root cause 3 (link to name matching)**: with `matchByName=false` the version rows equal all observed body hashes (17 here); with `matchByName=true` they fold into 1 row. The cost of root causes 1 and 2 is proportional to version rows, so more targets with name matching off and more body changes make the page slower.
- **Root cause 4 (the fixed 2 seconds of "sometimes")**: a bare-ref version that exceeds the overview's 2-second budget is treated as a failure, and the failure is cached for only 30 seconds; because the success cache does not cover failures and the next attempt still refreshes target content over the network, the first request after every expiry waits 2 seconds again. In hash mode this also silently marks the version unresolved, so the version contributes no matcher-associated Sessions (only cases hit by historical report aliases); name mode falls back to name-based association instead.
- **Root cause 5 (incidental waste)**: the detail card shows only the newest 5 versions by default (`versionLimit=5`), but `_analyses` first computes every version and slices afterwards; when a workspace has more than 50 targets, paging in `listAllOverviewTargets` repeats the full aggregation once per page.

### Solution

- **S1 Batch the matcher snapshot (root cause 1)**: add an explicit "load once, evaluate per version" interface to the shared `PotentialMatcher`. One load captures window cases, Session metadata, object events, Agent nodes, and anchor events; `associated_sessions` and `potential_cases` keep their current signatures as compatibility wrappers that internally use the same loader. The overview's `_analyse_target` loads once per member, then filters by each version's `observed_revisions` and evaluates in memory; the name-matching switch, candidate policy, and trigger ordering stay in the shared matcher.
- **S2 One aggregation shared by four reads (root cause 2)**: cache the `_analyses` result inside `TargetOverviewService` under `(workspace_id, window bounds, enabled target set and its configuration fingerprint)` and use single-flight so concurrent requests await the same Future; the TTL is a short value on the order of the front-end `staleTime` and acts only as a safety net, while target configuration changes, bad-case ingestion, and attribution writes invalidate explicitly. The list, trend, potential-case, and detail reads then share one computation; requests with different windows or target filters still get their own keys and the contract is unchanged.
- **S3 Trim detail to the requested versions (root cause 5)**: detail first builds version labels only (cheap, no matcher), then evaluates only the explicit `versions[]` or the newest `versionLimit` versions; `versionLimit=0` still means all. The list and trend keep covering every version, so semantics do not change.
- **S4 Budget version resolution (root cause 4)**: deduplicate resolution by `(repo, sub_dir, version)` within one aggregation; the overview uses one total budget per target instead of 2 seconds per version so the budget does not grow linearly with versions; a failure is remembered for at least one page visit instead of being repaid every 30 seconds; identities already carrying `digest:`, `tag:`, or `provider:` skip content reads, and a reusable cache is not refreshed over the network unconditionally. The preview 20-second limit (see #391) is out of scope for this issue.
- **Generality boundary**: batching lives in the shared matcher rather than an overview-private branch, so the launch wizard, run preparation, and other callers can adopt the same snapshot interface incrementally without behavior changes; cache keys derive from analysis inputs and are not hard-coded to the tab; both name-matching modes use the same path; no version-filter shortcut exists only for the overview.

## Implementation steps

1. Add snapshot loading and snapshot-based evaluation to `PotentialMatcher` and keep the existing public methods as compatibility wrappers; add unit tests proving the snapshot path and the per-call loading path return identical results for name matching on/off, multi-member, and knowledge cases.
2. Refactor `TargetOverviewService._analyse_target` so each member loads one snapshot, reuses the `facts` fetched by `_analyses`, and performs association and potential evaluation per version in memory; keep `TargetAnalysis` fields and ordering unchanged.
3. Add a single-flight, short-TTL `_analyses` cache to `TargetOverviewService` and wire invalidation into target configuration, bad-case ingestion, and attribution writes; add concurrency-coalescing and invalidation tests.
4. Push the detail's requested version scope down into evaluation and add tests for the default 5, explicit `versions[]`, and `versionLimit=0` paths, confirming `stats` and `byVersion` stay unchanged.
5. Tighten version resolution: deduplicate within one aggregation, budget per target, remember failures for the page visit, and avoid unconditional network refreshes for reusable caches; add timeout and failure-path tests with fake resolvers and content sources, without touching the preview 20-second constant.
6. Add counting-repository tests asserting that window-case, Session, event, Agent, and anchor loads grow with the number of targets only, not versions, and that 4 concurrent endpoint requests trigger one aggregation; re-measure at the production data volume and record wall time and query counts.
7. Add an Agent Note recording the production evidence, the snapshot and cache trade-offs, the invalidation scope, and residual risks; run the gates and open a PR whose title carries `(#N)`.

## Dependencies and boundary

- Dependencies: none. #391 already records that preview cold clones can hit the 20-second limit; this issue only adds a total budget and a cache on the overview side and changes neither that limit nor the launch wizard copy.
- Delivery boundary: code changes stay in `apps/api/**` and `.agents/**`, and the review document lands in `plans/**` per [docs/review.md](../../../docs/review.en.md); no OpenAPI, front-end, database structure, or overview response field changes. If an extra response field (for example an unresolved-version count) turns out to be necessary, open a separate issue instead of bundling it here.

## Verification

```sh
pnpm test:api -- tests/m11-03-target-overview tests/m10-02-potential-matcher
pnpm test:api:serial -- tests/m11-03-target-overview
pnpm typecheck:api
pnpm lint:api
pnpm verify:flow
```

- Counting assertion: the number of matcher input loads in one `_analyses` is independent of version count, and 4 concurrent endpoint requests over the same window trigger one load (single-flight hit).
- Equivalence assertion: list, trend, case, and detail responses for name matching on/off, multi-member, and knowledge scenarios are identical to the pre-change fixtures; results after cache invalidation equal results with the cache disabled.
- Production re-measurement: at the same data volume the tab wall time is under 1 second; the first request after 30 seconds idle no longer adds a fixed 2 seconds; the time difference between the 17-version and 1-version targets shrinks to a constant factor rather than the version-count factor.
- Contract assertion: `pnpm contract:check` shows no diff; no front-end build or visual comparison is involved.

## Acceptance

- Root causes 1 and 2 are removed: database queries and matcher loads grow with the number of targets only; the 4 target read endpoints share one aggregation instead of recomputing it.
- The performance target is met: at the current data volume first paint is under 1 second and there is no fixed 2-second spike after 30 seconds idle; name matching off no longer produces a 17x amplification.
- Behavior is unchanged: name matching on/off, hash mode, multi-member, and knowledge results match the previous behavior; candidate policy, three-state definitions, and trigger ordering do not change.
- Version resolution: resolution is deduplicated within one aggregation and failures are not repaid every 30 seconds; unresolved versions still associate by name in name mode and keep their current visible behavior in hash mode.
- Tests and gates: unit tests cover snapshot equivalence, cache single-flight and invalidation, detail version trimming, and the resolution budget; `pnpm test:api`, `pnpm typecheck:api`, `pnpm lint:api`, `pnpm verify:flow`, and `pnpm contract:check` are green; an Agent Note records the production re-measurement.

## Gates and CI

- `pnpm verify:flow`: validates the issue and PR title `(#N)`, scope coverage, and flow state.
- `pnpm lint:api`, `pnpm typecheck:api`, `pnpm test:api`: the regular API lane; database cases also run `pnpm test:api:serial` or `pnpm test:db` per repository convention.
- `pnpm contract:check`: this issue does not change OpenAPI, so no diff is expected; a diff means the implementation went out of scope and must be reverted rather than refreshing the snapshot.
- `pnpm test:e2e -- --pattern overview`: required only if the implementation unexpectedly changes user-visible behavior; a backend-only performance fix does not treat it as a precondition.

## Non-goals

- No change to object association, potential matching, candidate policy, trigger ordering, or the meaning of the name-matching switch.
- No new or changed API contract, front-end page, database table structure, or overview response field.
- No change to the #391 preview 20-second timeout or to the launch wizard's loading and error interaction.
- No global HTTP cache, CDN, cross-workspace shared cache, or persisted aggregation result.
- No migration, backfill, or recomputation of historical versions and attribution reports.
- No incidental optimization of unrelated summary, sources, or other overview endpoints; they are outside this issue's acceptance scope.
