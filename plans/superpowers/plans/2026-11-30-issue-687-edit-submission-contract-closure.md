# edit 提交契约闭合与一次反馈重试实现计划（#687）

> **For agentic workers:** this plan follows the superpowers task-by-task style; the linked issue `.agents/flow/issues/bugfix-edit-submission-contract-closure.md` is the implementation contract. Every interactive question is answered from `plans/fullstack-design`, not by asking the user.

**Goal:** 让 `EditPlan` 的每条语义约束都出现在模型可见契约（派生 JSON Schema 或 edit prompt）里；给 edit 提交补上与 analyze 一致的有界反馈重试（总调用 ≤ 2）；失败时把 `AgentProviderError.detail` 的字段级原因持久化到 `run_failed` 事件与 job error。不改评测流程、前端、超时与 round 状态机。

**Architecture:** `edits.py` 的单一 `EditOp` 模型拆成按 `op` 判别的四类不可变模型，Pydantic discriminated union 让 `model_json_schema()` 直接表达每种 op 的必填/禁填字段；能进 schema 的约束（`min_length`、路径 `pattern`）前置到字段，schema 表达不了的（锚唯一、受保护目录、预算、content 行数）由 `_edit_prompt()` 逐条写成正面契约。`edit_workspace()` 复制 `_analyze_with()` 的恢复形状：只对 `invalid`（解析或校验失败）做一次无状态反馈重试。`git_candidate.py` 把 detail 脱敏、限长后写入 `run_failed` 事件，并把同一份 detail 拼进抛给 job runner 的 `ConfigError` 文本。

**Scope:** `apps/api/app/third_party_api/ai_agent/edits.py`、`apps/api/app/third_party_api/ai_agent/claude_code.py`、`apps/api/app/third_party_api/ai_agent/__init__.py`、`apps/api/app/service/evolution/patch_source.py`、`apps/api/app/service/evolution/git_candidate.py`、`apps/api/tests/**`、`plans/fullstack-design/07-backend-implementation.md`、`plans/**`、`.agents/flow/issues/bugfix-edit-submission-contract-closure*`、`.agents/notes/implemented/bug-fix/2026-11-30-edit-submission-contract-closure*`。不改 `submission.py` 的六层防线、`EDIT_TIMEOUT_SECONDS`、`EDIT_MAX_TURNS`、评测平台、前端与 round 状态机。

## 交互问题的设计答案

| 问题 | 答案来源 | 决定 |
|---|---|---|
| 契约缺口怎么补？ | issue「契约闭合」+ 07 §5.5.3 六层防线第 0 层 | `EditOp` 拆成 `AppendEdit`/`ReplaceEdit`/`InsertAfterEdit`/`DeleteEdit`，discriminated union 进 `EditPlan.edits`；schema 直接表达 op 必填/禁填字段，字段级约束前置 `min_length`/`pattern` |
| 哪些规则 schema 表达不了？ | issue「契约闭合」+ #599 Note 结论 | 锚唯一性、受保护目录、`content` 行数、edit 预算由 `_edit_prompt()` 逐条写成正面契约，与 validator 一一对应 |
| prompt 放哪一层？ | 07 §5.5.3「调用方 prompt 必须把 schema 表达不了的语义约束说清楚」 | `_edit_prompt()` 增加「提交契约」清单；`submission.prepare()` 内联的新 schema 自动同步 |
| 重试触发条件？ | issue「有界反馈重试」+ 07 §5.5.3「`collect()` 失败由 `feedback_prompt()` 回喂、子类重试 ≤1 轮」 | 仅 `SubmissionOutcome.status == "invalid"`（解析失败或校验失败）；`missing`、工具面缺失、超时、取消、非零退出不重试 |
| 重试是否复用会话？ | issue「有界反馈重试」+ 07 §5.5.3 | 无状态新调用：`--no-session-persistence` 不变，prompt = 原 prompt + `feedback_prompt(outcome)`；总调用上限 2 |
| 重试计数怎么记？ | issue「有界反馈重试」+ `AgentCallTrace` 契约 | 复用 `_call_trace(outcomes)`：`attempts=2`、`submission_rounds=2`、`feedbackRetries=attempts-1=1`；重试进程提前失败时沿用 analyze 的 `attempts=len(outcomes)+1` |
| 失败原因怎么持久化？ | issue「失败原因可观测」 | `_fail_patch_generation()` 新增 `message`/`error_detail` 参数：事件 `message` 保持 `str(error)`，`error_detail` 写脱敏限长的 detail；抛给 job 的 `ConfigError` 文本追加同一 detail |
| job error 为什么不改 `jobs.py`？ | issue「交付边界」限定 `service/evolution/**` | job runner 用 `sanitize_job_error(str(exc))` 落库；把 detail 拼进抛出的 `ConfigError` 文本即可覆盖，不动通用 job 层 |
| 是否改 `submission.py`？ | issue 非目标 + 六层防线已满足 | 不改；`feedback_prompt()` 已存在且按 `schema_reference` 指向内联 schema |
| 是否改设计文档？ | issue「实施步骤 4」+ #599 先例 | 07 §5.5.4 同步「模型可见契约 + 一次反馈重试 + detail 可观测」 |
| UI 是否变化？ | issue 非目标 | 不变；本 PR 无用户可见界面改动，不做原型截图对比 |
| 资源接入？ | issue「依赖与交付边界」 | 无外部依赖，不需要购买或配置资源 |
| Agent Note 放哪？ | `.agents/notes/README.md` | `.agents/notes/implemented/bug-fix/2026-11-30-edit-submission-contract-closure` 三件套 |
| flow issue 怎么流转？ | `.agents/flow/README.md` 状态机 | `status: ready → in-progress`，`adr` 回填 note 路径，双语逐字节一致后 `pnpm record:i18n` |
| 合并与闭环谁做？ | 交付规则：未配置 merge CLI | 本 PR 由人合并；合并后按既有流程另提 close PR 把 `status` 改 `done` 并用 `flow:sync` 关闭 issue |

