# Agent Note: Separate the cluster waiting state from an empty result

Status: implemented

English | [中文](2026-12-02-cluster-waiting-state.md)

## Problem

While Step 5 of a self-evolution run detail is clustering and no cluster exists yet, it shows only the sentence "当前运行还没有生成问题簇" ("the current run has not generated any problem cluster"), together with statistics of 0 clusters, 0 source bad cases, 0% average confidence, and 0.0 maximum severity. The prototype goes further and collapses "running" and "clustering finished with no conclusion" into the same dashed box saying "没有可聚类的归因结论". Users cannot tell whether the background is still working, which stage it is in, or what will appear when clustering finishes, and cannot distinguish running, paused, blocked, and a genuinely empty result; they read normal waiting as a freeze. A separate problem is that the Step 5 step query is not refetched as the run snapshot advances, so after clustering completes the page can keep showing the old empty data.

## Decision

The Step 5 empty states split into six run facts: running, paused, pause-requested, blocked, unreached, and empty result, plus failed (which keeps the existing error block). Running and paused/pause-requested share one waiting panel: a status head (pulse or pause icon, title, one-sentence explanation, status badge), an overall run progress bar, a three-stage checklist (attribution conclusions ready with their count → cluster by root cause → compute severity and order), two cluster skeletons, and a note that clustering continues in the background and refreshes automatically, with actions to view the execution log and refresh. Pausing stops the skeleton shimmer, an empty result becomes a neutral "聚类完成，没有生成问题簇" with actions back to Step 4 or to the log, and failure no longer shares the waiting shape.

The panel consumes only existing facts: `run.status`, `run.controlState`, `run.progress` (overall progress and stage copy), step status, and the Step 4 attribution row count. It never invents clustering sub-progress and adds no API field or contract. The production implementation also invalidates the Step 5 step query as the run advances, so clusters appear without a manual refresh. The prototype uses `demo=clustering` to put the same run into progress=4 with empty clusters, and "advance one turn" puts the parked clusters back to demonstrate waiting becoming a result.

## Alternatives considered

Only improve the copy and keep the single dashed box: still no progress, stages, or result shape, so the user still stares at a blank area. Fill the card with a perpetual spinner: it says "something is moving" but not what is happening or what comes next, and it does not separate an empty result. Fake clustering sub-progress with a frontend timer: it drifts from the real backend state and creates a new false expectation. Move the waiting message to a global banner at the top of the page: the Step 5 card stays blank and the message detaches from the current stepper step. Poll whenever Step 5 opens: wasted requests while paused or blocked, and it is still less accurate than one invalidation driven by the run snapshot advancing.

## Consequences

The implementation landed: `RunStepContent` passes the run into `StepClusters`, the attribution count reads the Step 4 rows and falls back to `run.stats.attributed`; the Step 5 step query refetches as the run snapshot advances and is invalidated on SSE `run.progress`/`run.completed`, so clusters appear without a manual reload. The state machine keeps the prototype precedence with the zero-result check ahead of interruption, so a finished clustering step is never overwritten by a run-level state; `interrupted` joins the frozen family as a prototype-unmodeled extension, and the blocked/interrupted footer omits the auto-refresh promise; the cluster preview passes no run and keeps the historical one-line empty card. Component tests cover the states and the empty result, and E2E covers clusters appearing after the waiting state advances. The visuals reuse existing tokens and card structure and change no clustering algorithm, severity formula, API, contract, or SSE. The prototype waiting state is the design baseline; production is re-checked with screenshots in the same viewport. If the backend later exposes clustering sub-stages, only the three-stage checklist's data source changes.
