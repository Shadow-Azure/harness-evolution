# 归因、聚类与 edit patch 未按成员隔离：一个 bad case 需要每成员报告、成员簇与成员 patch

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

提出人进一步明确期望的模型：归因应落到成员，一个 bad case 一次归因可以属于进化对象的多个成员，且每个成员各有一份归因分析报告；聚类时不同成员的问题不能聚成一类；最后 edit patch 只针对该簇的成员修改。对照生产 run，当前三段行为都不符合这个模型：

| 阶段 | 生产现状 | 期望 |
|---|---|---|
| 归因 | 4 条潜在 case 各 1 份报告；3 份归到 codespec、1 份归到 code-generator，没有 case 产出多成员报告 | 一个 case 可对每个相关成员各出一份报告 |
| 聚类 | 3 簇；第 2 簇 `01M901ECX6X2NE767M4YQ4XFGF` 同时含 code-generator 的 case `swe-ba7af8b8c52626e231f9` 与 codespec 的 case `swe-d348ed547fc3c292d962` | 聚类键带成员，不同成员不合并 |
| edit patch | 第 1 轮 patch 同时含 `agents/code-generator/AGENT.md` 与 `skills/codespec-subagent-driven-development/SKILL.md`，commit 以首成员 `code-generator` 命名 | patch 只改簇成员目录，commit 写该成员 |

### 现场证据

| 层级 | 生产值 | 说明 |
|---|---|---|
| 第 4 步归因行 | `badCaseId=swe-31d26398caa9f2cc7fde`、`memberName=codespec-subagent-driven-development`、`objectLevel=false`、`attributionId=01M90194RSVZ1BCJ6RAJRNV22W` | 归因正确指向技能成员，但只有这一份 |
| 第 4 步其他行 | `swe-ba7af8…` 归到 code-generator、`swe-d348ed…` 归到 codespec、`swe-b76c10…` 归到 codespec | 每个 case 一份报告，没有 case 多成员 |
| 第 5 步混合簇 | `01M901ECX6X2NE767M4YQ4XFGF`：`swe-ba7af8…`（code-generator）与 `swe-d348ed…`（codespec） | 不同成员的 case 被聚成一簇 |
| 第 6 步第 1 轮 | `roundId=01M901ENC2HYP3TS6PFA5S3SEC`、`files=[agents/code-generator/AGENT.md, skills/codespec-subagent-driven-development/SKILL.md]`、`Harness-Patch-Hash: sha256:513bff…` | 一个轮次同时改两个成员 |
| patch note | “为 codespec-subagent-driven-development 技能补齐 per-task 审查流程的收敛判据、迭代上限与时间预算护栏，并给 code-generator 增加一次性批量处理与闭合证据回报纪律” | 模型把跨成员缓解写进同一候选 |
| candidate 提交正文 | “## 问题”写“`code-generator@openspec-cn-main-copy-ar-a7ec200-claude-core` 的聚类「…」包含需要处理的来源问题：swe-31d26398caa9f2cc7fde” | 提交信息把簇写成首成员 |
| 页面呈现 | 第 4 步按 case 一行；第 5 步簇头可同时出现两个成员 chip；第 6 步 patch 与 commit 没有成员作用域 | 三处身份没有对齐 |

run 当前在评测阶段超时被 blocked（`stage=eval`，`asset_source_validation_timeout`），与本问题无因果关系；第 2、3 轮还未生成 patch。

### 为什么不是归因绑错或 patch 越界

- 第 4 步该行的 `memberId`、`objectName` 与 `objectVersion` 都是 `codespec-subagent-driven-development` 的成员与 `digest:422aa583…`，与 run 成员快照一致；不是把 case 绑到了别的成员。
- patch 的两份文件都落在 `_run_allowed_paths()` 的成员并集内，应用器没有拒绝任何编辑；`SKILL.md` 里确实写入了“审查循环的收敛与停止策略”等根因修复。patch 不是“只改 code-generator”，也不是越界写文件。
- 真正的问题是：归因、聚类与 patch 没有共享同一个成员身份。归因是成员级，聚类可以跨成员合并，patch 生成又是对象级；模型按 prompt 的对象并集自由选择文件，把“给 code-generator 增加收敛纪律”作为跨成员缓解一并写入。

