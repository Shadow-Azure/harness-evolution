# Carry model confidence through case attribution reports

English | [中文](bugfix-local-attribution-confidence.md)

```yaml flow
kind: issue
id: bugfix-112
milestone: bugfix
depends:
  - bugfix-18
priority: P2
status: in-progress
scope:
  - attribute-badcases/**
  - apps/api/app/service/**
  - apps/api/app/db/crud/**
  - apps/api/app/third_party_api/ai_agent/attribution_case_tools.py
  - apps/api/tests/**
  - apps/web/src/**
  - packages/contracts/**
  - tests/e2e/**
  - .agents/flow/issues/bugfix-local-attribution-confidence*
  - .agents/notes/implemented/bug-fix/2026-11-22-attribution-rule-confidence*
  - attribute/README*
  - plans/fullstack-design/07-backend-implementation.md
adr:
  - ../../notes/implemented/bug-fix/2026-11-22-attribution-rule-confidence.md
github:
  number: 811
  url: https://github.com/Shadow-Azure/harness-evolution/issues/811
```

## Background

Local attribution persists zero for every report. Step four and the detail page also display 0% for historical reports with a missing score.

## Goals

Let the model assess its confidence in the selected verdict from the case evidence and carry that score through the report, storage and pages.

## Design authority

[Backend implementation §5.5.2](../../../plans/fullstack-design/07-backend-implementation.md#552-聚类三层分组--审查--评分) defines the boundary between case evidence scoring and cluster scoring.

## Implementation

The model supplies its verdict and a numeric score from 0 to 1 in the same attribution call. The writer requires `--confidence`, the tool and service validate the same contract, and the pages label historical missing scores.

## Implementation steps

1. Add confidence to the model instructions, writer arguments, tool inputs and report verification.
2. Carry the verified score through persistence and public reads.
3. Exercise all three verdicts, frozen snapshots, historical reports and both pages.

## Dependencies and boundary

The offline rule engine owns the three-signal rule. Older snapshots use their pinned writer contract, and historical reports and feedback revisions retain their original values.

## Verification

Run `pnpm test:api -- tests/test_attribution_confidence.py tests/attribution/test_local_runtime.py tests/attribution/test_case_tools.py` and `pnpm contract:check`. A synthetic candidate has the same score in the file, database and detail. A historical missing-score warning yields null.

## Acceptance

All three verdicts accept finite model scores including 0 and 1. The new writer rejects missing and invalid scores. Cache reuse preserves the report. Both pages distinguish zero from missing.

## Gates and CI

Run the affected API and Web tests, type checks, contract check and flow gate.

## Non-goals

Cluster model scoring, cluster admission thresholds and bulk rescoring of historical reports have separate ownership.
