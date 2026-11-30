# Agent Note: edit 提交失败——公开模型可见契约、一次反馈重试并保留 detail

Status: implemented

[English](2026-11-30-edit-submission-contract-closure.en.md) | 中文

## Problem

生产 full run `01M8KNMEK805Z1MDF2J3AYGF6X` 在第 6/7 步「迭代优化」第 3/7 轮的 patch 阶段失败，`ai_agent_call` 记录 `attempts=1 submissionRounds=1 feedbackRetries=0 submissionValidationFailures=1`：提交文件已被正常解析（`submissionParsedBy=repair`），失败发生在 `EditPlan.model_validate()`；调用耗时 255.590s，远低于 `EDIT_TIMEOUT_SECONDS=1800`，可排除超时、取消、工具面缺失与网络失败。run 事件与 job 只保存 `str(error)`，`AgentProviderError.detail` 里的 `edits[i]` 级原因在 `_fail_patch_generation()` 的 `ConfigError(str(error))` 转换处被丢弃，本次无法指名字段。

根因有三层。契约缺口：`EditPlan` 的 op 必填/禁填、路径规范、非空白与预算等语义约束只存在于 Pydantic validator，`submission.prepare()` 内联的 `model_json_schema()` 只表达类型与可空性，`_edit_prompt()` 也只写了允许范围、锚唯一、预算与提交格式；模型可以产出「schema 合法、validator 非法」的计划。恢复缺口：`edit_workspace()` 只调用一次 `collect()`，没有 07 §5.5.3 要求的「`collect()` 失败由 `feedback_prompt()` 回喂、子类重试 ≤1 轮」，一次校验失败直接进入不可重试终态。观测缺口：失败 detail 没有进入 `run_failed` 事件与 job error。2026-11-25 的同形态事故（#599）已经确认「schema 表达不了的约束必须进 prompt」，但 edit 的单次调用语义与 detail 丢弃当时都记为未偿欠账。

## Decision

- **契约闭合**：`EditOp` 拆成共享基类 + `AppendEdit`、`ReplaceEdit`、`InsertAfterEdit`、`DeleteEdit` 四个 `frozen` 模型，`EditPlan.edits` 使用以 `op` 为判别键的 discriminated union。`append` 没有 `target` 字段、`delete` 没有 `content` 字段，`extra="forbid"` 让派生 JSON Schema 用 `required`/`additionalProperties: false` 直接表达必填与禁填。`summary`、`rationale`、`content`、`target` 加 `min_length=1`，`file` 加 schema `pattern` 做第一层形状约束（非空、无首尾空白、无反斜杠、无 NUL、非绝对、不以 `/` 结尾）。为兼容旧持久化 intent（旧单一模型总是序列化 `target`/`content`），`EditPlan` 在校验前只把被禁止字段的显式 `null` 归一为缺失；非 `null` 值仍按额外字段拒绝。
- **schema 表达不了的规则进 prompt**：锚存在且唯一、受保护目录、`content` 行数、`edit_budget` 由 `edits.py` 的 `EDIT_VISIBLE_RULES` 单一常量维护，`_edit_prompt()` 逐条渲染成正面契约；回归测试把每条违规计划同时断言「validator 拒绝文案」与「prompt 对应文案」，防止两侧再次漂移。
- **一次有界反馈重试**：`edit_workspace()` 只在 `SubmissionOutcome.status == "invalid"`（解析失败或 `EditPlan` 校验失败）时用 `feedback_prompt()` 生成回喂 prompt，重新做一次无状态调用（`--no-session-persistence` 不变，不回放会话）。`missing`、工具面缺失、超时、取消、进程非零退出不重试；第二次仍失败才抛 `AgentProviderError`。`AgentCallTrace` 如实记录两轮：`attempts=2`、`submission_rounds=2`、`feedback_retries=1`。
- **失败原因可观测**：`_fail_patch_generation()` 新增 `message`/`error_detail`：事件 `message` 保持 `str(error)`，detail 经 `sanitize_detail` 脱敏、限长 2,000 字节后写入 `run_failed` 的 `error_detail`；同一 detail 追加到抛给 job runner 的 `ConfigError` 文本，因此 job error 也带字段级原因。只持久化字段级约束文案，不落 prompt、模型正文、提交文件原文或绝对路径；edit 提交的校验走 `validate_edit_plan()`，只渲染字段位置与约束消息，不含 Pydantic `ValidationError` 默认的 `input_value`（测试用带标记的非法计划锁住）。
- **不改的部分**：应用器逐条 status、锚唯一、原子写盘与预算硬截断语义不变；`EDIT_TIMEOUT_SECONDS=1800`、`EDIT_MAX_TURNS=120`、评测流程、前端与 round 状态机不变；`submission.py` 的六层防线与 `jobs.py` 的通用错误处理不动。

## Alternatives considered

- **只改 prompt、不拆模型**：能让约束「说出来」，但 op 必填/禁填仍无法由派生 schema 表达，模型仍可提交 schema 合法而 validator 非法的计划；而且 prompt 与 validator 继续各自维护。拒绝。
- **只拆模型、不加重试**：契约闭合能降低首次失败概率，但模型仍可能一次写错；07 §5.5.3 明确要求 `collect()` 失败回喂一次，edit 不应例外。拒绝。
- **重试时复用 CLI 会话（`--resume`）**：edit 与 analyze 一样用 `--no-session-persistence`，会话不可 resume；改为有状态会牵动 CLI 参数、临时目录生命周期与成本口径。用「原 prompt + 反馈」的无状态新调用，与 analyze 完全同形。拒绝。
- **修改 `jobs.py` 读取异常 detail**：通用 job 层不在本 issue 的交付边界内，且会改变所有失败类型的 job error 形态。把 detail 追加进抛出的 `ConfigError` 文本即可让既有 `sanitize_job_error(str(exc))` 覆盖。拒绝。
- **持久化原始提交文件或模型输出以便定位**：违反「不落 prompt、模型正文与提交文件原文」的既定边界；字段级 validator 文案已经足以定位约束。拒绝。
- **把 `content` 行数等条件约束塞进 JSON Schema**：行数是内容属性，无法用字段类型表达；强行用 `max_length` 会与行数语义不一致。继续用 prompt 正面契约。拒绝。

## Consequences

- edit 提交的最坏耗时从 1×1800s 变为 2×1800s；首次即合法的调用没有额外成本，只有解析或校验失败的轮次多一次模型调用，`ai_agent_call` 的 `attempts`/`feedbackRetries` 可区分。
- 派生 schema 变大（四种 op 各一份 shape），但只内联进 edit prompt，不影响 analyze 或 OpenAPI 契约。
- 失败诊断从「泛化 message」变为「泛化 message + 脱敏限长的字段级 detail」；detail 上限 2,000 字节，超长截断、凭据替换为 `<redacted>`。
- 新增的契约一致性测试是 prompt 与 validator 的同步锁：以后新增 validator 规则必须同时更新 `EDIT_VISIBLE_RULES` 与测试表，否则红。
- 应用期 `ambiguous` 锚仍不重试：那是执行语义问题，回喂同一计划不会修正锚的多义性，保持「失败即拒绝该轮」。
