This is by an automated agent, not a human.

# AI Agent optionally selects its model from .env

English | [中文](bugfix-ai-agent-model-env.md)

```yaml flow
kind: issue
id: bugfix-82
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - .agents/flow/issues/bugfix-ai-agent-model-env*
  - .agents/notes/**
  - .env.example
  - apps/api/app/config.py
  - apps/api/app/third_party_api/ai_agent/**
  - apps/api/tests/**
  - docs/ai-agent.md
  - docs/ai-agent.en.md
  - docs/ai-agent.i18n.yaml
  - docs/deployment.md
  - docs/deployment.en.md
  - docs/deployment.i18n.yaml
  - plans/fullstack-design/07-backend-implementation.md
  - scripts/doc-budgets.manifest.json
adr:
  - ../../notes/implemented/feature/2026-12-01-ai-agent-model-env-config.md
github:
  number: 694
  url: https://github.com/Shadow-Azure/harness-evolution/issues/694
```

## Background

`Settings` already exposes `AI_AGENT_PROVIDER`, `HE_AI_AGENT_BIN`, `HE_AI_AGENT_SETTINGS` and `HE_AI_AGENT_FAILURE_POLICY`, but it has no "which model" entry. `ClaudeCodeProvider` builds its `analyze` / `edit_workspace` calls in `_headless_argv()` (`apps/api/app/third_party_api/ai_agent/claude_code.py`), where argv only carries `--settings`; the model comes from the top-level `model` of the shared `settings.json` or from the process-level `ANTHROPIC_MODEL` (resolved by `claude_skill._provider_environment()`). The AI Agent section of `.env.example` has no model entry either.

Changing the model therefore means editing the shared `settings.json` written by Deploy, or putting the vendor-specific `ANTHROPIC_MODEL` directly into the server `.env` (undocumented in the template and outside the Provider contract). Subclasses also have no shared model-selection entry point: `default_skill_model()` exists, but analyze / edit have no channel for a configured model, so a future backend would have to invent its own name and precedence.

The requester wants an optional model configuration in `.env`: when an AI Agent subclass supports choosing a model, it uses that configuration to select one, and the current behavior stays unchanged when the value is unset.

## Goals

- Add the optional environment variable `HE_AI_AGENT_MODEL`, following the `HE_` prefix and the AI Agent configuration section; empty strings and whitespace mean unset, and the current behavior stays byte-identical when unset.
- Expose a shared "configured model" read on the `AIAgentProvider` parent; subclasses that support model selection use it to pick the actual model, while subclasses that do not support it stay unchanged.
- The `claude-code` subclass uses the configuration for analyze, edit and new Skill tasks; the CLI receives it explicitly as `--model <value>` instead of relying on an implicit environment override.
- Historical Skill snapshots keep the model recorded in the snapshot; changing `.env` only affects new tasks and never redirects an already frozen run.
- Change no API, frontend, database, evaluation flow or deployment-pipeline Secret injection set.

## Design authority

