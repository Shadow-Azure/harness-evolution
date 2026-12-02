# Multi-select an object's report labels in potential bad-case candidate rules (all selected by default)

English | [中文](bugfix-source-label-multi.md)

```yaml flow
kind: issue
id: bugfix-99
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/**
  - apps/web/**
  - packages/contracts/**
  - plans/**
  - tests/**
  - .agents/flow/issues/bugfix-source-label-multi*
  - .agents/flow/issues/bugfix-cluster-waiting-state-ux*
  - .agents/flow/issues/bugfix-attribution-skip-unavailable-trace*
  - .agents/notes/proposed/feature/2026-12-02-candidate-source-label-multi*
  - .agents/notes/implemented/feature/2026-12-02-candidate-source-label-multi*
adr:
  - ../../notes/implemented/feature/2026-12-02-candidate-source-label-multi.md
github:
  number: 723
  url: https://github.com/Shadow-Azure/harness-evolution/issues/723
```

## Background

In the evolution-target overview's "potential bad-case candidate rules" dialog, each source rule currently filters only by source object (Skill/Agent), report types and trace relation. The dialog's right-hand "label" filter is already multi-select and defaults to all, but it only affects the preview and is never saved into the rule. The user wants to select a source object, then multi-select the report labels related to that object, all selected by default, so the candidate scope narrows by label.

Here "label" means the bad case's report label (`catalog_label` / `metaData.label`, including unlabelled), not the source object name. The "label: all / unlabelled" row in the screenshot is this dimension; today it only filters the right-hand list and does not affect the saved candidate rule.

## Goals

- After a source object is selected in a source rule, add a multi-select of the labels related to that object; options come from that object's reports in the current window and selected report types.
- A new rule selects all these labels (including unlabelled) by default; label selection is a dropdown multi-select with search, select-all/clear and per-label toggling, and must keep at least one.
- Save labels into the candidate rule and apply them to candidate matching; no label setting means all, compatible with existing policies.
- Filter the right-hand "bad cases already reported by this source" preview by the rule labels; remove the separate second label filter so two states cannot diverge.
- Also deliver the production implementation: labels are saved into candidate rules, participate in candidate matching, and the production dialog provides the dropdown multi-select and preview following; the prototype remains the design reference.

## Current state

- Code: `SourceRule` currently has only `kind`, `name`, `types` and `relation`, with no label field (`apps/api/app/service/evolution/candidate_policy.py`).
- Code: the candidate-rules dialog's right-hand "label" filter holds selected labels in an array and unions multiple clicks; an empty array means all labels (`labels` / `toggleTag` in `CandidateRules.vue`). It only filters the preview list and never enters the rule or candidate matching.
- Code: the preview endpoint `candidate-source-reports` already accepts `labels` and `unlabelled`; `_report_label` reads both `catalog_label` and direct-report `metaData.label` (`apps/api/app/db/crud/candidate_sources.py`); the label vocabulary can be reused.
- Production: in the supplied screenshot the source name is still a single "Agent · claude-code" and the right-hand "label" row is "all / unlabelled"; the label filter exists, but only as a preview filter, and the rule has no label scope.
- Conclusion: rule-level object-label multi-select is not supported; preview-level label multi-select already is. This issue promotes labels from a preview filter to a source-rule field and makes the preview follow the rule.

## Prototype comparison

| Before · current implementation (single source + preview label filter) | After · multi-select the selected object's labels (all selected) |
| --- | --- |
| ![Before · candidate rules](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/candidate-source-labels-evidence-v2/plans/ui-prototype-v2/evidence/candidate-source-labels/before-candidate-rules.png) | ![After · candidate rules](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/candidate-source-labels-evidence-v2/plans/ui-prototype-v2/evidence/candidate-source-labels/after-candidate-rules.png) |

| Before · source card and preview labels | After · source-card labels and preview summary |
| --- | --- |
| ![Before · source card](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/candidate-source-labels-evidence-v2/plans/ui-prototype-v2/evidence/candidate-source-labels/before-source-field.png) ![Before · preview labels](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/candidate-source-labels-evidence-v2/plans/ui-prototype-v2/evidence/candidate-source-labels/before-tag-filter.png) | ![After · source card](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/candidate-source-labels-evidence-v2/plans/ui-prototype-v2/evidence/candidate-source-labels/after-source-field.png) ![After · preview summary](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/candidate-source-labels-evidence-v2/plans/ui-prototype-v2/evidence/candidate-source-labels/after-tag-filter.png) |

