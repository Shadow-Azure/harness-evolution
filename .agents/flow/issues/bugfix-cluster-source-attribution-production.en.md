# Implement the #786 prototype in production: cluster steps 5/6 show attribution reports

English | [中文](bugfix-cluster-source-attribution-production.md)

```yaml flow
kind: issue
id: bugfix-114
milestone: bugfix
depends:
  - bugfix-107
priority: P2
status: ready
scope:
  - apps/api/**
  - apps/web/**
  - packages/contracts/**
  - tests/**
  - plans/fullstack-design/**
  - .agents/**
adr: []
github:
  number: 817
  url: https://github.com/Shadow-Azure/harness-evolution/issues/817
```

## Background

#786 landed on the prototype side: PR #787 (merge `2dfcea99`) changed the step 5/6 source table to show the attribution report id and the problem description derived by that report, keeping the source bad case only as a link, and updated `plans/ui-prototype-v2/design-v2.md`. But the #786 delivery boundary explicitly left production implementation to a follow-up PR; #793 only changed the flow issue status from `in-progress` to `done` and closed #786, with no production follow-up.

The read and write models still disagree: `StepClusterCase` / `_cluster_cases()` keep projecting cluster members as bad cases, `StepCaseTable` still renders the `bad case / title` columns, and the `StepClusters` / `StepIterations` stats still say "source bad cases". In production run `01M9004SE7E4ZNS1SA1RV5K6M2`, `steps/attribution` already has 4 reports carrying `attributionId` / `description`, but the 4 cases in `steps/clusters` / `steps/iteration` only expose `badCaseId` / `title` and related fields; the report fields are dropped by the read model. Historical runs are affected by the same projection and must replay under the new grain without re-preparing.

This issue asks for the #786 prototype grain in production: source rows are attribution reports showing the report id and the problem description that report attributed, with the bad case kept only as a source link.

## Goals

- Production `steps/clusters` / `steps/iteration` expose attribution report fields per source row, including at least `attributionId`, report revision, report category / conclusion / problem description / confidence and report Session; one row per attribution report, falling back to the bad case only when the report is missing.
- Frontend steps 5/6 follow the #786 prototype: attribution report id, attributed problem description, source bad case link; cluster headers and stats switch to "reports ×N / source attribution reports".
- Historical runs replay without re-preparing; the clustering algorithm, persisted structure and severity formula stay unchanged.

## Design authority

- [06 §5.4/§5.10 cluster ↔ attribution detail](../../../plans/fullstack-design/06-database-design.md): a cluster member is the attribution report.
- [08 §11 cluster-only page and the step 5/6 source table](../../../plans/fullstack-design/08-frontend-implementation.md): source table, report deep links and the historical-run replay boundary; this implementation must also update that section's description of the session field and the source table.
- [V2 design §2.3 and step 5](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/design-v2.md): the prototype grain uses attribution reports as sources and keeps the bad case only as a link.
- #786 prototype PR #787 (merge `2dfcea99`); production evidence run `01M9004SE7E4ZNS1SA1RV5K6M2`: 3 clusters / 4 attributed reports, where the 4 reports in `steps/attribution` map one-to-one to the 4 cases in `steps/clusters` by cluster.

## Implementation

- Contract: add `attributionId` / `reportRevision` / `sessionId` / `reportCategory` / `reportConclusion` / `reportDescription` / `reportConfidence` to `StepClusterCase`, following the existing contract naming style; regenerate `packages/contracts` and the OpenAPI types.
- Projection: on the V2 path, `_cluster_cases()` joins `probe_reports` by the cluster's linked `probe_id` (`AttributionRecord.probe_id`), one row per report; fall back to the current case projection only when a report is missing; keep the existing bad-case behavior on the legacy path.
- Frontend: `StepCaseTable` gains attribution report / problem description columns and the `badCaseDeepLink(..., 'attr', attributionId, revision)` deep link; the section copy and stats in `StepClusters.vue` / `StepIterations.vue` switch to the report grain.
- Documentation: update the production read-model description in `plans/fullstack-design/05` / `06` / `08` and add an Agent Note per repository rules.
- Tests: API coverage for report joins, missing-report fallback and historical-run replay; frontend coverage for the new columns, empty values and deep links; contract tests follow the generated result.

## Implementation steps

1. Add the failing API / contract tests first (report join, missing-report fallback, historical-run replay) and confirm the old implementation fails as expected.
2. Change the contract and the `_cluster_cases()` projection, then run the API tests.
3. Change `StepCaseTable` and the step 5/6 stats copy, add frontend tests.
4. Replay a historical run (without re-preparing) and compare the table column by column with the #786 prototype.
5. Update the design docs and Agent Note, run the gates and wait for green CI.

## Dependencies and boundary

- Dependencies: #786 / bugfix-107 (prototype and design are done).
- Only the production read model, contract, frontend rendering, tests and docs change; do not change the clustering algorithm, LLM prompts, severity formula, persisted structure or historical data.
- Do not rework the prototype in this issue, and do not restore "problem report" as an independent product entity.

## Verification

```sh
pnpm verify:flow
pnpm contract:check
pnpm test:api -- tests/evolution
pnpm test:web -- src/pages/evolution
```

- Every case in `steps/clusters` / `steps/iteration` for a production or local historical run carries `attributionId`, and the report count matches the attributed reports in `steps/attribution` (run `01M9004SE7E4ZNS1SA1RV5K6M2`: 3 clusters / 4 reports).
- A missing-report fixture falls back to the old bad case row without losing rows.
- Page steps 5/6 show report ids and problem descriptions, the source bad case stays linkable, and there are no console errors.

## Acceptance

- Production steps 5/6 show attribution report ids and problem descriptions, with the bad case only as a source link.
- The `cases[]` rows in `steps/clusters` / `steps/iteration` correspond one-to-one with the attributed reports in `steps/attribution`; historical runs need no re-preparation.
- In multi-member / multi-report scenarios the displayed report and member match the cluster's linked `probe_id`.
- Lint, typecheck, test, contract, docs and flow are all green.

## Gates and CI

- `pnpm verify:flow`, `pnpm verify:docs`, `pnpm contract:check`, `pnpm test:api`, `pnpm test:web`, `pnpm lint:api`, `pnpm lint:web`, `pnpm typecheck`.
- UI-changing PRs include Before / After captures per repository rules.

## Non-goals

- Do not change the clustering algorithm, LLM grouping, severity or historical snapshots.
- Do not rework the #786 prototype and do not add an independent "problem report" entity.
- Do not change attribution flows or Session sync outside this scope.
