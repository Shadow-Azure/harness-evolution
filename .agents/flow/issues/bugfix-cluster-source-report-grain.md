This is by an automated agent, not a human.

# 归因来源表按归因报告呈现：生产长文未截断且来源仍以 bad case 为行主体

[English](bugfix-cluster-source-report-grain.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-116
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - plans/**
  - apps/web/src/pages/evolution/**
  - tests/e2e/**
  - .agents/**
adr: []
github:
  number: 826
  url: https://github.com/Shadow-Azure/harness-evolution/issues/826
```

## 背景

### 现象

发起人在生产自进化 run `01M9297ZSHMEHCKZR4WB0AEXG7` 的第 4 步「对象归因」截了一张表：单行高度接近一屏，左侧的 bad case、成员、报告 ID 只剩顶部一行字，下面是大片空白；行间是虚线，表头第一列写「来源 bad case」，报告 ID 在第三列。发起人问：聚类不是从归因报告来的吗，为什么这里显示的是来源 bad case，而不是来源的归因报告？

截图里的表不是第 5 步「聚类与严重度」，而是第 4 步「对象归因」的输入与报告表。两个步骤共用「来源」一词，但粒度不同：

- 第 4 步的行主体是**上报 bad case**（`StepAttribution.vue` 的 `caseGroups` 按 `badCaseId` 合组，首列 `rowspan`），归因报告 ID 是第三列；同一行末尾还有「本次聚类」列，因此这张表看起来像聚类的来源表。
- 第 5 步的行主体已经是**归因报告**（#817 已落地）。当前生产 run `01M8PKYNKYVHQD8B1K05N8EBP5` 的第 5 步显示「来源归因报告（7 份 · 由归因结论聚类而来）」，表头为归因报告 / 归因问题描述 / 进化对象 · 成员 / 分类 / 来源 bad case / 报告时间。
- 扫描该 workspace 全部 32 个已产出聚类的 run：每个簇的每个 case 都带 `attributionId`，缺失数为 0。第 5 步的聚类来源没有退回 bad case；截图是第 4 步，不是聚类表。

### 生产与原型差异

同一 1500×837 视口下：

| 场景 | 表格行高 | 描述单元格 | 截断 |
| --- | --- | --- | --- |
| 生产第 4 步（run `01M9297...`，`swe-ba7af...` 行） | 723px | 259×723 | `-webkit-line-clamp: none`，`overflow: visible` |
| V2 原型第 4 步（run `EV-20261118-07`） | 54px | 409×54 | `td.attr-desc span` 两行截断 |

生产 `StepAttribution.vue` 的 `td.desc` 只设置了 `max-width: 320px` 和 `vertical-align: top`，没有两行截断；`StepCaseTable.vue`（第 5/6 步）和 V2 原型都有 `-webkit-line-clamp: 2`。这是生产与原型之间可直接定位的差异：一段 1000 字级的归因描述被完整铺开，单行被撑到 723px，左列只剩顶部一行字。 原型第 4 步虽然行高正常，但列序同样把 bad case 放在首列、报告放在第三列，因此来源语义两边一致，需要一起改成报告优先；行高差异只来自生产缺少的两行截断。

### 根因

1. **行高**：`StepAttribution.vue` 的描述列缺少原型/`StepCaseTable.vue` 的两行截断和展开入口，长报告文本按 `max-width` 换行后把整行撑高；`rowspan` 的首列只占顶部，形成大片空白。这不是数据问题，是展示层与原型不一致。
2. **来源语义**：第 4 步把 bad case 作为行主体并把首列命名为「来源 bad case」，归因报告只在第三列；同一张表又有「本次聚类」。用户自然把第一列读成聚类来源。第 5 步虽已按报告呈现，但两步共用「来源」一词，缺少「第 4 步是归因输入、第 5 步才是聚类来源」的文案边界。

## 目标

- 第 4 步表格以归因报告为行主体：归因报告 ID 第一列、归因问题描述第二列；上报 bad case 改为第五列并保留深链与 `case 对象` 说明。
- 第 4 步长描述与第 5/6 步一致：两行截断 + 显式展开/收起，不再只依赖 `title`；1500×837 下单行回到约 54px。
- 第 4/5/6 步的列名把「来源 bad case」统一为「上报 bad case」，并注明聚类来源是归因报告。
- 不改 API、数据库、聚类算法与严重度；历史 run 读回放语义不变。

## 设计依据

- [08 §10.2 第 4 步对象归因](../../../plans/fullstack-design/08-frontend-implementation.md)：第 4 步表格列为来源 bad case / 归因 ID / 分类 / 现象 / 结果来源 / 置信度；本 issue 将来源粒度改为报告，并同步该节。
- [08 §10.3 第 5 步聚类与严重度](../../../plans/fullstack-design/08-frontend-implementation.md)：簇来源表已按归因报告，含来源 bad case 列；本 issue 只统一列名。
- [06 §5.4/§5.10 簇 ↔ 归因明细](../../../plans/fullstack-design/06-database-design.md)：一个簇的成员是归因报告（`probe_cluster_probes.probe_id` → `probe_reports.probe_id`）。
- [Agent Note 聚类来源行按归因报告投影](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/bug-fix/2026-12-05-cluster-source-attribution-reports.md)：第 5/6 步报告行的实现与回退边界；本 issue 不重复该数据修复。
- [08 §10.1 归因深链](../../../plans/fullstack-design/08-frontend-implementation.md)：上报 bad case 与归因报告 ID 的深链目标。
- V2 原型 `plans/ui-prototype-v2/harness-evolution.html` 的 `evStepAttr()` 与 `evClusterReportTable()`。

## 实现内容

### 原型（本 issue 先交付）

- `evStepAttr()` 的 9 列改为：归因报告 / 归因问题描述 / 进化对象 · 归因成员 / 分类 / 上报 bad case / 结果来源 / 置信度 / 本次聚类 / 我的反馈；移除 bad case 的 `rowspan`，每份报告一行；同一 case 的多份报告仍显示「N 份成员报告」徽标。
- 第 4 步表头「来源 bad case」改为「上报 bad case」，表下注明「聚类以本表的归因报告为来源；上报 bad case 只表示报告对应的输入」。
- 第 5/6 步报告表的「来源 bad case」列同步改为「上报 bad case」；反馈抽屉同名字段同步。
- 保留原型原有的两行截断与深链；不改演示数据与聚类算法。

修改前 / 修改后（同一 run `EV-20261118-07`、同一 1500×837 视口、同一滚动位置）：

| 修改前 · bad case 为行主体 | 修改后 · 归因报告为行主体 |
| --- | --- |
| ![修改前](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/agent/cluster-source-ui-8bce33856925/plans/evidence/cluster-source-ui/step4-before.png) | ![修改后](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/agent/cluster-source-ui-8bce33856925/plans/evidence/cluster-source-ui/step4-after.png) |

### 生产（待发起人确认后）

- `StepAttribution.vue` 采用与 `StepCaseTable.vue` 相同的 `attr-desc span` 两行截断，并增加显式展开/收起；列顺序改为归因报告 → 描述 → 成员 → 分类 → 上报 bad case → 结果来源 → 置信度 → 本次聚类 → 反馈。
- `StepCaseTable.vue` 第 5/6 步报告表列名「来源 bad case」改为「上报 bad case」。
- 同步 `plans/fullstack-design/08-frontend-implementation.md` 与 `plans/ui-prototype-v2/design-v2.md`；不新增契约字段（`StepAttributionRow` 已有报告与描述字段）。
- 展开状态只放前端本地，不写 API、不重跑历史 run。

## 实施步骤

1. 原型按报告优先重排第 4 步表，统一「上报 bad case」文案，补 before/after 截图（本 issue 的原型 PR）。
2. 发起人确认列序与文案后，改 `StepAttribution.vue` 的列序、截断与展开交互。
3. 改 `StepCaseTable.vue` 与反馈抽屉的列名，补组件测试与 E2E 断言（首列报告 ID、行高、展开可见全文）。
4. 更新 08 §10.2/§10.3 与 `design-v2.md`，跑门禁并附生产修复后的 before/after。

## 依赖与交付边界

- 依赖：无。#817 的第 5/6 步报告行已在生产；本 issue 只改第 4 步的展示与文案，不回改第 5 步数据投影。
- 本次先交付原型、证据与本 issue；生产实现待发起人确认后另提 PR。
- 非目标：不改聚类算法、`probe_clusters` / `probe_cluster_probes`、severity 或 API；不重跑历史 run；不以截图替代真实浏览器验证。

## 独立验证

```sh
# Prototype after (evidence in this issue)
# open plans/ui-prototype-v2/harness-evolution.html?u=admin&page=evo&ws=ws-harness&step=3#/run/EV-20261118-07 at 1500x837
# first row tr height should be about 54px; first column should be an attribution report ID

# After the production fix
# open run 01M9297ZSHMEHCKZR4WB0AEXG7 step 4 at the same viewport
# that row should be at most two lines plus an expand button; first column should be the report ID
```

- 原型当前：6 条报告行，`tr` 高度 54px；首列 `AR-0901-002` 等报告 ID；第五列 `上报 bad case`。
- 生产现状：同一行 `tr` 723px；`td.desc` 259×723，`line-clamp: none`。
- 第 5 步回归：run `01M8PKYNKYVHQD8B1K05N8EBP5` 仍显示「来源归因报告」，6 个簇 / 19 条报告行全部带 `attributionId`。

## 验收标准

- 原型 before/after 同 run、同视口、同滚动位置；after 首列为归因报告 ID，bad case 降为第五列，行高保持约 54px。
- 生产修复后同场景行高不超过两行 + 展开；首列为归因报告 ID；「来源 bad case」不再出现在第 4/5/6 步表头。
- 第 5 步来源仍按归因报告，不因本次改动退回 bad case；legacy V1 与报告缺失回退保持不变。
- 无 API/数据库/聚类算法 diff；历史 run 读语义不变。

## 门禁与 CI

- `pnpm verify:flow`、`pnpm verify:flow-online`（编号回填后）、`pnpm verify:docs`。
- 前端实现时：`pnpm lint:web`、`pnpm typecheck:web`、`pnpm test:web`、`pnpm test:e2e -- --pattern "run-detail|cluster"`。
- 截图证据放 `plans/evidence/cluster-source-ui/`，不写入生产截图、Session 内容或凭据。

## 非目标

- 不把第 4 步的潜在 bad case 列表改成新的数据源，也不改变「一个 bad case 可产出多份成员报告」的模型。
- 不调整聚类算法、严重度公式或报告回退策略。
- 不以「只改列名」替代行高修复，也不以「只截断」替代来源粒度修复。
