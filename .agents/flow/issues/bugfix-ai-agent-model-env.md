This is by an automated agent, not a human.

# AI Agent 支持通过 .env 可选指定模型

[English](bugfix-ai-agent-model-env.en.md) | 中文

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

## 背景

当前 `Settings` 已有 `AI_AGENT_PROVIDER`、`HE_AI_AGENT_BIN`、`HE_AI_AGENT_SETTINGS`、`HE_AI_AGENT_FAILURE_POLICY` 等入口，但没有「用哪个模型」的配置项。`ClaudeCodeProvider` 调用 `analyze` / `edit_workspace` 时由 `_headless_argv()`（`apps/api/app/third_party_api/ai_agent/claude_code.py`）拼命令，argv 只带 `--settings`，模型来自共享 `settings.json` 的顶层 `model` 或进程环境 `ANTHROPIC_MODEL`（读取逻辑在 `claude_skill._provider_environment()`）；`.env.example` 的 AI Agent 段也没有模型项。

这意味着换模型要么改部署写入的共享 `settings.json`，要么在服务器 `.env` 里直接塞厂商专用的 `ANTHROPIC_MODEL`（未在模板登记，也不经过 Provider 契约）。子类之间也没有统一的模型选择入口：`default_skill_model()` 已经存在，但 analyze / edit 没有接收配置模型的通道，未来新增后端只能各自发明命名与优先级。

提出人希望 `.env` 提供一个可选的模型配置；AI Agent 子类在支持选择模型时，通过该配置指定使用某个模型，未配置时保持当前行为。

## 目标

- 新增可选环境变量 `HE_AI_AGENT_MODEL`，沿用 `HE_` 前缀与 AI Agent 配置段；空串与纯空白视为未设置，未设置时现有调用行为逐字不变。
- 在 `AIAgentProvider` 父类暴露统一的「配置模型」读取面；支持模型选择的子类用它决定实际调用的模型，不支持或不适用的子类保持原状。
- `claude-code` 子类的 analyze、edit 与新建 Skill 任务都使用该配置；命令行以 `--model <value>` 显式传入，不依赖进程环境的隐式覆盖。
- 历史 Skill 快照继续按快照里记录的模型执行；修改 `.env` 只影响新任务，不重定向已冻结的运行。
- 不改 API、前端、数据库、评测流程与部署流水线的 Secret 注入集合。

## 设计依据

