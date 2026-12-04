# 归因成员与 edit patch 修改成员不一致：补丁生成缺少成员作用域

[English](bugfix-edit-patch-member-scope.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-114
milestone: bugfix
depends:
  - bugfix-102
  - bugfix-106
priority: P2
status: ready
scope:
  - apps/api/app/**
  - apps/api/tests/**
  - apps/web/src/**
  - packages/contracts/**
  - tests/e2e/**
  - plans/**
  - .agents/**
adr: []
github:
  number: 814
  url: https://github.com/Shadow-Azure/harness-evolution/issues/814
```

## 背景

2026-12-04 15:43（+08），生产 workspace `01M7KJ05ENF9784GPBDV544VB0` 启动 full run [`01M9004SE7E4ZNS1SA1RV5K6M2`](http://8.149.232.63/workspaces/01M7KJ05ENF9784GPBDV544VB0/evolution/runs/01M9004SE7E4ZNS1SA1RV5K6M2)。进化对象 `01M8WRB9Y7RMGKPYJE1345VADE`（`code-generator`）含两个成员：`agent:code-generator`（`agents/code-generator`，member `01M8WRB9YN3X4YKDDEHAY4DWMJ`）与 `skill:codespec-subagent-driven-development`（`skills/codespec-subagent-driven-development`，member `01M8WRB9YNFXV7DB4PAX7MV86E`）。

第 4 步 4 条归因结论中 3 条指向 `codespec-subagent-driven-development`、1 条指向 `code-generator`；第 5 步聚成 3 簇。第 6 步第 1 轮（cluster `01M901ECX67QDKKSS8QGHYWZ8G`）的来源 case 是 `swe-31d26398caa9f2cc7fde`，第 4 步该行的归因成员是 `codespec-subagent-driven-development`（`objectLevel=false`，`objectVersion=digest:422aa583…`），但该轮生成的 patch 同时包含 `agents/code-generator/AGENT.md` 与 `skills/codespec-subagent-driven-development/SKILL.md`，页面按文件路径排序把 `agents/code-generator/AGENT.md` 显示在第一块。提出人因此看到“归因对象是 codespec，edit patch 在修改 code-generator”。

### 现场证据

| 层级 | 生产值 | 说明 |
|---|---|---|
| 第 4 步归因行 | `badCaseId=swe-31d26398caa9f2cc7fde`、`memberName=codespec-subagent-driven-development`、`objectLevel=false`、`attributionId=01M90194RSVZ1BCJ6RAJRNV22W` | 归因正确指向技能成员 |
| 第 6 步第 1 轮 | `roundId=01M901ENC2HYP3TS6PFA5S3SEC`、轮次 case 的 `memberName=codespec-subagent-driven-development` | 轮次来源 case 同样标 codespec |
| 生成的 patch | `files=[agents/code-generator/AGENT.md, skills/codespec-subagent-driven-development/SKILL.md]`、`Harness-Patch-Hash: sha256:513bff…` | 不是只改 code-generator；技能文件也在内 |
| patch note | “为 codespec-subagent-driven-development 技能补齐 per-task 审查流程的收敛判据、迭代上限与时间预算护栏，并给 code-generator 增加一次性批量处理与闭合证据回报纪律” | 模型明确声明了跨成员扩展 |
| candidate 提交正文 | “## 问题”写“`code-generator@openspec-cn-main-copy-ar-a7ec200-claude-core` 的聚类「…」包含需要处理的来源问题：swe-31d26398caa9f2cc7fde” | 提交信息把簇的对象写成首成员 |
| 页面呈现 | `DiffView` 按文件路径顺序渲染且不标成员；`StepCaseTable` 有“归因成员”列 | 同一轮里两处口径不一致 |

run 当前在评测阶段超时被 blocked（`stage=eval`，`asset_source_validation_timeout`），与本问题无因果关系；第 2、3 轮还未生成 patch。

### 为什么不是归因绑错或 patch 越界

- 第 4 步该行的 `memberId`、`objectName` 与 `objectVersion` 都是 `codespec-subagent-driven-development` 的成员与 `digest:422aa583…`，与 run 成员快照一致；不是把 case 绑到了别的成员。
- patch 的两份文件都落在 `_run_allowed_paths()` 的成员并集内，应用器没有拒绝任何编辑；`SKILL.md` 里确实写入了“审查循环的收敛与停止策略”等根因修复。patch 不是“只改 code-generator”，也不是越界写文件。
- 真正的问题是：归因是成员级，patch 生成却是对象级，两者在数据、prompt 与页面上都没有衔接。模型按 prompt 的对象并集自由选择文件，把“给 code-generator 增加收敛纪律”作为跨成员缓解一并写入；页面的文件列表与提交正文又没有标明这一层归属。

### 根因

1. **归因成员没有进入 patch 生成链路。** `build_candidate_trace()` 从 `ProbeHitRow` 构造 `CandidateSource` 时只保留 `probe_id`、`bad_case_ids`、`session_id`、`description`、`analysis`，丢掉了 `probe_object`/`attribute_type`；`CandidateTrace` 也没有成员集合。`ProbeHitRow` 在上游由 `list_rows_by_ids()` 读出时本来就带 `probe_object`，信息是在 patch 边界被丢掉的；`probe_reports.member_id` 也没有被查询出来，因此无法区分成员级与对象级。
2. **patch 生成按对象并集放行。** `AgentEditPatchSource.build_bundle()` 用 `_run_allowed_paths(run)` 取全部成员子目录的并集，`_edit_prompt()` 只写“对象：code-generator@…、codespec@…”与允许范围，不写“本簇归因成员是谁”，也没有跨成员修改的声明要求。模型因此可以把根因修复和缓解性改动写到任意成员；设计文档 18 §5.4 目前描述的正是这种对象级行为，成员级 patch 语义从未定义。
3. **提交信息用首成员命名簇。** `_message_sections()` 的“## 问题”固定使用 `run.target_name`（首成员 `code-generator`），而不是簇的归因成员；因此同一条候选的正文写成“code-generator@… 的聚类”，与第 4/6 步的 codespec 结论矛盾。
4. **页面只有 case 维度标成员，patch 文件没有成员维度。** `StepIterations.vue` 用 `StepCaseTable` 显示来源 case 的“归因成员”，用 `DiffView` 显示 patch 文件；`DiffView` 只按 `diff --git` 切文件，不标注文件属于哪个成员，也不标“跨成员”。文件路径排序让 `agents/…` 出现在最前面，放大了“只改 code-generator”的错觉。

### 影响

- 评审者无法区分“有意的跨成员缓解”与“改错对象/范围泄漏”；当前两者在页面上完全同形。
- 提交正文是不可变审计记录，却把簇归到首成员，后续按成员统计接纳率、成本、回滚范围都会失真。
- 归因结论（成员级）与行动（对象级）没有契约，后续任何多成员对象都可能重复出现同一疑问；如果未来改成成员级 patch，也没有现成的归属数据可用。

## 目标

- 让 patch 生成显式携带簇的归因成员集合：成员级簇声明具体成员，对象级簇声明“对象级”，并把这份归属带进 `EditPlan` prompt 与落库的 patch。
- 让提交信息与第 6 步 UI 用归因成员描述簇与 patch：每个文件标注所属成员，落在归因成员之外的文件标注“跨成员”。
- 保留合理的跨成员修改能力：跨成员不是错误，但必须可见、可审计；prompt 要求 plan 在 rationale 中说明跨成员理由。
- 单成员 run、对象级簇与历史 patch 的读取保持兼容；不重写历史提交或历史 patch 归属。
- 更新设计文档 18 §5.4 的 patch 作用域约定与 Agent Note。

## 设计依据

- [`plans/fullstack-design/18-multi-member-evolution-target.md` §5.2](../../../plans/fullstack-design/18-multi-member-evolution-target.md)：归因结论以 `(evolution_object_id, member_id)` 表达；成员级报告 `probe_object` 是成员名，对象级报告 `member_id=null`。
- [`plans/fullstack-design/18-multi-member-evolution-target.md` §5.4](../../../plans/fullstack-design/18-multi-member-evolution-target.md)：当前只约定 `_allowed_paths(sub_dirs)` 返回多个 glob、`_edit_prompt` 列出成员；本 issue 补齐“归因成员 → patch 作用域”的缺失约定。
- [`plans/fullstack-design/07-backend-implementation.md` §5.5.4](../../../plans/fullstack-design/07-backend-implementation.md)：EditPlan 的 `allowed_paths`、逐条 status 与 `PatchBundle` 契约。

## 实现内容

- 归因数据进入 trace：`ProbeHitRow`/`_hit_selection()` 增加 `probe_reports.member_id`；`CandidateSource` 增加成员字段（`object_type`、`object_name`、`member_id`、`sub_dir`），`CandidateTrace` 暴露有序去重的 `members` 与 `objectLevel`；`build_candidate_trace()` 从 probe 行填充，不再丢弃 `probe_object`。
- prompt 声明作用域：`_edit_prompt()` 增加“本簇归因成员”段（成员级列 `type:name` 与子目录；对象级写“对象级结论，无单一成员”），并在提交契约中要求“根因修复优先落在归因成员；确需修改其他成员时，在该条 edit 的 rationale 中说明跨成员理由”。`_run_allowed_paths()` 保持对象并集，不硬性阻断跨成员修复。
- patch 归属落库与投影：`PatchSource`/`PatchBundle` 为每个文件计算所属成员（按 `run.targets[].sub_dir` 最长前缀匹配）与 `crossMember`（不在本簇归因成员集合内）；持久化的 patch payload 增加 `files[].member` 与 `files[].crossMember`，读取侧兼容旧数据（缺省 `null`）。
- 提交信息：`_message_sections()` 的“## 问题”改用簇的归因成员（多成员列全部；“对象级”写对象级），不再用 `run.target_name`；“## 改动”按文件列出成员与跨成员标记。
- 前端：`StepIterations.vue` 在簇头显示归因成员 chips（对象级显示“对象级”）；`DiffView.vue` 为每个文件块显示成员 chip，`crossMember` 时显示“跨成员”标签；`StepCaseTable` 的成员列与簇头口径一致。
- 契约与测试：`packages/contracts` 增加 patch 文件归属字段与轮次归因成员字段（如采用），运行 `pnpm contract:generate`；API 单测覆盖 prompt、提交信息与成员匹配；Web 组件测试与双成员 E2E 覆盖“归因 codespec、patch 同时含 code-generator”的展示与标记。
- 文档：更新 18 §5.4 的 patch 段，并新增/更新一条 Agent Note 记录“成员级归因 + 对象级 patch 的显式作用域”决策。

## 实施步骤

1. 先补失败测试：`_edit_prompt()` 含归因成员、`build_candidate_trace()` 保留成员、`_message_sections()` 使用归因成员、patch 文件归属与 `crossMember`。
2. 加 `probe_reports.member_id` 读取与 `CandidateSource`/`CandidateTrace` 字段，跑 API 单测。
3. 改 `_edit_prompt()` 与 `_message_sections()`，补单成员/对象级兼容断言。
4. 在 patch 生成后按 `run.targets[].sub_dir` 计算文件归属，扩展 `PatchBundle`/持久化 payload 与读取兼容。
5. 改契约与前端 `StepIterations`/`DiffView`，补 Web 测试。
6. 用双成员 fixture 补 E2E：归因成员与 patch 文件归属都显示，跨成员文件有标签。
7. 更新设计文档与 Agent Note，跑门禁。

## 依赖与交付边界

- 依赖：bugfix-102（成员级归因与 `probe_reports.member_id`）、bugfix-106（对象级报告与 `objectLevel` 投影）。
- 不重写历史提交或历史 patch 的归属；旧 patch 读取时 `member`/`crossMember` 缺省为 null，页面回退为只显示文件路径。
- 不在本 issue 里改评测平台或 run 的成员选择；不把对象级簇强行分配给某个成员。
- 交付边界：只补“作用域声明 + 归属投影 + 展示”，不改 `allowed_paths` 的对象并集语义。

## 独立验证

```sh
pnpm test:api -- tests/evolution
pnpm test:web -- src/pages/evolution
pnpm contract:check
pnpm test:e2e -- --pattern "multi-member|member-scope"
pnpm verify:flow
```

- `_edit_prompt` 单测断言包含 `codespec-subagent-driven-development` 与“归因成员”段；对象级输入断言不出现单一成员名。
- 生产形状 replay（双成员、case 归因为 codespec）：`build_candidate_message` 的“## 问题”出现 codespec、不出现 `code-generator@… 的聚类`；patch 文件归属中 `agents/code-generator/AGENT.md` 标为 `crossMember=true`，`skills/codespec-subagent-driven-development/SKILL.md` 标为归因成员。
- Web 测试断言簇头与文件块都显示 codespec；跨成员文件显示“跨成员”；对象级簇显示“对象级”。
- E2E 在双成员 fixture 上通过，单成员现有用例不回归。

## 验收标准

- 成员级簇的 patch prompt 明确出现归因成员；对象级簇明确写“对象级”，不借用首成员。
- 提交信息“## 问题”使用簇的归因成员，不再固定使用 `run.target_name`；改为对象级时写明对象级。
- 第 6 步每个 patch 文件都有成员归属（或旧数据回退），跨成员文件有可见标签；页面上“归因成员”和 patch 文件归属能互相对照。
- 跨成员修改不被静默丢弃，也不被误判为错误；plan rationale 说明理由的要求写入 prompt。
- 单成员 run 与历史 patch 读取兼容；`pnpm verify:flow`、`pnpm contract:check`、API/Web/E2E 测试通过。

## 门禁与 CI

- `pnpm verify:flow`（新增 issue 三件套与编号）、`pnpm contract:check`（契约变更）、`pnpm test:api`、`pnpm test:web`、`pnpm test:e2e`、`pnpm lint:docs`/`pnpm verify:docs`（文档与 i18n 配对）。
- 覆盖率不低于 80%；新增/更新 Agent Note 与设计文档 18 §5.4。

## 非目标

- 不把对象级簇重新归到首成员，也不改归因执行器的成员判定。
- 不硬性禁止跨成员 patch；本 issue 只做显式声明、归属与展示。
- 不重写历史 patch 的成员归属，也不重写已产生的提交正文。
