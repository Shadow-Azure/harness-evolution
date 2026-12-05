# Group step-4 attribution results by case with a full-width description row

English | [中文](bugfix-step4-attribution-row-layout.md)

```yaml flow
kind: issue
id: bugfix-119
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - plans/ui-prototype-v2/**
  - plans/fullstack-design/08-frontend-implementation.md
  - plans/fullstack-design/18-multi-member-evolution-target.md
  - plans/2026-12-05-pr838-review.md
  - apps/web/src/pages/evolution/**
  - tests/e2e/**
  - .agents/flow/**
  - .agents/notes/**
adr: []
github:
  number: 833
  url: https://github.com/Shadow-Azure/harness-evolution/issues/833
```

## Background

In production "Evolution → Run detail → Step 4 · Object attribution" at a 1500×837 viewport (the user screenshot is 3000×1674 @2x), the table squeezes "Problem / description" into a column about one quarter of the width. The production component also renders the full `row.description`, so a description of several hundred characters stretches its row beyond 500px. The short case, member, report-ID and category columns end early, leaving a large empty band from the row bottom to the next row; the dashed separator of a multi-member case spans the whole table and floats above the group together with the "2 member reports" badge. The two red boxes in the user screenshot mark the top of one extremely tall row and the next multi-member group separator, which points at both problems.

### Prototype comparison

The prototype `plans/ui-prototype-v2/harness-evolution.html` also uses a 9-column table for step 4 (source bad case / evolution object · attribution member / attribution report ID / category / problem description / result source / confidence / clustering / my feedback), but `.rep td.attr-desc span` has `-webkit-line-clamp: 2`. Production `StepAttribution.vue` renders `<td class="desc">{{ row.description }}</td>` without that clamp, so production is much more likely to grow extremely tall rows. The prototype's clamp only hides the symptom: the description is still confined to a roughly 390px column, long text shows only two lines with no way to expand, and the dashed line before a multi-member group remains. This issue therefore rebuilds the prototype's step-4 result area and asks a follow-up implementation PR to apply it to production, instead of only adding a clamp.

