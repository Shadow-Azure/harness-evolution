# Step 5 cluster waiting state: show run progress and expected output instead of a blank panel

English | [中文](bugfix-cluster-waiting-state-ux.md)

```yaml flow
kind: issue
id: bugfix-90
milestone: bugfix
depends: []
priority: P2
status: ready
scope:
  - plans/ui-prototype-v2/**
  - apps/web/**
  - tests/e2e/**
  - .agents/flow/**
  - .agents/notes/**
adr:
  - ../../notes/implemented/feature/2026-12-02-cluster-waiting-state.md
github:
  number: 722
  url: https://github.com/Shadow-Azure/harness-evolution/issues/722
```

## Background

In production, while a self-evolution run has reached Step 5 (clusters and severity) but no cluster exists yet, the whole step card shows only the sentence "当前运行还没有生成问题簇" ("the current run has not generated any problem cluster"). The page does not say that the run is still working, which stage it is in, or what will appear when clustering finishes, and it does not distinguish running, paused, blocked, and genuinely empty results. A blank card that does not change for a long time looks frozen, so users refresh or re-enter the page.

The current V2 prototype does not model this intermediate state: when Step 5 is active, `run.clusters` already exists in full; with zero data it renders "没有可聚类的归因结论" ("no attribution conclusion to cluster") plus 0/0/0%/0.0 statistics, sharing one shape with a completed run that has no clusters. On the production side the `waiting` block in `StepClusters.vue` is the same plain dashed box; `RunDetail.vue` only refetches Step 4 attribution when the run snapshot changes, and the Step 5 step query is not refetched as the run advances, so after clustering completes the page can stay on the stale empty state until the user switches steps, refreshes, or re-enters.

## Goals

- Model the Step 5 waiting (running / paused / pause-requested), unreached, empty-result, and failed states separately in the prototype. The waiting state shows status, overall run progress, a three-stage checklist, cluster skeletons, and a note that work continues in the background instead of a single blank line; the implementation PR adds the blocked state to the same status area.
- Use the existing `run.status`, `run.controlState`, `run.progress`, step status, and Step 4 attribution row count for the production implementation of the same information structure, without new API fields or contracts.
- Refetch the Step 5 step query automatically when the run advances to clustering completion, so clusters appear without a manual refresh.
- Provide before and after screenshots with the same scenario, viewport, and theme; this PR only changes the prototype, design notes, issue, and Agent Note, not the implementation.

## Design authority