### 当前实现根因

1. **归因只解析一个成员，不按成员 fan-out。** `_member_target()` 返回单个成员或 `None`（对象级）；`_build_input()` 为每个 case 构造一个 `AttributionInput`，执行器只返回一个结论；`probe_reports` 虽然有 `member_id`，但 runner 不按成员逐一产出报告，`AttributionRunSummary` 也按 case 计数。实际上 `cache_key`/`execution_manifest` 已包含 `member_id`，数据层有能力承载“同一 case × 多个成员”的多份报告，缺口在归因 runner 与 API 投影。
2. **聚类键没有成员。** `ProbeForCluster` 只有 `probe_id/attribute_type/text`；`cluster_probes()` 按类别与词面相似度分组，`build_attribution_drafts()` 一报告一草稿后由 LLM 复核按根因合并；`probe_clusters` 没有 `member_id`。因此不同成员的报告可以被同一个根因吸进一簇，生产第 5 步第 2 簇就是实例。簇一旦跨成员，后续 patch 就失去了单一成员归属。
3. **patch 按对象并集生成。** `AgentEditPatchSource.build_bundle()` 用 `_run_allowed_paths(run)` 取全部成员子目录的并集，`_edit_prompt()` 只写“对象：<全部成员>”，不写本簇成员；`_message_sections()` 的“## 问题”固定用 `run.target_name`（首成员）；`PatchBundle`/round payload 没有成员字段。设计文档 18 §5.4 目前只约定对象级允许范围，成员级 patch 语义从未定义。
4. **前端按 case 而非成员组织。** 第 4 步一行一个 case，只展示该 case 的单一报告；第 5 步簇头的成员 chip 来自来源 case 的集合，允许一簇多个 chip；第 6 步 patch/commit 没有成员标签与改动范围。三个页面各自推导成员，口径无法互相校验。

### 影响

- 一个 bad case 若同时涉及多个成员，当前只能保留一份结论，另一成员的证据被丢掉；聚类把不同成员的根因混在一起，簇标题无法说明是谁的问题。
- patch 候选耦合两个成员：评测只给整个 run 一个分数，无法判断是哪个成员的改动带来收益；接纳/拒绝也无法按成员归因，回滚一个成员会连带另一个。
- commit 正文是不可变审计记录，却把簇归到首成员；按成员统计报告、成本、接纳率与回滚范围都会失真。
- UI 让“同一轮改了哪些成员”不可见，评审者无法区分有意的跨成员缓解与范围泄漏。

## 前端原型对照（before / after）

原型以 `plans/ui-prototype-v2/harness-evolution.html` 的既有 demo run `EV-20261109-01`（成员 `deep-research`、`code-review`）为同一输入，视口 1440×900、默认主题、同一“归因复核已完成、所有潜在 case 均有新报告”的模拟状态。baseline 为提交 `da6396ea` 的 `HEAD` 原型，after 为提交 `245c4f30` 的原型；截图脚本在 [`plans/ui-prototype-v2/evidence/member-scope/capture.mjs`](../../../plans/ui-prototype-v2/evidence/member-scope/capture.mjs)。

**第 4 步 · 对象归因：一个 case 可以有多份成员报告**

| Before（`da6396ea`） | After（`245c4f30`） |
|---|---|
| <img src="https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/245c4f309ab51368e7ce7dd04b08f8e33b2bfa0c/plans/ui-prototype-v2/evidence/member-scope/before-step4-attribution.png" alt="归因 before" width="880"> | <img src="https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/245c4f309ab51368e7ce7dd04b08f8e33b2bfa0c/plans/ui-prototype-v2/evidence/member-scope/after-step4-attribution.png" alt="归因 after" width="880"> |