- [07 §5.5.1 AI Agent Provider 出站适配层](../../../plans/fullstack-design/07-backend-implementation.md)：配置约定是 `HE_AI_AGENT_*` 子配置段加 `from_settings()` 装配；模型选择应作为该段的提供商无关入口，而不是某一个子类的私有开关。
- [07 §5.5.1 配置通用入口](../../../plans/fullstack-design/07-backend-implementation.md)：`HE_AI_AGENT_BIN` / `HE_AI_AGENT_SETTINGS` 的「空值视为 unset、显式值优先」先例，本 issue 的模型项沿用同一语义。
- [07 §5.13.1 对象绑定、Skill 包与后台批次](../../../plans/fullstack-design/07-backend-implementation.md)：后台批次与向导重算共用 `run_skill()` 与快照模型身份，因此配置模型必须通过 `default_skill_model()` / `skill_model_identity()` 进入快照，而不是绕开它们。
- [部署 · 配置注入](https://github.com/Shadow-Azure/harness-evolution/blob/main/docs/deployment.md#配置注入)：Deploy 只注入固定 Secret 集合；本项是可选的手工 `.env` 配置，不改变注入清单。

## 实现内容

### 配置面

- `Settings` 增加 `ai_agent_model: str | None`（`HE_AI_AGENT_MODEL`）；before 校验器把空串与纯空白归一为 `None`，其余值 strip 后保留。不在启动期校验模型名是否受支持，模型可用性由 Provider 调用时决定。
- `.env.example` 的「AI Agent 与补丁生成」段增加注释项，写明语义：留空使用 Provider 默认模型，填写后新任务固定使用该模型，修改后需重启 API。

### Provider 契约

- 父类提供 `configured_model`（命名以实现为准）读取同一次 Settings 解析结果，供子类判断是否支持并选用模型；不新增抽象方法，避免 `fake` 等后端被迫实现无意义接口。
- `claude-code` 子类：配置存在时，analyze / edit 的 `_headless_argv()` 追加 `--model <value>`；`default_skill_model()` 优先返回配置值，未配置时保持现有共享 settings 解析；`skill_model_identity()` 继续把 selector 映射到端点与别名，快照身份因此可比较。
- 显式请求模型（`SkillRunRequest.model`，来自冻结快照）优先于配置；配置只填充「未显式指定」的默认值，使历史快照重放不被新的 `.env` 改写。
- `claude_skill._provider_environment()` 不吸收该配置：配置只在 `default_skill_model()` 与 argv 中显式生效，避免已冻结快照的 `modelIdentity` 随 `.env` 漂移。
- `fake` 子类保持确定性，模型仍为 `fake`；它不参与本次模型选择，并作为「不支持模型选择」的子类示例记录在文档中。

### 测试

- Settings：`HE_AI_AGENT_MODEL` 的设置、空串、纯空白、未设置四种输入的解析结果；与现有 env 前缀及大小写规则一致。
- Claude Code argv：配置设置时 analyze 与 edit 的 argv 都含 `--model <value>`；未设置或空白时 argv 不含 `--model`，与当前逐字一致。
- Skill：配置设置时 `default_skill_model()` 返回配置值、`skill_model_identity()` 记录该 selector；显式快照模型仍优先；旧快照在配置变化后仍能通过身份校验。
- 回归：现有 `test_ai_agent_claude_code`、`test_ai_agent_factory` 与归因执行链路用例不回归；fake 路径无行为变化。

### 文档

- `plans/fullstack-design/07-backend-implementation.md` §5.5.1 的配置清单补 `HE_AI_AGENT_MODEL` 及其优先级。
- `docs/deployment.md` 的 AI Agent 配置段落补一句：模型可选手工写入 `.env`，Deploy 不注入该变量；中英成对。
- `docs/ai-agent.md` 配置表补 `AI_AGENT_MODEL` 一行；中英成对并重录配对。
- 新增 Agent Note 记录「Provider 统一配置 + 子类选用 + 快照显式优先」的取舍，并回填到本 issue 的 `adr`。

## 实施步骤

1. 在 `apps/api/app/config.py` 增加 `ai_agent_model` 与空白归一校验，并补 settings 解析测试。
2. 在 `ai_agent/base.py` 增加配置模型的公共读取面；保持 `default_skill_model()` 的旧行为不变。
3. 修改 `claude_code.py`：argv 追加 `--model`，`default_skill_model()` 优先配置，补 analyze / edit / skill 三条路径的测试。
4. 确认 fake 与现有 Provider 装配无行为变化，补一条回归测试。
5. 更新 `.env.example`、07 §5.5.1、`docs/deployment.*` 与 Agent Note，跑流程、API 与文档门禁。

## 依赖与交付边界

- 依赖：无。基于当前 `Settings`、`AIAgentProvider` 与 `ClaudeCodeProvider` 的装配与调用链。
- 交付边界：改动限定在 `.env.example`、`apps/api/app/config.py`、`apps/api/app/third_party_api/ai_agent/**`、`apps/api/tests/**`、`docs/deployment.*`、`plans/fullstack-design/07-backend-implementation.md`、`scripts/doc-budgets.manifest.json`（如预算变化）与 `.agents/**`（本 issue 三件套与 Agent Note）。
- 不新增部署 Secret、不改 `deploy/**` 或 `.github/workflows/deploy.yml`；生产启用时由运维在 `/opt/harness/shared/.env` 手工填写。
- 触发条件：任何需要在不改共享 `settings.json` 的前提下固定 API 模型选择的部署。

## 独立验证

```sh
pnpm verify:flow
pnpm lint:api
pnpm typecheck:api
pnpm test:api
```

- Settings 解析矩阵：

| `HE_AI_AGENT_MODEL` | analyze / edit argv | `default_skill_model()` | 说明 |
|---|---|---|---|
| 未设置 | 无 `--model` | 共享 settings 的 `model` | 与当前一致 |
| 空串或纯空白 | 无 `--model` | 共享 settings 的 `model` | 视为未设置 |
| 例如 `MiniMax-M3.1-Flash[1m]` | `--model MiniMax-M3.1-Flash[1m]` | 同左 | 新任务固定 |
| 快照内显式模型 | `--model <快照值>` | `<快照值>` | 快照优先 |

- Claude Code 的 argv 测试用假 CLI 捕获参数，断言不启动真实模型；Skill 测试复用现有 fixture，不写入生产配置。
- 预期 `pnpm verify:flow`、`pnpm lint:api`、`pnpm typecheck:api`、`pnpm test:api` 全绿，新增用例覆盖上表四行。

## 验收标准

- 未配置 `HE_AI_AGENT_MODEL` 时，analyze / edit 的 argv、Skill 默认模型与现有测试逐字一致。
- 配置非空值时，Claude Code 的 analyze、edit 与新建 Skill 任务都使用该模型；调用事件与用量记录能看到实际模型。
- 空串与纯空白等同未设置，不会把空值传给 CLI。
- 冻结快照的显式模型优先于新配置，历史运行的身份校验不因改 `.env` 而失败。
- fake 与所有现有测试不回归；`.env.example`、07 §5.5.1、部署文档与 Agent Note 同步更新。
- 不新增 Secret、不改 API 契约、不改前端与评测流程。

## 门禁与 CI

- `pnpm verify:flow`、`pnpm lint:api`、`pnpm typecheck:api`、`pnpm test:api` 由常规 CI lane 执行。
- 改动文档时运行 `pnpm lint:docs` / `pnpm verify:docs`；不涉及 OpenAPI 或前端，无需 `contract:generate`、`typecheck:web`。
- Agent Note 与流程三件套分别按 `.agents/notes/README.md`、`.agents/flow/README.md` 校验。

## 非目标

- 不为模型配置新增 GitHub Secret 或修改部署流水线。
- 不新增 Provider，不做模型清单校验或下拉选择界面。
- 不改 `ANALYZE_TIMEOUT_SECONDS`、`EDIT_TIMEOUT_SECONDS`、评测流程与聚类预算。
- 不让 fake 模拟真实模型选择；不改历史快照的模型身份语义。
