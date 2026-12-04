# Implement the compact evolution run list

English | [中文](bugfix-evolution-run-compact-list-impl.md)

```yaml flow
kind: issue
id: bugfix-107
milestone: bugfix
depends:
  - bugfix-103
priority: P2
status: in-progress
scope:
  - .agents/flow/issues/bugfix-evolution-run-compact-list-impl*
  - .agents/notes/**
  - apps/api/app/api/evolution_workspace.py
  - apps/api/app/service/evolution/runs.py
  - apps/api/tests/**
  - packages/contracts/**
  - apps/web/src/api/evolutionRuns*
  - apps/web/src/composables/useEvolutionRuns*
  - apps/web/src/pages/evolution/**
  - apps/web/src/pages/shell-pages.test.ts
  - apps/web/src/test/server.ts
  - tests/e2e/**
  - plans/fullstack-design/**
  - plans/ui-prototype-v2/**
adr:
  - ../../notes/proposed/feature/2026-12-04-evolution-run-compact-list-impl.md
github:
  number: 789
  url: https://github.com/Shadow-Azure/harness-evolution/issues/789
```

## Background

#757 delivered only the prototype, before/after screenshots, design notes and an Agent Note. Production `pages/evolution/Index.vue` still renders a "running" group and a "history" group of roughly 150px run cards: there is no single timeline and no way to narrow runs by status, object, time or policy. With a dozen runs, confirming one run's status or finding one object's history means scrolling between two groups. The V2 prototype already defines a single list, four filters, 10 rows per page and roughly 80px compact rows; this issue brings that design to the production page and the run-list API.

## Goals

- Merge running and history into one list ordered by creation time descending, 10 rows per page by default, with no group headings.
- Put creation-time range, status, object and policy filters plus "Reset" in the list header; any filter change returns to page 1. Show the total, page number and previous/next at the bottom, with an empty state when nothing matches.
- Keep title, status badge, start time, object chip, object count, bad-case window, workspace, policy, cache switch, six statistics, progress/final result and pause/resume in each row; keep rows around 80px, truncate the title to one line and keep the full text in `title`.
- Let the workspace run-list API accept `from` / `to` / `status` / `object` / `policy` / `page` / `pageSize`, returning `items`, `total`, `page`, `pageSize` and filterable `objects`. Keep the legacy `/api/evolution/runs` `running` / `history` shape unchanged so existing callers do not break.
- Keep behavior boundaries intact: run detail, launch wizard, attribution, clustering, evaluation and the pause/resume state machine are not rewritten; only list reading and presentation change.

## Design authority

