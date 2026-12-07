# Make the single analyze-call timeout configurable via AI_AGENT_ANALYZE_TIMEOUT_SECONDS (default 600 seconds)

English | [中文](bugfix-analyze-timeout-env.md)

```yaml flow
kind: issue
id: bugfix-125
milestone: bugfix
depends: []
priority: P2
status: ready
scope:
  - apps/api/**
  - .env.example
  - docs/**
  - scripts/doc-budgets.manifest.json
  - .agents/**
adr: []
github:
  number: 862
  url: https://github.com/Shadow-Azure/harness-evolution/issues/862
```

## Background

The hard timeout for one AI analysis call is the code constant `ANALYZE_TIMEOUT_SECONDS = 600` in `apps/api/app/third_party_api/ai_agent/base.py`; issue #678 raised it from 300 to 600 seconds, and the Agent Note at the time explicitly kept it out of deployment configuration. Both the first `analysis` call and the feedback retry after a missing submission in `claude_code.py` read that constant. On expiry the transport sends SIGINT then SIGKILL to the process group and normalizes the result to `cancelled`; under the real provider's strict policy the `ClusterAIFailure` then fails the run and the page shows `cluster.review failed`.

On 2026-12-07 the requester reported that cluster analysis still hits the 600-second bound when the model is slow and fails with `cluster.review failed`. They want the bound to be configurable through `.env` with the default staying at 600 seconds, so a slow-model environment can widen it without waiting for a code release. No environment needs a non-default value now; the config item only has to exist and be usable.

The naming precedent already exists: `AI_AGENT_PROVIDER` / `HE_AI_AGENT_PROVIDER` use `AliasChoices` in `apps/api/app/config.py` to accept both the bare name and the `HE_` prefix. This issue follows the same shape with the requester-specified name `AI_AGENT_ANALYZE_TIMEOUT_SECONDS`.

## Goals

- Add the `.env` setting `AI_AGENT_ANALYZE_TIMEOUT_SECONDS` (also accepting `HE_AI_AGENT_ANALYZE_TIMEOUT_SECONDS`) for one `agent.analyze` call; the default stays 600 seconds and behavior is unchanged when it is unset.
- Use the configured value for both the first `analysis` call and the feedback retry after a missing submission; keep `ANALYZE_TIMEOUT_SECONDS` as the fallback when no settings are bound.
- Reject non-positive or non-integer values at startup. Do not change the post-timeout SIGINT→SIGKILL behavior, `cancelled` normalization, strict/degrade failure policy or retry count.
- Document the default and scope in `.env.example` and the configuration docs; do not write a non-default value to any deployment.

## Design authority

