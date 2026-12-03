# Agent Note: turn the evolution run list into a compact list

Status: proposed

English | [中文](2026-12-03-evolution-run-compact-list.md)

## Problem

The evolution page splits runs into running and historical card groups: a running card is about 150px tall and a completed one about 140px, with another 12px between cards. With a dozen or more runs, one screen shows only a few, and checking a run's status or finding an object's history means scrolling between the two groups, with no way to narrow by time, status, object or policy. None of the information can be dropped: target and version, window, workspace, policy, cache, six stats and progress/final result are what tell users whether a run is worth opening.

The same cards also carry a copy conflict: the stat row says "复用缓存", the same name as the cache switch but with a different meaning, while the production page and implementation count "复用归因"; the prototype borrowed the switch's name.

## Decision

The run list becomes one list card: the header's left side holds the title and hint, the right side holds creation-time range, status, object and policy filters plus reset; the list mixes running and historical runs, sorts by creation time descending and shows 10 per page; the footer's right side holds "共 N 条 · 第 X / Y 页" and previous/next. Any filter change returns to page 1, no match shows an empty state with reset, and running versus historical is expressed only by the status badge, the status filter and creation time. A row keeps the three-block structure: the main area holds the title with the adjacent status badge, target and range metadata, and progress or the final result; the fixed 344px side area holds start time and pause/resume on its first line and a 3-column × 2-row stat grid below; a running progress bar occupies the main column's third line. Every old card field survives at about 80px per row. The prototype fixture grows to 12 runs covering two pages and the statuses, and the capture script injects the same fixture into the before baseline so the comparison shares data; the stat copy becomes "复用归因" to match the implementation. Frontend and API filter/paging parameters are left to a later issue.

## Alternatives considered

Keep two groups and add filters above both: filters still narrow each group, but the timeline stays split, comparing a run with the other segment still takes two scans, and a status filter would apply in two places. Turn it into a fixed-column table like the bad-case list: column semantics are clear, but a run row also carries target metadata, six stats, progress/final result and a pause button; custom object names and long titles would overflow or be truncated, forcing information to be dropped. Add only pagination: it fixes the long list but still cannot answer "completed only" or "object X only", though the user explicitly asked for conditional filtering. Add only filters: results can still be long after filtering, and the user explicitly asked for pagination. Hand filtering and paging entirely to the server and wait for the API: this change only ships the prototype, the interaction must be validated first, and design must not block on an API refactor.

## Consequences

Only the prototype and design note change; `apps/**`, `packages/contracts/**` and `plans/fullstack-design/08` still describe the two card groups, so until the follow-up implementation merges, review relies on this note, the issue and the same-viewport captures. Filtering and paging run on the in-memory fixture in the prototype; production needs pagination and filter parameters on `GET …/evolution/runs`, or client-side paging over the full result with the same semantics, and the implementation issue decides which. Evidence screenshots are written locally by `capture.mjs` and ignored by `.gitignore`; they are uploaded only as GitHub attachments in the issue/PR and are not committed with the PR. Titles truncate to one line and rely on the `title` tooltip; 10 per page is the default for compact rows and the implementation may tune it to the viewport. Status uses the existing badge semantics (including blocked, interrupted and cluster_only); do not add status colours for the new filters.
