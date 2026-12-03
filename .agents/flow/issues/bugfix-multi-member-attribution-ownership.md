# 修复多成员 run 的成员归属丢失（第 3/4 步退化为首成员）

[English](bugfix-multi-member-attribution-ownership.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-101
milestone: bugfix
depends: []
priority: P1
status: ready
scope:
  - apps/api/app/service/evolution/**
  - apps/api/app/db/**
  - apps/api/app/api/**
  - apps/api/tests/**
  - apps/web/src/pages/evolution/**
  - packages/contracts/**
  - tests/e2e/**
  - plans/**
  - .agents/**
adr: []
github:
  number: 772
  url: https://github.com/Shadow-Azure/harness-evolution/issues/772
```

## 背景

### 问题现象

生产 run [01M8XDKWTK8KB7GAMBFCGMVPCF](http://8.149.232.63/workspaces/01M7KJ05ENF9784GPBDV544VB0/evolution/runs/01M8XDKWTK8KB7GAMBFCGMVPCF?step=attribution) 的进化对象含两个成员：

- `agent:code-generator`（`agents/code-generator`，member id `01M8WRB9YN3X4YKDDEHAY4DWMJ`）
- `skill:codespec-subagent-driven-development`（`skills/codespec-subagent-driven-development`，member id `01M8WRB9YNFXV7DB4PAX7MV86E`）

该 run 共关联 4 个 Session、4 个潜在 bad case。第 4 步“对象归因”页面实际呈现为：

- 副标题是“每条结论只作用于 `code-generator@openspec-cn-main-copy-ar-a7ec200-claude-core`”，只出现一个对象；
- “进化对象 · 成员”列显示 `code-generator · claude-code`，把 bad case 自身的对象 `claude-code` 当成了成员；
- 4 条归因全部以 `code-generator` 为 selected target 生成（3 条 `non_target`、1 条 `prompt`），第二个成员 `codespec-subagent-driven-development` 没有任何归因报告。

截图见提出人原消息；本次核对使用生产 API 原始响应，没有把 Session 内容或报告正文写入本 issue。

### 分析过程与数据证据

通过 `GET /api/evolution/runs/{run_id}` 与七个 `steps/*` 端点逐层核对：

1. **配置、启动、选择范围是正确的。** `run.targets[]` 返回两个成员且 `run.workspace.subDirs[]` 同时包含 `agents/code-generator` 与 `skills/codespec-subagent-driven-development`；第 1 步 `condition.targets[]` 也返回两个成员。前端 run 卡片与第 1 步能显示两个成员 chip。
2. **Session 关联按成员并集工作。** 4 个 Session 都关联成功；第 2 步每行 `members[]` 已能返回命中的成员名（例如 `["codespec-subagent-driven-development", "code-generator", "code-generator"]`），但当前前端没有渲染这个字段。
3. **第 3 步候选行已经丢失成员归属。** 4 条 `potential` 行全部是 `memberId: null`、`objectName: "claude-code"`。对应 bad case 的原始记录是 `objectType=agent`、`objectName=claude-code`、`objectVersion=2.x`、`badCaseType=discovery`、`anchor.kind=post_process`；`claude-code` 不是该进化对象的成员，4 条都是“触发点在对象后”的发现型 case。
4. **第 4 步把“没有成员”兜底成了“首成员”。** 4 条 `attribution` 行同样 `memberId: null`；`objectName` 是探针实际使用的目标 `code-generator`，`memberName` 却是候选行的 `claude-code`。生产报告正文也直接出现了“selected_target=code-generator”“被评估对象 code-generator”等表述，说明归因执行器收到的是首成员，而不是成员入口对应的成员。
5. **迭代优化的 patch 实际覆盖了两个成员。** 第 6 步第 1 轮 patch 同时修改 `agents/code-generator/AGENT.md` 与 `skills/codespec-subagent-driven-development/SKILL.md`，说明 patch 的成员并集逻辑本身正常；只是 round 与 case 行没有成员标注，无法在页面上看出“这一轮改了哪些成员”。

### 七步结论

| 步骤 | 现状 | 结论 |
|---|---|---|
| 1 选择范围 | `targets[]`、`subDirs[]` 均返回两个成员，前端展示成员与子目录 | 多成员支持正常 |
| 2 Session 关联 | 后端按成员并集关联并返回 `members[]`；前端表格不渲染 | 展示缺口 |
| 3 潜在 bad case | 发现型 case 的 `member_id` 为 null；成员列用 case 自身对象名 | 归属丢失的起点 |
| 4 对象归因 | `member_id` 为 null；归因目标被兜底到首成员；副标题仍是单目标 | 根因所在，同时有展示缺口 |
| 5 聚类与严重度 | 聚类按归因结论在 run 级聚合；来源 case 行没有成员字段 | 聚类逻辑可跨成员，但展示/审计缺成员 |
| 6 迭代优化 | patch 覆盖两个成员目录；round/case 行不标成员 | 功能正常，展示缺口 |
| 7 测试集终评 | 设计上整个 run 只有一个分数；changes 列表不标成员 | 设计使然，展示缺口 |

### 原型前后对照（V2 前端）

本 issue 涉及前端修改：第 2/3/4/5/6 步需要展示成员归属，第 4 步的文案、表头、成员列必须改。已按修复方向重设计 V2 原型（`plans/ui-prototype-v2/harness-evolution.html`），并基于同一 demo run `EV-20261109-01`（成员 `deep-research` 与 `code-review`）、同一 1440×900 视口、同一 demo 数据采集前后对照。before 取本提交前的 `HEAD` 原型，after 为本提交内的原型；截图与 `capture.mjs` 同在 `plans/ui-prototype-v2/evidence/multi-member-attribution/`。

| 步骤 | 修改前（HEAD 原型） | 修改后（本 issue 原型） |
|---|---|---|
| 第 2 步 · Session 关联 | ![修改前 · Session 关联](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/0597b2b400196eb6fb5dc97edae245f07e5300b7/plans/ui-prototype-v2/evidence/multi-member-attribution/before-step2-sessions.png) | ![修改后 · Session 关联](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/0597b2b400196eb6fb5dc97edae245f07e5300b7/plans/ui-prototype-v2/evidence/multi-member-attribution/after-step2-sessions.png) |
| 第 3 步 · 潜在 bad case | ![修改前 · 潜在 bad case](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/0597b2b400196eb6fb5dc97edae245f07e5300b7/plans/ui-prototype-v2/evidence/multi-member-attribution/before-step3-potential.png) | ![修改后 · 潜在 bad case](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/0597b2b400196eb6fb5dc97edae245f07e5300b7/plans/ui-prototype-v2/evidence/multi-member-attribution/after-step3-potential.png) |
| 第 4 步 · 对象归因 | ![修改前 · 对象归因](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/0597b2b400196eb6fb5dc97edae245f07e5300b7/plans/ui-prototype-v2/evidence/multi-member-attribution/before-step4-attribution.png) | ![修改后 · 对象归因](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/0597b2b400196eb6fb5dc97edae245f07e5300b7/plans/ui-prototype-v2/evidence/multi-member-attribution/after-step4-attribution.png) |

修改前：第 4 步副标题只有“按成员分别归因”，表格没有成员列；归因报告 ID 仅以 `deep-research` 小字提示报告目标；`code-review` 的候选即使存在，行上也只显示 case 自身 `object_name`，与成员无关。修改后：副标题直接列出两个成员，新增“成员分布”汇总（每个成员的报告数 / 候选数），表格新增“进化对象 · 成员”列并保留“case 对象”作为副标签；`code-review` 的 3 条候选在成员列中明确归属 `code-review`。第 2/3 步也补上命中成员、成员触发点和成员列。

说明：after 第 4 步中 `code-review` 显示 `0 条报告`，是因为该 demo 的缓存命中跳过了这 3 条候选，不是归因目标回退；成员归属列仍正确显示 `code-review`，真实 fresh run 会为它们生成对应成员的报告。原型使用合成 demo 数据，不含生产 Session 内容或生产截图。

### 根因

这不是单纯的前端问题。根因在后端“case 到成员”的归属计算与归因兜底，前端只是把这个缺失显示成了“只有一个成员”：

1. **候选归属只按对象名精确匹配，丢弃了已经算出的成员入口。** `apps/api/app/service/evolution/potential.py` 在 `potential_cases_from` 中先用 `session.entry_for(case.object_type, case.object_name)`（约 1063 行）取排序比较用的成员入口；但随后 `target = targets_by_key.get((case.object_type, case.object_name))`（约 1077 行）只认 case 自身对象名，`claude-code` 匹配不到任何成员，`member_id=target.member_id if target is not None else None`（约 1158 行）就写成了 null。用于 `compare_triggers` 的那个成员入口身份被丢弃了。
2. **归因在成员未知时静默回退到首成员。** `apps/api/app/service/evolution/attribution.py` 的 `_target_for`（769–781 行）在 `targets` 中找不到匹配成员时直接 `return targets[0]`；这个结果被用于构造归因输入（约 1295 行）和写 `probe_reports.member_id`（约 1374 行）。于是“没有成员”变成了“第一个成员”，4 条 case 全部归到 `code-generator`，第二个成员永远不会进入归因。
3. **投影把 case 对象当成了成员名。** `apps/api/app/service/evolution/stages.py` 的 `_v2_attribution_rows` 用 `member_name=candidate.object_name or record.probe_object`（约 1120 行），而 `StepPotentialRow` 只有 `member_id`、没有 `memberName`；候选 `member_id` 为 null 时，前端只能把 `claude-code` 当成成员。
4. **前端按单目标渲染第 3/4 步。** `StepAttribution.vue` 的副标题使用 `run.evolutionObjectName@run.target.version`（约 62–66、162 行），表格成员列使用 `row.memberName ?? "—"`（约 331–332 行）；`StepPotential.vue` 成员列直接使用 `row.objectName`（约 114–115 行）；`StepSessions.vue` 完全没有使用后端已返回的 `members[]`；`StepCaseTable.vue` 只有 `object_name`，聚类与迭代的来源 case 没有成员列。

因此，用户看到的“只显示一个成员”是两层问题叠加：后端候选/归因没有可用的成员归属并回退到首成员，前端又没有用成员快照去纠正展示。

## 目标

- 为每条被纳入的候选行计算一个确定的成员归属：case 自身对象命中成员时用该成员；发现型 case 用排序比较实际使用的那个成员入口；两者都不可得时显式标为“进化对象级”，不再回退到首成员。
- 归因目标按候选的 `member_id` 解析；成员未知时走显式的对象级归因或带原因的跳过路径，禁止静默使用其他成员的提示词、版本与定义。
- 第 3/4 步投影返回可展示的成员名；第 2/3/4/5/6 步在 UI 上能看到命中的成员或“未归属成员”，不再把 case 自身对象名伪装成成员。
- 单成员历史 run 的行为与缓存键保持不变；第 7 步继续按设计保持整个 run 一个分数。
- 用本次生产 run 的形状补回归测试，确保两个成员都能被正确归属与展示。

## 设计依据

- [18 §5.2 绑定归因](../../../plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因)：成员并集关联 Session、候选以 `(evolution_object_id, member_id)` 归属、case 按自身对象归因。
- [18 §5.4 Patch 与评测](../../../plans/fullstack-design/18-multi-member-evolution-target.md#54-patch-与评测)：多成员目录并集与一次评测，确认第 6 步当前的多成员 patch 行为。
- [18 §6.4 run 详情](../../../plans/fullstack-design/18-multi-member-evolution-target.md#64-run-详情)：第 2/3 步显示命中成员、run 详情展示成员与改动范围。
- [#640 同仓多 Skill / Agent 作为一条进化对象](https://github.com/Shadow-Azure/harness-evolution/issues/640)：成员模型、成员快照与成员并集的来源。
- [#746 把潜在 bad case 关联与归因提升到进化对象](https://github.com/Shadow-Azure/harness-evolution/issues/746)：`evolution_object_id` 与 `member_id` 的归属语义，以及“成员只是选择器”的边界。
- [Agent Note：同仓多成员作为一个进化对象](../../notes/implemented/architecture/2026-11-26-multi-member-target.md)：成员快照、绑定代次与单成员缓存兼容。

## 实现内容

### 1. 候选归属（`potential.py`）

- 让 `SessionObjectEntry` 的入口查询返回入口本身而不只是 `TriggerPoint`，或新增 `entry_for_case(...)` 返回 `(SessionObjectEntry, TriggerPoint)`，确保调用方拿得到入口所属的 `object_type / object_name`。
- 在 `potential_cases_from` 中，把 `compare_triggers` 实际使用的入口成员作为发现型 case 的归属成员：case 自身对象命中成员时优先用自身成员；否则用入口成员；都没有时 `member_id=None` 且显式标记为对象级。
- 同步写入 `PotentialCase.member_id`、`object_type`、`object_name`、`object_revision`，使候选行与 `probe_reports` 都能带上正确归属；不要改变 `source_evidence` 中 case 自身对象的信息，保留审计上下文。

### 2. 归因目标（`attribution.py`）

- `_target_for` 先按 `candidate.member_id` 精确匹配 `AttributionTarget.member_id`，再按对象身份匹配；删除 `return targets[0]` 兜底。
- 成员未知时不要借用其他成员：要么构造显式的对象级归因目标（只带进化对象，不带 member），要么以封闭原因跳过并在进度/事件中记录“成员未知”；实现时二选一并写进契约与 UI 文案。
- 保证单成员 run 与历史 run 的行为不变：单个成员时按现有路径仍解析到唯一成员，缓存键与 manifest 保持逐字兼容。

### 3. 投影与契约（`stages.py`、`runs.py`、`packages/contracts`）

- `StepPotentialRow` 增加 `member_name`（由 `run.targets` 按 `member_id` 解析）；`StepAttributionRow.member_name` 同样按 `member_id` 解析，不能用 `candidate.object_name`。
- `StepClusterCase` 增加成员归属字段（至少 `member_id`、`member_name`），让第 5/6 步来源 case 表能标出成员；`StepRound`/`StepFinalChange` 按需增加本轮涉及的成员列表，数据可从 patch 文件路径与 cluster cases 推导。
- 重新生成 OpenAPI 与前端类型；不改变 `targets[]`、`subDirs[]` 与单成员兼容字段。

### 4. 前端（`apps/web/src/pages/evolution`）

- `StepAttribution.vue`：副标题改为“本 run 含 N 个成员：…”，成员列使用 `row.memberName`，未知时显示“未归属成员”；反馈组件的 target/member 参数使用解析后的成员。
- `StepPotential.vue`：成员列使用新增的 `memberName`，不要把 `objectName` 当成员；保留 case 自身对象作为上下文。
- `StepSessions.vue`：渲染后端已有的 `members[]`（去重、带类型），让用户看到 Session 命中了哪些成员。
- `StepCaseTable.vue`、`StepClusters.vue`、`StepIterations.vue`、`StepFinal.vue`：在来源 case / round / change 上显示成员；第 7 步继续保持整个 run 一个分数，不做每成员分数。
- `runDetail.ts` 的成员工具继续作为唯一成员快照入口；避免在组件内用 `run.target` 代替 `run.targets[]`。

### 5. 测试与文档

- API 单测覆盖：两个成员 + 一个 `claude-code` 发现型 case，断言候选用的是入口成员、归因 target 是该成员、不会落到首成员；成员未知时走显式对象级/跳过分支。
- 投影测试覆盖：`StepPotentialRow.memberName`、`StepAttributionRow.memberName`、`StepClusterCase.memberName` 均来自 `run.targets`，且不等于 case 自身对象名。
- Web 组件测试覆盖：两个成员时副标题与成员列都出现两个成员；单成员历史 run 文案不变；第 2/5/6 步成员标注可见。
- E2E 增加“一条配置两成员 + 一个非成员对象的发现型 case”场景，验证第 3/4 步不会退化到首成员。
- 实现 PR 内新增或更新 Agent Note，记录成员归属的解析优先级与“禁止回退首成员”的决策；必要时同步设计文档 18 §5.2。

## 实施步骤

1. 在 `potential.py` 保留入口成员身份并写入候选 `member_id`，先补 API 单测锁定“发现型 case 归到入口成员”。
2. 在 `attribution.py` 按 `member_id` 解析目标，移除 `targets[0]` 兜底，补齐对象级/跳过分支的契约与事件。
3. 在 `stages.py` 增加成员名投影并更新 `StepClusterCase` 等 DTO，重新生成契约。
4. 更新第 2/3/4/5/6 步前端组件与文案，补 Web 组件测试。
5. 用本次生产 run 的形状补 API + E2E 回归，核对两个成员都能出现。
6. 跑门禁并提交 PR；PR 描述里给出修复前后的成员分布证据（不贴 Session 内容）。

## 依赖与交付边界

- 依赖：无新增前置 issue；`#640` 与 `#746` 已提供成员快照、`evolution_object_id` / `member_id` 归属列与绑定并集。
- 交付边界：只修成员归属解析、归因目标选择、投影与展示；不改 run 的单基线/单评测模型，不改聚类算法，不做每成员独立评测或每成员分数。
- 兼容：单成员 run、历史 run 与 V1 读端点保持现有行为；`probe_reports` 的两列语义不变，缓存键不迁移。

## 独立验证

```sh
pnpm test:api
pnpm test:web
pnpm typecheck
pnpm typecheck:web
pnpm contract:check
pnpm test:e2e --pattern multi-member
```

- API 单测：两个成员 + `claude-code` 发现型 case 的 fixture 中，候选 `member_id` 等于排序入口成员，归因 target 等于该成员；构造“无入口成员”的 case 时归因为对象级或显式跳过，绝不命中 `targets[0]`。
- 投影单测：`StepPotentialRow.memberName` 与 `StepAttributionRow.memberName` 来自 `run.targets`，不等于 `claude-code`；单成员历史 run 的字段与文案不变。
- Web 测试：两个成员时第 3/4 步出现两个成员名；第 2 步出现成员 chip；第 4 步副标题不再写“只作用于首成员”。
- E2E：一条两成员配置运行到第 4 步，两个成员均有可见归属，未归属项显示“未归属成员”。
- 生产形状复核（只读）：用本次 run 的 ID 复核时，4 条候选不再全部 `memberId=null`；按当前入口语义预期 3 条归 `codespec-subagent-driven-development`、1 条归 `code-generator`，归因报告的目标随成员分布，而不是全部 `code-generator`。该预期以实现后的 fixture 断言为准。

## 验收标准

- 两个成员 + 发现型 case 的运行中，每条候选都有确定成员或显式“对象级”标记；不存在 `member_id=null` 被下游当成首成员使用的情况。
- 第 4 步每行显示真实成员名；第二个成员即使 0 条报告也能在成员摘要/筛选中看到；副标题不再用单成员口径。
- 归因报告的目标成员与候选成员一致；同一 run 的多个成员可以分别得到报告，互不覆盖。
- 第 2/3/5/6 步能看出 case / round 的成员归属；第 7 步仍是一个 run 分数。
- 单成员历史 run、V1 读端点与既有缓存键不回归。
- 回归测试覆盖生产 run 的“非成员对象发现型 case”形状，且测试在修复前会失败。

## 门禁与 CI

- `pnpm lint:api`、`pnpm typecheck:api`、`pnpm test:api`、`pnpm test:web`、`pnpm typecheck:web`、`pnpm contract:check`、`pnpm test:e2e`。
- `pnpm verify:flow`、`pnpm verify:docs`、`pnpm test:gates`；提交与 PR 标题带 `(#N)`，diff 落在本 issue scope 内。
- API 单测与 Web 组件测试必须显式覆盖“两个成员 + 非成员对象 case”，不能只测单成员兼容。

## 非目标

- 不把评测改成每成员独立提交或每成员独立分数；第 7 步继续是一个 run 分数。
- 不重做聚类算法或把 cluster 强行拆成每成员一个；只补来源 case 的成员标注。
- 不新增数据库表/列或迁移；沿用 `evolution_object_id` / `member_id` 归属列。
- 不改绑定 worker 的成员并集与候选规则，不改归因 Skill 的提示词协议与执行器选择。
- 不改变 V1 六步读端点的语义与历史 run 的渲染。
