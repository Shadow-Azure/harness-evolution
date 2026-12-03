# 修复多成员 run 的归因退化为首成员（潜在关联保持对象级）

[English](bugfix-multi-member-attribution-ownership.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-102
milestone: bugfix
depends: []
priority: P2
status: done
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
adr:
  - ../../notes/implemented/feature/2026-12-03-multi-member-object-level-attribution.md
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

### 关键澄清：潜在关联本来就是对象级

提出人指出，潜在 bad case 的匹配应该是**进化对象级**，不是成员级。核对生产数据和代码后确认：候选关联本身已经是对象级，`member_id=null` **不是缺陷**：

- `binding_worker` 按进化对象的成员并集查 Session，任一成员出现即关联；
- 候选行以 `(evolution_object_id, bad_case_id)` 表达潜在关联；`member_id` 只在 case 自身对象就是某个成员时记录命中成员；
- 本次 4 条 case 的对象都是 `claude-code`（`objectType=agent`、`badCaseType=discovery`、`anchor.kind=post_process`），它不是该进化对象的成员，所以 4 条候选的 `memberId` 都是 null —— 这是 [#746](https://github.com/Shadow-Azure/harness-evolution/issues/746) 的设计，不是候选归属丢失。

真正的缺陷在**第 4 步归因**：对象级候选进入 `_target_for` 后找不到成员，被静默兜底成 `targets[0]`，于是归因执行器只看到首成员 `code-generator`，第二个成员永远不参与。第 3 步的 UI 又把 case 自身对象 `claude-code` 当成成员显示，才让用户看到“只匹配了一个成员”。

### 分析过程与数据证据

通过 `GET /api/evolution/runs/{run_id}` 与七个 `steps/*` 端点逐层核对：

1. **配置、启动、选择范围是正确的。** `run.targets[]` 返回两个成员且 `run.workspace.subDirs[]` 同时包含 `agents/code-generator` 与 `skills/codespec-subagent-driven-development`；第 1 步 `condition.targets[]` 也返回两个成员。前端 run 卡片与第 1 步能显示两个成员 chip。
2. **Session 关联按成员并集工作，属于对象级匹配。** 4 个 Session 都关联成功；第 2 步每行 `members[]` 已能返回命中的成员名（例如 `["codespec-subagent-driven-development", "code-generator", "code-generator"]`），但当前前端没有渲染这个字段。
3. **第 3 步候选关联是对象级，不是成员级。** 4 条 `potential` 行全部是 `memberId: null`、`objectName: "claude-code"`。这符合“任一成员出现即关联、case 按自身对象归因”的语义；`member_id` 只在 case 对象就是成员时才有值。当前 UI 把 `objectName` 直接放进“成员”列，混淆了“case 对象”和“进化对象成员”。
4. **第 4 步把“没有成员”兜底成了“首成员”，这是根因。** 4 条 `attribution` 行是 `memberId: null`；`objectName` 是探针实际使用的目标 `code-generator`，`memberName` 却是候选行的 `claude-code`。生产报告正文直接出现“selected_target=code-generator”“被评估对象 code-generator”等表述，说明归因执行器收到的是首成员，而不是按整个进化对象判定。
5. **迭代优化的 patch 实际覆盖了两个成员。** 第 6 步第 1 轮 patch 同时修改 `agents/code-generator/AGENT.md` 与 `skills/codespec-subagent-driven-development/SKILL.md`，说明 patch 的成员并集逻辑本身正常；只是 round 与 case 行没有归因成员标注，无法在页面上看出“这一轮改了哪些成员”。

### 七步结论

| 步骤 | 现状 | 结论 |
|---|---|---|
| 1 选择范围 | `targets[]`、`subDirs[]` 均返回两个成员，前端展示成员与子目录 | 多成员支持正常 |
| 2 Session 关联 | 后端按成员并集关联并返回 `members[]`；前端表格不渲染 | 展示缺口 |
| 3 潜在 bad case | 候选关联是对象级，`member_id=null` 符合设计；UI 把 case 对象名当成员 | 关联逻辑正常，展示语义错误 |
| 4 对象归因 | 对象级候选被 `targets[0]` 兜底到首成员；副标题仍是单目标 | 根因所在，同时有展示缺口 |
| 5 聚类与严重度 | 聚类按归因结论在 run 级聚合；来源 case 行没有归因成员字段 | 聚类逻辑可跨成员，但展示/审计缺成员 |
| 6 迭代优化 | patch 覆盖两个成员目录；round/case 行不标成员 | 功能正常，展示缺口 |
| 7 测试集终评 | 设计上整个 run 只有一个分数；changes 列表不标成员 | 设计使然，展示缺口 |

### 原型前后对照（V2 前端）

本 issue 涉及前端修改：第 2/3/4/5/6 步需要正确展示“对象级关联 + 归因成员”，第 3 步不能把 case 对象当成员，第 4 步不能只显示首成员。已按该方向重设计 V2 原型（`plans/ui-prototype-v2/harness-evolution.html`），并基于同一 demo run `EV-20261109-01`（成员 `deep-research` 与 `code-review`）、同一 1440×900 视口、同一 demo 数据采集前后对照。before 取改动前的 `HEAD` 原型，after 为本 issue 原型；截图与 `capture.mjs` 同在 `plans/ui-prototype-v2/evidence/multi-member-attribution/`。

| 步骤 | 修改前（HEAD 原型） | 修改后（本 issue 原型） |
|---|---|---|
| 第 2 步 · Session 关联 | ![修改前 · Session 关联](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/523ede06cd749b0024bad829215a1284c160d7d4/plans/ui-prototype-v2/evidence/multi-member-attribution/before-step2-sessions.png) | ![修改后 · Session 关联](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/523ede06cd749b0024bad829215a1284c160d7d4/plans/ui-prototype-v2/evidence/multi-member-attribution/after-step2-sessions.png) |
| 第 3 步 · 潜在 bad case | ![修改前 · 潜在 bad case](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/523ede06cd749b0024bad829215a1284c160d7d4/plans/ui-prototype-v2/evidence/multi-member-attribution/before-step3-potential.png) | ![修改后 · 潜在 bad case](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/523ede06cd749b0024bad829215a1284c160d7d4/plans/ui-prototype-v2/evidence/multi-member-attribution/after-step3-potential.png) |
| 第 4 步 · 对象归因 | ![修改前 · 对象归因](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/523ede06cd749b0024bad829215a1284c160d7d4/plans/ui-prototype-v2/evidence/multi-member-attribution/before-step4-attribution.png) | ![修改后 · 对象归因](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/523ede06cd749b0024bad829215a1284c160d7d4/plans/ui-prototype-v2/evidence/multi-member-attribution/after-step4-attribution.png) |

修改前：第 3 步把 case 自身 `object_name` 当成成员；第 4 步副标题只有“按成员分别归因”，表格没有归因成员列，报告 ID 仅以小字 `deep-research` 提示，`code-review` 的候选完全看不见。修改后：第 3 步明确展示“进化对象 = agent-skills”“潜在关联 · 对象级”，case 对象和 Session 命中成员分开显示；第 4 步按归因结论展示“进化对象 · 归因成员”，成员分布包含 `deep-research`、`code-review` 和“对象级”，不再把 case 对象当成员，也不再把对象级 case 兜底给首成员。

说明：after 第 4 步中 `code-review` 显示 `0 条报告`，是因为该 demo 的缓存命中跳过了这 3 条候选，不是归因目标回退；`deep-research` 与非成员的 `Explore`/`workflow` case 分别显示为成员级和对象级。原型使用合成 demo 数据，不含生产 Session 内容或生产截图。

### 根因

这不是单纯的前端问题，也不是“候选少写了成员”。根因是：

1. **潜在关联是对象级，这是正确的，不需要在候选阶段强行分配成员。** `apps/api/app/service/evolution/potential.py` 的 `potential_cases_from` 用 `target = targets_by_key.get((case.object_type, case.object_name))`（约 1077 行）只在 case 自身对象就是成员时记录 `member_id`（约 1158 行）；`claude-code` 不是成员时保持 null。候选以 `(evolution_object_id, bad_case_id)` 落在 run 上，符合 [#746](https://github.com/Shadow-Azure/harness-evolution/issues/746) 的“成员只是选择器，不承担关联身份”。把 null 改成入口成员，会把对象级 case 错误地成员化。
2. **归因在成员未知时静默回退到首成员。** `apps/api/app/service/evolution/attribution.py` 的 `_target_for`（769–781 行）在 `targets` 中找不到匹配成员时直接 `return targets[0]`；这个结果被用于构造归因输入（约 1295 行）和写 `probe_reports.member_id`（约 1374 行）。于是“对象级 case”变成了“首成员的 case”，4 条全部归到 `code-generator`，第二个成员永远不会进入归因。
3. **投影把 case 对象当成了成员名。** `apps/api/app/service/evolution/stages.py` 的 `_v2_attribution_rows` 用 `member_name=candidate.object_name or record.probe_object`（约 1120 行），而 `StepPotentialRow` 只有 `member_id`、没有成员名/对象级标记；候选 `member_id` 为 null 时，前端只能把 `claude-code` 当成成员。
4. **前端按单目标渲染第 3/4 步。** `StepAttribution.vue` 的副标题使用 `run.evolutionObjectName@run.target.version`（约 62–66、162 行），表格成员列使用 `row.memberName ?? "—"`（约 331–332 行）；`StepPotential.vue` 成员列直接使用 `row.objectName`（约 114–115 行）；`StepSessions.vue` 完全没有使用后端已返回的 `members[]`；`StepCaseTable.vue` 只有 `object_name`，聚类与迭代的来源 case 没有归因成员列。

## 目标

- **保持潜在关联在进化对象级**：候选仍以 `(evolution_object_id, bad_case_id)` 表达；`member_id` 只在 case 自身对象就是成员时记录，非成员对象保持 null；不为展示强行给候选分配成员。
- 归因对对象级候选走显式对象级路径（携带该进化对象的全部成员定义/上下文），或带封闭原因跳过；删除 `targets[0]` 兜底，禁止静默使用首成员的定义与提示词。
- 归因报告只有在结论能定位到成员时才写 `member_id`/成员名；否则写对象级/未定位，UI 显示“对象级”，不借用其他成员。
- 第 2/3/4/5/6 步能清楚区分“进化对象 / case 对象 / Session 命中成员 / 归因成员”；第 3 步不再把 case 对象当成员，第 4 步不再只显示首成员。
- 单成员历史 run 的行为与缓存键保持不变；第 7 步继续按设计保持整个 run 一个分数。

## 设计依据

- [18 §5.2 绑定归因](../../../plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因)：成员并集关联 Session、候选以 `(evolution_object_id, member_id)` 归属、case 按自身对象归因。
- [18 §5.4 Patch 与评测](../../../plans/fullstack-design/18-multi-member-evolution-target.md#54-patch-与评测)：多成员目录并集与一次评测，确认第 6 步当前的多成员 patch 行为。
- [18 §6.4 run 详情](../../../plans/fullstack-design/18-multi-member-evolution-target.md#64-run-详情)：第 2/3 步显示命中成员、run 详情展示成员与改动范围。
- [#640 同仓多 Skill / Agent 作为一条进化对象](https://github.com/Shadow-Azure/harness-evolution/issues/640)：成员模型、成员快照与成员并集的来源。
- [#746 把潜在 bad case 关联与归因提升到进化对象](https://github.com/Shadow-Azure/harness-evolution/issues/746)：候选以进化对象为关联身份、`member_id` 是命中的成员、“成员只是选择器”的边界；本 issue 修正的是归因阶段回退，不是候选阶段补成员。
- [Agent Note：同仓多成员作为一个进化对象](../../notes/implemented/architecture/2026-11-26-multi-member-target.md)：成员快照、绑定代次与单成员缓存兼容。

## 实现内容

### 1. 候选关联（`potential.py`）——保持对象级，不改成员归属

- 保持现有对象级语义：`evolution_object_id` 是关联身份，`member_id` 只在 case 自身对象就是成员时写入；`claude-code` 这类非成员对象保持 null。
- 把“对象级触发点”写清楚：多成员对象的排序比较使用最早成员入口（或代码现有等价规则），这是对象级匹配的基准，不是给 case 选成员。
- 不为展示新增“发现型 case 归入口成员”的逻辑；需要成员时由归因结论决定。

### 2. 归因目标（`attribution.py`）——对象级候选走对象级归因

- `_target_for` 先按 `candidate.member_id` 精确匹配 `AttributionTarget.member_id`，再按对象身份匹配；删除 `return targets[0]` 兜底。
- 成员未知时不要借用其他成员：构造显式的对象级归因目标（携带该 run 的全部成员定义/版本/上下文，manifest 的 `member_id=null`），或按封闭原因跳过并在进度/事件中记录“对象级/成员未定位”；实现时二选一并写进契约与 UI 文案。
- 归因执行器对对象级 case 应能访问全部成员的定义与入口，而不是首成员；报告只有在结论包含明确成员时才写 `member_id`。
- 保证单成员 run 与历史 run 的行为不变：单个成员时按现有路径仍解析到唯一成员，缓存键与 manifest 保持逐字兼容；对象级缓存键与成员级缓存键分开。

### 3. 投影与契约（`stages.py`、`runs.py`、`packages/contracts`）

- `StepPotentialRow` 不增加“候选成员归属”；保留 case 自身对象，并明确对象级标记（例如 `objectLevel: true`）。`StepAttributionRow` 的 `member_name` 只来自归因报告的 `member_id`，不能来自 `candidate.object_name`；新增对象级/未定位标记。
- `StepClusterCase` 增加归因成员字段（至少 `member_id`、`member_name`、`object_level`），让第 5/6 步来源 case 表能标出“归因成员 / 对象级”；`StepRound`/`StepFinalChange` 按需增加本轮涉及的归因成员列表。
- 重新生成 OpenAPI 与前端类型；不改变 `targets[]`、`subDirs[]` 与单成员兼容字段。

### 4. 前端（`apps/web/src/pages/evolution`）

- `StepPotential.vue`：从“进化对象 · 成员”改为“进化对象 / case 对象 / Session 命中成员（上下文）”；候选本身标为对象级，不把 case 对象当成员。
- `StepAttribution.vue`：副标题列出全部成员；表格列改为“进化对象 · 归因成员”，有报告且能定位成员时显示成员，否则显示“对象级”；成员分布汇总按报告统计（成员级 + 对象级），不再按候选强行归属。
- `StepSessions.vue`：渲染后端已有的 `members[]`（去重、带类型），让用户看到 Session 命中了哪些成员；这是对象级关联的上下文。
- `StepCaseTable.vue`、`StepClusters.vue`、`StepIterations.vue`、`StepFinal.vue`：来源 case / round / change 显示归因成员或“对象级”；第 7 步继续保持整个 run 一个分数。
- `runDetail.ts` 的成员工具继续作为唯一成员快照入口；避免在组件内用 `run.target` 代替 `run.targets[]`。

### 5. 测试与文档

- API 单测覆盖：两个成员 + `claude-code` 发现型 case，断言候选 `member_id` 保持 null（对象级），归因 target 是对象级（包含两个成员）或显式跳过，绝不落到 `code-generator`；case 自身对象是成员时仍解析到该成员。
- 投影测试覆盖：`StepAttributionRow.member_name` 来自报告而不是候选对象；`StepClusterCase` 的成员/对象级标记；单成员历史 run 字段不变。
- Web 组件测试覆盖：第 3 步显示“进化对象 / 对象级”且不把 case 对象当成员；第 4 步显示全部成员与对象级桶；第 2 步显示命中成员；第 5/6 步显示归因成员或对象级。
- E2E 增加“一条配置两成员 + 一个非成员对象的发现型 case”场景，验证关联保持对象级、归因不回退首成员。
- 实现 PR 内新增或更新 Agent Note，记录“候选对象级、归因成员可选”的边界；必要时同步设计文档 18 §5.2 与 #746 的说明。

## 实施步骤

1. 在 `potential.py` 保持对象级候选与 `member_id=null` 语义，补 API 单测锁定“发现型 case 不强制成员”。
2. 在 `attribution.py` 按 `member_id`/对象解析，增加对象级归因目标或显式跳过，删除 `targets[0]` 兜底，补契约与事件。
3. 在 `stages.py` 增加归因成员/对象级投影并更新 `StepClusterCase` 等 DTO，重新生成契约。
4. 更新第 2/3/4/5/6 步前端组件与文案，补 Web 组件测试。
5. 用本次生产 run 的形状补 API + E2E 回归，核对“候选对象级 + 归因成员/对象级”都能出现。
6. 跑门禁并提交 PR；PR 描述里给出修复前后的归因成员分布证据（不贴 Session 内容）。

## 依赖与交付边界

- 依赖：无新增前置 issue；`#640` 与 `#746` 已提供成员快照、`evolution_object_id` / `member_id` 归属列与绑定并集。
- 交付边界：只修归因目标选择、对象级/成员级投影与展示；不把候选关联改成成员级，不改 run 的单基线/单评测模型，不改聚类算法，不做每成员独立评测或每成员分数。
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

- API 单测：两个成员 + `claude-code` 发现型 case 的 fixture 中，候选 `member_id` 仍为 null（对象级）；归因 target 是包含两个成员的对象级目标或显式跳过，绝不命中 `targets[0]`；case 自身对象是成员时归因 target 是该成员。
- 投影单测：第 3 步不把 `claude-code` 投影成成员；第 4 步的 `memberName` 来自报告，非成员 case 显示对象级；单成员历史 run 字段与文案不变。
- Web 测试：两个成员时第 3 步显示“进化对象 / 对象级 / case 对象”；第 4 步显示两个成员和“对象级”桶；第 2 步出现成员 chip；第 4 步副标题不再写“只作用于首成员”。
- E2E：一条两成员配置运行到第 4 步，对象级 case 显示对象级，成员 case 显示对应成员；不存在全部落到首成员。
- 生产形状复核（只读）：用本次 run 的 ID 复核时，4 条候选的 `memberId` 仍为 null（这是对象级关联的正确结果）；归因报告按对象级或证据定位的成员生成，而不是全部 `code-generator`。该预期以实现后的 fixture 断言为准。

## 验收标准

- 潜在关联保持对象级：两个成员 + 发现型 case 的运行中，候选 `member_id` 可以是 null，且不会被下游当成首成员使用；不为了展示给候选强行分配成员。
- 第 4 步按归因结论显示成员或“对象级”；第二个成员即使 0 条报告也能在成员摘要中看到；副标题不再用单成员口径。
- 归因报告的目标与候选的对象级/成员级语义一致：成员 case 用对应成员，非成员 case 走对象级或显式跳过，互不覆盖。
- 第 2/3/5/6 步能看出“对象级关联 / Session 命中成员 / 归因成员”的区别；第 7 步仍是一个 run 分数。
- 单成员历史 run、V1 读端点与既有缓存键不回归。
- 回归测试覆盖生产 run 的“非成员对象发现型 case”形状，且测试在修复前会失败。

## 门禁与 CI

- `pnpm lint:api`、`pnpm typecheck:api`、`pnpm test:api`、`pnpm test:web`、`pnpm typecheck:web`、`pnpm contract:check`、`pnpm test:e2e`。
- `pnpm verify:flow`、`pnpm verify:docs`、`pnpm test:gates`；提交与 PR 标题带 `(#N)`，diff 落在本 issue scope 内。
- API 单测与 Web 组件测试必须显式覆盖“两个成员 + 非成员对象 case”，不能只测单成员兼容。

## 非目标

- 不把候选关联改成成员级，不为展示强行给发现型 case 分配成员。
- 不把评测改成每成员独立提交或每成员独立分数；第 7 步继续是一个 run 分数。
- 不重做聚类算法或把 cluster 强行拆成每成员一个；只补来源 case 的归因成员/对象级标注。
- 不新增数据库表/列或迁移；沿用 `evolution_object_id` / `member_id` 归属列。
- 不改绑定 worker 的成员并集与候选规则，不改归因 Skill 的提示词协议与执行器选择。
- 不改变 V1 六步读端点的语义与历史 run 的渲染。


## 实现交付

- 实现 PR [#777](https://github.com/Shadow-Azure/harness-evolution/pull/777) 已合入 main，CI 全绿；对象级候选显式跳过、第 3/4 步投影与 UI、历史报告兼容、Agent Note、设计文档 18 §5.2、V2 原型与真实浏览器 E2E 已落地。
- 冒烟证据在 PR #777 描述与 release `smoke-777-20261203`（同合成 run 的 before/after，不提交仓库）。
- 已知限制：存量生产 run 的旧错误报告不会自动改写；如要修正该 run，需后续重新归因/清理候选指针。完整多成员 executor 仍为后续 issue。