- [07 §5.5.1 AI Agent Provider outbound adapter](../../../plans/fullstack-design/07-backend-implementation.md): `analyze` is a stable structured-analysis capability and each call is bounded by a provider hard timeout; this issue only makes that bound deployment-configurable without changing the capability protocol.
- [Agent Note: raising the single analyze-call bound to 600 seconds](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/bug-fix/2026-11-29-analyze-timeout-600.md): records the 300→600 constant decision and the SIGINT→SIGKILL semantics; under the new requirement this issue turns the earlier "no deployment knob" conclusion into a setting while leaving every other semantic unchanged.
- [`AI_AGENT_PROVIDER` in `apps/api/app/config.py`](https://github.com/Shadow-Azure/harness-evolution/blob/main/apps/api/app/config.py): the existing shape where a bare name and the `HE_` prefix coexist through `AliasChoices`; the new key follows the same pattern.

## Implementation

1. `apps/api/app/config.py`: add `ai_agent_analyze_timeout_seconds: int = Field(default=600, gt=0)` with `validation_alias=AliasChoices("AI_AGENT_ANALYZE_TIMEOUT_SECONDS", "HE_AI_AGENT_ANALYZE_TIMEOUT_SECONDS")`; a non-integer or ≤0 value fails startup.
2. `apps/api/app/third_party_api/ai_agent/claude_code.py`: resolve the timeout from the bound `Settings` during assembly (falling back to `ANALYZE_TIMEOUT_SECONDS = 600` when none is bound) and use the resolved value in both the first call and the feedback retry; keep the constant as the default and update the comment near the "second 600s budget" to say it is now the fallback.
3. `.env.example`: add a commented `AI_AGENT_ANALYZE_TIMEOUT_SECONDS=600` entry in the AI Agent section stating "optional | per-analyze-call timeout in seconds, default 600, must be a positive integer; affects analyze only, not edit or skill". Example only; no real deployment value.
4. `docs/ai-agent.md` / `docs/ai-agent.en.md`: add a configuration-table row with the key, default 600, unit and scope; keep the paired docs in sync and re-record the pairing.
5. `apps/api/tests/`: cover the 600 default plus bare-name and `HE_`-prefix reads and invalid-value rejection in `test_app_config.py`; cover the provider passing the configured value to the runner and falling back to 600 without settings, for both the first call and the retry, in `test_ai_agent_factory.py` and `test_ai_agent_claude_code.py`.

## Implementation steps

1. Write the config tests first: default 600, `AI_AGENT_ANALYZE_TIMEOUT_SECONDS=900` effective, `HE_AI_AGENT_ANALYZE_TIMEOUT_SECONDS=900` effective, 0/negative rejected at startup.
2. Make `ClaudeCodeProvider` resolve the timeout from settings, replace both call sites, and assert both the first attempt and the retry; confirm `EDIT_TIMEOUT_SECONDS` and skill timeouts are untouched.
3. Update `.env.example` and the configuration tables in `docs/ai-agent.md` and `docs/ai-agent.en.md`.
4. Add an Agent Note covering the key, default, scope and the "no non-default value is set now" boundary.
5. Run the gates and open the PR with this issue number in the title.

## Dependencies and boundary

- Dependencies: none.
- Delivery boundary: the settings field, analyze-timeout resolution in the Claude Code provider, related tests, `.env.example`, `docs/ai-agent*` and `.agents/**`; no change to edit/skill timeouts, failure policy, retries, API, contracts or UI.
- Non-goals: no non-default value in any deployment, Secret or Deploy injection list; no frontend configuration entry or runtime hot reload.

## Verification

```sh
pnpm lint:api
pnpm typecheck:api
pnpm test:api -- tests/test_app_config.py tests/test_ai_agent_factory.py tests/test_ai_agent_claude_code.py
pnpm verify:flow
pnpm lint:docs
```

- Unset: `Settings().ai_agent_analyze_timeout_seconds == 600`, and the provider passes 600 to the runner for both the first call and the feedback retry.
- `AI_AGENT_ANALYZE_TIMEOUT_SECONDS=900` or `HE_AI_AGENT_ANALYZE_TIMEOUT_SECONDS=900`: the provider passes 900 for both calls.
- 0/negative fails startup; `EDIT_TIMEOUT_SECONDS` remains 1800 and edit/skill behavior is unchanged.

## Acceptance

- The `.env` key `AI_AGENT_ANALYZE_TIMEOUT_SECONDS` (or its `HE_` alias) sets the single analyze-call timeout, defaults to 600 when unset, and applies to both the first call and the feedback retry.
- Invalid values (≤0 or non-integer) fail startup with the key named in the error; other timeouts and the failure policy are unchanged.
- `.env.example` and `docs/ai-agent.md`/`.en.md` document the key's default and scope, and the bilingual pairing passes.
- The relevant unit tests and `pnpm lint:api`, `pnpm typecheck:api`, `pnpm test:api`, `pnpm verify:flow`, `pnpm lint:docs` are green.
- No non-default value is written to any environment, and there is no API, contract or UI change.

## Gates and CI

- CI `api-static`: `pnpm lint:api`, `pnpm typecheck:api`, `pnpm contract:check` (this issue does not change the contract).
- CI `unit-tests-api` / `api-coverage`: `pnpm test:api` coverage stays above the threshold.
- CI `docs-flow`: `pnpm test:gates`, `pnpm verify:docs`, `pnpm verify:flow --diff`; re-record the bilingual trio with `pnpm record:i18n`.

## Non-goals

- Set a non-600 value in any deployment `.env`, Secret or Deploy injection list.
- Change `EDIT_TIMEOUT_SECONDS`, skill timeouts, evaluation/attribution timeouts or any other bound.
- Change the post-timeout process termination semantics, `cancelled` normalization, strict/degrade policy or retry count.
- Add a frontend configuration entry or runtime hot reload.
