# Agent Note: analyze timeout becomes a .env setting read by the backend subclass

Status: implemented

English | [中文](2026-12-07-analyze-timeout-env-config.md)

## Problem

The hard timeout for one analyze call was long the code constant `ANALYZE_TIMEOUT_SECONDS = 600` in `apps/api/app/third_party_api/ai_agent/base.py`. The 2026-11-29 Note [raising the single analyze-call bound to 600 seconds](2026-11-29-analyze-timeout-600.en.md) recorded the production run that hit the 300-second bound and explicitly added no deployment knob at the time; on 2026-12-07 the requester reported again that a slow model still hits 600 seconds and fails with `cluster.review failed` ([GitHub #862](https://github.com/Shadow-Azure/harness-evolution/issues/862)), asking for per-environment configuration with the default staying at 600. A fixed constant means every adjustment needs a code release.

## Decision

Add `ai_agent_analyze_timeout_seconds` (default 600, `gt=0`) to `apps/api/app/config.py`, accepting both `AI_AGENT_ANALYZE_TIMEOUT_SECONDS` and `HE_AI_AGENT_ANALYZE_TIMEOUT_SECONDS` through `AliasChoices`. Resolution lives in the subclass `ClaudeCodeProvider.analyze_timeout_seconds`: it reads the configured value when settings are bound and falls back to `ANALYZE_TIMEOUT_SECONDS = 600` when none are; the first analyze call and the feedback retry after a missing submission share that value. The parent `AIAgentProvider` and the base constant keep only the protocol and the default and never read configuration. `.env.example` and `docs/ai-agent.md` document the key; no deployment gets a non-default value now.

## Alternatives considered

- **Raise the constant again**: every model change needs a release, and slow and fast environments are forced onto the same bound; rejected.
- **Read configuration in `AIAgentProvider` or the base constant**: the parent only defines the outbound protocol and should not own one backend's wall-clock budget; it also contradicts the "change it in the subclass" requirement; rejected.
- **Have Deploy inject a fixed value**: no environment needs a non-default value now, and injection would couple deployment to the default; keep it as a manual operator `.env` setting; rejected.
- **Retry automatically after a timeout**: it repeats model calls and cost and changes failure semantics, beyond this issue; rejected.

## Consequences

- One analyze call waits at most the configured value (default 600 seconds); the first call and the feedback retry each use that budget, so the worst case is about double while the retry count is unchanged.
- A slow-model environment can widen the timeout without a release; an invalid (≤0 or non-integer) value fails startup instead of silently shortening calls.
- A provider assembled without settings (tests or direct construction) is unchanged; edit/skill timeouts, the SIGINT→SIGKILL semantics, strict/degrade policy and retry count are untouched.
- There is no API, contract, database or UI change, and deployment does not inject the key.
