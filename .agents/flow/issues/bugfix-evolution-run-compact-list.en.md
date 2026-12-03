# Turn the evolution run list into a compact list

English | [中文](bugfix-evolution-run-compact-list.md)

```yaml flow
kind: issue
id: bugfix-103
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - plans/ui-prototype-v2/**
  - .agents/flow/**
  - .agents/notes/**
  - .gitignore
adr:
  - ../../notes/proposed/feature/2026-12-03-evolution-run-compact-list.md
github:
  number: 757
  url: https://github.com/Shadow-Azure/harness-evolution/issues/757
```

## Background

The evolution page splits running and historical runs into two card groups: one run is about 150px tall with another 12px between cards, the two groups share no single timeline, and there is no filtering or pagination. With a dozen or more runs, checking a run's status or finding an object's history means scrolling between the two groups, with no way to narrow by status, object or time.

The reference is the bad-case list: one header carries the time range, source and type filters, reset and total, and pagination sits at the bottom; the run list needs the same kind of entry points while keeping every field from the old cards.

## Goals

- Merge running and historical runs into one list, sorted by creation time descending and paginated at 10 per page by default.
- Put creation-time range, status, object and policy filters plus reset in the list header, and the total count plus previous/next paging at the bottom; any filter change returns to page 1 and an empty match shows an empty state.
- Keep every field inside a row — title, status, start time, target configuration and version, member count, window, workspace, policy, cache, six stats and progress or final result — at about 80px per row.

## Prototype comparison