[Download the single-file interactive prototype](https://github.com/Shadow-Azure/harness-evolution/blob/candidate-source-labels-evidence-v2/plans/ui-prototype-v2/harness-evolution.html?raw=true). Open it with `?u=admin&page=overview&tab=targets&demo=candidate-labels&variant=after`; switch `variant` to `before` for the current-implementation baseline. The before capture is a prototype baseline backfilled from the current implementation, not a production screenshot; the production page keeps the status quo until the follow-up implementation issue lands.

## Design authority

- [API design §4.20](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/05-api-design.md#420-自进化预览与启动v2): the preview and launch entry for candidate policies.
- [Database design §7.5](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/06-database-design.md#75-v2-口径空间--触发点--潜在--归因三态): workspace, trigger point and potential bad-case criteria.
- [V2 design §5.3](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/design-v2.md#53-双视角bad-case--进化对象): the evolution-target overview and candidate-rule interaction boundary.
- [Candidate-source Agent Note](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/feature/2026-11-26-target-candidate-sources.md): the existing boundary of per-target candidate sources, per-source reports and label reads.
- [#625](https://github.com/Shadow-Azure/harness-evolution/issues/625): the existing candidate-source rules and preview label filter.

## Design proposal

**Recommended: make labels a persisted `SourceRule` field and let the preview reuse the same label set.**

- Data: add `labels: list[str | None] | None = None` to `SourceRule`. `None` means all labels (including unlabelled; the default and backward-compatible value); `[]` means none selected (rejected on save); an explicit list stores `catalog_label` / `metaData.label` values, with `None` representing unlabelled. Labels match exactly and case-sensitively, consistent with the preview endpoint.
- Contract: the candidate-policy JSON gains `labels`; no database migration is needed (the policy lives in a JSON column). Update the Pydantic model, OpenAPI and generated types. `policy_version` serializes with `None` labels excluded so existing policies keep their version hash; explicit labels change the version and historical runs keep their own policy snapshot.
- Matching: reuse the `report_label_expression` expression; `labels is None` adds no condition; otherwise filter by `label.in_(non-null labels)` or `label.is_(None)` when the list contains `None`. `types`, `relation` and source-object identity stay unchanged.
- UI: the source object remains single-select. After it is selected, the source card uses a dropdown multi-select for that object's labels (including unlabelled and counts) for the current window and report types, all selected by default. The trigger stays one line and reads "all labels" or "N labels selected"; the popover has a search field, a checkbox list with select-all/clear at the bottom, and a capped scrolling area, so more labels do not grow the card. Switching the source object or report types resets to all for the new set. The right-hand preview filters by the rule labels and keeps only the type filter; the old label filter row becomes a read-only summary to avoid two sources of truth.
- Compatibility: policies without `labels` read as `None` and behave as today. An explicit subset does not automatically include labels added later; keep "select all" (`None`) to include everything dynamically.
- Rejected: multi-select the source names. That changes the source-object set, not the label dimension, and does not match "select an object, then select that object's labels"; a frontend-only preview filter also fails because candidate matching would not change; a separate label-vocabulary endpoint is unnecessary because the preview endpoint already returns labels.

## Implementation

- Prototype (already merged via #725): `plans/ui-prototype-v2/harness-evolution.html`'s `demo=candidate-labels` provides both the `variant=before` baseline and the `variant=after` label-dropdown design; `design-v2.md` §5.3 records the source-card label multi-select, all-selected default, preview following the rule and the read-only summary.
- Production contract: `apps/api/app/service/evolution/candidate_policy.py` adds `labels: list[str | None] | None` to `SourceRule`; `None` means all and `[]` is rejected by Pydantic `min_length=1`. `policy_version` excludes `None` labels, keeping existing hashes and cache keys stable. The candidate-policy API and generated types follow the regenerated FastAPI OpenAPI.
- Matching: `apps/api/app/db/crud/candidate_sources.py` exports `report_label_expression`; `potential.py` reads the window case label and filters a source-rule hit by the explicit labels. Rule identity includes the label list, so `normalize_sources` no longer merges rules that differ only by labels.
- Preview endpoint: `candidate-source-reports` returns `labelCounts` (including unlabelled and counts) while reusing the existing `labels`/`unlabelled` query semantics.
- Frontend: `CandidateRules.vue` implements the one-line trigger, searchable checkbox list, select-all/clear, per-label toggling, capped scrolling, source/type reset and at-least-one validation; the right-hand preview requests by the rule labels, the old label filter row becomes a read-only summary, and an empty selection stops the preview with a notice.
- Tests: API coverage for the contract, version hash, rule dedupe, labelled/unlabelled matching, `combined` and `custom` semantics, endpoint read-back and `labelCounts`; web component coverage for the all-selected default, search, per-label toggling, clear/select-all, reset and preview following.
- Move the Agent Note to `implemented/feature/2026-12-02-candidate-source-label-multi.md` and add the implemented facts.
- No database schema change: policies stay in a JSON column, and old rows without `labels` mean all.

## Implementation steps

1. The prototype and design note already merged via #725; this implementation follows their visual and interaction contract.
2. Change the API first: `SourceRule`, the label expression, matching and version serialization, with contract and matcher tests.
3. Regenerate OpenAPI and generated types; implement the label dropdown, all-selected default and preview-follows-rule behavior on the frontend.
4. Add web component tests and an integration smoke test; run the API/web/contract/docs/flow gates.
5. Put screenshots and smoke conclusions in the PR description instead of the repository; close the issue through the flow after merge.

## Dependencies and boundary

- Depends on [#625](https://github.com/Shadow-Azure/harness-evolution/issues/625), which already provides per-target candidate sources, per-source reports and label reads; the preview endpoint already has `labels`/`unlabelled`.
- Boundary: this issue lands the production frontend/backend and contract; it does not change database migrations, single-source selection, report types, trace relation or historical data.
- Non-goals: do not change exact label matching; do not redesign the entry, charts or run detail.

## Verification

```sh
node plans/ui-prototype-v2/evidence/candidate-source-labels/capture.mjs before
node plans/ui-prototype-v2/evidence/candidate-source-labels/capture.mjs after
pnpm test:api tests/m10-02-potential-matcher
pnpm test:web
pnpm typecheck:api && pnpm typecheck:web && pnpm lint:api && pnpm lint:web
pnpm contract:check
pnpm verify:flow && pnpm lint:docs && pnpm verify:docs && pnpm test:gates
```

- Open the candidate-rules dialog: with claude-code the labels start at 8/8 (review 2, tool-use 2, security / perf / docs / test / ux 1 each, unlabelled 1) and the right side shows 10 reports; deselecting review changes the count to 7/8 and the right side to 8 reports; clearing disables save with an at-least-one message; select-all restores 10; searching `re` keeps only review.
- Switching the source to Explore resets labels to review / tool-use / unlabelled, all selected, and the right side shows 3 reports; deselecting discovery narrows the label set and the right side together.
- After saving an explicit subset and reopening, the subset reads back; a legacy policy (without `labels`) reads back `labels: null` and keeps the previous candidate scope.
- At 1280px and 1440px the dialog does not overflow horizontally; the source card and report list scroll; label checkboxes and select-all/clear are keyboard focusable.

## Acceptance

- After selecting a source object, the source card shows that object's labels (including unlabelled) with counts in a dropdown, all selected by default; search, deselect, select-all and clear work; at least one label is required to save, and a growing label list scrolls inside the menu instead of growing the card.
- Labels are saved into the rule; no setting equals all, existing policies need no migration; an explicit subset applies to candidate matching and the preview.
- Switching the source object or report types resets labels to all for the new set instead of keeping the previous object's labels.
- The right-hand preview filters by the rule labels and keeps only the type filter; the label row is a read-only summary, with no second savable label state.
- Before/after captures share viewport, theme and data state and label the baseline; smoke screenshots and the prototype comparison live in the PR description.
- API, web, contract, docs and flow gates pass, and the prototype has no console errors.

## Gates and CI

- `pnpm verify:flow`: issue triple, state machine, `(#N)` linkage and PR diff scope.
- `pnpm lint:docs`: bilingual pairing, structural mirror and links for the issue and Agent Note.
- `pnpm verify:docs`: document structure, dead links and pairing record.
- `pnpm test:gates`: gate-script self-tests (scripts unchanged, expected green).
- `pnpm test:api`, `pnpm test:web`, `pnpm typecheck:api`, `pnpm typecheck:web`, `pnpm lint:api`, `pnpm lint:web` and `pnpm contract:check`.
- The capture script needs local Chrome; CI runs the code, contract, documentation and flow gates, not the screenshots.

## Non-goals

- No production frontend or backend; no `SourceRule` contract or database change.
- No change to candidate matching, report types, trace relation, permissions or historical run snapshots.
- No change to workspace-level label allowlists, report-label routing or `catalog_label` semantics.
- No redesign of the evolution-target card entry, overview charts or run detail.
