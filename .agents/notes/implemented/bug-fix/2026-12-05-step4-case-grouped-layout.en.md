# Agent Note: Group step-4 attribution results by case with a full-width description

Status: implemented

English | [中文](2026-12-05-step4-case-grouped-layout.md)

## Problem

Production step 4 used a 9-column table to carry both case-level and report-level information: the source bad case spanned rows with `rowspan`, the description was squeezed into a roughly 390px column, and a long description could stretch the row past several hundred pixels, leaving a large empty band beneath the short left columns. The dashed separator of a multi-member case ran across the whole table and floated above the group together with its badge. The prototype's two-line clamp only hid the symptom and offered no way to read the full description. The data layer already exposes `caseGroups`, `categoryLabel`, `sourceLabel`, `AttributionFeedback` and the deep links; only the presentation arrangement was wrong.

## Decision

- Replace `table.rep` with a `.af-results` grouped list: one fixed case header per case (source bad-case deep link, case object, right-aligned badge slot) and one metadata row plus one full-width description row per report. Single-report, multi-report, failure and no-report cases share the same header structure; the badge slot shows "N member reports", "1 attribution report", "No report" or the failure count.
- The metadata row keeps the member / joint / object-level / failure chip, report-ID deep link, category, source, confidence, clustering state (including restore) and `AttributionFeedback`. Failure details and joint per-object findings stay in the description area.
- Add `AttributionDescription` to own the two-line clamp and expand/collapse. It uses `scrollHeight > clientHeight` for real overflow and re-measures on `ResizeObserver` and `document.fonts.ready`, so short descriptions never show a useless control.
- Separate groups with a solid `.af-case + .af-case` border and reports inside a group with dashed `.af-report + .af-report`; remove `rowspan`, `multi-report-row` and the table-wide dashed line before a group.
- Do not change `StepAttributionRow`, contracts, APIs, attribution/clustering algorithms or the step-5/6 source tables; update the presentation wording in 08 §10.1 and 18 §6.4.

## Alternatives considered

- **Only add the two-line clamp**: the description still lives in a narrow column with no way to expand, and the dashed line before a multi-member group remains. Rejected.
- **Keep the table and give the description a `colspan` row**: this splits the 9-column/`rowspan` semantics into two row shapes, and single-report cases still look different from multi-report ones. Rejected.
- **Switch between inline single-report and grouped multi-report headers**: the prototype review already rejected this because the same bad case changes layout with its attribution result count. Rejected.
- **Always show the "expand" button**: it adds a no-op control for short descriptions and contradicts the prototype's overflow-only rule. Rejected.
- **Measure overflow by character count**: Chinese/English, font size and column width all vary, so it cannot match the actual layout. Rejected.

## Consequences

- Description measurement depends on browser layout; unit tests stub `scrollHeight` / `clientHeight` for the expanded state, while real overflow still needs browser E2E coverage.
- Long descriptions no longer compete for column width and cannot stretch a row to hundreds of pixels at 1500×837 / 1366×768. The trade-off is that metadata and description occupy separate lines, so slightly fewer report rows fit on one screen.
- Failed and no-report rows now belong to a case header, and the header badge is the single place to judge whether that case produced a report; tests and E2E selectors migrate from `td.*` to `.af-*`.
- No data or contract changes; historical runs render through the same projection.
