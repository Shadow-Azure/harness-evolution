# Blocked evolution runs cannot be cancelled and prevent target deletion

English | [中文](bugfix-evolution-run-cancel.md)

```yaml flow
kind: issue
id: bugfix-92
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/**
  - apps/web/**
  - packages/contracts/**
  - tests/**
  - plans/**
  - .agents/**
adr:
  - ../../notes/implemented/feature/2026-11-20-evolution-pause-resume.md
github:
  number: 691
  url: https://github.com/Shadow-Azure/harness-evolution/issues/691
```


## Background

Source confirms blocked runs remain active, target deletion returns TARGET_IN_USE, and run controls only pause/resume. Job cancellation exists but does not terminate a run. The user reports hanging tasks; the exact external hang still needs reproduction.

## Goals

Allow explicit run cancellation, safely release target usage, and preserve history.

## Design authority

[05 sections 4.10 and 4.11](../../../plans/fullstack-design/05-api-design.md); [07 sections 5 and 6](../../../plans/fullstack-design/07-backend-implementation.md). Cancellation extends the existing design and requires a state contract before implementation.

## Implementation

Recommend a run terminal cancellation state and pending feedback on list/detail pages. Enforce workspace roles and idempotency. Persist intent; stop retries, sweeper, evaluation polling and scheduling; cancel related jobs and confirm execution exit before releasing usage. Guard completion races, late callbacks, multiple workers and restart recovery. Preserve irreversible external effects and audit. Job-only cancellation leaves the run active; bypassing deletion guards risks background writes; pause retains resumability.

## Implementation steps

1. Reproduce with synthetic blocked runs and inventory writers/recovery.
2. Specify transitions, transactions and execution cleanup; record an Agent Note.
3. Implement service/API, generated contracts, controls and deletion guidance.
4. Verify concurrency, recovery, authorization and cross-stack behavior.

## Dependencies and boundary

No prerequisites. Cancellation is available for blocked runs. Prioritize blocked runs and their associated jobs; confirm other active states during implementation design. Other active runs must still prevent deletion.

## Verification

Use fake Provider fixtures for prepare/attribution/eval failures and hangs and multiple runs per target. Run pnpm test:api:serial, pnpm test and pnpm test:e2e. Cancellation survives restarts and late callbacks; deletion succeeds after the last usage is released and remains blocked otherwise.

## Acceptance

Blocked runs can reach durable cancellation; repeated requests are idempotent; authorization holds; failures are visible and retryable; cleanup does not falsely report completion; history remains; retries and writes cannot revive cancelled work. Cover completion/retry/delete races and multiple workers.

## Gates and CI

During implementation run pnpm contract:generate, pnpm contract:check, pnpm typecheck, pnpm typecheck:web, pnpm lint:api, pnpm test:api:serial, pnpm test, pnpm test:e2e, pnpm verify:flow and pnpm lint:docs. CI runs behavior regressions with coverage at least 80%.

## Non-goals

No forced deletion of busy targets, history removal, external side-effect rollback or general task management platform.
