# Agent Note: AI Agent 模型改为 .env 可选配置项

Status: implemented

[English](2026-12-01-ai-agent-model-env-config.en.md) | 中文

## Problem

`Settings` 的 AI Agent 段有 `AI_AGENT_PROVIDER`、`HE_AI_AGENT_BIN`、`HE_AI_AGENT_SETTINGS`、`HE_AI_AGENT_FAILURE_POLICY` 与 `AI_AGENT_ANALYZE_TIMEOUT_SECONDS`，却没有「用哪个模型」的入口（[GitHub #694](https://github.com/Shadow-Azure/harness-evolution/issues/694)，2026-12-01 提出）。模型只能来自部署写入的共享 `settings.json` 顶层 `model` 或进程环境 `ANTHROPIC_MODEL`：换模型要么改共享文件，要么塞一个未登记的厂商专用变量，都不经 Provider 契约。analyze 与 edit 的 argv 也只有 `--settings`，子类之间没有统一的模型选择通道，未来新增后端只能各自发明命名与优先级。

## Decision

`Settings` 新增 `ai_agent_model: str | None`，`AliasChoices` 兼收 `AI_AGENT_MODEL` 与 `HE_AI_AGENT_MODEL`，空白归一为 `None`，启动期不校验模型名（可用性由 Provider 调用时决定）。父类 `AIAgentProvider.configured_model()` 提供同一次 Settings 解析的公共读取面，不新增抽象方法：`fake` 无视它保持确定性，作为「不支持模型选择」的子类样例。`claude-code` 子类在 `_headless_argv()` 末尾为 analyze 与 edit 追加显式 `--model <value>`，`default_skill_model()` 优先返回配置值，让新建 Skill 任务经既有冻结链路带上该模型；显式快照模型（`SkillRunRequest.model`）依旧优先，`claude_skill._provider_environment()` 不吸收该配置，已冻结快照的 `modelIdentity` 不随 `.env` 漂移。`.env.example`、07 §5.5.1、`docs/ai-agent.md` 与部署文档同步登记该键。

## Alternatives considered

- **继续写共享 `settings.json` 或直接用 `ANTHROPIC_MODEL`**：换模型要动部署产物，且绕开 Provider 契约、不在模板登记；拒绝。
- **只给 `claude-code` 加私有配置键**：未来后端要各自发明命名与优先级，违背 07 §5.5.1 的 provider 无关配置段约定；拒绝。
- **在父类加抽象方法强制所有子类实现**：`fake` 等不支持选择的子类被迫给出无意义实现；改为具体方法、子类自选是否采用；拒绝。
- **把配置值注入 `claude_skill._provider_environment()`**：会让已冻结快照的 `modelIdentity` 随 `.env` 漂移，破坏重放校验；配置只在 `default_skill_model()` 与 argv 显式生效；拒绝。

## Consequences

- 未配置时所有调用路径与现状逐字一致；配置非空值后 analyze、edit 与新建 Skill 任务固定使用该模型，调用事件与用量记录可见实际模型。
- 修改 `.env` 只影响新任务；冻结 Skill 快照的显式模型优先，身份校验不因改配置失败。
- 空串与纯空白等同未设置，不会把空值传给 CLI；启动期不校验模型名，模型不可用表现为调用期失败。
- 无 API 契约、数据库或 UI 变更；部署不注入该键，由运维按需手工写入。