- [08 §8 Evolution list page](../../../plans/fullstack-design/08-frontend-implementation.md#8-自进化列表页pagesevolutionindexvue): current component tree, empty state and page scrolling; this issue replaces grouped cards with one list plus filters and pagination.
- [05 §3.5 Evolution runs](../../../plans/fullstack-design/05-api-design.md#35-自进化运行): `RunCard` fields and the `policy` / `cacheEnabled` contract; this issue adds a paginated list response.
- [V2 design §7.6 Evolution run list](../../../plans/ui-prototype-v2/design-v2.md#76-自进化运行列表): single list, four filters, 10 rows per page and compact row structure.
- [Interactive prototype `plans/ui-prototype-v2/harness-evolution.html`](../../../plans/ui-prototype-v2/harness-evolution.html): `evRenderList`, `evRunCard` and the filter/pagination interactions are the visual and behavior baseline.
- [issue #757](https://github.com/Shadow-Azure/harness-evolution/issues/757): the delivered prototype, evidence script and before/after screenshots.
- [Agent Note](../../notes/proposed/feature/2026-12-04-evolution-run-compact-list-impl.en.md): scope, status mapping and the client/server pagination trade-off for production.

## Implementation

- `EvolutionRunPage` contract: `items: RunCard[]`, `total: int`, `page: int`, `pageSize: int`, `objects: string[]`; `pageSize` defaults to 10 and accepts 1..50.
- `GET /api/workspaces/{wid}/evolution/runs` gains query parameters: `from` / `to` (inclusive natural-day range), `status` (`active | paused | done | failed | all`), `object` (member name; a multi-member run matches any member), `policy` (`default | custom | all`), `page` and `pageSize`.
- `EvolutionRunService.list_page`: read the workspace runs, project cards and order by `createdAt` descending; map status to "running (preparing/running/blocked)", "paused", "done (completed/interrupted)" or "failed"; match objects against run snapshot members and policy against `policy.preset`; compute `total` and distinct object names after filtering, then slice the requested page and clamp an out-of-range page to the last page.
- The legacy `GET /api/evolution/runs` keeps returning `EvolutionRunList` with `running` / `history`; the service `list()` signature does not change, and the workspace page uses the new page response.
- Frontend `Index.vue` owns filter and page state; `useEvolutionRuns` puts the condition into the query key and requests the workspace endpoint. Add `RunList.vue` (list card, filter header, pager) and `RunRow.vue` (compact row, status badge, error tooltip, pause/resume), and remove the list's use of `RunGroup` / `RunCard`.
- Rows keep every field and interaction from the old cards: clicking opens the detail route; failed/interrupted error summaries use a tooltip; pause/resume calls `RunControl` without navigating.
- The object dropdown uses `objects` from the API; any filter change resets `page` to 1; "Reset" restores defaults; the empty state offers reset.
- Update the production contract in `plans/fullstack-design/05-api-design.md` and `08-frontend-implementation.md`; add a sentence to `plans/ui-prototype-v2/design-v2.md` that the workspace run-list API backs production; add an Agent Note.
- Tests cover service filtering/pagination/status mapping, workspace API query parameters, page filters and paging, row interactions, the empty state and legacy compatibility. E2E covers the merged list, filters, reset, paging, pause/resume, the failed tooltip and no horizontal overflow at narrow viewports.

## Implementation steps

1. Add the paginated/filtered projection and `EvolutionRunPage` in `apps/api/app/service/evolution/runs.py`, expose query parameters in the workspace route and add service/API tests.
2. Run `pnpm contract:generate` to refresh OpenAPI and generated types, and confirm the legacy `EvolutionRunList` shape is unchanged.
3. Update `apps/web/src/api/evolutionRuns.ts`, `useEvolutionRuns.ts` and `pages/evolution/Index.vue`, add `RunList.vue` / `RunRow.vue`, and preserve the launch wizard and focus-case behavior.
4. Update Web unit tests, page tests and E2E; remove component tests that only served the old grouped list.
5. Update the design docs and Agent Note; capture real before/after page screenshots from the same fixture set and compare them with the prototype at the same viewport.
6. Run focused gates, type checks, contract checks and docs gates, and resolve CI.

## Dependencies and boundary

- Depends on bugfix-103 (the #757 prototype, design notes and evidence script, now done).
- Delivers the paginated/filtered API and contract, the compact list UI, filter/pagination interactions, tests, design docs, Agent Note and real page screenshots.
- Does not remove the legacy `/api/evolution/runs`, change `RunDetail` / `LaunchWizard` / attribution, clustering, evaluation or the control state machine, change the database schema, or redesign mobile-only interactions.

## Verification

```sh
pnpm test:api -- tests/m5-04-run-list tests/m7-07-evolution-workspace-scope
pnpm test:web -- evolution
pnpm lint:web
pnpm typecheck:web
pnpm typecheck:api
pnpm lint:api
pnpm contract:check
pnpm verify:flow
pnpm verify:flow -- --diff origin/main
pnpm verify:docs
```

- Service/API: `GET /api/workspaces/{wid}/evolution/runs?status=done&page=1&pageSize=10` returns only terminal runs and `total` equals the filtered count; `object=Explore` matches any member of a multi-member run; `from/to` is inclusive; an out-of-range page is clamped.
- Page: the first page has 10 rows and no group headings; status/object/policy filters and the time range intersect; any filter returns to page 1; reset restores 10 rows; no matches show the empty state; row click, pause/resume and the failed tooltip work.
- Legacy API: `GET /api/evolution/runs` still returns `running` / `history`, and existing callers and tests do not regress.
- Visuals: before/after use the same fixture set, the same 1440×1100 viewport and the same `admin` role; after is compared with the prototype at the same viewport, and the page has no console errors.

## Acceptance

- Running and history share one list with no group headings, ordered by creation time descending, 10 rows per page, with total, page number and previous/next at the bottom.
- Creation-time, status, object and policy filters plus reset work; combinations intersect; filtering returns to page 1; no matches show the empty state.
- Rows keep every field at roughly 80px; running rows show progress, completed rows show the final result, and failed rows do not collapse and keep the error summary visible.
- The workspace API returns `items/total/page/pageSize/objects`, validates parameters and behaves deterministically for out-of-range pages; the legacy `/api/evolution/runs` is unchanged.
- Web/API tests, type checks, lint, contract and docs gates pass; E2E covers the core interactions with no console errors.
- The PR description contains real before/after page screenshots and a prototype comparison; screenshots are not committed.

## Gates and CI

- API: `pnpm lint:api`, `pnpm typecheck:api`, `pnpm test:api -- tests/m5-04-run-list tests/m7-07-evolution-workspace-scope`, contract generation/check.
- Web: `pnpm lint:web`, `pnpm typecheck:web`, `pnpm test:web -- evolution`.
- E2E: `pnpm test:e2e -- --pattern m5-run-list` (or the matching CI shard).
- Flow and docs: `pnpm verify:flow`, `pnpm verify:flow -- --diff origin/main`, `pnpm verify:docs`; commit and PR titles contain `(#N)`.
- Evidence: the before baseline comes from the real `origin/main` page and after comes from this PR; screenshots are PR attachments and do not enter the repository.

## Non-goals

- Do not change run detail, the seven-step stepper, execution logs, the launch wizard, target configuration or attribution feedback.
- Do not change potential matching, clustering, evaluation, patch generation or the run-control state machine.
- Do not add database columns or migrations or recompute historical runs.
- Do not remove the legacy `/api/evolution/runs` or compatibility interfaces other than the old grouped components.
- Do not redesign mobile-only interactions; only keep filters wrapping without horizontal overflow at narrow viewports.
