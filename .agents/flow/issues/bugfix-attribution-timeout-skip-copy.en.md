# Raise attribution Skill timeout to 1200s and distinguish object-level skip reasons

English | [中文](bugfix-attribution-timeout-skip-copy.md)

```yaml flow
kind: issue
id: bugfix-110
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/app/config.py
  - apps/api/app/service/evolution/attribution.py
  - apps/api/tests/**
  - apps/web/src/pages/evolution/components/**
  - .env.example
  - tests/e2e/**
  - plans/**
  - .agents/**
adr: []
github:
  number: 804
  url: https://github.com/Shadow-Azure/harness-evolution/issues/804
```

## Background

Production run `01M8ZE64EW3R0KTTQ490VWREQ4` (an evolution object with `code-generator` and `codespec-subagent-driven-development` members) had four object-level potential bad cases. Two object-level reports resolved to members and produced `prompt` reports; the other two object-level Skill calls timed out at the 600-second limit and the job recorded `OBJECT_LEVEL_ATTRIBUTION_FAILED`.

The page merged `OBJECT_LEVEL_UNATTRIBUTED` and `OBJECT_LEVEL_ATTRIBUTION_FAILED` into "对象级未归因 2 个" and explained it only as "未定位到单一成员", presenting an execution timeout as missing candidate ownership. The page also used different scopes for the same wording: the stats tile "对象级已归因" read `summary.objectLevelAttributed` (0 for this run), while the runtime panel "对象级" read the job's `objectLevelAttributed` (2 for this run). The analysis is in [#802](https://github.com/Shadow-Azure/harness-evolution/issues/802); the requester decided to raise the attribution Skill timeout to 1200 seconds.

After #783, new runs no longer produce `OBJECT_LEVEL_UNATTRIBUTED` and `_object_level_skip` has no call sites, but historical jobs can still carry that reason, so display compatibility must remain.

## Goals

- Raise the `attribution_timeout_seconds` default from 600 to 1200 seconds; keep `HE_ATTRIBUTION_TIMEOUT_SECONDS` override semantics unchanged.
- Split object-level skips in step 4 by reason: historical `OBJECT_LEVEL_UNATTRIBUTED` versus current `OBJECT_LEVEL_ATTRIBUTION_FAILED` (report failure/timeout), with separate counts and copy.
- Show the redacted `evidenceSkips[].detail` summary so operators see "timeout" instead of only "did not identify one member".
- Remove the ambiguity between the stats tile and the runtime panel: label the runtime metric "对象级输入" and explain it.
- Delete the unused `_object_level_skip`; keep `OBJECT_LEVEL_UNATTRIBUTED` as a historical reason with a comment.
- Add tests for the config default, the frontend copy, and historical compatibility; update `.env.example`, the affected flow document, and an Agent Note.

## Design authority

