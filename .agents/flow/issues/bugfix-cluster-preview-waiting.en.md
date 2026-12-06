This is by an automated agent, not a human.

# Cluster-only preview goes blank during attribution instead of showing the run-detail waiting state

English | [中文](bugfix-cluster-preview-waiting.md)

```yaml flow
kind: issue
id: bugfix-120
milestone: bugfix
depends: []
priority: P2
status: backlog
scope:
  - apps/web/**
  - plans/**
  - tests/e2e/**
  - .agents/flow/**
  - .agents/notes/**
adr: []
github:
  number: 842
  url: https://github.com/Shadow-Azure/harness-evolution/issues/842
```

## Background

On 2026-12-06 a `mode=cluster_only` run was started in the production workspace OpenSpec-cn_SWE-bench for two members (agent:code-generator and skill:codespec-subagent-driven-development). While the run was `status=preparing` at 60% progress (step 4/5, 对象归因中…), the cluster-only page showed only the page header, the compact mode note and one status line; everything below was blank. The input summary, current-step content and cluster list were all absent. A user seeing a blank page during preparation can easily read it as stuck.

Comparing with the V2 prototypes shows this is not a one-off "results failed to render" problem:

- The `plans/14-15-ui-prototype` cluster-only result page (`plans/14-15-ui-prototype/evolution.html#/cluster`) has an input summary and a cluster list, but only models the completed state, not a waiting state.
- The current V2 prototype (`plans/ui-prototype-v2/harness-evolution.html`) has no standalone cluster-only page; its run detail shows the attribution content at step 4 and a `cluster-waiting` state at step 5 (#722), including progress, a three-stage checklist, cluster skeletons and log/refresh actions.
- Production `ClusterPreview.vue` gates the input summary, cluster list and step queries on `status=completed`; during preparation/attribution/cluster waiting there is no equivalent content, only the `progress.stageLabel` line. That single status area came from #674 to avoid a duplicate preparation card; the user reports that it still looks stuck during several minutes of preparation and does not say what the backend is doing.

## Goals

- While `preparing` / `running`, the cluster-only page shows the same waiting information as run detail: an input summary (linked Sessions, bad-case reports, potential bad cases, current cluster count) and the current-step waiting state, instead of a blank page.
- Make the waiting state stage-aware: step 4 explains attribution in progress; step 5 reuses the `cluster-waiting` progress, three-stage checklist and cluster skeletons; running, paused, pause-requested, blocked, interrupted, failed and zero-result remain distinguishable.
- Do not fake sub-progress; consume only `run.progress`, `run.status`, `run.controlState`, step status and the step-4 attribution count.
- Keep #674's top-aligned layout, page scrolling, single status area and compact mode note; keep showing the input summary + cluster list after completion, with automatic refresh.

## Design authority

- [08 §11 Cluster-only page](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/08-frontend-implementation.md#11-仅聚类页pagesevolutionclusterpreviewvue): input summary, cluster list, status area and page-scroll contract.
- [08 §10.1 Run detail structure](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/08-frontend-implementation.md#101-结构): content hierarchy and waiting states for steps 4/5.
- [08 §10.2 Live progress](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/08-frontend-implementation.md#102-交互): polling/SSE contract for `run.progress`; the page must not fake background progress.
- [Earlier merged prototype's cluster-only result page](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/14-15-ui-prototype/evolution.html): visual baseline for the completed input summary and cluster list.
- [V2 prototype run detail](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/harness-evolution.html): information structure of the `demo=clustering` `cluster-waiting` state.
- [#722](https://github.com/Shadow-Azure/harness-evolution/issues/722): step-5 cluster waiting state already implemented; this issue reuses it rather than rebuilding it.

## Prototype and production evidence

Same 1408×788 CSS viewport, 2× DPR, light theme; production is a real run, prototypes use synthetic fixtures.

| V2 prototype · step 4 attribution (production's step 4/5) | V2 prototype · step 5 cluster waiting |
| --- | --- |
| [![V2 prototype step 4 attribution: stat strip, member distribution and source-case result table](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/v2-step4-active.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/v2-step4-active.png) | [![V2 prototype step 5 waiting: 67% run progress, three-stage checklist, cluster skeletons and refresh action](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/v2-cluster-waiting.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/v2-cluster-waiting.png) |

| Earlier merged prototype · cluster-only completed | Production · reproduction (step 4/5, 对象归因中…) |
| --- | --- |
| [![Earlier merged prototype cluster-only completed: input summary and severity-sorted cluster cards](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/v2-cluster-only.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/v2-cluster-only.png) | [![Production reproduction: cluster-only page with one status line and the rest blank](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/production-waiting.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/production-waiting.png) |

Production state (screenshot provided by the user, same run and stage):

[![Production state: cluster-only page with one status line and the rest blank](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/user-production.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/user-production.png)

The production screenshots show no cards after the status area; the input summary and cluster list are rendered only after `status=completed`, so the whole preparation phase is left blank. The V2 prototype has explicit progress and content structure for the corresponding steps, so the two do not match.

## Implementation

- `apps/web/src/pages/evolution/ClusterPreview.vue`: replace the "render the whole body only after completed" gate with state-driven rendering; during `preparing` / `running`, render the input summary from `run.stats` and the range condition (cluster count may be 0), and put the waiting state in the same 1720px content column.
- Step 5: pass `run` and `attributedCount` to `StepClusters` and reuse its `cluster-waiting` branch; step 4: reuse the run-detail attribution step content, or at least show an attribution-in-progress summary (potential cases, done/attributing, failed), without duplicating a second waiting component.
- Data loading: widen `useEvolutionRunStep`'s `enabled` from `completed` to the steps readable during preparation/running (range / attribution), or load by step status; do not change the API, contract or SSE.
- Tests and docs: add `ClusterPreview` waiting-state component tests and a focused E2E; update 08 §11's waiting-state contract and add an Agent Note recording why waiting content returns after #674.

## Implementation steps

1. First add `ClusterPreview` waiting-state assertions with synthetic run data, covering preparing, running, paused, pause_requested, blocked, interrupted, completed and 0 clusters.
2. Adjust the `completed` gate and step-query `enabled`, render the input summary and current-step waiting state; reuse `StepClusters`'s `cluster-waiting` at step 5.
3. Smoke-test: progress and input summary visible while waiting, cluster cards appear automatically after completion, pause/resume copy is correct, no horizontal overflow on narrow screens.
4. Capture same-viewport Before/After screenshots, update design docs and the Agent Note, and run focused unit tests, typecheck, lint, style, E2E and flow gates.

## Dependencies and boundary

- Dependencies: none blocking; reuses #722's waiting component and #674's page layout.
- Delivery boundary: only the cluster-only page, the necessary step loading, related tests and docs; do not change the clustering algorithm, severity formula, API, contract, SSE, database or run state machine.
- Do not restore the duplicate preparation card removed by #674; keep production screenshots and run information in issue / PR evidence only, not committed as images to the repository.

## Verification

```sh
pnpm --filter @harness/web exec vitest run src/pages/evolution/ClusterPreview.test.ts
pnpm --filter @harness/web exec vitest run src/pages/evolution/components
pnpm typecheck:web
pnpm lint:web
pnpm verify:web-style
pnpm test:e2e -- --pattern cluster
pnpm verify:flow
```

- Component tests cover preparing, running, paused, pause_requested, blocked, interrupted, completed and 0 clusters; the waiting state never shows fabricated progress.
- E2E covers: input summary and waiting state visible while preparing; cluster cards appear after completion without a manual refresh; waiting copy and skeletons freeze after pause.
- Screenshots at 1408×788, 2× DPR match the V2 prototype information structure; no horizontal overflow, and page scrolling reaches the last cluster.

## Acceptance

- While `preparing` / `running`, the cluster-only page shows the input summary and a readable waiting state, no longer a blank page; the waiting state matches the V2 prototype `cluster-waiting` information structure.
- Running, paused, pause-requested, blocked, interrupted, zero-result and failed are distinguishable; zero-result is not written as waiting.
- After completion the input summary + cluster list still show; clustering completion refreshes automatically without re-entering the page.
- #674's top alignment, page scrolling, single status area and compact mode note are preserved; no horizontal overflow on narrow screens.
- Before/After screenshots use the same scenario, viewport and theme; production and V2 prototype comparison is clear.

## Gates and CI

- `pnpm test:web` for the cluster-only page and step-component cases.
- `pnpm typecheck:web`, `pnpm lint:web`, `pnpm verify:web-style`.
- `pnpm test:e2e -- --pattern cluster`.
- `pnpm verify:flow`, `pnpm lint:docs`.
- Merged by the maintainer after GitHub CI passes.

## Non-goals

- Do not change the clustering algorithm, similarity threshold, severity formula or degradation policy.
- Do not add API fields, contract changes, SSE events or persisted state.
- Do not reorder run detail, the evolution list or other steps, and do not change the global shell.
- Do not hide waiting behind fake progress, fixed heights or hidden information.
