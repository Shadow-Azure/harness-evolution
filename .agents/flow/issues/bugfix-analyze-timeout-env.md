# 单次 analyze 超时改为 .env 配置项 AI_AGENT_ANALYZE_TIMEOUT_SECONDS（默认 600 秒）

[English](bugfix-analyze-timeout-env.en.md) | 中文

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

## 背景

单次 AI 分析的硬超时是 `apps/api/app/third_party_api/ai_agent/base.py` 的代码常量 `ANALYZE_TIMEOUT_SECONDS = 600`；issue #678 曾把它从 300 秒提高到 600 秒，Agent Note 当时明确“不把超时改成部署配置”。`claude_code.py` 的首次 `analysis` 调用与提交缺失后的反馈重试都引用该常量，超时后传输层对进程组 SIGINT→SIGKILL 并归一为 `cancelled`；真实 provider 的 strict 策略再把 `ClusterAIFailure` 传播成 run failed，页面看到 `cluster.review failed`。

2026-12-07 提出人反馈：聚类分析在模型较慢时仍会撞上 600 秒上限并报 `cluster.review failed`；希望这个上限能走 `.env` 配置，默认仍为 600 秒，让慢模型环境自行放宽而不必等代码发布。本次不需要为任何环境写入非默认值，只要配置项本身可用、可配置。

配置命名已有先例：`AI_AGENT_PROVIDER` / `HE_AI_AGENT_PROVIDER` 在 `apps/api/app/config.py` 用 `AliasChoices` 同时接受裸名与 `HE_` 前缀。本 issue 的键沿用同一形状，名称由提出人指定为 `AI_AGENT_ANALYZE_TIMEOUT_SECONDS`。

## 目标

- 新增 `.env` 配置项 `AI_AGENT_ANALYZE_TIMEOUT_SECONDS`（兼容 `HE_AI_AGENT_ANALYZE_TIMEOUT_SECONDS`），约束单次 `agent.analyze` 调用；默认 600 秒，未配置时行为与现状一致。
- 首次 `analysis` 调用与提交缺失后的反馈重试使用同一配置值；`ANALYZE_TIMEOUT_SECONDS` 保留为未绑定 settings 时的默认回落。
- 配置值必须为正整数，非法值在启动时失败；不改超时后的 SIGINT→SIGKILL、`cancelled` 归一、strict/degrade 失败策略与重试次数。
- 在 `.env.example` 与配置文档中给出默认值和作用域；本次不为任何部署写入非默认值。

## 设计依据