| Before · attribution result list | After · attribution result list |
|---|---|
| ![Before · attribution result list](https://github.com/Shadow-Azure/harness-evolution/releases/download/step4-attribution-layout-evidence-20261205/before-step4-list.png) | ![After · attribution result list](https://github.com/Shadow-Azure/harness-evolution/releases/download/step4-attribution-layout-evidence-20261205/after-v2-step4-list.png) |

| Before · full step-4 card | After · full step-4 card |
|---|---|
| ![Before · full step-4 card](https://github.com/Shadow-Azure/harness-evolution/releases/download/step4-attribution-layout-evidence-20261205/before-step4-card.png) | ![After · full step-4 card](https://github.com/Shadow-Azure/harness-evolution/releases/download/step4-attribution-layout-evidence-20261205/after-v2-step4-card.png) |

After · long description expanded in place:

![After · long description expanded](https://github.com/Shadow-Azure/harness-evolution/releases/download/step4-attribution-layout-evidence-20261205/after-v2-step4-expanded.png)

The screenshots are produced by `plans/ui-prototype-v2/evidence/step4-attribution-layout/capture.mjs` at 1500×900 with the same synthetic long description; the baseline is prototype `3ba4899a`, using only the built-in demo run `EV-20261109-01` and no production content.

### Layout consistency revision

The first prototype iteration switched structure by report count: a single report showed the case ID inline in the metadata row, while multi-report/failure cases added a group header. The requester reported that "the same bad case gets a different layout depending on its attribution result, which is tiring." After checking the prototype's existing grouping pattern (step 5 `member-group` uses one fixed group header plus grouped items), the design now gives **every case the same header**: one report, several reports, failure or no report all show case ID, case object and a fixed badge slot on the right, with report rows underneath. The previous mixed-layout after screenshot is [here](https://github.com/Shadow-Azure/harness-evolution/releases/download/step4-attribution-layout-evidence-20261205/after-step4-list.png); the final images use `after-v2-*`.

## Goals

- Turn the prototype's step 4 into a case-grouped result list: **every case has one uniform header** (case ID, case object, fixed badge slot on the right); one report, several reports, failure and no-report cases share the same layout instead of changing structure with the attribution result.
- Give every report one compact metadata row (member, report ID, category, result source, confidence, clustering state, feedback) plus one full-width description row; clamp the description to two lines and expand/collapse in place.
- Separate groups with a solid border and use dashed lines only between member reports inside a group; remove the table-wide dashed line before a group so the group header badge no longer floats.
- Keep fields, deep links, feedback and multi-member/object-level/failure semantics unchanged; do not change contracts or backend data.
- In production, replace the step-4 table with the new prototype so long descriptions no longer enter a narrow column or stretch rows to hundreds of pixels.

## Design authority

- [08 §10.1 run-detail structure / §10.2 interactions](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/08-frontend-implementation.md#101-结构): step-4 presentation and deep-link rules; this issue changes only the presentation arrangement and keeps every field and link.
- [18 §6.4 run detail](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/18-multi-member-evolution-target.md#64-run-详情): step 4 shows "evolution object · attribution member"; member reports carry their member, object-level reports are marked "object-level". Group headers and member rows must preserve that attribution.
- [design-v2.md §7.1.1](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/design-v2.md): prototype semantics for case grouping and member reports; this issue replaces the rowspan description with grouped rows.
- `apps/web/src/pages/evolution/components/StepAttribution.vue`: `caseGroups`, `categoryLabel`, `sourceLabel`, `AttributionFeedback` and deep links already exist; the new layout reuses them and turns the rowspan/mixed layout into one uniform case header plus report rows.
- Prototype evidence script and screenshots: `plans/ui-prototype-v2/evidence/step4-attribution-layout/` (script committed, screenshots attached to a GitHub release).

## Implementation

### 1. Prototype (the prototype PR for this issue)

- `plans/ui-prototype-v2/harness-evolution.html`: replace the step-4 table in `evStepAttr()` with a `.af-results` grouped list; add `evReportBlock()` / `evCaseFailureBlock()` / `evDescBlock()`; `evInitDescToggles()` reveals the expand control only when the text actually overflows; the `ev-desc-toggle` action expands/collapses in place; add `.af-case` / `.af-report` / `.af-desc` styles.
- Every case renders a header, including single-report cases. The fixed badge slot shows the report count, "Attribution failed" or "No report"; the dashed border is applied only to `.af-report + .af-report` inside a group.
- Update `plans/ui-prototype-v2/design-v2.md` §7.1.1 to say "group by case + metadata row + full-width description" and remove the rowspan wording.
- `plans/ui-prototype-v2/evidence/step4-attribution-layout/capture.mjs` produces the before/after evidence; screenshots are attached to this issue through a GitHub release and are not committed.

### 2. Production (follow-up implementation PR, not in the prototype PR)

- `StepAttribution.vue`: replace `table.rep` with the grouped list (reuse `caseGroups`, `categoryLabel`, `sourceLabel`, `afMembership`); metadata row plus full-width description row; clamp to two lines with in-place expansion; solid borders between groups, dashed borders inside a group; keep `AttributionFeedback` and deep links.
- Tests: keep the existing "非该对象问题" / "2 份成员报告" assertions in `StepContent.test.ts` / `RunDetailConformance.test.ts`; add rendering assertions for multi-member groups, object-level rows, failure rows, long-description expansion and feedback buttons.
- Docs: update the step-4 row in 08 §10 and the group/description wording in 18 §6.4.
- Do not change `StepAttributionRow`, contracts or APIs; do not change the step-5/6 source tables.

## Implementation steps

1. Prototype: change `evStepAttr`, CSS and the expand interaction; update `design-v2.md` §7.1.1.
2. Prototype: run `capture.mjs` at 1500×900 for before/after, review every image; upload the screenshots to the release and reference them from this issue.
3. Review the prototype: fields, badges, separators, expand behavior and data semantics.
4. Production implementation PR: replace the `StepAttribution` table and styles, add tests and update the 08/18 docs.
5. In the production PR, take before/after at 1500×837 and 1366×768 and confirm long descriptions no longer stretch rows, expansion works and feedback/deep links do not regress.

## Dependencies and boundary

- Dependencies: none.
- Boundary: the prototype PR only changes `plans/ui-prototype-v2/**`, `design-v2.md`, flow files and the evidence script; production `apps/web/**` is delivered by a follow-up implementation PR. This is a presentation rearrangement only; attribution/clustering algorithms and APIs stay unchanged.

## Verification

```sh
cd plans/ui-prototype-v2/evidence/step4-attribution-layout
node capture.mjs after
```

- Produces `after-step4-card.png` / `after-step4-list.png` / `after-step4-expanded.png` (uploaded to the release as `after-v2-*`); at 1500×900 a long description shows two lines and "展开全文", expanding shows the full text and "收起"; a multi-member group shows `2 份成员报告` in its header, dashed lines between member reports and solid lines between groups.

Before baseline:

```sh
git show 3ba4899a:plans/ui-prototype-v2/harness-evolution.html > /tmp/prototype-before.html
cd plans/ui-prototype-v2/evidence/step4-attribution-layout
PROTOTYPE_HTML=/tmp/prototype-before.html node capture.mjs before
```

```sh
pnpm verify:flow
pnpm lint:docs
```

- Both green.

## Acceptance

- Failure/object-level/member-level rows still show their original category, source, confidence, clustering state and feedback; source bad-case and attribution-report deep links are unchanged.
- Every case has one header (case ID, case object, fixed badge slot), including single-report cases; one-report, multi-report, failure and no-report cases share the same header structure; dashed lines appear only between reports inside a group, never before the group.
- Long descriptions default to two lines and expand/collapse; the description spans the full row; at 1500×900 the hundreds-of-pixels empty bands from the production screenshot no longer appear.
- After production implementation, 1500×837 / 1366×768 show no extremely tall rows and feedback, restore and exclude interactions do not regress.

## Gates and CI

- `pnpm verify:flow`, `pnpm lint:docs`.
- The production implementation PR also runs `pnpm typecheck:web`, `pnpm test:web`, `pnpm test:gates` and focused E2E.
- The prototype PR does not run production tests; screenshot evidence is provided as release attachments and not committed.

## Non-goals

- No changes to step-4 data semantics, attribution/clustering algorithms, contracts or the database.
- No changes to the step-5/6 source tables, run list or wizard.
- Do not commit production screenshots or Session content.
- Do not rearrange the whole run-detail page; only the step-4 result area changes.