- [07 §5.5.1 AI Agent Provider outbound adapter](../../../plans/fullstack-design/07-backend-implementation.md): the configuration convention is the `HE_AI_AGENT_*` sub-section plus `from_settings()` assembly; model selection belongs in that provider-neutral section, not in a private switch of one subclass.
- [07 §5.5.1 generic configuration entry](../../../plans/fullstack-design/07-backend-implementation.md): `HE_AI_AGENT_BIN` / `HE_AI_AGENT_SETTINGS` already establish "blank means unset, explicit value wins"; the model entry follows the same semantics.
- [07 §5.13.1 object bindings, Skill packages and background batches](../../../plans/fullstack-design/07-backend-implementation.md): background batches and the wizard recompute share `run_skill()` and the snapshot model identity, so the configured model must enter snapshots through `default_skill_model()` / `skill_model_identity()` rather than around them.
- [Deployment · configuration injection](https://github.com/Shadow-Azure/harness-evolution/blob/main/docs/deployment.md#配置注入): Deploy injects only a fixed Secret set; this entry is an optional manual `.env` setting and does not change that list.

## Implementation

### Configuration

- Add `ai_agent_model: str | None` to `Settings` (`HE_AI_AGENT_MODEL`); a before-validator maps empty strings and whitespace to `None` and keeps other values stripped. Do not validate whether the model is supported at startup; the Provider decides at call time.
- Add a commented entry to the "AI Agent and patch generation" section of `.env.example` explaining the semantics: blank uses the Provider default, a value pins new tasks to that model, and a change requires an API restart.

### Provider contract

- The parent exposes `configured_model` (final naming left to implementation) over the same resolved Settings, so a subclass can decide whether it supports model selection; do not add an abstract method, which would force meaningless implementations such as `fake`.
- The `claude-code` subclass: when configured, append `--model <value>` to the analyze / edit `_headless_argv()`; `default_skill_model()` returns the configured value first and otherwise keeps the existing shared-settings resolution; `skill_model_identity()` keeps mapping the selector to the endpoint and aliases, so snapshot identities stay comparable.
- An explicit request model (`SkillRunRequest.model`, taken from a frozen snapshot) wins over the configuration; the configuration only fills the default when nothing explicit was recorded, so replaying a historical snapshot is not rewritten by a new `.env`.
- `claude_skill._provider_environment()` does not absorb this configuration: it takes effect only explicitly through `default_skill_model()` and argv, so the `modelIdentity` of an already frozen snapshot does not drift with `.env`.
- The `fake` subclass stays deterministic with model `fake`; it does not participate in this selection and serves as the documented example of a subclass that does not support model selection.

### Tests

- Settings: parsing results for a configured `HE_AI_AGENT_MODEL`, an empty string, whitespace and unset; consistent with the existing env prefix and case rules.
- Claude Code argv: with a configured value, both analyze and edit argv contain `--model <value>`; unset or blank means argv contains no `--model` and stays byte-identical to today.
- Skill: with a configured value, `default_skill_model()` returns it and `skill_model_identity()` records that selector; an explicit snapshot model still wins; an old snapshot still passes identity verification after the configuration changes.
- Regression: existing `test_ai_agent_claude_code`, `test_ai_agent_factory` and attribution execution-chain cases do not regress; the fake path has no behavior change.

### Documentation

- Add `HE_AI_AGENT_MODEL` and its precedence to the configuration list in `plans/fullstack-design/07-backend-implementation.md` §5.5.1.
- Add one sentence to the AI Agent configuration paragraph of `docs/deployment.md`: the model is optional, is written to `.env` by hand, and Deploy does not inject that variable; keep the bilingual pair.
- Add an `AI_AGENT_MODEL` row to the `docs/ai-agent.md` configuration table; keep the bilingual pair and re-record it.
- Add an Agent Note recording the "shared Provider configuration + subclass opt-in + explicit snapshot wins" trade-off, and backfill it into this issue's `adr`.

## Implementation steps

1. Add `ai_agent_model` and the blank-normalization validator to `apps/api/app/config.py`, with settings parsing tests.
2. Add the shared configured-model read to `ai_agent/base.py`; keep the old `default_skill_model()` behavior unchanged.
3. Change `claude_code.py`: append `--model` to argv, make `default_skill_model()` prefer the configuration, and add tests for analyze / edit / skill.
4. Confirm that fake and the existing Provider assembly do not change behavior, and add a regression test.
5. Update `.env.example`, 07 §5.5.1, `docs/deployment.*` and the Agent Note, then run the flow, API and documentation gates.

## Dependencies and boundary

- Dependencies: none. The change builds on the current `Settings`, `AIAgentProvider` and `ClaudeCodeProvider` assembly and call chain.
- Delivery boundary: changes are limited to `.env.example`, `apps/api/app/config.py`, `apps/api/app/third_party_api/ai_agent/**`, `apps/api/tests/**`, `docs/deployment.*`, `plans/fullstack-design/07-backend-implementation.md`, `scripts/doc-budgets.manifest.json` (if the budget changes) and `.agents/**` (this issue's three files and the Agent Note).
- Do not add a deployment Secret or change `deploy/**` or `.github/workflows/deploy.yml`; production enables this by editing `/opt/harness/shared/.env` by hand.
- Trigger: any deployment that needs to pin the API's model choice without editing the shared `settings.json`.

## Verification

```sh
pnpm verify:flow
pnpm lint:api
pnpm typecheck:api
pnpm test:api
```

- Settings parsing matrix:

| `HE_AI_AGENT_MODEL` | analyze / edit argv | `default_skill_model()` | Meaning |
|---|---|---|---|
| unset | no `--model` | `model` from shared settings | current behavior |
| empty or whitespace | no `--model` | `model` from shared settings | treated as unset |
| for example `MiniMax-M3.1-Flash[1m]` | `--model MiniMax-M3.1-Flash[1m]` | same | new tasks pinned |
| explicit snapshot model | `--model <snapshot value>` | `<snapshot value>` | snapshot wins |

- The Claude Code argv tests capture arguments with a fake CLI and never start a real model; the Skill tests reuse existing fixtures and never write production configuration.
- Expect `pnpm verify:flow`, `pnpm lint:api`, `pnpm typecheck:api` and `pnpm test:api` to be green, with new cases covering the four rows above.

## Acceptance

- With `HE_AI_AGENT_MODEL` unset, analyze / edit argv and the Skill default model match the current tests byte for byte.
- With a non-empty value, Claude Code uses that model for analyze, edit and new Skill tasks; call events and usage records show the actual model.
- Empty strings and whitespace count as unset and never pass an empty value to the CLI.
- The explicit model of a frozen snapshot wins over the new configuration, so changing `.env` does not break identity verification for historical runs.
- fake and all existing tests do not regress; `.env.example`, 07 §5.5.1, the deployment docs and the Agent Note are updated together.
- No new Secret, no API contract change, no frontend or evaluation-flow change.

## Gates and CI

- `pnpm verify:flow`, `pnpm lint:api`, `pnpm typecheck:api` and `pnpm test:api` run through the regular CI lanes.
- Documentation changes run `pnpm lint:docs` / `pnpm verify:docs`; no OpenAPI or frontend change is involved, so `contract:generate` and `typecheck:web` are not needed.
- The Agent Note and the flow three-file pair are checked by `.agents/notes/README.md` and `.agents/flow/README.md` respectively.

## Non-goals

- Do not add a GitHub Secret or change the deployment pipeline for the model configuration.
- Do not add a Provider, model-list validation or a dropdown selector.
- Do not change `ANALYZE_TIMEOUT_SECONDS`, `EDIT_TIMEOUT_SECONDS`, the evaluation flow or the clustering budget.
- Do not make fake simulate real model selection; do not change the historical snapshot model identity semantics.
