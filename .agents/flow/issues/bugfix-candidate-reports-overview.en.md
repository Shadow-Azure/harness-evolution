# Show the workspace bad case list in candidate rule settings

English | [中文](bugfix-candidate-reports-overview.md)

```yaml flow
kind: issue
id: bugfix-104
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/web/src/**
  - apps/api/app/**
  - apps/api/tests/**
  - packages/contracts/**
  - tests/e2e/**
  - plans/ui-prototype-v2/harness-evolution.html
  - plans/evidence/candidate-rules-overview/**
  - .agents/flow/issues/bugfix-candidate-reports-overview*
  - .agents/notes/**
adr:
  - ../../notes/implemented/feature/2026-11-26-target-candidate-sources.md
github:
  number: 773
  url: https://github.com/Shadow-Azure/harness-evolution/issues/773
```

## Background

People editing a source rule need to check workspace reports, trigger lines, trace status, and existing attributions. The compact cards show only a subset of fields from one source.

## Goals

Filter reports by type and label beside the rule editor. The overview’s nine-column table and pager show either the workspace or an inspected source card.

## Design authority

[API design §4.18, workspace bad case list](../../../plans/fullstack-design/05-api-design.md#418-总览与空间-session-列表v2)

## Implementation

Reuse the overview table, pager, and workspace query. Inspecting a card applies its date window, exact reporting identity, report types, and labels. One preview type intersects with the union of selected labels. Label counts reflect the current type before pagination. Returning to all sources restores the workspace list and preserves the draft.

## Implementation steps

1. Share source identity and label conditions between pagination and counting.
2. Connect the dialog and V2 prototype target entries. Verify filtering, paging, detail links and returning to all sources with seeded reports.

## Dependencies and boundary

Use existing workspace visibility and attribution counts. The candidate matcher evaluates execution order.

## Verification

```sh
node --test tests/e2e/issue-723-candidate-labels.test.mjs
```

## Acceptance

The initial list matches the same page of workspace reports in the overview. Inspecting a card narrows rows and total together. Paging retains the selection. After reset, the same draft remains editable.

## Gates and CI

`pnpm contract:check`, `pnpm typecheck:web`, source API tests, and browser tests.

## Non-goals

The creation wizard uses its single-column form and temporary inspection dialog.
