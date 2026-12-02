This is by an automated agent, not a human.

# Implement the redesigned candidate-rule entry on evolution target cards

English | [中文](bugfix-candidate-rule-entry-impl.md)

```yaml flow
kind: issue
id: bugfix-93
milestone: bugfix
depends:
  - bugfix-89
priority: P2
status: ready
scope:
  - apps/web/**
  - tests/**
  - plans/ui-prototype-v2/**
  - .agents/**
adr: []
github:
  number: 735
  url: https://github.com/Shadow-Azure/harness-evolution/issues/735
```

## Background

[#720](https://github.com/Shadow-Azure/harness-evolution/issues/720) redesigned the candidate-rule entry in the prototype and merged it into main (PR #721): a full-row button right next to the object title, with a slider icon and a "候选规则" label on the left, a status chip that distinguishes default (neutral), default＋custom · N (purple), and custom-only · N (blue), and an "调整 →" verb action on the right, complete with `title` and `aria-label`. That issue's delivery boundary explicitly stated "prototype and design notes only, no implementation changes", leaving production implementation to this issue. Production still shows the pre-redesign shape: `apps/web/src/pages/overview/components/TargetSideList.vue` renders the entry as a footer summary line at the end of each card ("默认规则", "默认规则 + 自定义来源 · N 条", "仅自定义来源 · N 条") plus an outlined "候选规则" button — the label has no subject, the action is not a verb, and the status carries no visual hierarchy, so the row is easy to miss next to the card's other actions. The 2026-12-02 closure smoke test (workspace `reports/2026-12-02/pr720-close-flow/`) compared two production cards against three prototype cards at the same viewport and confirmed that this gap is exactly the scope of this issue.

## Goals

- Implement the redesigned entry in production: enabled and disabled cards both render a full-row button (slider icon, "候选规则" label, status chip, "调整 →") right after the title and before members and stats, replacing the footer summary line.
- Make the three chip states distinguishable: default (neutral), default＋custom · N (purple), custom-only · N (blue), where N comes from the deduplicated source-rule count of the object's `candidatePolicy`.
- Give the entry a `title` (current policy description) and an `aria-label` (adjust this object's candidate rules) with hover, keyboard-focus, and click feedback; clicking the row opens the existing candidate-rule dialog, whose behavior stays unchanged.
- Land three-state comparison screenshots (including the blue chip at `&ws=ws-agent`) following the `capture.mjs` convention, closing the evidence gap registered as observation DP3 in the #720 review.

## Design basis

- [Frontend design §6.2 Interaction and URL](../../../plans/fullstack-design/08-frontend-implementation.md#62-交互与-url): component and interaction boundaries of the overview targets column; this issue only replaces the entry presentation, not the page structure.
- [API design §4.20 Evolution preview and launch (V2)](../../../plans/fullstack-design/05-api-design.md#420-自进化预览与启动v2): the object candidate-rule mode and source contract; `candidatePolicy` already exists and this issue does not touch the contract.
- [V2 design notes §5.3](../../../plans/ui-prototype-v2/design-v2.md#53-双视角bad-case--进化对象): the finalized state naming, colors, and action for the entry.
- [Prototype harness-evolution.html](../../../plans/ui-prototype-v2/harness-evolution.html): the redesigned entry shape and three-state data samples (`?u=admin&page=overview&tab=targets` and `&ws=ws-agent`).
- Agent Note `proposed/feature/2026-12-02-candidate-rule-entry-redesign.md`: redesign trade-offs and implementation boundary — reuse design tokens and add no new color sources.
- Agent Note `implemented/feature/2026-11-26-target-candidate-sources.md`: data and interaction boundaries of object-level candidate sources.

## Implementation content

- `apps/web/src/pages/overview/components/TargetSideList.vue`: remove the footer `.rule-entry` summary line and render a full-row button after the title line and before members and stats — slider icon, "候选规则" label, status chip, "调整 →"; enabled and disabled cards both render it, with disabled cards showing a lower-contrast chip; the row is clickable and keyboard-focusable, carries `title` and `aria-label`, and shows visible hover and `focus-visible` feedback.
- Compute the status chip from the object's `candidatePolicy`: `mode: default` shows neutral "默认"; `combined` shows purple "默认＋自定义 · N 条"; `custom` shows blue "仅自定义 · N 条"; N is the deduplicated source-rule count, matching the prototype's `v2CandidateLabel`.
- `apps/web/src/pages/overview/components/TargetsOverview.vue`: clicking the entry still opens the existing candidate-rule dialog (`CandidateRules`); the mode switching and source editing inside the dialog stay unchanged.
- Styles reuse existing design tokens and add no new color sources; `verify:web-style` stays green.
- Tests: component tests or `tests/e2e` cover the three states, full-row click, keyboard Tab focus, `aria-label` matching the visible text, and no wrapping or overflow at 1280 and 1440 viewports.
- `plans/ui-prototype-v2/evidence/`: land three-state comparison screenshots (including the `&ws=ws-agent` blue chip) following the existing `capture.mjs` convention, with captions marking the "implemented" versus prototype "finalized" comparison.
- Agent Note: move `proposed/feature/2026-12-02-candidate-rule-entry-redesign.md` into `implemented` or add an implementation record describing landing trade-offs and any prototype differences.

## Implementation steps

1. Failing tests first: assert the current entry is the old shape (footer summary line plus outlined button), then write redesign assertions (full-row button, three chip states, keyboard reachability) and confirm they are red.
2. Rework `TargetSideList.vue` and its styles while keeping the dialog wiring in `TargetsOverview.vue` unchanged; bring component tests to green.
3. Add E2E assertions for the three states, keyboard reachability, and the 1280/1440 viewports; land three-state comparison screenshots following `capture.mjs`.
4. Move or add the Agent Note, sync both languages with `pnpm record:i18n`, and run the independent verification and gate self-check.

## Dependencies and delivery boundary

- Dependencies: bugfix-89 (#720 prototype redesign) is merged; the candidate-rule dialog and the `candidatePolicy` contract come from the merged [#625](https://github.com/Shadow-Azure/harness-evolution/issues/625).
- Non-goals: no changes to the mode/source editing inside the candidate-rule dialog; no changes to the card's other information or the "编辑 / 移除" actions; no API or data-model changes.

## Independent verification

```sh
pnpm typecheck:web && pnpm lint:web
pnpm test:web
pnpm test:e2e --pattern 候选规则
pnpm verify:web-style && pnpm verify:flow && pnpm lint:docs
```

- Open the production equivalent of `?u=admin&page=overview&tab=targets`: the three cards show "默认＋自定义 · 2 条", "默认", and "默认" respectively, and the `ws-agent` workspace shows "仅自定义 · 1 条", matching the prototype at the same viewport.
- Keyboard Tab can focus the entry, `aria-label` matches the visible text, and the entry does not wrap or overflow at 1280 or 1440 viewports.
- Clicking the row opens the existing candidate-rule dialog with no console errors; `verify:web-style` reports no new color sources.

## Acceptance criteria

- Enabled and disabled cards both present "候选规则 + status chip + 调整 →" with the three states distinguishable.
- The entry is a full-row button that is clickable and keyboard-focusable, with `title` and `aria-label` describing the current policy.
- Compared with the prototype at `?u=admin&page=overview&tab=targets` in the same viewport, the entry shape matches; three-state comparison screenshots (including the blue chip) are landed.
- No new design-token color sources; `verify:web-style`, `verify:flow`, and `lint:docs` pass, and E2E plus component tests are green.

## Gates and CI

- `pnpm test:web`, `pnpm test:e2e`, `pnpm typecheck:web`, `pnpm lint:web`, `pnpm verify:web-style`, `pnpm verify:flow`, `pnpm lint:docs`; no new gates.
- If the entry styles touch the first-screen bundle boundary, run `pnpm verify:bundle` as well.

## Non-goals

- No changes to mode switching, source editing, or per-source report views inside the candidate-rule dialog.
- No changes to the card's other information, the "编辑" and "移除" actions, or the enable flow for disabled objects.
- No API or data-model changes; the `candidatePolicy` contract stays as is and `contract:generate` is not re-run.
- No adjustments to the overview trend chart, distribution chart, or the potential bad-case list.
