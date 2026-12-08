# Badcase type tab switches to a multi-select fed by catalog labels

English | [中文](bugfix-badcase-label-multiselect.md)

```yaml flow
kind: issue
id: bugfix-127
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
  - .agents/**
adr: []
github:
  number: 866
  url: https://github.com/Shadow-Azure/harness-evolution/issues/866
```

## Background

Requester ask from 2026-12-08: when picking labels in the workspace admin "Badcase 类型" (badcase types) tab, they want a multi-select dropdown whose options are the badcase labels already available in the database. The requester's screenshot shows the production page today: below the configured-label chips sits a free-text "输入 label" input with an "添加" (add) button.

Treating label configuration as pure typing has two costs: the configurator must already know which labels exist in the public catalog, and a typo or case mismatch silently creates a rule that never matches; meanwhile the distinct `catalog_label` set of public badcases in the database has no read-only endpoint, so the frontend cannot show the valid options. The interaction language has precedent: [#723](https://github.com/Shadow-Azure/harness-evolution/issues/723) introduced a label multi-select in the candidate-rules dialog (search, select-all/clear, per-item uncheck, height-capped scroll, per-option counts).

The requester confirmed the shape the same day: the top input should be a search box that live-filters the multi-select checkbox list below it — a standing search box with the checklist hanging underneath, not a button that opens a menu containing another search field. The V2 prototype (`plans/ui-prototype-v2/harness-evolution.html`) has already been updated to that shape; this issue carries the before/after prototype screenshots and the final design. Production implementation follows.

## Goals

- Replace the "输入 label + 添加" row in the V2 prototype's badcase-types tab with a standing search box plus a multi-select list underneath: options are the distinct labels already present on public badcases in the database, each showing its public case count.
- Clicking or focusing the search box expands the list below; typing live-filters the options; per-item checkboxes work, select-all only adds the currently visible (filtered) options, and clear empties the whole draft; checking and unchecking update the draft chips in place, equivalent to removing chips one by one; the footer keeps showing "已选 N / M · 标签来自公共 badcase 仓库"; clicking outside or pressing Escape collapses the list.
- The free-text entry goes away; saving stays unchanged: still a full-set atomic replace via `PUT /api/workspaces/{wid}/bad-case-labels` with history reassignment.
- Production adds a read-only options endpoint plus contract; the frontend `BadCaseLabelsTab.vue` adopts the same interaction.

## Design authority

- [17 §6 API](../../../plans/fullstack-design/17-workspace-bad-case-label-routing.md): existing GET/PUT bad-case-labels contracts; this issue adds the read-only `GET /api/workspaces/{wid}/bad-case-labels/options` endpoint, contract documented in the same section.
- [17 §7 workspace admin UI](../../../plans/fullstack-design/17-workspace-bad-case-label-routing.md): updated in this issue's prototype PR with the new wireframe and interaction; the standing search box with the multi-select list underneath is the UI authority.
- [design-v2 §5.3](../../../plans/ui-prototype-v2/design-v2.md): the #723 candidate-rule label multi-select precedent (search / select-all/clear / per-item uncheck / capped scroll / counts); this dropdown reuses the same language.
- [`bad_cases.catalog_label`](../../../plans/fullstack-design/06-database-design.md): the query projection extracted from `meta_data.label` by catalog sync; it is the data source for the options set, and no label dictionary table is created.

## Prototype before/after

Same 1500×900 CSS viewport, 2× clip, light theme; prototype uses stub data (8 demo labels; `ws-harness` preconfigured with `code-review` and `tool-use`). Before: the baseline prototype's free-text input with the add button. After: a standing search box with the multi-select list underneath — clicking or focusing the box expands the list, and typing `a` live-filters it to the 4 matching labels.

| Before · free-text input + add | After · standing search box | After · list expanded under the box | After · typing `a` live-filters |
| --- | --- | --- | --- |
| [![Before: free-text input with add button](https://github.com/Shadow-Azure/harness-evolution/releases/download/badcase-label-multiselect-prototype-20261208/before-badcase-labels-tab.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/badcase-label-multiselect-prototype-20261208/before-badcase-labels-tab.png) | [![After: standing search box, list collapsed](https://github.com/Shadow-Azure/harness-evolution/releases/download/badcase-label-multiselect-prototype-20261208/after-badcase-labels-tab.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/badcase-label-multiselect-prototype-20261208/after-badcase-labels-tab.png) | [![After: focusing the box expands the multi-select list](https://github.com/Shadow-Azure/harness-evolution/releases/download/badcase-label-multiselect-prototype-20261208/open-badcase-labels-tab.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/badcase-label-multiselect-prototype-20261208/open-badcase-labels-tab.png) | [![After: typing a filters the list to 4 matches](https://github.com/Shadow-Azure/harness-evolution/releases/download/badcase-label-multiselect-prototype-20261208/filtered-badcase-labels-tab.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/badcase-label-multiselect-prototype-20261208/filtered-badcase-labels-tab.png) |

Prototype changes: a `V2_CATALOG_LABELS` stub (returned by the options endpoint in production) and the `v2LabelPicker` renderer — a standing search box on top, with the menu holding only the checkbox list and the footer ("已选 N / M · 标签来自公共 badcase 仓库" plus select-all/clear); clicking or focusing the box expands the list, typing filters it in place (with a "没有匹配的标签" empty state), checks update the draft and refocus the box, select-all adds only the currently visible options, clear empties the draft, and clicking outside or pressing Escape collapses it; `plans/ui-prototype-v2/evidence/badcase-label-multiselect/capture.mjs` produced the four screenshots above, and `smoke.mjs` exercises check/search filtering/empty state/filtered select-all/clear/outside-click and Escape dismissal/save end to end. Design doc [17 §7](../../../plans/fullstack-design/17-workspace-bad-case-label-routing.md) now carries the new wireframe.

## Implementation

1. Contract and API: `packages/contracts` gains the `GET /api/workspaces/{wid}/bad-case-labels/options` response (`items: { label, count }[]`, sorted by label); `apps/api` adds the read-only endpoint next to the workspace bad-case-labels routes, readable by workspace members, querying distinct `bad_cases.catalog_label` with public case counts; run `pnpm contract:generate` after the interface change.
2. Frontend: `apps/web/src/api/workspaces.ts` adds the options query and a `queryKeys` entry; `BadCaseLabelsTab.vue` replaces the free-text input with the standing search box plus the multi-select list underneath — click/focus expands, typing live-filters, options come from the options query, with per-item checkboxes, select-all over visible options, clear, and the footer counter; checks update the existing draft and saving keeps the existing PUT flow.
3. Tests: API tests cover permissions (members read, non-members 403/404), distinct ordering, count semantics, and an empty database returning an empty list; web component tests cover option rendering, check-to-chip and dirty coupling, clearing, and read-only roles rendering neither dropdown nor save button.
4. Docs and flow: 17 §6/§7/§8 were updated in this issue's prototype PR; the implementation PR adds an Agent Note recording the "options are queried live, no dictionary table" decision.

## Implementation steps

1. Contract and API tests first: options permissions, ordering, distinctness, counts; implement the endpoint and run `pnpm contract:generate`.
2. Wire the options query into the frontend, rework `BadCaseLabelsTab.vue` into the multi-select dropdown, and update component tests.
3. Accept interactions against the prototype screenshots and 17 §7; run gates (contract:check, lint/typecheck, related tests).
4. Add an Agent Note and open the PR (title carries this issue number).

## Dependencies and boundary

- Dependencies: none blocking; label routing (17) has shipped, and `bad_cases.catalog_label` plus the association tables exist.
- Boundary: contract artifacts, the API endpoint and its tests, `BadCaseLabelsTab.vue` with the API client/queryKeys, the V2 prototype and evidence scripts (done), design doc 17, the flow trio, and an Agent Note. Screenshots travel as release assets and stay out of the repository.
- Non-goals: no changes to the PUT contract, save transaction, or history reassignment; no persistent label dictionary or standalone label management page; no free-form label creation inside the dropdown; no pagination or virtual scrolling for options.

## Verification

```sh
pnpm contract:generate && pnpm contract:check
pnpm lint:api && pnpm typecheck:api
pnpm test:api -- tests/workspaces
pnpm --filter @harness/web exec vitest run src/pages/workspaces/components/BadCaseLabelsTab.test.ts
pnpm typecheck:web && pnpm lint:web
pnpm verify:flow && pnpm lint:docs
node plans/ui-prototype-v2/evidence/badcase-label-multiselect/smoke.mjs plans/ui-prototype-v2/harness-evolution.html
```

- After `fixtures:seed`, `GET /api/workspaces/{wid}/bad-case-labels/options` returns the distinct public labels present in fixtures; options are unchanged across a `PUT` save (options read public facts only, never the rules table).
- The prototype smoke prints `SMOKE OK`: checking adds a chip, search filters (with the no-match empty state), select-all yields 8, filtered select-all only adds visible options, clear returns to the empty state, outside click and Escape both dismiss, and saving raises "Badcase 类型已保存，历史数据已重新划分" with the list collapsed.

## Acceptance

- Workspace admin → badcase types: an admin sees the standing "搜索标签" box; clicking or focusing it expands the multi-select list underneath, with options as the lexicographic set of database public labels, each with its public case count; typing live-filters (no match shows "没有匹配的标签"); per-item checks, filtered select-all, clear, and chip removal update live and show "有未保存更改".
- The page no longer shows the "输入 label" free text or the "添加" button; viewer/member roles are read-only with neither search box nor save button.
- Saving keeps the existing PUT contract, success toast, and history reassignment; clicking outside or pressing Escape collapses the list; leaving the tab with unsaved changes discards the draft.
- The options endpoint has correct permissions, distinctness, and counts, and the contract matches generated types; before/after screenshots share the same viewport (attached in this issue).
- Related unit tests, `pnpm contract:check`, `pnpm verify:flow`, and `pnpm lint:docs` are green.

## Gates and CI

- CI `api-static`: `pnpm lint:api`, `pnpm typecheck:api`, `pnpm contract:check` (this issue changes the contract).
- CI `unit-tests-api` / `api-coverage`: the options endpoint tests join `pnpm test:api` with coverage at or above the threshold.
- CI web: `pnpm typecheck:web`, `pnpm lint:web`, and the `BadCaseLabelsTab` component tests.
- CI `docs-flow`: `pnpm test:gates`, `pnpm verify:docs`, `pnpm verify:flow --diff`; the bilingual trio is re-recorded with `pnpm record:i18n`.

## Non-goals

- No changes to the `PUT /api/workspaces/{wid}/bad-case-labels` contract, save transaction, or history reassignment semantics.
- No persistent label dictionary table or label management page; options always come live from `bad_cases.catalog_label`.
- No free-form "create label" input inside the search box; labels absent from the database never appear as options.
- No pagination, virtual scrolling, or cross-workspace label comparison for options.
