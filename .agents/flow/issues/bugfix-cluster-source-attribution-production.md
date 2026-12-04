# 生产实现 #786 原型：聚类第 5/6 步来源表显示归因报告

[English](bugfix-cluster-source-attribution-production.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-114
milestone: bugfix
depends:
  - bugfix-107
priority: P2
status: ready
scope:
  - apps/api/**
  - apps/web/**
  - packages/contracts/**
  - tests/**
  - plans/fullstack-design/**
  - .agents/**
adr: []
github:
  number: 817
  url: https://github.com/Shadow-Azure/harness-evolution/issues/817
```

## 背景

#786 已在原型侧落地：PR #787（merge `2dfcea99`）把第 5/6 步来源表改为归因报告 ID + 报告问题描述，来源 bad case 只保留链接，并更新了 `plans/ui-prototype-v2/design-v2.md`。但 #786 的交付边界明确把生产实现留给后续 PR；随后 #793 只把 flow issue 状态从 `in-progress` 改成 `done` 并关闭 #786，生产代码没有对应的后续实现。

现状是读写模型仍不一致：`StepClusterCase` / `_cluster_cases()` 继续把簇成员投影成 bad case，`StepCaseTable` 表头仍是「bad case / 标题」，`StepClusters` / `StepIterations` 的统计仍写「来源 bad case」。生产 run `01M9004SE7E4ZNS1SA1RV5K6M2` 中，`steps/attribution` 已有 4 条带 `attributionId` / `description` 的报告，但 `steps/clusters` / `steps/iteration` 的 4 条 case 只有 `badCaseId` / `title` 等字段，报告字段在读模型层被丢弃。历史 run 受同一投影影响，不重新 prepare 也应能按新口径回放。

本 issue 要求把 #786 的原型口径落到生产：来源表以归因报告为行，显示报告 ID 与报告归因出的问题描述，bad case 只作为来源链接。

## 目标

- 生产 `steps/clusters` / `steps/iteration` 的每条来源行暴露归因报告字段，至少包含 `attributionId`、报告版本、报告分类 / 结论 / 问题描述 / 置信度与报告 Session；一条归因报告一行，只有报告缺失时才回退到 bad case。
- 前端第 5/6 步按 #786 原型渲染：归因报告 ID、归因问题描述、来源 bad case 链接；簇头与统计条同步改为「报告 ×N / 来源归因报告」。
- 历史 run 不重新 prepare 也能回放；聚类算法、落库结构与严重度口径保持不变。

## 设计依据

- [06 §5.4/§5.10 簇 ↔ 归因明细](../../../plans/fullstack-design/06-database-design.md)：一个簇的成员就是归因报告。
- [08 §11 仅聚类页与第 5/6 步来源表](../../../plans/fullstack-design/08-frontend-implementation.md)：来源表、报告深链与历史 run 回放边界；本次实现需同步更新该节对 session 字段与来源表的描述。
- [V2 设计说明 §2.3、第 5 步](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/design-v2.md)：本轮以归因报告为来源、bad case 只保留链接的原型口径。
- #786 原型 PR #787（merge `2dfcea99`）；生产证据 run `01M9004SE7E4ZNS1SA1RV5K6M2`：3 簇 / 4 条 attributed 报告，`steps/attribution` 的 4 条报告与 `steps/clusters` 的 4 条 case 按簇一一对应。

## 实现内容

- 契约：`StepClusterCase` 增加 `attributionId` / `reportRevision` / `sessionId` / `reportCategory` / `reportConclusion` / `reportDescription` / `reportConfidence`，字段命名沿用现有契约风格；重新生成 `packages/contracts` 与 OpenAPI 类型。
- 投影：`_cluster_cases()` 在 V2 路径按簇链接的 `probe_id` join `probe_reports`（`AttributionRecord.probe_id`），一条报告一行；只有报告缺失时才回退到当前 case 投影；legacy 路径保持现有 bad case 行为。
- 前端：`StepCaseTable` 增加归因报告 / 问题描述列与 `badCaseDeepLink(..., 'attr', attributionId, revision)` 深链；`StepClusters.vue` / `StepIterations.vue` 的段标题与统计改为报告口径。
- 文档：同步 `plans/fullstack-design/05` / `06` / `08` 的生产读模型说明，并按仓库规则新增 Agent Note。
- 测试：API 覆盖报告 join、报告缺失回退、历史 run 回放；前端覆盖新列、空值与深链；契约测试跟随生成结果。

## 实施步骤

1. 先补 API / 契约测试（报告 join、报告缺失回退、历史 run 回放），确认旧实现按预期失败。
2. 改契约与 `_cluster_cases()` 投影，跑 API 测试。
3. 改 `StepCaseTable` 与第 5/6 步统计文案，补前端测试。
4. 用历史 run 回放验证（不重新 prepare），并与 #786 原型逐列对照。
5. 更新设计文档与 Agent Note，跑门禁并等 CI 全绿。

## 依赖与交付边界

- 依赖：#786 / bugfix-107（原型与设计已完成）。
- 只改生产读模型、契约、前端渲染、测试与文档；不改聚类算法、LLM 提示词、严重度公式、落库结构或历史数据。
- 不在本 issue 重做原型，也不恢复「问题报告」独立产品实体。

## 独立验证

```sh
pnpm verify:flow
pnpm contract:check
pnpm test:api -- tests/evolution
pnpm test:web -- src/pages/evolution
```

- 生产或本地历史 run 的 `steps/clusters` / `steps/iteration` 每条 case 都有 `attributionId`，报告数与 `steps/attribution` 的 attributed 报告数一致（run `01M9004SE7E4ZNS1SA1RV5K6M2` 为 3 簇 / 4 条报告）。
- 报告缺失的 fixture 回退到旧 bad case 行，不丢行。
- 页面第 5/6 步显示 `AR-…` / 报告 ID 与问题描述，来源 bad case 可跳转，无控制台错误。

## 验收标准

- 生产第 5/6 步来源表显示归因报告 ID + 报告问题描述，bad case 仅作为来源链接。
- `steps/clusters` / `steps/iteration` 的 `cases[]` 与 `steps/attribution` 的 attributed 报告一一对应；历史 run 不需要重新 prepare。
- 多成员 / 多报告场景显示的报告与成员等于簇链接的 `probe_id`。
- lint、typecheck、test、contract、docs、flow 全绿。

## 门禁与 CI

- `pnpm verify:flow`、`pnpm verify:docs`、`pnpm contract:check`、`pnpm test:api`、`pnpm test:web`、`pnpm lint:api`、`pnpm lint:web`、`pnpm typecheck`。
- 涉及 UI 的 PR 按仓库规则附 Before / After 截图。

## 非目标

- 不修改聚类算法、LLM 分组、严重度或历史快照。
- 不重做 #786 原型，不新增独立「问题报告」实体。
- 不改本轮之外的归因流程或 Session 同步逻辑。
