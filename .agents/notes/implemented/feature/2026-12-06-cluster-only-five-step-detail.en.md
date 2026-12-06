# Agent Note: Cluster-only page reuses the full run detail with five steps

Status: implemented

English | [中文](2026-12-06-cluster-only-five-step-detail.md)

## Problem

The production cluster-only page was a separate simplified layout: while preparing or during step 4 object attribution, everything below the single status line was blank, and the input summary and cluster list rendered only after `completed`; its header, status area, and information strip were a second design. Users read normal background clustering as a freeze, and one run concept had two layouts and two status vocabularies. The design direction is explicit: cluster-only is the first five steps of the full run detail, not another page.

## Decision

`ClusterPreview.vue` reuses the run detail's header, target-and-input panel, stepper, step content, problem banner, and execution log, truncating `run.steps` to the first five (range, sessions, potential, attribution, clusters); `iteration` / `final` are neither rendered, selectable, nor requested. The contract keeps the seven-step `run.steps`; the page serves only `mode=cluster_only` and unconditionally slices the first five, adding no API field, contract, or SSE event.

The header keeps run-detail status colors: preparing, running · step X/5, paused, blocked, failed, interrupted, with the completed state reading "✓ 已完成 · 仅聚类"; the workspace disclosure is hidden because cluster-only generates no patch, push, or evaluation. Tabs are "五步详情 / 执行日志", and log jumps only target clickable first-five steps. A compact neutral mode note and "以这批问题启动自进化 →" sit below the header; the action is disabled until completion, then creates a full run with the same object, version, window, policy, and cache switch.

To keep the two pages from drifting, the information panel and problem banner are extracted from `RunDetail.vue` into `RunInfoPanel.vue` / `RunProblemBanner.vue` and shared; the stepper, step content, cluster cards, and log keep their existing components. The cluster page requests `steps/range`, `steps/attribution`, and `steps/clusters` according to each step's `clickable` flag, and builds the target-and-input facts from `run.stats` plus the reached steps. Step 5 passes `run` and the step-4 attribution count into `StepClusters`, reusing its waiting, paused, blocked, interrupted, and empty states without inventing clustering sub-progress.

Polling keeps `runDetailRefetchInterval` (15s while active); every `progress.unit` advance invalidates `steps/clusters`, so clusters appear without a manual refresh on completion, immediately when step 5 is already open.

## Alternatives considered

Only add a waiting card to the old page: the status area, information strip, and input summary remain a second layout, so the header and steps stay inconsistent and every future run-detail change forks again. Copy the run-detail panel and banner wholesale into the cluster page: small short-term change, but two templates and two statistics vocabularies to maintain, which is exactly the drift this issue removes. Have the backend return five-step `run.steps` for cluster-only: requires a contract and state-machine change and conflicts with the existing fixed seven-step schema; slicing in the page suffices. Reuse the `RunDetail.vue` route with a query mode: mixes the two routes' back links, log state, and deep-link semantics and enlarges the regression surface. Fake clustering sub-progress with a timer or fixed widths: detaches from backend facts and violates the waiting-state decision not to fabricate progress.

## Consequences

The run detail keeps its DOM and test contract, while the cluster page gains the same header, target-and-input panel, five-step stepper, step content, and problem banner; preparing already shows the input summary and current step, and step-5 waiting shows real run progress, the three-stage checklist, and skeletons. Completed, zero-cluster, paused, blocked, and interrupted land in the shared state machine; narrow viewports keep document scrolling, the page root owns page scrolling, and there is no horizontal overflow. The log tab is part of the full detail, but cluster-only logs use REST paging and refresh without SSE. Sharing the components leaves one implementation of the input statistics. The change touches no clustering algorithm, severity formula, API, contract, SSE, database, or run state machine; before/after screenshots and the prototype comparison go in the PR description, not the repository.