### Task 1: 契约闭合（RED → GREEN）

**Files:** Modify `apps/api/app/third_party_api/ai_agent/edits.py`.

- [x] 把 `EditOp` 拆成共享基类 + `AppendEdit`、`ReplaceEdit`、`InsertAfterEdit`、`DeleteEdit` 四个 `frozen` 模型；`EditOp` 保留为 discriminated union 类型别名。
- [x] `AppendEdit` 无 `target` 字段、`DeleteEdit` 无 `content` 字段；`extra="forbid"` 让 schema 表达禁填字段。
- [x] `summary`/`rationale`/`content`/`target` 加 `min_length=1`，保留非空白 validator。
- [x] `file` 加 schema `pattern` 做第一层形状约束（非空、无首尾空白、无反斜杠、无 NUL、非绝对、不以 `/` 结尾），完整规则仍由 `_safe_relative_path()` 执行。
- [x] `_coerce_edit()` 改用 `TypeAdapter(EditOp).validate_python()`；应用器按 `isinstance` 分派，四 op 的逐条 status、锚唯一与原子写盘语义不变。
- [x] 更新 `__init__.py` 导出新增模型。

### Task 2: 模型可见契约

**Files:** Modify `apps/api/app/service/evolution/patch_source.py`.

- [x] `_edit_prompt()` 增加「## 提交契约」清单：op 必填/禁填字段、路径规则、空白与行数、锚唯一、edit 预算，全部用正面语句。
- [x] 新增契约一致性测试：每个违规计划同时断言 validator 拒绝文案与 prompt 对应文案；schema 断言每种 op 的 required/forbidden 字段与 `pattern`。

### Task 3: 一次有界反馈重试

**Files:** Modify `apps/api/app/third_party_api/ai_agent/claude_code.py`.

- [x] `edit_workspace()` 首轮 `collect()` 为 `invalid` 时用 `feedback_prompt()` 生成回喂 prompt，重新做一次无状态调用；第二次仍失败才抛 `AgentProviderError`。
- [x] 复用 `_ensure_submission_tool(attempts=2, outcomes=...)` 与 `replace(_call_trace(outcomes), attempts=len(outcomes)+1)` 的 analyze 形状。
- [x] 更新/新增测试：首轮非法次轮合法 → ok 且 `attempts=2`、`feedbackRetries=1`；两轮都非法 → 抛错且 trace 记 2 轮；`missing` 与工具面缺失不重试。

### Task 4: 失败原因可观测

**Files:** Modify `apps/api/app/service/evolution/git_candidate.py`.

- [x] `_record()` 增加 `error_detail` 透传。
- [x] `_fail_patch_generation()` 增加 `message`/`error_detail` 参数：事件 message 保 `str(error)`，detail 经 `sanitize_detail` 限长后写入事件。
- [x] `_handle_provider_failure()` 非可重试分支把 detail 拼进抛出的 `ConfigError` 文本（job error 可见），并作为 `error_detail` 写入 `run_failed`。
- [x] 新增测试：`run_failed` 记录的 `error_detail` 含字段级原因、message 仍为泛化文案、抛出的 `ConfigError` 文本含 detail；超长 detail 被限长、凭据被脱敏。

### Task 5: 设计文档、Note 与流程

**Files:** Modify `plans/fullstack-design/07-backend-implementation.md`; create `.agents/notes/implemented/bug-fix/2026-11-30-edit-submission-contract-closure.{md,en.md,i18n.yaml}`; modify flow issue 三件套。

- [x] 07 §5.5.4 执行流补「模型可见契约逐条公开」「提交失败一次反馈重试」「detail 进 run_failed/job」；§5.5.3 不再与此矛盾。
- [x] Agent Note：Problem / Decision / Alternatives considered / Consequences，记录生产证据、契约清单、2×1800s 最坏耗时与 detail 脱敏边界。
- [x] flow issue `status: ready → in-progress`、`adr` 回填；`pnpm record:i18n` 重录两组双语。

### Task 6: 验证与交付

- [x] `pnpm lint:api`、`pnpm typecheck:api`、`pnpm test:api`（全量）、`pnpm verify:flow`、`pnpm lint:docs`。
- [x] 提交 PR；等 CI；失败即修复重跑。
- [x] 按 `.agents/skills/pr-review/SKILL.md` 产出 `plans/2026-11-30-pr<N>-review.md`；有明显问题按 `pr-review-fix` 修复。
- [x] 集成冒烟：本变更无 UI，用 API 全量测试 + “首轮非法次轮合法”的端到端 provider 用例作为集成证据；不伪造 GUI 截图。
