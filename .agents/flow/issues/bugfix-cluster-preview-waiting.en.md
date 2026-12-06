This is by an automated agent, not a human.

# Cluster-only page adopts the full self-evolution detail layout with five steps

English | [中文](bugfix-cluster-preview-waiting.md)

```yaml flow
kind: issue
id: bugfix-120
milestone: bugfix
depends: []
priority: P2
status: in-progress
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

On 2026-12-06 the production cluster-only page was `status=preparing` at step 4/5, 对象归因中, and showed only the page header, the mode note and one status line; everything below was blank. The user screenshot and a reproduction are included below. The user then clarified the design direction: the cluster-only page should match the full self-evolution detail, with the only difference being five steps instead of seven.

The current V2 prototype only has the seven-step full self-evolution detail (`plans/ui-prototype-v2/harness-evolution.html`) and no cluster-only page; the production `ClusterPreview.vue` is a separate simplified page that does not match run detail. The V2 prototype now adds the five-step cluster-only detail in this issue's prototype PR, and the production implementation will follow.

## Goals

- Add the cluster-only detail to the V2 prototype by reusing the run-detail header, target/input panel, stepper and step content, keeping only the first five steps (选择范围, Session 关联, 潜在 bad case, 对象归因, 聚类与严重度) and dropping iteration and final evaluation.
- Use the「仅聚类」status badge and the「五步详情」tab in the cluster-only header; do not show the workspace block (branch / push / eval).
- Keep a compact neutral mode note and「以这批问题启动自进化 →」below the header; disable it until clustering completes, then create a full run with the same object, version, window and policy.
- Show the cluster-only state, `第 X/5 步` progress and cluster count on the run-list card; the completed tail reads「聚类完成 · N 个簇 · 未执行 patch / 评测迭代」.
- Show attribution at step 4 and reuse `cluster-waiting` at step 5: progress, three-stage checklist and cluster skeletons while waiting, cluster list when done; never fake sub-progress.
- Implement the production `ClusterPreview.vue` with the same five-step design, replacing the current page that renders only one status line until `completed`; keep the input summary and cluster list after completion.

## Design authority

- [08 §11 Cluster-only page](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/08-frontend-implementation.md#11-仅聚类页pagesevolutionclusterpreviewvue): input summary, cluster list, status area and page-scroll contract.
- [08 §10.1 Run detail structure](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/08-frontend-implementation.md#101-结构): header, target/input panel, stepper and step content.
- [08 §10.2 Live progress](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/08-frontend-implementation.md#102-交互): polling/SSE contract for `run.progress`; the page must not fake background progress.
- [V2 prototype run detail](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/harness-evolution.html): the seven-step full self-evolution detail that the cluster-only page reuses with five steps.
- [V2 prototype cluster-only five-step detail](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/harness-evolution.html): the `mode=cluster_only` page added by this issue.
- [#722](https://github.com/Shadow-Azure/harness-evolution/issues/722): step-5 cluster waiting state and its component.
- [#674](https://github.com/Shadow-Azure/harness-evolution/issues/674): existing decision on cluster-only top alignment and a single status area.

## Prototype before and after

Same 1500×900 CSS viewport, 2× DPR, light theme; prototypes use synthetic fixtures. Before is the main prototype's seven-step full self-evolution detail (example run `EV-20261110-10`); after is the new five-step cluster-only detail (example run `EV-20261206-01`).

| Before · full self-evolution seven-step detail | After · cluster-only five-step detail |
| --- | --- |
| [![Before: full self-evolution seven-step detail](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-5-step-prototype-20261206/before-full-7-step.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-5-step-prototype-20261206/before-full-7-step.png) | [![After: cluster-only five-step detail](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-5-step-prototype-20261206/after-cluster-5-step.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-5-step-prototype-20261206/after-cluster-5-step.png) |

After · cluster waiting state (same five-step page, step 5; `clusterwait=1`):

[![After: cluster-only five-step detail showing progress, three-stage checklist and cluster skeletons while waiting](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-5-step-prototype-20261206/waiting-cluster-card.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-5-step-prototype-20261206/waiting-cluster-card.png)

Prototype changes: add the `mode=cluster_only` run and run-list card, the five-step stepper, the cluster-only mode note and launch CTA, mode-scoped step indexes and content, and reuse of the waiting state; design notes are in `plans/ui-prototype-v2/design-v2.md` §7.7 and the capture script is `plans/ui-prototype-v2/evidence/cluster-only-5-step/capture.mjs`.

## Production evidence

Production reproduction (step 4/5, 对象归因中…) and the user screenshot: there are no cards below the status area; the input summary and cluster list are rendered only after `status=completed`.

| Production · reproduction | Production · user screenshot |
| --- | --- |
| [![Production reproduction: cluster-only page with one status line and the rest blank](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/production-waiting.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/production-waiting.png) | [![Production state: cluster-only page with one status line and the rest blank](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/user-production.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/user-production.png) |

## Implementation

- Prototype (this issue's prototype PR): add the `mode=cluster_only` run and run-list card; make `evStepper` render only five steps in this mode; add the「五步详情」tab and mode note/CTA to the header; render five-step content in `evDetailSteps`; reuse `cluster-waiting` at step 5; sync `design-v2.md` §7.7 and the capture script.
- Production `ClusterPreview.vue`: stop gating the whole body on `completed`; render the five-step detail or waiting state from `run.status`, read the input summary from `run.stats`, and pass `run` and `attributedCount` to `StepClusters` at the cluster stage to reuse its `cluster-waiting`.
- Data loading: read `steps/range`, `steps/attribution` and `steps/clusters` by step status, or widen `useEvolutionRunStep`'s `enabled`; do not change the API, contract or SSE.
- Tests and docs: add `ClusterPreview` five-step/waiting-state component tests and a focused E2E; sync 08 §11 and an Agent Note recording the five-step reuse, mode note and CTA boundaries.

## Implementation steps

1. Prototype PR: add the cluster-only five-step detail, list card, mode note/CTA and waiting state, plus design notes and the capture script; run `pnpm lint:docs` and `pnpm verify:flow`.
2. Production PR: first add `ClusterPreview` five-step/waiting-state assertions, then change the page and step loading, reusing `StepClusters`' waiting state.
3. Production verification: five-step detail and input summary visible while waiting, cluster cards appear after completion, pause/resume copy correct, no horizontal overflow on narrow screens.
4. Capture same-viewport Before/After screenshots and sync design docs, the Agent Note and flow status.

## Dependencies and boundary

- Dependencies: none blocking; reuses #722's waiting component and #674's page layout.
- Delivery boundary: the prototype PR only changes the prototype, design notes, evidence script and flow files; the production PR only changes the cluster-only page, necessary step loading, related tests and docs; do not change the clustering algorithm, severity formula, API, contract, SSE, database or run state machine.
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

- Prototype: `capture.mjs` produces before, after and waiting images at 1500×900, 2× DPR; browser review covers the five-step stepper, mode note, CTA disabled/enabled and waiting-state switch.
- Production: component tests cover preparing, running, paused, pause_requested, blocked, interrupted, completed and 0 clusters; the waiting state never shows fabricated progress.
- E2E covers: five-step detail and input summary visible while preparing; cluster cards appear after completion without a manual refresh; waiting copy and skeletons freeze after pause.

## Acceptance

- The cluster-only page and the full self-evolution detail use the same header, target/input panel, stepper and step content; cluster-only has five steps and full self-evolution has seven.
- The cluster-only header shows the「仅聚类」state and「五步详情」; the workspace block is hidden; the mode note and CTA position and disabled rules match the design.
- Step 4 shows attribution; step 5 shows progress, three-stage checklist and skeletons while waiting and the cluster list when done; no fabricated sub-progress.
- The run-list card shows the cluster-only state, `第 X/5 步` progress and cluster count; the completed tail reads「聚类完成 · N 个簇 · 未执行 patch / 评测迭代」.
- Production keeps the input summary and cluster list after completion and refreshes automatically; no horizontal overflow on narrow screens; Before/After screenshots use the same scenario, viewport and theme.

## Gates and CI

- Prototype PR: `pnpm lint:docs`, `pnpm verify:flow`, the browser capture script and a prototype smoke test.
- Production PR: `pnpm test:web` cases for the cluster-only page and step components.
- `pnpm typecheck:web`, `pnpm lint:web`, `pnpm verify:web-style`.
- `pnpm test:e2e -- --pattern cluster`.
- Merged by the maintainer after GitHub CI passes.

## Non-goals

- Do not change the clustering algorithm, similarity threshold, severity formula or degradation policy.
- Do not add API fields, contract changes, SSE events or persisted state.
- Do not reorder run detail, the evolution list or other steps, and do not change the global shell.
- Do not change production `apps/web` in the prototype PR; the production implementation is a separate PR.
- Do not hide waiting behind fake progress, fixed heights or hidden information.
