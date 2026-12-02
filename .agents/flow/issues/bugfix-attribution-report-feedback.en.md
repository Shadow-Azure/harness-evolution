# Capture human feedback on versioned attribution reports

English | [中文](bugfix-attribution-report-feedback.md)

```yaml flow
kind: issue
id: bugfix-89
milestone: bugfix
depends: []
priority: P2
status: ready
scope:
  - apps/api/**
  - apps/web/src/**
  - packages/contracts/**
  - tests/**
  - plans/ui-prototype-v2/attribution-feedback.html
  - plans/ui-prototype-v2/evidence/attribution-feedback/**
  - .agents/flow/issues/bugfix-attribution-report-feedback*
  - .agents/notes/**
  - docs/**
adr: []
github:
  number: 717
  url: https://github.com/Shadow-Azure/harness-evolution/issues/717
```

## Background

One bad case can produce separate attribution reports for several targets. A reviewer can agree with the symptom but find that the report picked the wrong target or cited trace evidence that does not support its conclusion. Improving the attribution Skill prompt requires connecting that judgment to the output, evidence and Skill revision the reviewer actually saw.

## Goals

Offer “Accurate” and “Incorrect” at both result surfaces. One click records a vote and further details are optional. Please review whether the rated report is clear, whether the reasons cover common errors and whether the stored data can retrieve examples for prompt revision.

## Prototype review

Right-click the [standalone prototype](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/3e137b19d4633104ebf9c4fcbf2034ebfa0aa0ef/plans/ui-prototype-v2/attribution-feedback.html), save it as HTML and open it in Chrome. The screenshots use the same synthetic fixture.

### 1. Session error detail and attribution analysis

The controls sit below the reasoning of the selected report. `BC-2417` has two reports. The selected report evaluates `deep-research@v2.4.1`. The report for `workflow@v1.8.2` can receive an independent vote.

![Reviewing the selected report in Session detail](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/3e137b19d4633104ebf9c4fcbf2034ebfa0aa0ef/plans/ui-prototype-v2/evidence/attribution-feedback/session-attribution.png)

### 2. Optional feedback after a downvote

“Incorrect” saves immediately, including when the drawer is dismissed. Reviewers can select multiple issues with the target, classification, evidence or reasoning and optionally supply the expected conclusion, applicable category and rationale. The example reviewer notes that event `#31` verified the original link and downstream `workflow` truncated it at `#36`. They expect “not this target.” Upvotes can also carry optional reasons.

![Optional reasons, expected verdict and trace evidence after downvoting](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/3e137b19d4633104ebf9c4fcbf2034ebfa0aa0ef/plans/ui-prototype-v2/evidence/attribution-feedback/feedback-detail.png)

### 3. Evolution run details, step 4, object attribution

Each report row has “My feedback.” The first row shows the downvote cast in Session detail and the second shows an upvote on a cached report. The report ID opens the matching analysis. A reviewer can change or withdraw their vote from either surface.

![My feedback on fresh and cached report rows in step four](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/3e137b19d4633104ebf9c4fcbf2034ebfa0aa0ef/plans/ui-prototype-v2/evidence/attribution-feedback/run-attribution.png)

## Design authority

The run list already points to the matching Session report by `attributionId`. A cache-key upsert can replace the output of an existing report. Reviews therefore refer to an immutable output revision. The existing execution manifest provides the Skill revision and content hash, model-configuration fingerprint and context fingerprint. [Session errors](../../../plans/fullstack-design/02-features.md#21-session-错误查看域) · [Evolution](../../../plans/fullstack-design/02-features.md#22-自进化域) · [Attribution reads](../../../plans/fullstack-design/05-api-design.md#419-归因读取v2错误详情) · [Report persistence](../../../plans/fullstack-design/06-database-design.md#43-bad_case_analysis--probe_reports-读写口径)

## Implementation

| Data | Server-side storage |
| --- | --- |
| Scenario | Workspace, Session, bad case, reporter type and name, `self` / `discovery`, evaluated target and revision, available trigger order and evidence references. |
| Report snapshot | Platform `attributionId`, immutable revision, original conclusion, category and reasoning. Reference the generating execution, actual attribution Skill key/revision/content hash, prompt hash and retrievable archive reference, model configuration and context snapshot. Mark unavailable historical metadata as unknown. |
| Generation and viewing | Record the generating binding batch or evolution run and its available ID. Separately record the feedback surface, viewing run and whether that row reused a cached report or produced it in that run. |
| Human assessment | Derive the reviewer from the authenticated principal. Record vote, reason codes, expected conclusion and category, optional note and timestamps. Keep one current assessment per workspace, platform report ID, report revision and reviewer, with a separate history for vote changes and withdrawals. |

Filter by Skill/prompt version, vote, reason, reporter and evaluated target. For example, `attribute-badcases@r12`, `workflow · discovery` and “wrong target” should retrieve the original output, expected verdict and evidence together. A cache hit uses the same snapshot. A newly generated revision collects its own assessments.

## Implementation steps

1. Define storage constraints and indexes for report revisions, snapshots, current assessments and events. Resolve context on the server from stored reports and executions.
2. Provide workspace-scoped reads, votes, annotations and withdrawals. Load the reviewer's votes for the list in a batch, display a confirmed write on success and allow retry on failure.
3. Use the same controls and drawer at both surfaces. Exercise the UI, stored records and scenario query with one fixture.

## Dependencies and boundary

Use workspace identity, platform report identity and execution records. The review prototype includes synthetic examples and uses browser IndexedDB. Production feedback is shared through the server database with workspace access checks.

## Verification

In the prototype, downvote the `deep-research` report for `BC-2417`, dismiss the drawer, add the expected verdict, then check the same row in step 4, reload and switch to the independent `workflow` report. For the implementation, use that fixture with `pnpm test:api`, `pnpm test:db:mysql` and `pnpm test:e2e --pattern attribution-feedback` and compare API responses with the stored records. Include the acceptance paths in CI.

## Acceptance

- [ ] Both surfaces show the same current vote for a reviewer. Repeat clicks and retries retain one vote. Changes and withdrawals are auditable. Failed writes show an error.
- [ ] Both kinds of vote persist immediately. Dismissing the drawer retains the vote. Reviewers can edit the reason, expectation and rationale later. Items awaiting a report have no voting controls.
- [ ] Reports for different targets and different revisions are reviewed independently. A cache hit on the same report reflects its existing vote. Users have independent votes and workspaces remain isolated.
- [ ] The example filters return the negative example, originating Skill/prompt version, original report and human judgment. Recalculation preserves the prior sample.

## Gates and CI

The implementation PR runs `pnpm contract:check`, `pnpm typecheck:web` and the API, database and browser tests. Run `pnpm verify:flow` for the issue record.

## Non-goals

Automatic verdict changes, automated prompt tuning or publication, and a feedback operations dashboard are separate proposals.
