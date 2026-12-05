# Agent Note: Project cluster source rows from attribution reports

Status: implemented

English | [中文](2026-12-05-cluster-source-attribution-reports.md)

## Problem

`StepClusterCase` / `_cluster_cases()` project cluster members as bad cases, but the write side already clusters by attribution report: `probe_cluster_probes.probe_id` points at `probe_reports.probe_id`. The report id, problem description, category, confidence, Session and report time are therefore dropped by the read model. In production run `01M9004SE7E4ZNS1SA1RV5K6M2`, `steps/attribution` has 4 reports carrying `attributionId`, while `steps/clusters` returns 4 bad-case rows; steps 5/6 still say "source bad cases", and historical V2 runs share the same defect. #786 delivered only the prototype and design note; this change supplies the production implementation.

## Decision

- Add optional `attributionId` / `reportRevision` / `sessionId` / `reportCategory` / `reportConclusion` / `reportDescription` / `reportConfidence` / `reportAt` to `StepClusterCase`. `reportAt` uses `probe_reports.analyzed_at or created_at`, never the cache-reuse-updated `updated_at`.
- The V2 `_cluster_cases()` path iterates the cluster's linked `probe_id`s: one row per report, with member, object-level, category and description taken from that report. Only when the report is missing and the candidate exists does it fall back to the old bad-case row. The legacy V1 path keeps its bad-case dedupe unchanged; historical V2 runs replay directly without re-preparing.
- Frontend steps 5/6 share `StepCaseTable`: report rows show attribution report / attributed problem description / evolution object · member / category / source bad case / report time. The report id deep-links with `at` and `revision`, the source bad case opens the problem description (`tab=desc`), and the Session comes from the row `sessionId` instead of a step-4 lookup. When the table has no report rows (legacy V1), it keeps the old 7-column bad-case table; a V2 fallback row shows "—" in the report cells.
- Counting: `caseCount` / `cases.length` is the report-row count used by "reports ×N" and the "source attribution reports" stat; severity's `reportCount` remains distinct `bad_case_id`. The two do not replace each other. `StepFinalChange.reportCount` consequently becomes the real report count.
- Update 05 §3.6, 06 §5.4/§5.10, 08 §10.3/§11, 02 F12 and 07 for the new read grain; add no table, and do not change the clustering algorithm, persistence, severity or historical snapshots.

## Alternatives considered

- **Add a new "problem report" entity/table**: cluster members already point at `probe_reports` through `probe_cluster_probes`; another entity would duplicate the relation. Rejected.
- **Add an `evolution_cluster_cases` table**: `probe_cluster_probes` already is the cluster ↔ report relation, and `UNIQUE(probe_cluster_id, probe_id)` keeps it idempotent. Rejected.
- **Keep bad-case rows and let the UI resolve reports by `probe_id`**: this duplicates the projection in a second client, cannot express one case with several reports, and still needs step 4 for the Session. Rejected.
- **Re-prepare historical runs to write report rows**: a read-side join suffices, and re-running changes snapshots and already-confirmed clusters. Rejected.
- **Rename `caseCount` to `reportCount`**: this widens the contract change, and `reportCount` already means the severity input; keep the name and document the new semantics. Rejected.
- **Add a separate preview endpoint for report rows**: `steps/clusters` / `steps/iteration` are already the single source of truth; a second entry would let the two pages drift. Rejected.

## Consequences

- A cluster can show more rows than distinct bad cases; severity still uses distinct `bad_case_id`, so the stat bar and the severity card may legitimately differ.
- A report-missing V2 row keeps its source link but leaves the report cells empty; legacy V1 runs keep the old table and never disguise a V1 probe as a V2 report.
- `StepClusterCase` and the generated OpenAPI types must be regenerated; the payload grows, but there is no database migration and no new table.
- Cluster rows read live reports: after a report is recomputed, its revision can differ from the step-4 snapshot. The deep link still prefers the archived snapshot and only falls back when the live report changed and no snapshot exists. This is the cost of reusing live rows; freezing it strictly would need a separate snapshot override.
- Historical dirty `attribute_type` values outside `error|prompt|model|flow|context` become `null` instead of failing the whole step.
