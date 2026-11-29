# Raise the single analysis call timeout from 300s to 600s

English | [中文](bugfix-analyze-timeout-600.md)

```yaml flow
kind: issue
id: bugfix-79
milestone: bugfix
depends: []
priority: P2
status: ready
scope:
  - apps/api/app/third_party_api/ai_agent/base.py
  - apps/api/app/third_party_api/ai_agent/claude_code.py
  - apps/api/tests/**
  - .agents/**
adr: []
github:
  number: 678
  url: https://github.com/Shadow-Azure/harness-evolution/issues/678
```

## Background

At 09:40:57 (+08:00) on 2026-11-29, production workspace `01M7KJ05ENF9784GPBDV544VB0` started full run [01M8JFCRZ5Y935231XGC0QYD4X](http://8.149.232.63/workspaces/01M7KJ05ENF9784GPBDV544VB0/evolution/runs/01M8JFCRZ5Y935231XGC0QYD4X): target `skill:codespec-subagent-driven-development`, version `openspec-cn-main-copy-ar-a7ec200-claude-core`, window `2026-10-30`~`2026-11-28`.

The run failed at 09:45:58 at step 5/7 "Clustering and severity" with:

```text
cluster.review failed: AgentProviderError: claude-code analysis call was cancelled
```

Events show the `cluster.review` `ai_agent_call` with `outcome=error` and `latencyMs=300420`; `/steps/clusters` reports `failurePolicy=strict` and `clusters=0`. The per-call `analyze` hard cap is fixed by `ANALYZE_TIMEOUT_SECONDS = 300` in `apps/api/app/third_party_api/ai_agent/base.py`; the process receives SIGINT→SIGKILL at 300s and is normalized to `cancelled`, and the strict policy for real providers (#521) then propagates `ClusterAIFailure` into a failed run.

This is not an input-size problem: the previous run over the same target, version and window, `01M8H33…TMGR0B`, completed the same `cluster.review` in 110.6s on 2026-11-28 20:48 (34,327 input / 11,499 output tokens, `MiniMax-M3.1-Flash[1m]`), with the same 24/24 cache reuse and 19 attribution drafts. The call fits the budget, but its slow tail can exceed 300s. The requester asks to raise the cap to 600s so a slow tail no longer fails the whole run.

## Goals

- Raise the per-call `analyze` hard cap from 300s to 600s; the first call and the feedback retry after a failed submission share the same constant.
- Keep the change minimal: only the constant plus matching tests and notes; do not change `edit`/skill limits, failure policy or retry semantics.
- Lock 600 in unit tests and record the production evidence and impact in an Agent Note.

## Design authority

- [`plans/fullstack-design/07-backend-implementation.md` §5.5.1 AI Agent Provider outbound adapter](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/07-backend-implementation.md): `analyze` is a stable structured-analysis capability and each call is bounded by a provider hard timeout; this issue only moves that bound and does not change the capability protocol.
- [Agent Note: Claude Code analyze submission tool surface and write permission](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/bug-fix/2026-11-23-claude-analyze-tool-surface.md): documents the existing semantics where exhausting `ANALYZE_TIMEOUT_SECONDS` makes the runner SIGINT→SIGKILL the process group and normalize it to `cancelled`; this issue keeps that semantics.
- The strict policy for real providers is the existing contract in issue #521; this issue does not modify it.

## Implementation

- Change `ANALYZE_TIMEOUT_SECONDS` from `300` to `600` in `apps/api/app/third_party_api/ai_agent/base.py`; both the initial `analysis` call and the feedback retry in `claude_code.py` reference that constant, so both move together.
- Update the `ANALYZE_TIMEOUT_SECONDS == 300` assertion in `apps/api/tests/test_ai_agent_factory.py` to 600.
- In `apps/api/tests/test_ai_agent_claude_code.py`, confirm the analyze call passes `timeout_seconds == ANALYZE_TIMEOUT_SECONDS` and avoid another hard-coded number.
- Add an Agent Note recording the 2026-11-29 300s evidence, the new 600s budget and its impact: a single `analyze` may wait up to 600s, and with one feedback retry after a missing submission the worst case is about 1200s; the job runner renews its lease every 15s, so the longer call is safe.

## Implementation steps

1. Set `ANALYZE_TIMEOUT_SECONDS` to 600 and confirm both calls in `claude_code.py` reference the constant.
2. Update test assertions and keep the regression assertion on the constant reference.
3. Add an Agent Note with evidence, decision and worst-case duration.
4. Run the gates and open a PR whose title carries `(#N)`.
5. After merge, move this issue to done and close it through the flow.

## Dependencies and boundary

- Dependencies: none.
- Non-goals: do not turn the timeout into deployment configuration; do not change `EDIT_TIMEOUT_SECONDS=1800` or skill timeouts; do not add automatic retries for `cancelled`; do not change the strict policy, event contract or API/UI.
- Delivery boundary: changes stay in `base.py`, `claude_code.py` comments, related tests and `.agents/**`; if a document really hard-codes 300, an equivalent update under `docs/**` is allowed and must be stated in the PR.

## Verification

```sh
pnpm verify:flow
pnpm lint:api
pnpm typecheck:api
pnpm test:api
```

- In `pnpm test:api`, `test_ai_agent_factory` asserts `ANALYZE_TIMEOUT_SECONDS == 600` and `test_ai_agent_claude_code` asserts the analyze runner timeout equals that constant; all pass.
- `pnpm lint:api`, `pnpm typecheck:api` and `pnpm verify:flow` report no errors.
- Production check (optional, not a PR gate): if a new run still times out, its `ai_agent_call.latencyMs` should be close to 600000 rather than 300000.

## Acceptance

- `ANALYZE_TIMEOUT_SECONDS` is 600, and both the first analyze call and the feedback retry use the 600s cap.
- Unit tests cover the new value and the constant reference; CI is green.
- The Agent Note exists and explains the evidence, impact and worst-case duration.
- The change stays inside `scope` and introduces no configuration knob, retry or policy change.

## Gates and CI

- `pnpm verify:flow`, `pnpm lint:api`, `pnpm typecheck:api` and `pnpm test:api`, executed by the regular CI lanes.
- No OpenAPI contract change, so `pnpm contract:generate` is not needed.

## Non-goals

- Do not make 300/600 seconds a `HE_AI_AGENT_*` deployment knob.
- Do not adjust the clustering strict/degrade policy or failure semantics.
- Do not change evaluation, push or edit stage timeouts.
- Do not retry or recover the run that already failed.