Before：10 条潜在 case、10 条报告，每行只有一份报告（`deep-research` 4、`code-review` 3、对象级 3）。After：10 条潜在 case、11 条报告；`BC-HC-016` 同时产出 `deep-research` 与 `code-review` 两份报告，行首用 rowspan 合并，并标“2 份成员报告”；汇总按成员分别计数。

**第 5 步 · 聚类：不同成员不合并**

| Before（`da6396ea`） | After（`245c4f30`） |
|---|---|
| <img src="https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/245c4f309ab51368e7ce7dd04b08f8e33b2bfa0c/plans/ui-prototype-v2/evidence/member-scope/before-step5-clusters.png" alt="聚类 before" width="880"> | <img src="https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/245c4f309ab51368e7ce7dd04b08f8e33b2bfa0c/plans/ui-prototype-v2/evidence/member-scope/after-step5-clusters.png" alt="聚类 after" width="880"> |

Before：`C1` 同时含 `deep-research` 与 `code-review` 的 4 份来源报告，簇头并列两个成员 chip。After：按成员分组，`deep-research` 3 个簇、`code-review` 3 个簇；每个簇头只有一个成员 chip，统计显示“0 跨成员簇”；同一个 case `BC-HC-016` 分别在两个成员的簇中各出现一次。

**第 6 步 · edit patch：只改簇成员**

| Before（`da6396ea`） | After（`245c4f30`） |
|---|---|
| <img src="https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/245c4f309ab51368e7ce7dd04b08f8e33b2bfa0c/plans/ui-prototype-v2/evidence/member-scope/before-step6-iteration.png" alt="迭代 before" width="880"> | <img src="https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/245c4f309ab51368e7ce7dd04b08f8e33b2bfa0c/plans/ui-prototype-v2/evidence/member-scope/after-step6-iteration.png" alt="迭代 after" width="880"> |

