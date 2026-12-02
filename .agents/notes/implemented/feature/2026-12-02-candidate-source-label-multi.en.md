# Agent Note: Filter candidate rules by object labels

Status: implemented

English | [中文](2026-12-02-candidate-source-label-multi.md)

## Problem

Potential bad-case candidate source rules filter only by source object, report types and trace relation. The dialog's right-hand label filter is already multi-select and defaults to all, but it only filters the preview and is never saved into the rule; after selecting a source object, the user cannot narrow the candidate scope to that object's report labels. The label filter shown in the preview and the saved candidate scope therefore disagree, and the label dimension is entirely missing from the rule.

## Decision

Add `labels: list[str | None] | None = None` to `SourceRule`. `None` means all labels (including unlabelled; the default and backward-compatible value); `[]` means none selected and is rejected on save; an explicit list stores `catalog_label` / `metaData.label` values, with `None` representing unlabelled. The UI keeps the source object single-select; after selecting it, the source card uses a dropdown multi-select for that object's labels and counts for the current window and report types, all selected by default. The trigger stays one line and reads "all labels" or "N labels selected"; the popover has a search field, a checkbox list with select-all/clear at the bottom, and a capped scrolling area, so more labels do not grow the card. Switching the object or report types resets to all for the new set. On save the labels participate in candidate matching; the preview reuses the same labels, and the old label filter row becomes a read-only summary.

The implementation lives in `candidate_policy.py`, `candidate_sources.py`, `potential.py`, the candidate-policy API and generated OpenAPI types, and `CandidateRules.vue`. Rule identity now includes the label list, so rules that differ only by labels are no longer merged; matching reuses the `_report_label` expression, adds no condition when labels is `None`, and filters an explicit list by exact label, with a `None` element matching unlabelled. `policy_version` serializes with `None` labels excluded, keeping old policy hashes and cache keys stable. The preview endpoint returns `labelCounts` alongside the existing label vocabulary, which the frontend reuses without a new endpoint. Legacy policies read back `labels: null` in API responses and are stored without the field, so no database migration is needed.

## Alternatives considered

Multi-select the source names. That changes the source-object set, not the label dimension, and does not match "select an object, then select that object's labels"; it would also make the rule semantics and the preview diverge. Frontend-only preview filtering. It is the cheapest option, but candidate matching stays the same and the saved scope is still unaffected by labels, so it does not solve the problem. A separate label-vocabulary endpoint. The preview endpoint already returns the selected source's labels and counts; reusing it avoids a new contract surface. Storing labels as a display preference outside the rule. It would create two states for the same object and still drift.

## Consequences

Label options depend on the window and report types, so switching object or types resets to all; an explicit subset does not automatically include labels added later, while "select all" (`None`) does. The preview no longer keeps a separate label-filter state, so users adjust labels in the source card; this removes dual-state drift at the cost of one extra click. Labels apply only at the source-rule layer; the default self / after candidates are unaffected. In `combined` mode a case already included by the default rules keeps its original hit reason, and the label filter only decides whether a source rule adds `custom_source`. Revisit a higher abstraction only if cross-source label unions or rule-level label composition are needed.