- [`plans/fullstack-design/18-multi-member-evolution-target.md` §5.2 binding attribution](../../../plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因): object-level candidates use object scope; a failed object-level report is an explicit skip that does not block sibling member reports.
- [`plans/fullstack-design/18-multi-member-evolution-target.md` §6.4 run detail](../../../plans/fullstack-design/18-multi-member-evolution-target.md#64-run-详情): step 4 shows "evolution object · attribution member"; object-level reports are marked "object level" and object-level candidates without a report are marked "object level · unattributed".
- [V2 prototype step 4](../../../plans/ui-prototype-v2/harness-evolution.html): existing visuals for object-level attributed/unattributed stats, member distribution, and the "object level · unattributed" row label.
- [#802](https://github.com/Shadow-Azure/harness-evolution/issues/802): production evidence, reason split, and the 1200-second decision.
- [Agent Note: multi-member object-level attribution reports and repair](../../notes/implemented/feature/2026-12-04-object-level-attribution-reports.en.md): object scope, explicit skip on failure, and frontend semantics.
- [Agent Note: raise attribution Skill timeout to 1200s and distinguish object-level skip reasons](../../notes/implemented/bug-fix/2026-12-04-attribution-timeout-1200.en.md): the 1200-second decision, explicit skip on failure, historical reason retention, and frontend copy boundary.

## Implementation

### 1. Timeout limit

- Change the `attribution_timeout_seconds` default in `apps/api/app/config.py` to 1200.
- Change the `HE_ATTRIBUTION_TIMEOUT_SECONDS` comment in `.env.example` to a 1200-second default.
- Add a unit test for the default and verify the environment override still works; do not change `ANALYZE_TIMEOUT_SECONDS` or other stage timeouts.
- Update the current-state row in `.agents/flow/issues/bugfix-evolution-pause-latency.md` from "attribution batch 600s / up to about 10 minutes" to 1200s / up to about 20 minutes; update the English side too.

### 2. Step 4 copy split

- In `StepAttribution.vue`, split `objectLevelSkipped` into `objectLevelUnattributed` and `objectLevelFailed` computed counts; `evidenceUnavailableSkipped` still counts only non-object-level reasons.
- Render two separate banner branches:
  - `OBJECT_LEVEL_UNATTRIBUTED`: keep the historical "object-level unattributed N: associated at evolution-object level, no single member identified..." copy;
  - `OBJECT_LEVEL_ATTRIBUTION_FAILED`: show "object-level report failed N: attribution execution did not finish (including timeout) and was recorded as an explicit skip".
- Add a collapsible failure detail inside the banner: read object-level failed entries from `latestJob.observation.evidenceSkips`, show `badCaseId` plus the already-redacted `detail`, cap at five entries and state truncation; no API change.
- Rename the runtime "对象级" metric to "对象级输入" with a `title` explaining it counts object-level inputs that produced reports (including reports that resolved to a member), distinguishing it from the "对象级已归因" stats tile.

### 3. Dead code and historical compatibility

- Remove the unused `_object_level_skip` from `attribution.py`.
- Keep `OBJECT_LEVEL_UNATTRIBUTED` and `EVIDENCE_UNAVAILABLE_REASONS` for historical job observations and frontend display; add a comment at the constant that the reason is historical and new runs do not emit it.
- Do not change the definitions of `AttributionRunSummary`, `StepAttributionSummary`, or job observation fields; no contract change.

### 4. Tests

- API: default 1200, environment override, object-level failure still records `OBJECT_LEVEL_ATTRIBUTION_FAILED`, and existing object-level tests stay green after deleting dead code.
- Web: historical `OBJECT_LEVEL_UNATTRIBUTED` copy remains; `OBJECT_LEVEL_ATTRIBUTION_FAILED` shows the new copy and detail; both render when present; the runtime panel shows "对象级输入" without contradicting the stats tile.
- Update the existing copy assertions in `StepAttributionJobs.test.ts`; add a runtime panel assertion to `StepContent.test.ts` when needed.

## Implementation steps

1. Write failing tests for the config default and the frontend reason split (RED).
2. Change `config.py`, `.env.example`, and `StepAttribution.vue`; update component tests to GREEN.
3. Delete `_object_level_skip`, add the historical-reason comment, and run object-level attribution tests.
4. Update the `bugfix-evolution-pause-latency` current-state table and the Agent Note; re-record i18n.
5. Run gates and open the PR; handle review comments with `pr-review` / `pr-review-fix`.
6. Run a real-browser step-4 smoke covering both the historical-unattributed banner and the report-failure/timeout banner; put the screenshots and prototype comparison in the PR description (not in the repository).

## Dependencies and boundary

- Dependencies: none; the #783 object-level report path is merged.
- No external resource purchase or integration; tests use fake providers, component tests, and a local browser.
- Non-goals: retry or repair of skipped candidates (separate issue), attribution ownership or object scope changes, backfilling historical runs, database/contract changes, evaluation or clustering changes.

## Verification

```sh
pnpm test:api -- tests/test_app_config.py tests/attribution
pnpm test:web -- src/pages/evolution/components/StepAttributionJobs.test.ts src/pages/evolution/components/StepContent.test.ts
pnpm typecheck:api
pnpm typecheck:web
pnpm lint:api
pnpm lint:web
pnpm test:gates
pnpm verify:flow
pnpm contract:check
```

- `Settings().attribution_timeout_seconds == 1200`; with `HE_ATTRIBUTION_TIMEOUT_SECONDS=150` it is 150.
- The `OBJECT_LEVEL_ATTRIBUTION_FAILED` banner contains "对象级报告失败" and the timeout detail, and does not contain "未定位到单一成员"; `OBJECT_LEVEL_UNATTRIBUTED` keeps the historical copy.
- The runtime panel shows "对象级输入"; the stats tile still shows "对象级已归因".
- All commands pass; `pnpm verify:flow` is green.

## Acceptance

- The attribution Skill default timeout is 1200 seconds and the environment override still works.
- Step 4 distinguishes "historical object-level unattributed" from "object-level report failed/timeout" and shows the redacted detail.
- The runtime panel and the stats tile no longer use the same wording for different scopes.
- Dead code is removed and historical `OBJECT_LEVEL_UNATTRIBUTED` still renders.
- Relevant API/Web tests and gates pass; smoke screenshots cover both banners and are compared with the prototype.

## Gates and CI

- `pnpm verify:flow`, `pnpm verify:docs`, `pnpm test:gates`, `pnpm test:api`, `pnpm test:web`, `pnpm typecheck:api`, `pnpm typecheck:web`, `pnpm lint:api`, `pnpm lint:web`, `pnpm contract:check`.
- Coverage at least 80%; add an Agent Note and keep the bilingual pair.

## Non-goals

- Do not implement retry for `OBJECT_LEVEL_ATTRIBUTION_FAILED` or a repair entry for runs that already left the attribution stage.
- Do not add a new config switch for 1200 seconds or change skip semantics on timeout.
- Do not change object-level report ownership, clustering, the report contract, or the database schema.
- Do not modify production data, rerun production runs, or commit production Session content or screenshots.