- [08 §10.1 Structure / §10.2 Interaction](../../../plans/fullstack-design/08-frontend-implementation.md#101-结构): run-detail hierarchy, Step 5 display points, and the default selected step.
- [08 §10.2 Live progress](../../../plans/fullstack-design/08-frontend-implementation.md#102-交互): `run.progress` updates over SSE and polling; the page never invents background progress.
- [V2 design §7.1.1 Cluster waiting state](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/design-v2.md#711-聚类等待态与零结果): how waiting, paused, and empty results divide responsibility.
- [V2 prototype](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/harness-evolution.html): the `demo=clustering` waiting-state demo and `cw-*` components.
- [Agent Note](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/feature/2026-12-02-cluster-waiting-state.en.md): why waiting and empty results are separated, and the rejected options.

## Prototype screenshot comparison

Same V2 prototype, same run (`EV-20261109-01`, progress=4, empty clusters), 1440×1400 CSS viewport, 2× DPR, light theme; the data is a synthetic prototype fixture. Before is the main prototype baseline (`0ab9c3c5`); after is this issue's prototype. Click an image to open it at full size.

| Before (main prototype) | After (this issue's prototype) |
| --- | --- |
| [![Before: 0 clusters, 0% average confidence, and a dashed box with only "no attribution conclusion to cluster"](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-waiting-ux-evidence-20261202/cluster-waiting-before.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-waiting-ux-evidence-20261202/cluster-waiting-before.png) | [![After: 67% run progress, a three-stage attribution → clustering → severity checklist, two cluster skeletons, and log/refresh actions](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-waiting-ux-evidence-20261202/cluster-waiting-after.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-waiting-ux-evidence-20261202/cluster-waiting-after.png) |

The left image is the baseline prototype's zero-cluster shape: every statistic is zero (0/0/0%/0.0), with no run progress, no stage explanation, and no hint of the result's shape; the right image keeps the same header, info panel, and stepper and changes only the step card to the waiting state. Production currently shows "当前运行还没有生成问题簇" in the same place, which is the same kind of blank waiting as the left side of this prototype.

## Implementation

- Prototype (this PR): `plans/ui-prototype-v2/harness-evolution.html` adds the `cluster-waiting` / `cw-*` states and the `demo=clustering` demo entry; `design-v2.md` §7.1.1 records the waiting-state rules; `index.html` gains a demo link. The waiting state never invents clustering sub-progress and only consumes `run.progress`.
- Production implementation (later PR): `RunStepContent.vue` passes `run` to `StepClusters`; when `clusters` is empty and `failure` is absent, `StepClusters` renders running, paused, blocked, unreached, empty-result, and failed states from `run.status`, `run.controlState`, `step.status`, and `run.progress`; the attribution count comes from the Step 4 rows or `run.stats.attributed`.
- Data refresh (later PR): `RunDetail.vue` invalidates the Step 5 step query when the run snapshot advances or when `run.progress` / `run.completed` arrives; the existing Step 4 attribution refetch stays unchanged and the SSE protocol is untouched.
- Tests and boundaries (later PR): component tests cover running / paused / pause-requested / blocked / empty-result / failed and zero clusters, and E2E covers waiting-to-cluster refresh. Keep the existing `degraded`, `failure`, cluster deep-link, and missing-focus behavior.

## Implementation steps

1. Land the prototype states, `design-v2.md` notes, issue, and Agent Note in this PR, and capture before and after screenshots in the same run state.
2. In the implementation PR, add `StepContent.test.ts` state assertions first (running, paused, empty result, failed), then change `StepClusters` rendering.
3. Wire run and step data: `RunStepContent` passes run state and the attribution count, and the component shows overall progress plus the three-stage checklist from `run.progress`.
4. Add Step 5 step-query invalidation and E2E coverage, regress cluster deep links, pause, and failure, and recapture screenshots in the same viewport.

## Dependencies and boundary

- Dependencies: none blocking; the visuals and tests reuse the #674 cluster-preview status area, the #669 empty-state layout, and existing tokens.
- Related: Agent Note `2026-12-02-cluster-waiting-state.md` records the state split and rejected options.
- Boundary: this PR does not touch `apps/**`; the implementation PR only changes the run-detail Step 5, the Step 5 step refetch, and their tests, and does not change the clustering algorithm, severity formula, API, contracts, SSE, or other steps.

## Verification

```sh
python3 -m http.server 4173 --directory plans/ui-prototype-v2
pnpm lint:docs
pnpm verify:docs
pnpm verify:flow
```

- Open `http://127.0.0.1:4173/harness-evolution.html?u=admin&page=evo&demo=clustering`: Step 5 shows 67% run progress, the three-stage checklist, two cluster skeletons, and the "view execution log / refresh" actions; "advance one turn" then reveals three cluster cards with no console error.
- After pausing, the status head reads "聚类已暂停" and the skeletons stop shimmering; with progress 5 and empty clusters it reads "聚类完成，没有生成问题簇".
- `pnpm lint:docs`, `pnpm verify:docs`, and `pnpm verify:flow` pass; both issue screenshots resolve and share the same viewport.

## Acceptance

- The Step 5 waiting state shows run status, overall progress, the three-stage checklist, cluster skeletons, and a background-work note instead of a single blank line.
- Running / paused / pause-requested / blocked / unreached / empty-result / failed are visually and textually distinct; an empty result is not written as waiting, and a paused run no longer shimmers.
- Production Step 5 refetches as the run advances; clusters appear after clustering completes without a manual refresh or re-entry.
- `degraded`, `failure`, cluster deep-link, and missing-focus behavior do not regress, and other steps and page layouts stay unchanged.
- Before and after screenshots share the same scenario, viewport, and theme, and the before side is labelled with the current main prototype baseline.

## Gates and CI

- This PR hits `pnpm lint:docs`, `pnpm verify:docs`, `pnpm verify:flow`, and the CI docs-flow lane; it adds no Web or API tests because it changes no code.
- The implementation PR hits Web unit coverage ≥80%, `pnpm typecheck:web`, `pnpm lint:web`, `pnpm verify:web-style`, and focused E2E.

## Non-goals

- Do not change the clustering algorithm, similarity threshold, severity formula, or fallback policy.
- Do not add API fields, contracts, SSE events, or persisted state.
- Do not change other steps, other page layouts, or the global shell.
- Do not hide waiting behind fake progress, fixed card heights, or missing information.