- [07 §5.5.1 AI Agent Provider 出站适配层](../../../plans/fullstack-design/07-backend-implementation.md)：`analyze` 是稳定的结构化分析能力面，单次调用由 provider 硬超时约束；本 issue 只把该上限改为部署可配置，不改能力协议。
- [Agent Note：单次 analyze 调用上限提高到 600 秒](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/bug-fix/2026-11-29-analyze-timeout-600.md)：记录 300→600 的常量决策与 SIGINT→SIGKILL 语义；本 issue 按新需求把“不新增部署开关”的当时结论改为配置项，其余语义不变。
- [`apps/api/app/config.py` 的 `AI_AGENT_PROVIDER`](https://github.com/Shadow-Azure/harness-evolution/blob/main/apps/api/app/config.py)：裸名与 `HE_` 前缀通过 `AliasChoices` 并存的既有配置形状，新键沿用同一模式。

## 实现内容

1. `apps/api/app/config.py`：新增 `ai_agent_analyze_timeout_seconds: int = Field(default=600, gt=0)`，`validation_alias=AliasChoices("AI_AGENT_ANALYZE_TIMEOUT_SECONDS", "HE_AI_AGENT_ANALYZE_TIMEOUT_SECONDS")`；非整数或 ≤0 的值启动失败。
2. `apps/api/app/third_party_api/ai_agent/claude_code.py`：装配时从绑定的 `Settings` 解析该超时（未绑定 settings 时回落 `ANALYZE_TIMEOUT_SECONDS = 600`），首次与反馈重试两处 `timeout_seconds` 都使用解析值；常量保留为默认值并在注释与 `_analyze_with` 的“second 600s budget”旁说明它现在是回落值。
3. `.env.example`：在 AI Agent 段新增注释项 `AI_AGENT_ANALYZE_TIMEOUT_SECONDS=600`，说明“选填｜单次 analyze 超时秒数，默认 600，必须为正整数；只影响 analyze，不影响 edit 与 skill”。只做示例，不写入任何实际部署值。
4. `docs/ai-agent.md` / `docs/ai-agent.en.md`：配置表新增一行，写清键名、默认 600、单位与作用域；双语文档成对更新并重录配对。
5. `apps/api/tests/`：`test_app_config.py` 覆盖默认 600、裸名与 `HE_` 前缀读取、非法值拒绝；`test_ai_agent_factory.py` 与 `test_ai_agent_claude_code.py` 覆盖 provider 用配置值调用 runner、未绑定 settings 时回落 600，且首次与反馈重试都断言。

## 实施步骤

1. 先写配置单测：默认 600、`AI_AGENT_ANALYZE_TIMEOUT_SECONDS=900` 生效、`HE_AI_AGENT_ANALYZE_TIMEOUT_SECONDS=900` 生效、0/负数启动失败。
2. 让 `ClaudeCodeProvider` 从 settings 解析超时并替换两处调用，补首次/重试断言；确认 `EDIT_TIMEOUT_SECONDS`、skill 时限未被改动。
3. 更新 `.env.example` 与 `docs/ai-agent.md`、`docs/ai-agent.en.md` 的配置表。
4. 新增 Agent Note，说明键名、默认值、作用域与“本次不设置非默认值”的边界。
5. 跑门禁并提交 PR（标题带本 issue 编号）。

## 依赖与交付边界

- 依赖：无。
- 交付边界：配置文件字段、Claude Code provider 的 analyze 超时解析、相关测试、`.env.example`、`docs/ai-agent*` 与 `.agents/**`；不改 edit/skill 时限，不改失败策略与重试，不改 API/契约/UI。
- 非目标：不为任何部署、Secret 或 Deploy 注入清单写入非默认值；不新增前端配置入口或运行时热更新。

## 独立验证

```sh
pnpm lint:api
pnpm typecheck:api
pnpm test:api -- tests/test_app_config.py tests/test_ai_agent_factory.py tests/test_ai_agent_claude_code.py
pnpm verify:flow
pnpm lint:docs
```

- 未配置时 `Settings().ai_agent_analyze_timeout_seconds == 600`，provider 首次与反馈重试传给 runner 的 `timeout_seconds` 都是 600。
- `AI_AGENT_ANALYZE_TIMEOUT_SECONDS=900` 或 `HE_AI_AGENT_ANALYZE_TIMEOUT_SECONDS=900` 时，provider 首次与反馈重试都传 900。
- 0/负值启动失败；`EDIT_TIMEOUT_SECONDS` 仍为 1800，edit/skill 行为不变。

## 验收标准

- `.env` 的 `AI_AGENT_ANALYZE_TIMEOUT_SECONDS`（或 `HE_` 前缀别名）能设置单次 analyze 超时，未设置时默认 600，首次调用与反馈重试都生效。
- 非法值（≤0、非整数）启动失败，错误信息包含配置键；其它时限与失败策略不变。
- `.env.example` 与 `docs/ai-agent.md`/`.en.md` 有该键的默认值与作用域说明，双语配对通过。
- 相关单测与 `pnpm lint:api`、`pnpm typecheck:api`、`pnpm test:api`、`pnpm verify:flow`、`pnpm lint:docs` 全绿。
- 没有为任何环境写入非默认值，没有 API/契约/UI 变化。

## 门禁与 CI

- CI `api-static`：`pnpm lint:api`、`pnpm typecheck:api`、`pnpm contract:check`（本 issue 不改契约，应无差异）。
- CI `unit-tests-api` / `api-coverage`：`pnpm test:api` 覆盖率不低于阈值。
- CI `docs-flow`：`pnpm test:gates`、`pnpm verify:docs`、`pnpm verify:flow --diff`；双语三件套用 `pnpm record:i18n` 重录。

## 非目标

- 不在任何部署 `.env`、Secret 或 Deploy 注入清单中设置非 600 的值。
- 不改 `EDIT_TIMEOUT_SECONDS`、skill 超时、评测/归因等其它时限。
- 不改超时后的进程终止语义、`cancelled` 归一、strict/degrade 策略或重试次数。
- 不新增前端配置入口或运行时热更新。
