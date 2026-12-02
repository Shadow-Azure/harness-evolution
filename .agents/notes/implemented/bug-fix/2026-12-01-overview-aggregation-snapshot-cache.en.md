# Agent Note: overview aggregation loads one snapshot per member and single-flights a short cache

Status: implemented

English | [中文](2026-12-01-overview-aggregation-snapshot-cache.md)

## Problem

The production "evolution targets" overview tab consistently took about 2 seconds with 3 enabled targets, 28 Sessions, 46 potential rows, and 24 attributed rows. Re-measurement showed the cost grew almost linearly with the number of version rows: the trend endpoint took 0.74–0.80 s for a 17-version target, 0.13–0.27 s for a 2-version target, and 0.10–0.12 s for a 1-version target. The data volume is not the cause; the same window inputs are loaded once per version. `TargetOverviewService._analyse_target` calls the shared matcher for every version, and each call re-queries window cases, Sessions, object events, Agent nodes, and anchor events — about `5 × versions` queries per aggregation. The tab's four read endpoints each recompute the whole aggregation, and the detail request also waits for the list response before it starts.

Version resolution has a second, independent cost: a bare ref is read under a 2-second budget and a timeout is treated as a failure cached for only 30 seconds. The first request after 30 seconds idle therefore refreshes over the network again and consistently waits an extra 2 seconds. With `matchByName=false` the version rows equal every observed body hash, so the cost is multiplied directly by the number of version rows.

## Decision

- Add `MatcherSnapshot` and an explicit two-stage API to `PotentialMatcher`: `load_snapshot` loads window cases, Session metadata, object events, Agent nodes, and anchor events once; `associated_sessions_from` and `potential_cases_from` filter by `observed_revisions` and evaluate only in memory. The existing `associated_sessions` / `potential_cases` signatures remain as compatibility wrappers that use the same loader.
- The overview's `_analyse_target` loads one snapshot per member and reuses it across versions. Name matching on and off both use this path; the shared matcher still owns candidate policy, the three-state vocabulary, and trigger ordering.
- Add a short cache and single-flight to `TargetOverviewService`, keyed by `(workspace, window boundaries, enabled target set and config fingerprint)`. Concurrent requests wait on one Future, so the object list, trend, potential cases, and detail share one computation. The 30-second TTL is the same order of magnitude as the frontend `staleTime`.
- Add a `TargetOverviewInvalidator` generation signal. Target configuration writes, bad-case reports, and attribution writes bump the same generation, and the service drops stale entries on its next read. Requests for different workspaces never share a key.
- When no shared aggregation is available, detail first builds version identities (cheap) and calls the matcher only for `versions[]` or the newest `versionLimit` versions; `versionLimit=0` still means all versions. The list and trend still cover every version.
- Within one aggregation, version resolution is single-flighted by `(object_type, repo_url, sub_dir, version)`. The overview uses one total budget per target instead of 2 seconds per version, the failure cache rises from 30 to 60 seconds, `digest:` / `tag:` / `provider:` identities return directly without entering content resolution, and `SubprocessGitContent` gains a configurable freshness window so a just-refreshed reusable cache is not fetched unconditionally.
- The overview still loads the window cases once for `facts_by_id`. Each member snapshot loads its own window inputs; that is the boundary between fixing "once per version" and "once per member".

## Alternatives considered

- **Only extend the cache TTL**: hides the symptom without reducing one computation, and makes it more likely to serve stale data after a window or configuration change.
- **Filter by version only in an overview-private branch**: the wizard, run preparation, and background binding would keep loading repeatedly, and the problem would reappear through another entry point; batching belongs in the shared matcher so every caller can reuse it.
- **Keep a 2-second budget per version**: budgets add up linearly, so 17 versions can still accumulate 34 seconds; one total budget per target caps it.
- **Make the failure cache unbounded**: in hash mode an unresolved version would stop contributing associated Sessions for a long time, silently changing the three-state vocabulary; 60 seconds already covers one page stay.
- **Share the aggregation cache across processes**: that needs a new persistence and invalidation protocol, beyond this issue's delivery boundary, and turns an in-process single-flight problem into a distributed consistency problem.
- **Let detail reuse the full result without version trimming**: the fourth endpoint would repeat every version on the cold path; the cold path trims to the selection, while the warm path still shares one aggregation.
- **Give `SubprocessGitContent` a default refresh interval**: preview and launch share the same content source, so a default behavior change would spread to callers that were not evaluated; expose an explicit parameter and enable the 30-second window only in `main.py`.

## Consequences

- The cache is in-process and application-scoped: each worker holds its own entries, and write invalidation only covers the current process; the 30-second TTL remains the cross-process safety net.
- Attribution invalidation is coarse-grained (one write clears every window entry in this process). Writes are infrequent, trading that for a simple implementation that cannot miss an invalidation.
- A version read that times out inside an aggregation is not cancelled with the request: it keeps one resolution slot, clears any failure entry if it later succeeds, and leaves the 60-second failure cache in place when it fails.
- The first cold request can still spend up to 2 seconds of resolution budget on one target; this issue does not change the preview 20-second cap from #391 and does not pre-warm in the background.
- No OpenAPI, frontend interaction, or database structure is added or changed; `pnpm contract:check` is expected to show no diff. Production wall-clock re-measurement at the same data volume was not performed in this execution environment (no production administrator credentials); this PR records counting tests and local timing bounds, and the production measurement must follow after merge.
