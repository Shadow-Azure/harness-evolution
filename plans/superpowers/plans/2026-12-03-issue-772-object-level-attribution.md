# 多成员对象级归因实现计划（#772）

> **For agentic workers:** this plan follows the superpowers task-by-task style; `.agents/flow/issues/bugfix-multi-member-attribution-ownership.md` and issue #772 are the implementation contract. Every interactive question is answered from `plans/fullstack-design`, not by asking the user.

**Goal:** 让多成员 run 的潜在关联保持进化对象级（`member_id=null` 是正确结果），第 4 步归因不再把对象级候选静默兜底到 `targets[0]`；对象级候选走显式跳过，并在第 3/4 步显示为“对象级”，成员级 case 继续使用自己的成员。

**Architecture:** `AttributionRunner` 在 `_build_input` 前把 `member_id=null` 的候选分流为对象级跳过，写一个封闭的 `OBJECT_LEVEL_UNATTRIBUTED` 原因；不生成 probe、不写候选指针。`stages._v2_attribution_rows` 把对象级候选渲染成无报告的“对象级”行，`StepAttributionRow`/`StepPotentialRow` 增加 `objectLevel` 与可空成员名；前端第 2/3/4/5/6 步按“进化对象 / case 对象 / Session 命中成员 / 归因成员”四层展示。

**Scope:** `apps/api/app/service/evolution/attribution.py`、`stages.py`、`apps/api/tests/**`、`packages/contracts/**`、`apps/web/src/pages/evolution/**`、`plans/ui-prototype-v2/harness-evolution.html`、`plans/ui-prototype-v2/evidence/multi-member-attribution/**`、`.agents/flow/issues/bugfix-multi-member-attribution-ownership*`、`.agents/notes/**`、`plans/superpowers/plans/**`。不改数据库表、不新增迁移、不改评测模型与聚类算法。

## 交互问题的设计答案

| 问题 | 答案来源 | 决定 |
|---|---|---|
| 潜在关联是成员级还是对象级？ | #746「成员只是选择器，不承担关联身份」+ 18 §5.2 | 对象级；候选以 `(evolution_object_id, bad_case_id)` 关联，`member_id` 只在 case 自身对象就是成员时记录 |
| `member_id=null` 是否要补成员？ | 同上 + 本次生产 run 证据 | 不补；补成员会把对象级 case 错误成员化，重新引入首成员兜底 |
| 对象级 case 归因怎么做？ | 18 §5.2 + issue #772「对象级目标或显式跳过」 | 本 PR 选**显式跳过**：不生成 probe，不借用首成员定义；UI 标“对象级 · 未归因”。完整的多成员 executor 留到后续 issue |
| 为什么选跳过而不是首成员？ | issue 根因 | `_target_for` 的 `targets[0]` 是本次事故根因；跳过消除误归因，且保留对象级关联事实 |
| 第 3 步显示什么？ | 18 §6.4 + 原型 | 进化对象、case 对象、Session 命中成员（上下文）；候选标对象级，不把 case 对象当成员 |
| 第 4 步显示什么？ | 18 §6.4 + 原型 | 进化对象 + “归因成员 / 对象级”；有报告的成员级行显示成员，对象级行显示“对象级 · 未归因”；成员分布按报告统计并单列对象级 |
| 第 5/6/7 步？ | 设计非目标 | 聚类/迭代只消费有报告的归因；来源 case 标归因成员或对象级；第 7 步仍是 run 级单分 |
| 是否改 executor/skill 契约？ | issue 非目标 + 本 PR 取舍 | 不改；对象级 case 不进入 executor，避免把首成员定义发给模型 |
| 资源采购？ | issue「依赖与交付边界」 | 不需要；纯仓库内代码与测试 |
| 合并与闭环？ | 交付规则未命名 merge CLI | 人合并；不启用 auto-merge，合并后另提 close PR 闭环 issue |

## Task 1: 后端归因分流（RED → GREEN）

**Files:** Modify `apps/api/app/service/evolution/attribution.py`.

- [ ] 在 `EvidenceUnavailableReason` 封闭集合增加 `OBJECT_LEVEL_UNATTRIBUTED`，`EVIDENCE_UNAVAILABLE_REASONS` 同步。
- [ ] `_target_for(run, candidate)` 在无匹配成员时返回 `None`，删除 `return targets[0]`。
- [ ] `run()` 在 `pending` 中分出对象级候选（`candidate.member_id is None`），不调用 `_build_input`/engine；记录 `AttributionSkippedCase(bad_case_id, "OBJECT_LEVEL_UNATTRIBUTED", detail)`，计入 `skipped`/`evidence_skipped`。
- [ ] 保持成员级候选行为不变；单成员 run 的唯一成员仍按成员级路径处理；缓存键不变。
- [ ] 补失败用例：两个成员 + `member_id=null` 的发现型 case 当前被 `_target_for` 兜底到 `targets[0]`；修复后不生成 probe、skipped reason 正确、不写候选指针。

