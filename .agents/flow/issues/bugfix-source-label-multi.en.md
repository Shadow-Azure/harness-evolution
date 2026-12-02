# Multi-select source labels in potential bad-case candidate rules (all selected by default)

English | [中文](bugfix-source-label-multi.md)

```yaml flow
kind: issue
id: bugfix-81
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - plans/ui-prototype-v2/**
  - .agents/flow/issues/bugfix-source-label-multi*
  - .agents/notes/proposed/feature/2026-12-02-candidate-source-label-multi*
adr:
  - ../../notes/proposed/feature/2026-12-02-candidate-source-label-multi.md
github:
  number: 723
  url: https://github.com/Shadow-Azure/harness-evolution/issues/723
```

## Background

In the evolution-target overview's "potential bad-case candidate rules" dialog, each source rule selects a single "source name" (Skill or Agent). Covering several sources requires adding a rule per source. The user wants the source field to be a multi-select label set, all selected by default, then narrowed by deselecting; one rule can start from all sources and shrink.

Here "source label" means the name of an object that already has reports in the current workspace (`bad_cases.object_name`, Skill/Agent), not the bad case's report label (`catalog_label` / `metaData.label`). Both appear in the dialog's right-hand "bad cases already reported by this source" panel, so the current-state section separates them.

## Goals

- Replace the single-select "source name" in candidate rules with multi-select labels; a new source rule selects every available label of the current kind by default.
- Keep the existing single-source rule semantics for the selected labels combined with report types and trace relation; saving must not change matching criteria.
- Keep per-source report inspection; a multi-label rule shows the union of its sources by default and can switch to one source.
- Keep the right-hand report-label filter multi-select and make "all by default" explicit with every label selected plus select-all/clear.
- Deliver only the prototype, design note, issue and Agent Note; production frontend and backend implementation follows in a later issue.

## Current state

- Code: `SourceRule.name` is a single string (`apps/api/app/service/evolution/candidate_policy.py`), and the candidate-rules dialog's "source name" is a single `ElSelect` (`apps/web/src/pages/evolution/targets/components/CandidateRules.vue`); each saved rule maps to one source.
- Code: the dialog's right-hand "label" filter already holds selected labels in an array and unions multiple clicks; an empty array means all labels (`labels` / `toggleTag` in `CandidateRules.vue`). It only filters the report list and never enters the candidate rule.
- Code: the workspace overview's "bad case report source" already uses the multi-select `SourceMultiSelect.vue` with search, select all, clear, and empty meaning all sources; it is the interaction precedent reused here.
- Production: in the supplied screenshot the source name is still a single "Agent · claude-code"; the right-hand "label" row only shows "all / unlabelled" because that source's reports in the window have no labels. The screenshot cannot prove multi-label selection, but the code confirms it works.
- Conclusion: source-label multi-select and default-all are not supported; report-label multi-select exists but is a preview filter, not rule scope. This issue designs the former and makes the latter's all-selected default explicit.

## Prototype comparison

| Before · prototype baseline backfilled from the current implementation (single source) | After · source labels multi-select, all selected |
| --- | --- |
| ![Before · single source](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/1a03bb2094ae469e33cdd299bf86195e1ef643bf/plans/ui-prototype-v2/evidence/candidate-source-labels/before-candidate-rules.png) | ![After · source labels](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/1a03bb2094ae469e33cdd299bf86195e1ef643bf/plans/ui-prototype-v2/evidence/candidate-source-labels/after-candidate-rules.png) |

| Before · source field and report labels | After · source field and report labels |
| --- | --- |
| ![Before · source field](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/1a03bb2094ae469e33cdd299bf86195e1ef643bf/plans/ui-prototype-v2/evidence/candidate-source-labels/before-source-field.png) ![Before · report labels](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/1a03bb2094ae469e33cdd299bf86195e1ef643bf/plans/ui-prototype-v2/evidence/candidate-source-labels/before-tag-filter.png) | ![After · source field](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/1a03bb2094ae469e33cdd299bf86195e1ef643bf/plans/ui-prototype-v2/evidence/candidate-source-labels/after-source-field.png) ![After · report labels](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/1a03bb2094ae469e33cdd299bf86195e1ef643bf/plans/ui-prototype-v2/evidence/candidate-source-labels/after-tag-filter.png) |

