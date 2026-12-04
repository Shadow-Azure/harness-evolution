# Show attribution report id and problem description in cluster source

English | [中文](bugfix-cluster-source-attribution-report.md)

```yaml flow
kind: issue
id: bugfix-107
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - plans/ui-prototype-v2/**
  - plans/fullstack-design/**
  - apps/api/**
  - apps/web/**
  - packages/contracts/**
  - tests/**
  - .agents/**
adr: []
github:
  number: 786
  url: https://github.com/Shadow-Azure/harness-evolution/issues/786
```

## Background

The step-5 "Clusters and severity" source table shows only bad case ids and titles: the attribution report id and the report's problem description are dropped by the read model. The write side already clusters by attribution report (`probe_cluster_probes.probe_id` points at `probe_reports.probe_id`), while `StepClusterCase` / `_cluster_cases()` projects it as a bad case. The original V2 prototype also showed bad cases; the requester confirmed the table should show the attribution report id and the problem description derived by that report, so the prototype is changed first and production follows the same grain.

## Frontend prototype comparison

| Before · bad case id/title | After · attribution report id + problem description |
| --- | --- |
| ![Before](https://github.com/user-attachments/assets/efe33d15-4502-4430-aa76-373042a0290e) | ![After](https://github.com/user-attachments/assets/1f7fdf8f-22a1-497c-851a-6e84227d5c0d) |

Same run (EV-20261118-07), same 1722×1200 viewport and expansion state; the captures are embedded in this issue/PR as GitHub attachments and are not committed.

## Goals

- In prototype steps 5/6 the source table shows the attribution report id and the report's problem description, while the bad case is only a link; cluster headers and stats become "reports ×N / source attribution reports".
- Production `steps/clusters` / `steps/iteration` exposes `attributionId` and related report fields, and the frontend renders the new prototype; historical runs replay without re-preparing.
- The clustering algorithm, persisted structure and severity formula stay unchanged.

## Design authority

- [06 §5.4/§5.10 cluster ↔ attribution detail](../../../plans/fullstack-design/06-database-design.md): a cluster member is the attribution report.
- [08 step 5 clusters and severity](../../../plans/fullstack-design/08-frontend-implementation.md): source table, report deep links and historical-run replay boundary.
- [V2 design §2.3 and step 5](../../../plans/ui-prototype-v2/design-v2.md): the prototype now uses attribution reports with a bad case link.
- Production run `01M8PKYNKYVHQD8B1K05N8EBP5`: 6 clusters / 19 attributed reports, and the `cases[]` rows also total 19.

## Implementation

- Prototype: in `plans/ui-prototype-v2/harness-evolution.html`, replace `evCaseTable()` with `evClusterReportRows()` / `evClusterReportTable()`; columns become attribution report, report problem description, evolution object/member, category, source bad case and report time; step 6 reuses the same table.
- Production contract: add `attributionId` / `reportRevision` / `sessionId` / `reportCategory` / `reportConclusion` / `reportDescription` / `reportConfidence` to `StepClusterCase`.
- Production projection: `_cluster_cases()` joins `probe_reports` by the cluster's linked `probe_id`, one row per report, and falls back to the case only when a report is missing.
- Frontend: `StepCaseTable` gains the report column and the deep link `badCaseDeepLink(..., 'attr', attributionId, revision)`; section copy and counting are aligned.
- Documentation: `plans/ui-prototype-v2/design-v2.md` is updated; `05` / `06` / `08` follow the production implementation PR.

## Implementation steps

1. The prototype and `design-v2.md` are updated, with before/after captures embedded in this issue and PR.
2. Change the production contract and projection, with API, frontend and contract tests.
3. Replay a historical run to verify without re-preparing it.
4. Update the production design docs and the Agent Note, run the gates and wait for green CI.

## Dependencies and delivery boundary

- Dependencies: none.
- This PR delivers only the prototype, the prototype design note and the issue documents; production implementation is a follow-up PR.
- Do not change the clustering algorithm, the LLM prompt, the severity formula or historical data.

## Verification

```sh
pnpm verify:flow
pnpm contract:check
pnpm test:api -- tests/evolution
pnpm test:web -- src/pages/evolution
```

- Prototype steps 5/6 show `AR-…` report ids and problem descriptions with no console errors.
- A production run replay shows `attributionId` on all 19 rows across 6 clusters, matching the 19 attributed reports in `steps/attribution`.

## Acceptance

- Prototype steps 5/6 show attribution report ids and problem descriptions, with the source bad case still linkable (this PR).
- Production steps 5/6 show the same report id and description, and historical runs need no recomputation (follow-up PR).
- In multi-member / multi-report cases the displayed report and member equal the cluster's linked `probe_id`.

## Gates and CI

- `pnpm verify:flow`, `pnpm verify:docs`, `pnpm contract:check`, `pnpm test:api`, `pnpm test:web`.
- This PR must at least pass flow/docs and a prototype page smoke; the production PR runs the full suite.

## Non-goals

- Do not restore "problem report" as an independent product entity.
- Do not change the clustering algorithm, LLM grouping, severity or historical snapshots.
- Do not change `apps/**` production code in this PR.
