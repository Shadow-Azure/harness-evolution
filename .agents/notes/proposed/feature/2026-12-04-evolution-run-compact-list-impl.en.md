# Agent Note: production implementation of the compact evolution run list

Status: proposed

English | [中文](2026-12-04-evolution-run-compact-list-impl.md)

## Problem

#757 only put the single list, four filters and pagination into the prototype. Production `pages/evolution/Index.vue` still renders a "running" and a "history" group of cards, and the backend `GET /api/evolution/runs` only returns `running` / `history`. With a dozen runs, users cannot narrow the list by status, object, time or policy, and page scrolling must hold the header, two group labels and the cards. The prototype already validated the information density and filter/pagination interactions; the production page and the run-list API are what remain.

## Decision

Production uses a "workspace API pagination + compact frontend list" approach: `GET /api/workspaces/{wid}/evolution/runs` gains `from/to/status/object/policy/page/pageSize` and returns `items/total/page/pageSize/objects`. The legacy `GET /api/evolution/runs` keeps returning `running` / `history`, and the service `list()` signature stays unchanged. The service adds `list_page`: order by `createdAt` descending, map status to "running (preparing/running/blocked)", "paused (controlState=paused)", "done (completed/interrupted)" or "failed", match objects against run snapshot member names (any member of a multi-member run), and policy against `policy.preset`; compute distinct object names before filtering, compute the total after filtering, slice the page and clamp an out-of-range page to the last page. Frontend `Index.vue` owns filter and page state; add `RunList.vue` / `RunRow.vue`, preserving every field, the error tooltip and pause/resume from the old cards, with 10 rows per page by default.

## Alternatives considered

Filter and paginate the full `running + history` payload in the frontend: smallest change, but the list endpoint already returns every run, so the first paint still downloads everything as runs grow; and `design-v2 §7.6` already says the list API carries page size and filter parameters, so frontend pagination would fork the prototype and production contracts. Change `/api/evolution/runs` to a single paginated shape: cleaner contract, but the launch wizard, security matrix and E2E consume `running/history`, which would break existing callers; not worth the blast radius in a bugfix. Add a separate endpoint: keeps the old shape, but leaves two long-lived list entry points for the same resource, making docs and callers harder to converge. Add filters to the old endpoint without pagination metadata: the frontend would know only the current page and could not render total or page numbers.

## Consequences

The workspace list API and the page are bound to a paginated contract; the legacy endpoint remains, and unifying them later requires a separate issue to migrate callers. `objects` is the distinct set of member names across the whole workspace, not the current page or the filtered set; otherwise the filter would lose options when paging. Status mapping puts `interrupted` under "done" because it is terminal, and `blocked` under "running" to match existing badge semantics. Ten rows is the default; the API accepts 1..50 and the frontend does not expose a page-size selector yet. Filter conditions enter the query key and any filter change resets the page; pause/resume control state still refreshes on the 15-second fallback, and the list query does not take over control state. Screenshots remain GitHub attachments and do not enter the repository; the before baseline comes from the real `origin/main` page and after comes from this PR, with the same fixture, viewport and role.
