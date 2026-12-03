# Capture human feedback on versioned attribution reports

English | [中文](bugfix-attribution-report-feedback.md)

```yaml flow
kind: issue
id: bugfix-97
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/**
  - apps/web/src/**
  - packages/contracts/**
  - tests/**
  - plans/ui-prototype-v2/harness-evolution.html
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

Offer “Accurate” and “Incorrect” at both result surfaces. Either vote in the evolution list immediately opens the feedback drawer. A reviewer can also choose to exclude that attribution from a run awaiting review before clustering. Please review when the vote and exclusion each take effect, when restoration is possible and whether the captured evidence supports prompt improvements.

## Prototype review

Open the existing [Harness Evolution V2 prototype](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/af03bce2390672fea59eb277547ae007c00d65c6/plans/ui-prototype-v2/harness-evolution.html) in Chrome. From GitHub, first save the linked file as `harness-evolution.html`. Choose 林澈 on the login screen. In the Harness 核心研发 workspace, open 自进化 and choose the run marked 待人工复核, `agent-skills 2 个对象 v2.4.0 自进化` (`EV-20261109-01`). A report ID in step 4 opens its Session attribution view. All five screenshots come from this file.

### 1. Session error detail and attribution analysis

Select report `AR-0901-002` for `BC-HC-024`. The Session sidebar selects that report. Below the reasoning, rate `deep-research@v2.4.0`, or switch to a different report for the same bad case and rate it independently.

![Reviewing the selected report in Session detail](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/af03bce2390672fea59eb277547ae007c00d65c6/plans/ui-prototype-v2/evidence/attribution-feedback/session-attribution.png)

### 2. Optional feedback after a downvote

“Incorrect” records the vote immediately and retains it when the drawer closes. Reviewers can select several reasons, an expected conclusion and supporting evidence. For the index-read failure in the screenshot, the reviewer selected “Evidence does not support the conclusion” and expected “Insufficient evidence.” Positive feedback also accepts optional reasons.

![Optional reasons, expected verdict and trace evidence after downvoting](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/af03bce2390672fea59eb277547ae007c00d65c6/plans/ui-prototype-v2/evidence/attribution-feedback/feedback-detail.png)

### 3. Evolution run details, step 4, object attribution

**Both “Accurate” and “Incorrect” immediately open the drawer.** It shows the save status of the vote. Reasons and supporting evidence are optional, and a failed write can be retried in the drawer. Dismissing it retains a saved vote.

![The feedback drawer opens immediately after an upvote in the run list](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/af03bce2390672fea59eb277547ae007c00d65c6/plans/ui-prototype-v2/evidence/attribution-feedback/run-feedback-accurate.png)

**A downvote offers an unchecked option to exclude this attribution from the current run.** Choosing “Save and exclude” removes it from the inputs for this run’s clustering and subsequent iterations. Dismissing the drawer before applying the change retains only the vote. The vote is visible on the same report in Session detail and in other runs that reuse it. Exclusion applies only to this run.

![Choosing the run-only exclusion after a downvote](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/af03bce2390672fea59eb277547ae007c00d65c6/plans/ui-prototype-v2/evidence/attribution-feedback/run-feedback-exclude.png)

**Check the clustering column for the result.** Of ten candidates, four have reports and three qualify for clustering. Excluding the `deep-research` report for `BC-HC-024` leaves two inputs. The report stays available, and the row offers “Restore” until the list is confirmed. Changing or withdrawing a vote updates the individual review. Operators of this run share the input list.

![The excluded row, restore action and two remaining inputs in step four](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/af03bce2390672fea59eb277547ae007c00d65c6/plans/ui-prototype-v2/evidence/attribution-feedback/run-attribution.png)

## Design authority

The run list already points to the matching Session report by `attributionId`. A cache-key upsert can replace the output of an existing report. Reviews therefore refer to an immutable output revision. The existing execution manifest provides the Skill revision and content hash, model-configuration fingerprint and context fingerprint. [Session errors](../../../plans/fullstack-design/02-features.md#21-session-错误查看域) · [Evolution](../../../plans/fullstack-design/02-features.md#22-自进化域) · [Attribution reads](../../../plans/fullstack-design/05-api-design.md#419-归因读取v2错误详情) · [Report persistence](../../../plans/fullstack-design/06-database-design.md#43-bad_case_analysis--probe_reports-读写口径)

Preparation currently goes directly from attribution to clustering. Only included reports with an `attributed` verdict are eligible. Offer an opt-in “Review before clustering” switch at launch, off by default. When enabled, persist a waiting state after step 4 and release the worker. Members with run management permission can exclude, restore and confirm the final list. Freeze the inputs before the clusterer reads them. Retries and resumed work consume that same revision. Locked and completed runs remain open for report feedback. Existing clusters and rounds keep their original inputs. [Preparation handoff](https://github.com/Shadow-Azure/harness-evolution/blob/e206c966c4221f7950d764b3bbee30302b23b85e/apps/api/app/service/evolution/prepare.py#L361-L379) · [Input eligibility](https://github.com/Shadow-Azure/harness-evolution/blob/e206c966c4221f7950d764b3bbee30302b23b85e/apps/api/app/db/crud/attributions.py#L588-L617) · [Rounds generated from clusters](https://github.com/Shadow-Azure/harness-evolution/blob/e206c966c4221f7950d764b3bbee30302b23b85e/apps/api/app/service/evolution/prepare.py#L770-L789)

## Implementation

| Data | Server-side storage |
| --- | --- |
| Scenario | Workspace, Session, bad case, reporter type and name, `self` / `discovery`, evaluated target and revision, available trigger order and evidence references. |
| Report snapshot | Platform `attributionId`, immutable revision, original conclusion, category and reasoning. Reference the generating execution, actual attribution Skill key/revision/content hash, prompt hash and retrievable archive reference, model configuration and context snapshot. Mark unavailable historical metadata as unknown. |
| Generation and viewing | Record the generating binding batch or evolution run and its available ID. Separately record the feedback surface, viewing run and whether that row reused a cached report or produced it in that run. |
| Human assessment | Derive the reviewer from the authenticated principal. Record vote, reason codes, expected conclusion and category, optional note and timestamps. Keep one current assessment per workspace, platform report ID, report revision and reviewer, with a separate history for vote changes and withdrawals. |
| Run-specific clustering inputs | Bind exclusion or restoration to the workspace, run, candidate and report revision. Retain actor, time, feedback reference and membership revision. Preserve the original candidate policy result, report and individual assessment. Persist the final input revision when locked. |

Filter by Skill/prompt revision, vote, reason, reporter and evaluated target. The example can be retrieved using `attribute-badcases`, its archived prompt content hash, `deep-research · self` and “Evidence does not support the conclusion.” The result includes the original report and the human judgment. A cache hit shares the snapshot. A recalculated revision collects its own assessments.

## Implementation steps

1. Define storage constraints and indexes for report revisions, snapshots, current assessments and events. Resolve context on the server from stored reports and executions.
2. Provide workspace-scoped reads, votes, annotations and withdrawals. Load the reviewer's votes for the list in a batch, display a confirmed write on success and allow retry on failure.
3. Use the same controls and drawer at both surfaces. Exercise the UI, stored records and scenario query with one fixture.
4. Introduce optional review between attribution and clustering. Serialize membership changes and input freezing in the same transaction boundary. Cluster, retry and iterate from the frozen inputs. Offer explicit completion when all eligible inputs have been removed.

## Dependencies and boundary

Use workspace identity, platform report identity and execution records. The review prototype includes synthetic examples and uses browser IndexedDB. Production feedback is shared through the server database with workspace access checks.

## Verification

In the prototype, downvote `AR-0901-002` for `BC-HC-024`, dismiss the drawer, then reopen it to add an expected verdict. Move between Session and step 4, reload to check the same vote and switch to another report to verify independent feedback. For the implementation, run `pnpm test:api`, `pnpm test:db:mysql` and `pnpm test:e2e --pattern attribution-feedback` with the same cases and compare responses with database records. Include these review paths in CI.

In step 4, try both votes and dismiss each drawer. Check the persisted vote and the original input count. Exclude `BC-HC-024`, verify the count falls from three to two and restore it. Confirm clustering in a second window while the first has the drawer open. The annotation should save and the frozen inputs and count should stay consistent.

## Acceptance

- [ ] Both surfaces show the same current vote for a reviewer. Repeat clicks and retries retain one vote. Changes and withdrawals are auditable. Failed writes show an error.
- [ ] Both kinds of vote persist immediately. Dismissing the drawer retains the vote. Reviewers can edit the reason, expectation and rationale later. Items awaiting a report have no voting controls.
- [ ] Reports for different targets and different revisions are reviewed independently. A cache hit on the same report reflects its existing vote. Users have independent votes and workspaces remain isolated.
- [ ] The example filters return the negative example, originating Skill/prompt version, original report and human judgment. Recalculation preserves the prior sample.
- [ ] Either step-4 vote opens the drawer immediately and persists independently. Selecting exclusion and then dismissing keeps the original membership. A successful “Save and exclude” visibly changes this run and makes restoration available.
- [ ] Automatic runs continue through clustering. Reviewed runs await confirmation by a member with run management permission and then freeze their inputs. Step 4 retains all reports. `non_target` and `inconclusive` are ineligible for clustering. If every input is excluded, explicit completion creates zero clusters and zero iterations.
- [ ] Operators share the run membership decision, and reviewers retain their individual votes. Changing or withdrawing a vote does not restore an input. Concurrent requests, retries and restarts preserve the frozen membership. Other runs, the Session and historical results retain their own state.

## Gates and CI

The implementation PR runs `pnpm contract:check`, `pnpm typecheck:web` and the API, database and browser tests. Run `pnpm verify:flow` for the issue record.

## Non-goals

Automatic verdict changes, automated prompt tuning or publication, and a feedback operations dashboard are separate proposals.
