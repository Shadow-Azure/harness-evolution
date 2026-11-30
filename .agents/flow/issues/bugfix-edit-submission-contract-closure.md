# 编辑提交校验失败：补全模型可见契约、一次反馈重试并保留失败原因

[English](bugfix-edit-submission-contract-closure.en.md) | 中文

This is by an automated agent, not a human.

```yaml flow
kind: issue
id: bugfix-80
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/app/third_party_api/ai_agent/**
  - apps/api/app/service/evolution/**
  - apps/api/tests/**
  - docs/**
  - plans/**
  - .agents/**
adr:
  - ../../notes/implemented/bug-fix/2026-11-30-edit-submission-contract-closure.md
github:
  number: 687
  url: https://github.com/Shadow-Azure/harness-evolution/issues/687
```

## 背景

2026-11-29T22:25:26+08:00，生产 workspace `01M7KJ05ENF9784GPBDV544VB0` 的 full run [01M8KNMEK805Z1MDF2J3AYGF6X](http://8.149.232.63/workspaces/01M7KJ05ENF9784GPBDV544VB0/evolution/runs/01M8KNMEK805Z1MDF2J3AYGF6X) 在第 6/7 步「迭代优化」的第 3/7 轮 patch 阶段失败，终态 `stage=patch`、进度 54%，run 事件与 job 里只有一行泛化错误：

```text
claude-code edit submission failed validation
```

失败轮次的 `agent.edit` 调用事件（`ai_agent_call`，seq 48）记录如下，说明提交文件已经解析成功，失败发生在 `EditPlan` 的语义校验：

```text
task=agent.edit model=MiniMax-M3.1-Flash[1m] outcome=error
attempts=1 submissionRounds=1 feedbackRetries=0
submissionParsedBy=repair submissionRepaired=true
submissionParseFailures=0 submissionValidationFailures=1
latencyMs=255590 inputTokens=46496 outputTokens=25379 costUsd=1.0571525
```

- 校验只发生一次：`attempts=1`、`submissionRounds=1`、`feedbackRetries=0`，没有第二次 `collect()` 与回喂调用，一次不过就直接进入终态。
- 调用耗时 255.590s，远低于 `EDIT_TIMEOUT_SECONDS=1800`；没有 cancelled、进程被信号杀死或工具面缺失的记录，因此可以排除超时、取消、CLI 工具面问题与模型网络失败。
- run 事件与 job `01M8KTWSGXSX208SCHPGFCGHVV` 都只保存 `str(error)`；`AgentProviderError.detail` 里 `edits[i]` 级别的具体原因在 `ConfigError` 转换时被丢弃，本次无法指名字段。
- 同形态事故在 2026-11-25 已发生一次：run [01M885592456VVK5B68DSMRKTE](http://8.149.232.63/workspaces/01M7KJ05ENF9784GPBDV544VB0/evolution/runs/01M885592456VVK5B68DSMRKTE) 第 3/10 轮因 `insert_after` 锚点被一条只存在于 validator 的单行规则拒绝而失败（#599）；当时的 Agent Note 已得出「schema 表达不了的条件约束必须进 prompt」的结论，并明确把 `ConfigError` 丢弃 detail 记为未偿观测欠账。

提出人确认编辑失败属于本仓问题，要求登记 issue，写清问题、分析过程、根因与根因修复方案。

## 分析过程

1. 事件取证：读取该 run 的 50 条事件，定位 seq 48 的 `ai_agent_call`（outcome=error）与 seq 50 的 `run_failed`；再读 job 行确认 `kind=evolution_advance`、`attempt=1` 和同一错误，run 的 `error.stage=patch`，排除 prepare、eval、push 阶段与 job 重试状态。
2. 提交链路取证：`claude_code.edit_workspace()`（`apps/api/app/third_party_api/ai_agent/claude_code.py:437`）只调用一次 `SubmissionChannel.collect()`（同文件 :476），失败即在 :491 抛出；对照 `analyze()`（同文件 :251，重试块 :300 至 :375）在失败时会用 `feedback_prompt()` 追加一次无状态重试，edit 没有这条路径。
3. 模型可见面取证：`SubmissionChannel.prepare()`（`apps/api/app/third_party_api/ai_agent/submission.py:215`）内联的是 `EditPlan.model_json_schema()`，只表达字段类型与可空性；`_edit_prompt()`（`apps/api/app/service/evolution/patch_source.py:528`）只写了允许范围、锚文本唯一且可跨行、最多 8 条、单条内容 ≤400 行与提交格式。
4. 校验面取证：逐条读 `edits.py`，模型不可见的约束至少包括 `file` 必须是规范相对 POSIX 路径（无首尾空白、无反斜杠、无盘符、无 `.`/`..`/空段、不得落在 `.git` 或 `.harness-evolution` 下，`_safe_relative_path()` :88）、`rationale` 与 `summary` 非空白（:143、:194）、`append` 禁止 `target` 而 `delete` 禁止 `content`、三个 anchored op 必须有 `target` 且除 delete 外必须有 `content`（`_validate_op_fields()` :158）、`edits` 不超过 8 条（:201）。
5. 根因定位：JSON 已成功解析而 `EditPlan` 校验失败，违反项只可能来自上述 validator；当前 prompt 与内联 schema 都没有覆盖任何一条条件约束，本次具体违反项因 detail 丢失无法命名，完整根因链见下一节。
6. 设计约定核对：`plans/fullstack-design/07-backend-implementation.md` §5.5.3 的六层防线明确要求提交失败由 `feedback_prompt()` 回喂、子类重试不超过 1 轮；§5.5.4 的「edit 单次调用，不回喂」只描述应用期 ambiguous 不重试，不覆盖提交校验，edit 当前实现与 §5.5.3 不一致。

## 根因

- 契约缺口（根因）：`EditPlan` 的语义约束只存在于 Pydantic validator，内联 JSON Schema 只表达类型与可空性，edit prompt 也没有逐条公开 op 条件、路径与空白规则，模型可以产出「schema 合法、validator 非法」的计划。
- 恢复缺口（放大）：edit 只 `collect()` 一次，没有 §5.5.3 要求的 ≤1 次反馈重试，一次校验失败直接进入不可重试终态。
- 观测缺口（不可诊断）：`_fail_patch_generation()` 用 `ConfigError(str(error))` 丢弃 `AgentProviderError.detail`，字段级原因既没进 run 事件也没进 job。

## 目标

- 让 `EditPlan` 的每条语义约束都出现在模型可见契约（内联 schema 或 edit prompt）里，并用回归测试锁住「validator 规则必须同步可见契约」。
- 给 edit 提交补上与 analyze 一致的有界反馈重试，只用于可修正的解析与校验失败，总调用上限 2 次。
- 失败时把字段级校验原因持久化到 `run_failed` 事件与 job，无需残留提交文件也能定位根因。
- 不改评测流程、前端、`EDIT_TIMEOUT_SECONDS` 与 round 状态机。

## 设计依据

- [07 §5.5.3 结构化提交通道与六层防线](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/07-backend-implementation.md)：`collect()` 失败由 `feedback_prompt()` 回喂、子类重试 ≤1 轮；本 issue 让 edit 回到该契约。
- [07 §5.5.4 Edit 指令式 patch](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/07-backend-implementation.md)：`EditPlan` 是 Pydantic 单一事实源，跨字段语义放 validator 而不塞 schema；本 issue 不推翻该分层，只要求 validator 规则在模型可见面逐条公开。
- [Agent Note：edit 的 insert_after 锚点契约统一为可跨行文本块](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/bug-fix/2026-11-25-edit-insert-anchor-multiline.md)：同形态事故的根因结论与 detail 丢失欠账。
- [#599 edit 提交校验拒绝合法的多行 insert_after 锚点](https://github.com/Shadow-Azure/harness-evolution/issues/599)：上一次同形态生产失败的处理记录。

## 实现内容

### 契约闭合

- 在 `edits.py` 把 `EditOp` 拆成按 `op` 判别的四个不可变模型（`append` 无 `target`；`replace` 与 `insert_after` 需要 `target`+`content`；`delete` 有 `target` 无 `content`），让 `model_json_schema()` 直接表达必填与禁止字段；应用器继续按 `op` 分派并保留现有逐条 status 语义。
- 把能进 schema 的约束前置到字段定义（`summary`/`rationale` 用 `min_length`，路径用 `pattern` 做第一层形状约束），锚唯一性、受保护目录与预算等 schema 表达不了的规则由 `_edit_prompt()` 逐条写成正向契约，并与 validator 的约束条数一一对应。

### 有界反馈重试

- 在 `edit_workspace()` 复制 analyze 的恢复形状：`collect()` 非 ok 时用 `feedback_prompt(outcome)` 生成回喂文案，重新做一次无状态调用（`--no-session-persistence`，不回放会话）；第二次仍失败才抛 `AgentProviderError`。
- 只对解析与校验失败重试；`missing`、工具面缺失、超时、取消、进程非零退出不重试；每次调用仍受 `EDIT_TIMEOUT_SECONDS=1800` 约束。
- `AgentCallTrace` 的 `attempts`、`submission_rounds` 如实记录两次调用，`feedback_retries` 派生为 1，继续进入 `ai_agent_call` 的 `feedbackRetries`。

### 失败原因可观测

- `_handle_provider_failure()`（`apps/api/app/service/evolution/git_candidate.py:878`）与 `_fail_patch_generation()`（同文件 :778）不再用 `ConfigError(str(error))` 丢弃 detail：把 `AgentProviderError.detail` 经 `sanitize_detail` 与长度上限后写进 `run_failed` 事件的 `error_detail` 与 job error，`str(error)` 仍作为 message。
- 只持久化字段级约束文案，不落 prompt、模型正文、提交文件原文或绝对路径。

### 回归测试

- 契约测试：每个 op 的必填/禁止字段、路径规则、空白规则与预算都有「违规计划被拒绝且模型可见契约含对应文案」的断言。
- 重试测试：第一次非法、第二次合法时 `edit_workspace()` 返回 ok 且 `attempts=2`、`feedbackRetries=1`；两次都非法时抛错且 detail 保留；超时与工具面缺失不重试。
- 观测测试：patch 失败事件携带字段级 `error_detail`，job error 中可见同一原因。

## 实施步骤

1. 重构 `edits.py` 的 op 模型为按 `op` 判别的四类不可变模型，保持 `apply_edit_plan()` 的逐条 status、锚唯一与原子写盘行为，更新相关单测与 `EditPlan` 序列化断言。
2. 扩展 `_edit_prompt()` 的约束清单并同步 `07 §5.5.4` 的模型可见契约描述，加契约一致性测试。
3. 给 `edit_workspace()` 增加一次反馈重试，复用 `feedback_prompt()` 与 `_call_trace()`，把重试计数带进 `ai_agent_call`。
4. 在 `git_candidate.py` 的 patch 失败路径保留 detail 到事件与 job，补事件断言测试。
5. 跑门禁与 API 测试，新增 Agent Note 记录本次生产证据、契约清单与 2×1800s 最坏耗时。

## 依赖与交付边界

- 依赖：无外部依赖，基于当前 `EditPlan`、`SubmissionChannel` 与 `git_candidate` 失败路径。
- 交付边界：改动限定在 `third_party_api/ai_agent/**`、`service/evolution/**`、`apps/api/tests/**`、`plans/**`、`docs/**` 与 `.agents/**`，不触碰评测平台、前端与部署配置。
- 触发条件：任何 edit 提交的解析或校验失败；本 issue 以 2026-11-29 的生产 run 与 2026-11-25 的同形态事故为验收样本。

## 独立验证

```sh
pnpm verify:flow
pnpm lint:api
pnpm typecheck:api
pnpm test:api
```

- 新增的契约、重试、观测测试全部通过，现有 `test_ai_agent_claude_code`、`test_ai_agent_submission`、`test_edit_plan_applier` 不回归。
- 用合成提交复现「第一次非法、第二次合法」时，`edit_workspace()` 只多调用一次，事件记录 `attempts=2`、`feedbackRetries=1`。
- `pnpm verify:flow`、`pnpm lint:api`、`pnpm typecheck:api` 全绿，事件字段可在本地 fixture 中断言。

## 验收标准

- 每条 `EditPlan` validator 约束都能在模型可见契约里找到对应文案或 schema 约束，契约测试覆盖全部 op 与路径/空白/预算规则。
- edit 提交失败最多重试一次，且只对解析与校验失败生效；`ai_agent_call` 记录真实 attempts 与 feedbackRetries。
- `run_failed` 事件与 job error 携带字段级 detail（脱敏、限长），不再只有泛化 message。
- 现有 edit、apply、patch source 与轮次结果不变，非 edit 调用路径无行为变化。
- 新增 Agent Note 说明证据、契约清单、决策与最坏耗时。

## 门禁与 CI

- `pnpm verify:flow`、`pnpm lint:api`、`pnpm typecheck:api`、`pnpm test:api` 由常规 CI lane 执行。
- 不涉及 OpenAPI 契约或前端，无需 `contract:generate` 或 `typecheck:web`。
- 若改动常驻文档，按双语配对与词数预算门禁执行。

## 非目标

- 不改评测平台、评测数据集或分数口径。
- 不改变 `EDIT_TIMEOUT_SECONDS`、`EDIT_MAX_TURNS` 或 `ANALYZE_TIMEOUT_SECONDS`。
- 不为评测 reject 增加 round 级重试或 rejected-edit buffer。
- 不持久化原始 prompt、模型输出或提交文件内容。
- 不重构 `edits.py` 应用器的语义（锚唯一、逐条 status、原子写盘保持不变）。
