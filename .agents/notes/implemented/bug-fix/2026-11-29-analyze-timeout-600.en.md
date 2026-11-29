# Agent Note: Raise the single analyze call timeout to 600 seconds

Status: implemented

English | [中文](2026-11-29-analyze-timeout-600.md)

## Problem

On 2026-11-29 at 09:40:57 (+08:00), the full run `01M8JFCRZ5Y935231XGC0QYD4X` in production workspace `01M7KJ05ENF9784GPBDV544VB0` failed at step 5/7, "Clustering and severity", with `AgentProviderError: claude-code analysis call was cancelled` ([GitHub #678](https://github.com/Shadow-Azure/harness-evolution/issues/678)). The `cluster.review` `ai_agent_call` recorded `outcome=error` and `latencyMs=300420`, exactly hitting `ANALYZE_TIMEOUT_SECONDS = 300`; after the timeout the transport sends SIGINT to the process group, SIGKILL after a grace period, and normalizes the result to `cancelled`, and the real provider's strict policy then propagates `ClusterAIFailure` into a failed run.

This is not an input-size or cache problem: the previous run over the same target, version and window, `01M8H33…TMGR0B`, completed the same call in 110.6s (34,327 input / 11,499 output tokens, `MiniMax-M3.1-Flash[1m]`), with the same 24/24 cache reuse and 19 attribution drafts. The call fits the budget; only its slow tail exceeded 300s, and one slow call should not fail the whole run. The first call and the feedback retry after a missing submission share this constant, so the retry faces the same slow tail. The 300s bound is a code constant, not a deployment knob; see [Claude Code analyze tool surface and write permissions](2026-11-23-claude-analyze-tool-surface.en.md).

## Decision

Raise `ANALYZE_TIMEOUT_SECONDS` in `apps/api/app/third_party_api/ai_agent/base.py` from 300 to 600; the first `analysis` call and the feedback retry both keep using this constant. The transport's SIGINT→SIGKILL semantics are unchanged, as are `EDIT_TIMEOUT_SECONDS = 1800`, skill timeouts, the strict/degrade failure policy, and the absence of an automatic retry for `cancelled`. `apps/api/tests/test_ai_agent_factory.py` locks the constant to 600, and `apps/api/tests/test_ai_agent_claude_code.py` asserts the first call's and the retry's timeout against the constant instead of a literal.

## Alternatives considered

- **Keep 300s and let slow tails fail**: the production failure is exactly the 300s hard cap; keeping it would fail a call again that is known to be able to complete; rejected.
- **Turn the timeout into a `HE_AI_AGENT_*` deployment knob**: adds configuration, docs and startup validation, while there is one clear required value; rejected.
- **Automatically retry `cancelled` calls**: repeats model calls and cost that are already spent and changes failure semantics; this issue explicitly leaves retry semantics unchanged; rejected.
- **Extend to 1800s to match edit**: there is no evidence analyze needs an edit-sized budget, and a longer single call increases resource use and time to detect failures; rejected.

## Consequences

- A single `analyze` may wait up to 600s; if the first submission is missing and triggers one feedback retry, the worst case is about 1200s. The job runner renews its lease every 15s, so the longer call does not interrupt it.
- A call still unfinished after 600s fails as `cancelled` under the existing semantics, and the strict policy and error contract are unchanged; this change only widens the slow-tail success window from 300s to 600s.
- No API, contract, UI or deployment-config change; tests and the Agent Note change with the constant.
