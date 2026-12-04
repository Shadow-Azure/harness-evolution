# 聚类第 5 步来源表改为归因报告 ID 与问题描述

[English](bugfix-cluster-source-attribution-report.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-107
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - plans/ui-prototype-v2/**
  - plans/fullstack-design/**
  - apps/api/**
  - apps/web/**
  - packages/contracts/**
  - tests/**
  - .agents/**
adr: []
github:
  number: 786
  url: https://github.com/Shadow-Azure/harness-evolution/issues/786
```

## 背景

生产第 5 步「聚类与严重度」的来源表只显示 bad case ID 与标题：归因报告 ID、归因结论/问题描述在读模型里被丢掉了。聚类写侧其实以归因报告为成员（`probe_cluster_probes.probe_id` 指向 `probe_reports.probe_id`），读侧 `StepClusterCase` / `_cluster_cases()` 却把它投影成 bad case。原 V2 原型也按 bad case 展示；发起人确认这里应显示归因报告 ID 和归因报告归因出的问题描述，因此先改原型，再用同一口径改生产。

## 前端原型对比

| 修改前 · bad case ID/标题 | 修改后 · 归因报告 ID + 问题描述 |
| --- | --- |
| ![修改前](https://github.com/user-attachments/assets/efe33d15-4502-4430-aa76-373042a0290e) | ![修改后](https://github.com/user-attachments/assets/1f7fdf8f-22a1-497c-851a-6e84227d5c0d) |

同一 run（EV-20261118-07）、1722×1200 视口、同一展开状态；截图作为 GitHub 附件嵌入本 issue/PR，不进入仓库。

## 目标

- 原型第 5/6 步来源表显示归因报告 ID 与报告问题描述，bad case 只保留链接；簇头与统计条同步改为「报告 ×N / 来源归因报告」。
- 生产 `steps/clusters` / `steps/iteration` 暴露 `attributionId` 等报告字段，前端按新原型渲染；历史 run 不重新 prepare 也能回放。
- 聚类算法、落库结构与严重度口径不变。

## 设计依据

- [06 §5.4/§5.10 簇 ↔ 归因明细](../../../plans/fullstack-design/06-database-design.md)：一个簇的成员就是归因报告。
- [08 第 5 步 聚类与严重度](../../../plans/fullstack-design/08-frontend-implementation.md)：来源表、报告深链与历史 run 回放边界。
- [V2 设计说明 §2.3、第 5 步](../../../plans/ui-prototype-v2/design-v2.md)：本轮原型改为归因报告（附 bad case 链接）。
- 生产 run `01M8PKYNKYVHQD8B1K05N8EBP5`：6 簇 / 19 条 attributed 报告，`cases[]` 合计正好 19 条。

## 实现内容

- 原型：`plans/ui-prototype-v2/harness-evolution.html` 把 `evCaseTable()` 换成 `evClusterReportRows()` / `evClusterReportTable()`；列改为归因报告、归因问题描述、进化对象·成员、分类、来源 bad case、报告时间；第 6 步复用同一张表。
- 生产契约：`StepClusterCase` 增加 `attributionId` / `reportRevision` / `sessionId` / `reportCategory` / `reportConclusion` / `reportDescription` / `reportConfidence`。
- 生产投影：`_cluster_cases()` 按簇链接的 `probe_id` join `probe_reports`，每条报告一行；只有报告缺失时才回退到 case。
- 前端：`StepCaseTable` 增加报告列与深链 `badCaseDeepLink(..., 'attr', attributionId, revision)`；段标题与统计口径同步。
- 文档：`plans/ui-prototype-v2/design-v2.md` 已改；`05` / `06` / `08` 随生产实现 PR 更新。

## 实施步骤

1. 原型与 `design-v2.md` 已改，修改前/后截图嵌入本 issue 与 PR。
2. 生产契约与投影改造，补 API、前端与契约测试。
3. 用历史 run 回放验证，不重新 prepare。
4. 更新生产设计文档与 Agent Note，跑门禁并等 CI 全绿。

## 依赖与交付边界

- 依赖：无。
- 本 PR 只交付原型、原型设计说明与 issue 文档；生产实现由后续 PR 承接。
- 不改聚类算法、LLM 提示词、严重度公式或历史数据。

## 独立验证

```sh
pnpm verify:flow
pnpm contract:check
pnpm test:api -- tests/evolution
pnpm test:web -- src/pages/evolution
```

- 原型第 5/6 步显示 `AR-…` 报告 ID 与问题描述，控制台无错误。
- 生产 run 回放时 6 簇 19 行都有 `attributionId`，与 `steps/attribution` 的 19 条 attributed 报告一一对应。

## 验收标准

- 原型第 5/6 步来源表为归因报告 ID + 问题描述，来源 bad case 可跳转（本 PR）。
- 生产第 5/6 步同样展示报告 ID 与描述，历史 run 无需重算（后续 PR）。
- 多成员/多报告场景显示的报告与成员等于簇链接的 `probe_id`。

## 门禁与 CI

- `pnpm verify:flow`、`pnpm verify:docs`、`pnpm contract:check`、`pnpm test:api`、`pnpm test:web`。
- 本 PR 至少通过 flow/docs 与原型页面 smoke；生产实现 PR 再跑全量。

## 非目标

- 不恢复「问题报告」独立产品实体。
- 不改聚类算法、LLM 分组、严重度或历史快照。
- 不在本 PR 改 `apps/**` 生产代码。