Before：混合簇 `C1` 的来源报告跨两个成员，但 patch 只落 `skills/deep-research/SKILL.md`，commit 主题却写 `evolve(deep-research、code-review@v2.4.0)`，没有改动范围。After：簇属于 `deep-research`，patch 只落 `skills/deep-research/SKILL.md`，显示“改动范围：skills/deep-research/**（仅 deep-research）”，commit 为 `evolve(deep-research@v2.4.0)`。

说明：原型使用 demo 数据演示交互与信息层级，不等同生产数据；生产行为与代码证据见上文。截图脚本复用 `tests/support/runtime.mjs`，无额外依赖。

## 目标

- 归因阶段：对多成员进化对象，一个潜在 bad case 按“可能相关的成员”逐一评估并各产出一份成员级报告；报告带成员、分类、结论与置信度，对象级报告只在无法归属任何成员时兜底。
- 聚类阶段：聚类键包含归因成员，不同成员的报告不进入同一簇；同一 case 的多份成员报告分别进入各自成员的簇；簇记录自己的成员，供 patch 与 UI 使用。
- patch 阶段：每个轮次继承簇的成员，`allowed_paths` 只含该成员子目录，patch 文件必须落在该成员目录内；commit 主题与“## 问题”写该成员，不写全部成员。
- 前端：第 4 步按 case 分组展示多份成员报告；第 5 步按成员分组展示单成员簇；第 6 步显示成员、改动范围与成员级 commit。
- 历史兼容：旧报告/簇/轮次的 `member_id` 为 null 时按对象级或历史数据读取，不重写；单成员 run 保持现有路径与缓存键。
- 更新设计文档 18 §5.2/§5.4、07 §5.5.2/§5.5.4、`plans/ui-prototype-v2/design-v2.md` §7.1.1 与 Agent Note。

## 设计依据

- [`plans/fullstack-design/18-multi-member-evolution-target.md` §5.2](../../../plans/fullstack-design/18-multi-member-evolution-target.md)：归因结论以 `(evolution_object_id, member_id)` 表达；成员级报告 `probe_object` 是成员名，对象级报告 `member_id=null`。
- [`plans/fullstack-design/18-multi-member-evolution-target.md` §5.4](../../../plans/fullstack-design/18-multi-member-evolution-target.md)：当前只约定 `_allowed_paths(sub_dirs)` 返回多个 glob、`_edit_prompt` 列出成员；本 issue 将其改为“成员簇 → 成员目录”的 patch 作用域。
- [`plans/fullstack-design/07-backend-implementation.md` §5.5.2](../../../plans/fullstack-design/07-backend-implementation.md)：聚类算法与归因草稿；成员键需要进入该层。
- [`plans/fullstack-design/07-backend-implementation.md` §5.5.4](../../../plans/fullstack-design/07-backend-implementation.md)：EditPlan 的 `allowed_paths`、逐条 status 与 `PatchBundle` 契约。
- [`plans/ui-prototype-v2/design-v2.md` §7.1.1](../../../plans/ui-prototype-v2/design-v2.md)：本次原型的成员级归因、聚类与 patch 交互与截图。

## 实现内容

- **归因 fan-out**：多成员 run 的潜在 case 先取候选成员集合（Session 命中成员 ∪ case 自身成员；发现型 case 不借用首成员）；执行器对每个候选成员产出一份 `probe_reports` 行，写 `evolution_object_id`、`member_id`、`probe_object`、独立分类/结论/置信度；`cache_key`/manifest 已含 `member_id`，按成员复用；无任何成员可归属时才写对象级报告。`AttributionRunSummary` 增加成员报告数与多成员 case 数。
- **聚类成员键**：`ProbeForCluster`/`ClusterDraft` 增加 `member_id`；`cluster_probes()` 按 `(member_id, attribute_type)` 分组，`build_attribution_drafts()` 的 LLM 复核只允许同一成员的草稿合并；`probe_clusters` 增加 `member_id`（可空，对象级/历史为 null）；API 的簇与来源报告返回成员；同一 case 可被多个成员簇引用。
- **patch 成员作用域**：`ClusterDraft`/round 继承成员；`AgentEditPatchSource` 用成员子目录作为 `allowed_paths`，`_edit_prompt()` 写“本簇归因成员：<member>，只修改该成员定义”；`PatchBundle`/round patch payload 增加 `member`；`_message_sections()` 用成员写“## 问题”和“## 改动”；跨成员修改不静默合并，必须拆成另一成员的簇/轮次。
- **前端**：第 4 步把 case 的报告展开为多行（rowspan 分组），汇总按成员计数；第 5 步按成员分组、簇头单成员 chip、统计“跨成员簇 0”；第 6 步显示成员、改动范围、成员级 patch/commit；契约增加 `reports[]`/`member`/`scope` 字段。
- **兼容与迁移**：`probe_clusters.member_id`、`evolution_rounds.member_id` 可空；旧行按 null 读取，页面回落为对象级/旧口径；单成员 run 的缓存键与报告身份不变；不重写历史报告、簇或提交。
- **成本取舍**：一个 case 的成员报告数等于候选成员数；使用 Session 命中成员收敛候选，按成员缓存，必要时在同一个 executor 调用内批量返回多成员结论，避免 N×M 次独立调用。
- **文档**：更新 18 §5.2/§5.4、07 §5.5.2/§5.5.4、design-v2 §7.1.1；新增 Agent Note 记录“成员级归因 → 成员簇 → 成员 patch”的决策与对象级兜底。

## 实施步骤

1. 先写失败测试：同一 case 两个候选成员产出两份报告、成员级缓存复用、对象级兜底；不同成员报告不进入同一簇；成员 patch 只允许成员目录。
2. 改归因 runner 与 store：候选成员集合、逐成员报告、`AttributionRunSummary`、API 投影与契约。
3. 改聚类：`ProbeForCluster`/`ClusterDraft`/`probe_clusters` 成员字段，分组与 LLM 复核约束，迁移与读取兼容。
4. 改 patch：round 成员、`_edit_prompt`、`allowed_paths`、`PatchBundle`/payload、commit 消息与校验。
5. 改前端：Step 4 多报告行、Step 5 成员分组、Step 6 成员作用域；补 Web 组件测试。
6. 用双成员 fixture 补 API/集成/E2E：一个 case 双报告、两个成员簇、两个成员 patch。
7. 更新设计文档与 Agent Note；跑门禁、生产形状 replay 和原型截图。

## 依赖与交付边界

- 依赖：bugfix-102（成员级归因与 `probe_reports.member_id`）、bugfix-106（对象级报告与 `objectLevel` 投影）。
- 不重写历史报告、簇、轮次或已产生提交；旧 `member_id=null` 按对象级/历史读取。
- 候选关联保持进化对象级（步骤 2/3 不改）；不把潜在 case 强行分配给首成员。
- 不在本 issue 改评测平台、run 的成员选择或成员定义格式；跨成员 patch 默认禁止，需拆成另一个成员簇/轮次。
- 交付边界：先完成成员级归因、成员簇与成员 patch 的主链路；对象级兜底与历史兼容必须保留。

## 独立验证

```sh
pnpm test:api -- tests/evolution
pnpm test:web -- src/pages/evolution
pnpm contract:check
pnpm test:e2e -- --pattern "multi-member|member-scope"
pnpm verify:flow
node plans/ui-prototype-v2/evidence/member-scope/capture.mjs after
```

- 生产形状 replay（run `01M9004SE7E4ZNS1SA1RV5K6M2`）：`swe-31d26398caa9f2cc7fde` 只产出 codespec 报告；混合簇 `01M901ECX6X2NE767M4YQ4XFGF` 拆成 code-generator 簇与 codespec 簇；成员 patch 分别落在 `agents/code-generator/**` 与 `skills/codespec-subagent-driven-development/**`，不再出现一份 patch 同时改两个成员。
- 双成员 demo：一个 case 产出两份成员报告；两个成员簇；每个簇的 patch 只在该成员子目录；`0` 跨成员簇。
- API 单测断言 `probe_reports` 两行同 case 不同 `member_id`、独立 `cache_key`；聚类单测断言成员不同的报告不合并；patch 单测断言越出成员目录的编辑被拒绝。
- Web/组件测试断言第 4/5/6 步的成员口径一致；历史 `member_id=null` 读取不报错。

## 验收标准

- 一个潜在 bad case 可产出多份成员报告（每个相关成员一份），每份报告有独立成员、分类、结论与置信度；对象级只在无成员可归属时出现。
- 同一簇内所有来源报告属于同一成员；簇记录成员；不同成员的问题不合并；同一 case 可以进入多个成员簇。
- 每个轮次的 patch 文件全部落在该簇成员子目录内，prompt 与 commit 写该成员；跨成员修改不会被静默合并到同一轮。
- 第 4 步按 case 分组展示多份成员报告；第 5 步按成员分组且簇头单成员；第 6 步显示成员、改动范围与成员级 commit；原型 before/after 截图与生产证据一致。
- 单成员 run、历史报告/簇/轮次读取兼容；`pnpm verify:flow`、`pnpm contract:check`、API/Web/E2E 测试通过。

## 门禁与 CI

- `pnpm verify:flow`、`pnpm contract:check`、`pnpm test:api`、`pnpm test:web`、`pnpm test:e2e`、`pnpm lint:docs`/`pnpm verify:docs`。
- 覆盖率不低于 80%；新增/更新 Agent Note、设计文档 18 §5.2/§5.4、07 §5.5.2/§5.5.4 与 design-v2 §7.1.1。

## 非目标

- 不改写历史报告、簇、轮次或已产生的提交正文。
- 不改评测平台协议，不为每个成员单独出分；评测仍是整个 run 一个分数。
- 不改候选关联的对象级语义，不把对象级 case 强行归到首成员。
- 不把跨成员 patch 作为默认能力；确需跨成员时拆成独立成员簇/轮次并在后续 issue 决策。
