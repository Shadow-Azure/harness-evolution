# Agent Note: Badcase type picker options come live from public catalog_label, no dictionary table

Status: implemented

English | [中文](2026-12-08-badcase-label-options.md)

## Problem

The workspace admin "Badcase 类型" (badcase types) tab offered a free-text "输入 label" input with an "添加" (add) button: the configurator had to know the public catalog's labels from memory, and a typo or case mismatch silently created a `workspace_bad_case_labels` rule that never matches — the save succeeds but no public badcase ever enters the workspace; meanwhile the distinct `bad_cases.catalog_label` set in the database had no read-only endpoint, so the frontend could not present the valid option range (requester ask from 2026-12-08, [GitHub #866](https://github.com/Shadow-Azure/harness-evolution/issues/866)).

## Decision

Add a read-only `GET /api/workspaces/{wid}/bad-case-labels/options`: the route reuses the existing workspace-member read boundary (`require_workspace_role("viewer")`), the business rule lives in `WorkspaceBadCaseLabelService.options()`, and storage is a single SQL aggregate in `WorkspaceBadCaseLabelRepository.options()` (`SELECT catalog_label, COUNT(*) … WHERE catalog_label IS NOT NULL`, with GROUP BY and ORDER BY on the `binary_key` byte expression — `CAST(catalog_label AS BINARY)` on MySQL, the plain column on SQLite — so labels differing only in case stay distinct rows, as the case-sensitive matching contract requires; the column is a validated VARCHAR projection written by sync, parses no JSON in SQL, and needs no pagination). No persistent label dictionary table: options query the public facts live every time and never read the rule table. The frontend `BadCaseLabelsTab.vue` removes the free-text entry and adopts the hand-rolled search combobox aligned with the V2 prototype (`v2LabelPicker` and the `.label-picker` CSS in `plans/ui-prototype-v2/harness-evolution.html`): a standing search box expands the multi-select panel on click or focus, typing live-filters case-insensitively, "全选" (select all) unions only the currently visible filtered options into the draft, "清空" (clear) empties the whole draft, the draft and the server snapshot compare as a multiset (order-insensitive and repetition-sensitive, so the different sort keys on the two ends never fake a dirty state), and checking writes the existing draft so saving still goes through the full-set-replacement PUT. Not `ElSelect`: the prototype requires refocusing the search box after a toggle and a footer that always shows counts — details a component-library multiselect cannot match without heavy style overrides.

## Alternatives considered

- **Persistent label dictionary table**: adds sync and governance cost, and a dictionary inevitably drifts from the `catalog_label` facts; the live aggregate is fast enough at catalog scale. Rejected.
- **`ElSelect` multiple + `filterable`**: the interaction shape (standing search box, in-panel checkboxes that refocus the input, footer "已选 N / M · 标签来自公共 badcase 仓库") diverges from the prototype and would need large style overrides. Rejected.
- **Keep free text alongside the dropdown**: two parallel entry points keep producing never-matching rules, contradicting the core motivation of this issue. Rejected.

## Consequences

- Options always agree with the database's public facts: a new label from catalog sync becomes selectable immediately and a removed label disappears immediately; no dictionary upkeep.
- Labels absent from the database can never be selected: a saved draft label that vanished from the public warehouse still renders as a chip and stays saveable, but no longer appears among the options.
- Save semantics are unchanged: still a full-set atomic replacement plus history recomputation; options are read-only and rule changes never feed back into them.
- The public label set stays at catalog-category scale, so the single aggregate query has no pagination; if the label count ever explodes, pagination or virtual scrolling must be added separately.
