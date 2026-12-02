# Redesign the candidate-rule entry on evolution target cards

English | [中文](bugfix-candidate-rule-entry.md)

```yaml flow
kind: issue
id: bugfix-89
milestone: bugfix
depends: []
priority: P2
status: ready
scope:
  - plans/ui-prototype-v2/**
  - plans/fullstack-design/**
  - .agents/flow/**
  - .agents/notes/**
adr:
  - ../../notes/proposed/feature/2026-12-02-candidate-rule-entry-redesign.md
github:
  number: 720
  url: https://github.com/Shadow-Azure/harness-evolution/issues/720
```

## Background

Each target card in the overview's right-hand column ends with a candidate-rule summary: the left side reads "默认规则" or "默认规则 + 自定义来源 · N 条" / "仅自定义来源 · N 条", and the right side is an outlined button labelled "候选规则" that opens the target's potential bad-case candidate rules. The row comes from the per-target candidate-source capability in [#625](https://github.com/Shadow-Azure/harness-evolution/issues/625) and is the only entry point for inspecting and changing the policy.

The row has three presentation problems. First, the label has no subject: "默认规则" does not say it belongs to candidate rules, and it differs in meaning from the button of the same name, so the row reads as a label plus a jump link. Second, the action is a noun: "候选规则" repeats the object and does not tell users whether it opens, edits or toggles, especially beside "编辑 / 移除" above. Third, states have no hierarchy: default and custom policies use the same faint text, so scanning targets does not reveal which ones have custom rules; the divider also turns the row into a footer that is easy to miss.

The current V2 prototype does not contain this entry: the prototype comparison from [#625](https://github.com/Shadow-Azure/harness-evolution/issues/625) stopped on an unmerged branch, so the entry exists only in the implementation. This issue therefore brings the current implementation form into the prototype as a baseline, then redesigns it. Only the prototype and design notes change; implementation is out of scope.

## Goals

- Add the candidate-rule entry to the prototype so the overview's right column matches the current implementation.
- Keep the information architecture and candidate-rule dialog unchanged while redesigning the entry: it sits directly with the target title, states are recognisable at a glance, the action is explicitly "调整", and the whole row is clickable.
- Record the change with before/after captures at the same viewport, theme and data state, as design input for a later implementation issue.

## Prototype comparison

| Before · prototype baseline backfilled from the current implementation | After · redesign |
| --- | --- |
| ![Before · prototype baseline backfilled from the current implementation](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/b838f5a51182dc14f200c365d887a5cdceaba3aa/plans/ui-prototype-v2/evidence/target-rule-entry/before-targets.png) | ![After · redesign](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/b838f5a51182dc14f200c365d887a5cdceaba3aa/plans/ui-prototype-v2/evidence/target-rule-entry/after-targets.png) |

| Before · one card (default plus custom) | After · one card (default plus custom) |
| --- | --- |
| ![Before · one card (default plus custom)](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/b838f5a51182dc14f200c365d887a5cdceaba3aa/plans/ui-prototype-v2/evidence/target-rule-entry/before-card.png) | ![After · one card (default plus custom)](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/b838f5a51182dc14f200c365d887a5cdceaba3aa/plans/ui-prototype-v2/evidence/target-rule-entry/after-card.png) |

[Download the single-file interactive prototype](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/harness-evolution.html?raw=true). Open the downloaded HTML and append `?u=admin&page=overview&tab=targets`; the right-hand "进化对象" list then contains default, default plus custom and custom-only entry states. Click the whole row to open the candidate-rule dialog.

## Design authority

- [Frontend design §6.2](../../../plans/fullstack-design/08-frontend-implementation.md#62-交互与-url): components and interaction boundary of the target overview's right column.
- [API design §4.20](../../../plans/fullstack-design/05-api-design.md#420-自进化预览与启动v2): modes and source contract of target candidate rules.
- [Database design §7.5](../../../plans/fullstack-design/06-database-design.md#75-v2-口径空间--触发点--潜在--归因三态): workspace, trigger and potential bad-case semantics.
- [V2 design §5.3](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/design-v2.md#53-双视角bad-case--进化对象): information hierarchy and disabled-target rules of the target overview.
- [Candidate-source Agent Note](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/feature/2026-11-26-target-candidate-sources.en.md): data and interaction boundary of per-target candidate sources.

## Implementation

- Prototype `plans/ui-prototype-v2/harness-evolution.html`:
  - Both enabled and disabled target cards render the candidate-rule entry directly below the target title and before the members and stats, as a full-row button: slider icon, "候选规则" label and state chip on the left, "调整 →" on the right.
  - The state chip distinguishes three modes: default (neutral), default plus custom · N sources (purple), custom only · N sources (blue).
  - The entry carries a `title` (current policy description) and an `aria-label` (adjust the candidate rules of the named target); hover, keyboard focus and click all give feedback.
  - Clicking opens the candidate-rule dialog; in the prototype it only demonstrates mode switching, while source-level editing keeps the existing implementation and stays out of this redesign.
  - Prototype data gains the three policy examples, covering single-member and multi-member targets, to show the states.
- Design note `plans/ui-prototype-v2/design-v2.md`: record the entry states and action in the target overview section.
- Add the issue trio and an Agent Note, and embed before/after captures at the same viewport.
- Do not change `apps/**`, `packages/contracts/**` or any production implementation.

## Implementation steps

1. Backfill the current implementation form into the prototype and capture the before baseline at a fixed viewport.
2. Apply the redesign, capture the after state, and verify default, default plus custom, custom-only and disabled-target presentations.
3. Add the design note, Agent Note and captures, and sync the issue body.
4. Run the documentation, flow and gate self-tests.

## Dependencies and boundary

- Dependencies: none. [#625](https://github.com/Shadow-Azure/harness-evolution/issues/625) already provides per-target candidate rules and the dialog.
- Boundary: only the prototype, design notes and flow documents; frontend implementation belongs to a later issue.
- Do not commit production workspaces, report records or real screenshots.

## Verification

```sh
node plans/ui-prototype-v2/evidence/target-rule-entry/capture.mjs before
node plans/ui-prototype-v2/evidence/target-rule-entry/capture.mjs after
pnpm lint:docs
pnpm verify:flow
```

- `capture.mjs` writes before/after captures at the same viewport and theme; before is the prototype backfilled from the implementation, after is the redesign.
- Open `?u=admin&page=overview&tab=targets`: the three target cards show "默认＋自定义 · 2 条", "默认", "默认" respectively; switch to `&ws=ws-agent` to see "仅自定义 · 1 条". Clicking the entry opens the candidate-rule dialog with no console errors.
- At 1280px and 1440px the entry does not wrap or overflow; Tab focuses it, and the `aria-label` matches the visible copy.

## Acceptance

- Enabled and disabled target cards both present the entry as "候选规则 + state chip + 调整 →", with distinguishable default, default plus custom and custom-only states.
- The entry is a full-row button, clickable and keyboard-focusable, with `title` and `aria-label` describing the current policy.
- Before/after captures use the same viewport, theme and data state and label the baseline and the redesign.
- The design note records the entry rules; the Agent Note explains the trade-offs and the follow-up implementation boundary.
- `pnpm lint:docs` and `pnpm verify:flow` pass, and the prototype has no console errors.
- No production implementation file changes.

## Gates and CI

- `pnpm verify:flow`: issue trio, state machine and PR diff scope.
- `pnpm lint:docs`: bilingual pairing, format and links for the issue and Agent Note.
- `pnpm verify:docs`: document structure, dead links and pairing records.
- `pnpm test:gates`: gate self-tests (no script changes here, so they should stay green).
- CI `docs-flow`, `flow-online` and all static/test lanes; no implementation changes, so all are expected to pass.

## Non-goals

- Do not change modes, source editing or per-source report inspection inside the candidate-rule dialog.
- Do not change the rest of the target card, the "编辑" / "移除" actions or the enable flow for disabled targets.
- Do not implement frontend code or change APIs/data models; a later issue owns implementation.
- Do not adjust the overview trend chart, distribution chart or potential bad-case list.