| Before · two card groups (same 12-run fixture, 1440×1100) | After · one list with filters and paging (same 12-run fixture, 1440×1100) |
| --- | --- |
| ![Before · two card groups](https://github.com/user-attachments/assets/68b718c8-6225-4028-87fa-fa79a8116389) | ![After · one list with filters and paging](https://github.com/user-attachments/assets/952c7d34-d21e-4928-966a-8e4f25451b51) |

| Before · running card | After · running row |
| --- | --- |
| ![Before · running card](https://github.com/user-attachments/assets/09bfe2c5-30d5-4b82-8ad3-9c01ee8d8c33) | ![After · running row](https://github.com/user-attachments/assets/d8782cf7-e61a-4dab-bfd9-e5d384dd4a59) |

| Before · completed card | After · completed row |
| --- | --- |
| ![Before · completed card](https://github.com/user-attachments/assets/b6a482c7-ef09-409a-94bf-9573afb8e3d0) | ![After · completed row](https://github.com/user-attachments/assets/02a28bbd-d338-4966-b902-cda206d4e262) |

Both captures use the same prototype lineage, the same 12-run stub fixture and a 1440×1100 viewport (`?u=admin&page=evo`); the before side is the card prototype at baseline commit `7034eaa8`, and the capture script injects the working-tree run fixtures into the baseline so both sides share one data set; the after side is this PR's list. The captures are embedded in this issue as GitHub attachments and are not committed to the repository.

[Download the single-file interactive prototype](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/harness-evolution.html?raw=true). Open the downloaded HTML and append `?u=admin&page=evo`; filters, reset, paging, pause/resume and row clicks are interactive.

## Design authority

- [Frontend design §8 Evolution list page](../../../plans/fullstack-design/08-frontend-implementation.md#8-自进化列表页pagesevolutionindexvue): current grouping, RunCard responsibilities and status badges; this issue's single filtered list is the new direction that section has yet to implement.
- [Feature list §2.2 F10](../../../plans/fullstack-design/02-features.md#22-自进化域): fields and real/placeholder boundary the run list must show.
- [V2 design §7.6](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/design-v2.md#76-自进化运行列表): single list, filters, pagination and compact row structure.

## Implementation

- Prototype `plans/ui-prototype-v2/harness-evolution.html`: merge the two groups into one run-list card; the header holds the title, hint and filters, the footer holds the total, page position and previous/next; the list sorts by creation time descending at 10 rows per page.
- Filters cover creation-time range (inclusive calendar days on `createdAt`), status (running including preparing / paused / completed / failed), object (run-snapshot member names, a multi-object run matches any member) and policy (default/custom); reset clears all conditions, any filter change returns to page 1, and no match shows an empty state.
- A row keeps the target chip, member count, window, workspace, potential policy, cache switch, associated Sessions, bad cases, potential bad cases, attributable cases, reused attributions, completed rounds, start time, progress/final result and pause/resume; titles truncate to one line with a full `title`, and a row stays about 80px.
- The fixture grows `ws-harness` to 12 runs covering two pages and the status combinations; the capture script injects the same fixture into the before baseline so the screenshots share data.
- Design note §7.6, the evidence script, the issue triple and the Agent Note ship together; the three before/after pairs produced by the evidence script are embedded in this issue and the PR as GitHub attachments, and the repository tracks no PNGs; `apps/**`, `packages/contracts/**` and every production implementation stay untouched.

## Implementation steps

1. Rebuild the two card groups as one list card and add the filter bar, result total and pagination.
2. Add the status, object, policy and creation-time filters with reset, empty state and paging, and grow the fixture to 12 runs covering the combinations.
3. Make the capture script inject the same fixture into the before baseline, then capture same-viewport, same-data before/after pairs.
4. Update the design note, Agent Note and issue body, run the document/flow gates and wait for green CI.

## Dependencies and boundary

- Dependency: none.
- Delivery boundary: only the prototype, evidence and documents; filter keys, paging parameters and the frontend implementation are for a later issue.
- Do not bring real workspaces, run data or production screenshots into the repository.

## Verification

```sh
node plans/ui-prototype-v2/evidence/run-list-layout/capture.mjs before
node plans/ui-prototype-v2/evidence/run-list-layout/capture.mjs after
pnpm lint:docs
pnpm verify:flow
```

- `capture.mjs before` reads the card prototype from `origin/main` and injects the working-tree 12-run fixture, while `after` reads the working tree; both use a 1440×1100 viewport and the script exits non-zero on a console error.
- Open `?u=admin&page=evo`: one list card, 10 rows on the first page, "共 12 条 · 第 1 / 2 页" at the bottom, and 2 rows on page 2.
- Filtering by completed leaves 5, running 3, paused 1 and failed 3; object Explore 3; policy custom 2; creation time 2026-11-01 to 2026-11-30 leaves 9; any filter returns to page 1, and reset restores 10 rows.
- Clicking a row opens the run detail; pause → pause requested → paused → resume works.

## Acceptance

- Running and historical runs share one list with no group headings; sorted by creation time descending, 10 per page, with total, page position and previous/next at the bottom.
- Creation time, status, object and policy filters plus reset work, combine by intersection, return to page 1 on change and show an empty state when nothing matches.
- Every field survives in the row at about 80px; running rows show progress, completed rows show the final result, and failed rows keep their height.
- Before/after captures use the same 12-run fixture, viewport and theme and are labelled as before and after; the design note and Agent Note record the trade-offs.
- `pnpm lint:docs` and `pnpm verify:flow` pass, the prototype has no console error, and no production implementation file changes.
- Paging and filtering run entirely on the client fixture; API paging/filter parameters are the prerequisite for the follow-up implementation issue.

## Gates and CI

- `pnpm verify:flow`: issue triple, state machine and PR diff scope.
- `pnpm lint:docs`: bilingual pairing, Agent Note skeleton, links and paragraph wrapping.
- `pnpm verify:docs`: document structure, dead links, pairing records and gate self-tests.
- `pnpm test:gates`: gate script self-tests (no script changes here, so they should stay green).
- The CI `docs-flow`, `flow-online` and static/test lanes; with no implementation change, all are expected to pass.

## Non-goals

- Do not change `apps/**`, `packages/contracts/**` or any production implementation, API or data model; the server-side filters and paging parameters are for the follow-up implementation issue.
- Do not change the run detail, seven-step stepper, execution log, launch wizard or evolution target configuration.
- Do not change the bad-case list's filtering and paging interactions.
- Do not redesign the mobile layout or interactions below the narrower breakpoints.