[Download the single-file interactive prototype](https://github.com/Shadow-Azure/harness-evolution/blob/1a03bb2094ae469e33cdd299bf86195e1ef643bf/plans/ui-prototype-v2/harness-evolution.html?raw=true). Open it with `?u=admin&page=overview&tab=targets&demo=candidate-labels&variant=after`; switch `variant` to `before` for the current-implementation baseline. The before capture is a prototype baseline backfilled from the current implementation, not a production screenshot; the production page keeps the single select until the follow-up implementation issue lands.

## Design authority

- [API design §4.20](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/05-api-design.md#420-自进化预览与启动v2): the preview and launch entry for candidate policies.
- [Database design §7.5](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/06-database-design.md#75-v2-口径空间--触发点--潜在--归因三态): workspace, trigger point and potential bad-case criteria.
- [V2 design §5.3](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/design-v2.md#53-双视角bad-case--进化对象): the evolution-target overview and candidate-rule interaction boundary.
- [Candidate-source Agent Note](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/feature/2026-11-26-target-candidate-sources.md): data and interaction boundary of per-target candidate sources.
- [#625](https://github.com/Shadow-Azure/harness-evolution/issues/625): the existing candidate-source capability, per-source reports and report-label multi-select.

## Design proposal

**Recommended: multi-select in the UI, expand to several single-source rules on save; no API or storage change.**

- Source labels come from the existing `candidate-sources` response: filter by `kind` to the Skill/Agent names with reports in the current workspace and window, showing self/discovery counts. A new rule selects every label of that `kind`; switching `kind` resets to all labels of the new kind.
- Each source-rule card shows the multi-select source labels, the selected count, select-all/clear and per-label counts. At least one label is required; clearing disables save with a message. A saved name with no reports in the current window stays selected and is marked "no reports in this window" so configuration is not lost silently.
- On save, a card's N labels expand into N existing `SourceRule` entries (one `name` each, same `types` and `relation`), deduplicated by `(kind, name, types, relation)`. The matcher, `policy_version`, historical snapshots and permission checks stay unchanged; saving the same label set twice yields the same rules.
- On read, saved single-source rules group into one card by `(kind, types, relation)`; a single rule degrades to one selected label. Rules with different types or relation are never merged.
- "View badcases" on a multi-label card shows the union of selected sources by default: the frontend calls the existing `candidate-source-reports` once per label in parallel, merges by creation time and unions `sourceTotal`/`labels`; a single-source view keeps the existing pagination. Cap labels per rule (20 suggested) and ask users to split beyond it.
- The right-hand report-label filter keeps its array semantics; when all labels are selected every chip renders selected, with select-all/clear. It still only filters the preview and never enters the rule.
- Compatibility: existing single-source policies need no migration; `name` remains; `policy_version` stays stable for the same expanded rules. A rule-level source set (`names: string[]`) is a later contract decision, out of scope here.

**Rejected: change `SourceRule.name` to `names: string[]` directly.** It expresses the intent more directly, but it also changes the contract, generated types, matching, validation, version hash and historical policy reads; the only benefit is skipping the read-time grouping. The UI-level expansion ships the behavior first; upgrade when rule-level cross-source semantics (such as group-level ordering) appear.

## Implementation

- Prototype `plans/ui-prototype-v2/harness-evolution.html`:
  - Add a `?u=admin&page=overview&tab=targets&demo=candidate-labels&variant=after` demo; `variant=before` backfills the current single-select baseline.
  - Before: a single source-name select and a "all / unlabelled" report-label filter.
  - After: source labels as a checked list with all selected by default, selected count, select-all/clear, self/discovery counts and at-least-one validation; the report header aggregates "3 sources", the label filter has every label selected plus select-all/clear, and rows show their source.
  - The save demo expands the multi-selection into several single-source rules and reports the expanded count; it does not call the backend.
- Design note `plans/ui-prototype-v2/design-v2.md`: record source-label multi-select, default-all, save-time expansion and the all-selected report-label default in the evolution-target overview section.
- Add the issue triple and a proposed Agent Note; place capture evidence and a re-runnable `capture.mjs` under `plans/ui-prototype-v2/evidence/candidate-source-labels/`.
- Do not change `apps/**`, `packages/contracts/**`, the database or matching.

## Implementation steps

1. Backfill the single-source dialog and right-hand label filter from the current implementation and capture the before baseline.
2. Implement source-label multi-select, default-all, select-all/clear, kind-switch reset and validation; add the right-hand union and all-selected label state.
3. Capture the after state at the same viewport, theme and data state; check 1280px and 1440px for overflow.
4. Add the design note, Agent Note, issue body and screenshots; run the documentation, flow and gate self-tests.

## Dependencies and boundary

- Depends on [#625](https://github.com/Shadow-Azure/harness-evolution/issues/625), which already provides per-target candidate sources, per-source reports and report-label filtering. It does not block or depend on the #720 entry redesign; this dialog content fits either entry.
- Boundary: only the prototype, design note, issue and Agent Note; no production frontend/backend, API, migration, matcher or historical-data change.
- Non-goals: do not change exact source-label matching, add fuzzy search or cross-workspace sources, redo report types/relation, or turn the report-label filter into rule scope.

## Verification

```sh
node plans/ui-prototype-v2/evidence/candidate-source-labels/capture.mjs before
node plans/ui-prototype-v2/evidence/candidate-source-labels/capture.mjs after
pnpm lint:docs
pnpm verify:flow
pnpm verify:docs
pnpm test:gates
```

- `capture.mjs` writes same-viewport, same-theme, same-data before/after PNGs; before is the prototype baseline backfilled from the implementation, after is the multi-select design.
- Open `?u=admin&page=overview&tab=targets&demo=candidate-labels&variant=after`: source labels start at 3/3; deselecting one changes the count to 2/3 and narrows the right-hand header and list; clearing disables save with an at-least-one message; switching the source kind resets to all labels of the new kind.
- The right-hand "label" filter is all-selected after the change; select-all/clear toggles it; report rows match the selected source labels.
- At 1280px and 1440px the dialog does not overflow horizontally; the source list and report cards scroll; checkboxes and select-all/clear are keyboard focusable.

## Acceptance

- A new source rule selects every available label of the current kind by default and supports deselect, select-all and clear; saving requires at least one label.
- Saving expands the multi-selection into several single-source rules with the same matching semantics, `types` and `relation`; saving the same set twice does not duplicate rules.
- Existing single-source rules read as one selected label; a historical label with no reports in the current window stays selected and marked instead of disappearing.
- The right-hand header and report list reflect the union of selected labels; the report-label filter stays multi-select, all-selected by default, with working select-all/clear.
- Before/after captures share viewport, theme and data state and label the baseline; production implementation is untouched.
- `pnpm lint:docs`, `pnpm verify:flow`, `pnpm verify:docs` and `pnpm test:gates` pass, and the prototype has no console errors.

## Gates and CI

- `pnpm verify:flow`: issue triple, state machine, `(#N)` linkage and PR diff scope.
- `pnpm lint:docs`: bilingual pairing, structural mirror and links for the issue and Agent Note.
- `pnpm verify:docs`: document structure, dead links and pairing record.
- `pnpm test:gates`: gate-script self-tests (scripts unchanged, expected green).
- The capture script needs local Chrome; CI runs the documentation and flow gates, not the screenshots.

## Non-goals

- No production frontend or backend; no `SourceRule` contract or database change.
- No change to candidate matching, report types, trace relation, permissions or historical run snapshots.
- No change to workspace-level label allowlists, report-label routing or `catalog_label` semantics.
- No redesign of the evolution-target card entry, overview charts or run detail.