## Task 2: 投影与契约

**Files:** Modify `apps/api/app/service/evolution/stages.py`、`packages/contracts/**`.

- [ ] `StepAttributionRow` 增加 `objectLevel: bool = False`、`memberName` 可为 null；`StepPotentialRow` 增加 `objectLevel`（不增加候选成员名）。
- [ ] `_v2_attribution_rows` 遍历所有 included candidate：有报告的成员级行沿用现有逻辑；无报告且 `member_id=null` 的行生成对象级行（`attributionId=""`、`category=null`、`conclusion=null`、`source="skipped"`、`description` 取 source_evidence/title、`memberId=null`、`memberName=null`、`objectLevel=true`）。
- [ ] `_v2_attribution_rows` 的 `member_name` 只来自报告的 member_id，不再用 `candidate.object_name`。
- [ ] 生成 OpenAPI 与前端类型；`StepPotentialRow.objectLevel` 用于第 3 步显示对象级。
- [ ] 补投影单测：对象级候选行、成员级行、单成员兼容。

## Task 3: 前端

**Files:** Modify `apps/web/src/pages/evolution/components/StepPotential.vue`、`StepAttribution.vue`、`StepSessions.vue`、`StepCaseTable.vue`、`StepClusters.vue`、`StepIterations.vue`、`StepFinal.vue` 及测试。

- [ ] 第 2 步渲染 `members[]`（去重、带类型）；说明任一成员出现即关联。
- [ ] 第 3 步列改为“进化对象 / case 对象 / Session 命中成员”，对象级行明确标“对象级”，不把 case 对象当成员。
- [ ] 第 4 步副标题列出全部成员；表格列“进化对象 · 归因成员”；成员级行显示成员，对象级行显示“对象级 · 未归因”；成员分布按报告统计并单列对象级；无报告行不显示投票按钮。
- [ ] 第 5/6/7 步来源 case/轮次/修改点显示归因成员或“对象级”；第 7 步保持 run 级单分。
- [ ] 补 Web 组件测试：两个成员、对象级行、单成员兼容。

## Task 4: 原型与截图

**Files:** Modify `plans/ui-prototype-v2/harness-evolution.html`、`plans/ui-prototype-v2/evidence/multi-member-attribution/capture.mjs`、PNG evidence.

- [ ] 第 3 步按“进化对象 / case 对象 / Session 命中成员”展示，候选标对象级。
- [ ] 第 4 步对象级行显示“对象级 · 未归因”，不再给对象级 case 生成假报告；成员级行显示归因成员。
- [ ] 重跑 `capture.mjs before|after`，同一 demo run、同一 1440×900 视口；更新 issue #772 描述中的前后截图与说明（如果本 PR 同时更新 issue）。

## Task 5: 文档与流程

- [ ] 新增/更新 Agent Note：记录“候选对象级、对象级归因显式跳过、禁止首成员兜底”的决策与代价。
- [ ] issue #772 状态 `ready → in-progress`；实现完成后保持 in-progress，合并后另提 close PR。
- [ ] `pnpm record:i18n` 重录受影响的 issue/note。

## Task 6: 验证与交付

- [ ] `pnpm test:api -- <相关测试>`、`pnpm test:web`、`pnpm typecheck`、`pnpm typecheck:web`、`pnpm contract:check`、`pnpm test:e2e --pattern multi-member`。
- [ ] 对比实现与 `plans/fullstack-design/18-multi-member-evolution-target.md` 的 §5.2/§6.4：候选对象级、归因对象级/成员级、UI 三列语义一致。
- [ ] 提交 PR，等 CI；失败即修复重跑。
- [ ] 调用 `pr-review` skill 产出检视文档；按 `pr-review-fix` 修复高优先级意见。
- [ ] 调用 `computer-use-smoke-reporting` 做真实浏览器集成测试；对象级 case 不再出现首成员归因；截图与原型对比，写入 PR 描述（不入库）。
- [ ] 人合并 PR；合并后检查 issue #772 是否满足闭环条件，必要时提交 close PR。
