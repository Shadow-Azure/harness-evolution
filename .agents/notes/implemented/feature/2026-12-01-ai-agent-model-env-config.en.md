# Agent Note: the AI Agent model becomes an optional .env setting

Status: implemented

English | [中文](2026-12-01-ai-agent-model-env-config.md)

## Problem

The AI Agent section of `Settings` covers `AI_AGENT_PROVIDER`, `HE_AI_AGENT_BIN`, `HE_AI_AGENT_SETTINGS`, `HE_AI_AGENT_FAILURE_POLICY`, and `AI_AGENT_ANALYZE_TIMEOUT_SECONDS`, but it has no "which model" entry ([GitHub #694](https://github.com/Shadow-Azure/harness-evolution/issues/694), raised 2026-12-01). The model could only come from the top-level `model` of the shared `settings.json` written by Deploy or from the process-level `ANTHROPIC_MODEL`; switching models meant editing the shared file or adding an undocumented vendor-specific variable, both outside the Provider contract. The analyze and edit argv carried only `--settings`, so subclasses had no shared model-selection channel and a future backend would have to invent its own naming and precedence.

## Decision

`Settings` gains `ai_agent_model: str | None`; `AliasChoices` accepts `AI_AGENT_MODEL` and `HE_AI_AGENT_MODEL`, blank values normalize to `None`, and startup does not validate the model name (usability is decided by the Provider at call time). The parent `AIAgentProvider.configured_model()` exposes one read surface over the same Settings parse without adding an abstract method: `fake` ignores it and stays deterministic, the documented example of a subclass that does not support model selection. The `claude-code` subclass appends an explicit `--model <value>` for analyze and edit at the end of `_headless_argv()`, and `default_skill_model()` returns the configured value first so new Skill tasks carry it through the existing freeze chain; an explicit snapshot model (`SkillRunRequest.model`) still wins, `claude_skill._provider_environment()` does not absorb the configuration, and the `modelIdentity` of an already frozen snapshot does not drift with `.env`. `.env.example`, 07 §5.5.1, `docs/ai-agent.md`, and the deployment docs register the key together.

## Alternatives considered

- **Keep editing the shared `settings.json` or use `ANTHROPIC_MODEL` directly**: switching models would keep touching deployment artifacts, bypassing the Provider contract and the template; rejected.
- **Add a private configuration key to `claude-code` only**: future backends would each invent their own naming and precedence, violating the provider-neutral configuration section in 07 §5.5.1; rejected.
- **Add an abstract method on the parent and force every subclass to implement it**: subclasses that cannot select a model, such as `fake`, would be forced into meaningless implementations; a concrete method plus opt-in per subclass; rejected.
- **Inject the configured value into `claude_skill._provider_environment()`**: the `modelIdentity` of frozen snapshots would drift with `.env` and break replay verification; the configuration takes effect only through `default_skill_model()` and argv; rejected.

## Consequences

- With the key unset, every call path stays byte-identical to today; with a non-empty value, analyze, edit, and new Skill tasks pin that model, visible in call events and usage records.
- Changing `.env` affects new tasks only; the explicit model of a frozen Skill snapshot wins, and identity verification does not fail because of a configuration change.
- Empty strings and whitespace count as unset and never pass an empty value to the CLI; startup does not validate the model name, and an unusable model surfaces as a call-time failure.
- No API contract, database, or UI change; Deploy does not inject the key, operators write it by hand when needed.
