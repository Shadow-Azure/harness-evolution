# 第 4 步归因结果改为按 case 分组的两行布局

[English](bugfix-step4-attribution-row-layout.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-119
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - plans/ui-prototype-v2/**
  - plans/fullstack-design/08-frontend-implementation.md
  - plans/fullstack-design/18-multi-member-evolution-target.md
  - plans/2026-12-05-pr838-review.md
  - apps/web/src/pages/evolution/**
  - tests/e2e/**
  - .agents/flow/**
  - .agents/notes/**
adr: []
github:
  number: 833
  url: https://github.com/Shadow-Azure/harness-evolution/issues/833
```

## 背景

生产「自进化 → 运行详情 → 第 4 步 · 对象归因」在 1500×837 视口（用户截图 3000×1674 @2x）下，表格把「问题现象/描述」压成约 1/4 宽的窄列；生产实现又直接输出完整 `row.description`，一条数百字的描述会把所在行撑到 500px 以上。左侧的 case、成员、报告 ID、分类等短列早已结束，行底到下一行之间留下大片空白；多成员 case 的虚线分隔还横贯整表，与「2 份成员报告」badge 一起悬在组前。用户截图里的两个红框分别标出一条超高行的行首区域和下一处多成员组的分隔线，指向的就是这两个问题。

### 原型对照

原型 `plans/ui-prototype-v2/harness-evolution.html` 的第 4 步同样是 9 列表格（来源 bad case / 进化对象 · 归因成员 / 归因报告 ID / 分类 / 问题现象 · 描述 / 结果来源 / 置信度 / 本次聚类 / 我的反馈），但 `.rep td.attr-desc span` 有 `-webkit-line-clamp: 2`；生产 `StepAttribution.vue` 的 `<td class="desc">{{ row.description }}</td>` 没有同等截断，所以生产比原型更容易出现超高行。原型的截断只掩盖了症状：描述仍被压在约 390px 的窄列里，长文本只能看到两行且没有展开入口；多成员组前的虚线也没有解决。因此本 issue 不只补截断，而是重做原型的第 4 步结果区，再由后续实现 PR 按新原型改生产。

| 修改前 · 归因结果列表 | 修改后 · 归因结果列表 |
|---|---|
| ![修改前 · 归因结果列表](https://github.com/Shadow-Azure/harness-evolution/releases/download/step4-attribution-layout-evidence-20261205/before-step4-list.png) | ![修改后 · 归因结果列表](https://github.com/Shadow-Azure/harness-evolution/releases/download/step4-attribution-layout-evidence-20261205/after-v2-step4-list.png) |

| 修改前 · 第 4 步完整卡 | 修改后 · 第 4 步完整卡 |
|---|---|
| ![修改前 · 第 4 步完整卡](https://github.com/Shadow-Azure/harness-evolution/releases/download/step4-attribution-layout-evidence-20261205/before-step4-card.png) | ![修改后 · 第 4 步完整卡](https://github.com/Shadow-Azure/harness-evolution/releases/download/step4-attribution-layout-evidence-20261205/after-v2-step4-card.png) |

修改后 · 长描述原位展开：

![修改后 · 长描述展开](https://github.com/Shadow-Azure/harness-evolution/releases/download/step4-attribution-layout-evidence-20261205/after-v2-step4-expanded.png)

截图由 `plans/ui-prototype-v2/evidence/step4-attribution-layout/capture.mjs` 以 1500×900 视口、同一段合成长描述生成；基线为原型 `3ba4899a`，数据只用原型内置演示 run `EV-20261109-01`，不含生产内容。

### 布局一致性修订

第一版原型曾按归因结果数量切换结构：单报告把 case ID 内联到元信息行，多报告/失败才加组头。提出人反馈「同样 bad case 会随着归因结果的不同而布局不同，看着有些累」。核对原型既有分组模式（第 5 步 `member-group` 使用固定组头 + 组内条目）后，改为**每个 case 都使用同一个组头**：无论 1 份、多份、失败还是无报告，组头都显示 case ID、case 对象和右侧固定 badge 槽，其下才是报告行。第一版混合布局的 after 截图见 [这里](https://github.com/Shadow-Azure/harness-evolution/releases/download/step4-attribution-layout-evidence-20261205/after-step4-list.png)，最终稿使用 `after-v2-*`。

## 目标

- 原型第 4 步改为按 case 分组的结果列表：**每个 case 都有一行统一组头**（case ID、case 对象、右侧固定 badge 槽）；1 份、多份、失败与无报告共用同一布局，不因归因结果数量改变结构。
- 每份报告一行紧凑元信息（归因成员、报告 ID、分类、结果来源、置信度、本次聚类、反馈）+ 一行全宽描述；描述默认 2 行，溢出时原位「展开全文 / 收起」。
- 组间用实线分隔，组内成员报告之间才用虚线；删除组前的横贯虚线，避免与组头 badge 形成悬空线。
- 保持字段、深链、反馈、多成员/对象级/失败语义不变；不改接口契约与后端数据。
- 生产实现按新原型替换第 4 步表格，让长描述不再进入窄列、不再把行撑到数百像素。

## 设计依据

- [08 §10.1 运行详情结构 / §10.2 交互](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/08-frontend-implementation.md#101-结构)：第 4 步的展示要点与深链约定；本 issue 只调整展示层编排，保留全部字段与深链。
- [18 §6.4 run 详情](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/18-multi-member-evolution-target.md#64-run-详情)：第 4 步按「进化对象 · 归因成员」展示，成员级报告标成员、对象级报告标「对象级」；组头与成员行必须保持该归属。
- [design-v2.md §7.1.1](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/design-v2.md)：原型第 4 步的 case 分组与成员报告语义；本 issue 把 rowspan 改为「每个 case 一个统一组头 + 组内报告行」。
- `apps/web/src/pages/evolution/components/StepAttribution.vue`：`caseGroups`、`categoryLabel`、`sourceLabel`、`AttributionFeedback` 与深链已有；新布局复用这些数据与组件。
- 原型证据脚本与截图：`plans/ui-prototype-v2/evidence/step4-attribution-layout/`（脚本入库，截图走 GitHub release 附件）。

## 实现内容

### 1. 原型（本 issue 的原型 PR）

- `plans/ui-prototype-v2/harness-evolution.html`：`evStepAttr()` 从 9 列表格改为 `.af-results` 分组列表；新增 `evReportBlock()` / `evCaseFailureBlock()` / `evDescBlock()`；`evInitDescToggles()` 按真实溢出显示展开入口；`ev-desc-toggle` 事件原位展开/收起；新增 `.af-case` / `.af-report` / `.af-desc` 等样式。
- 每个 case 都渲染组头，单报告不例外；badge 槽固定显示报告数 / 归因失败 / 无报告；虚线只用于组内 `.af-report + .af-report`。
- `plans/ui-prototype-v2/design-v2.md` §7.1.1 同步「按 case 分组 + 元信息行 + 全宽描述」，删除 rowspan 描述。
- 证据脚本 `plans/ui-prototype-v2/evidence/step4-attribution-layout/capture.mjs` 生成 before/after；截图通过 GitHub release 附件放入本 issue，不提交图片。

### 2. 生产实现（后续实现 PR，不在原型 PR）

- `StepAttribution.vue`：把 `table.rep` 替换为分组列表（沿用 `caseGroups`、`categoryLabel`、`sourceLabel`、`afMembership` 等）；元信息行与全宽描述行；描述 2 行截断 + 原位展开；组间实线、组内虚线；保留 `AttributionFeedback` 与深链。
- 测试：`StepContent.test.ts` / `RunDetailConformance.test.ts` 里「非该对象问题」「2 份成员报告」等断言保持；新增多成员组、对象级、失败行、长描述展开与反馈按钮的渲染断言。
- 文档：08 §10 第 4 步的展示表改为新布局；18 §6.4 补充组头与全宽描述口径。
- 不改 `StepAttributionRow` / 契约 / API；不改第 5/6 步来源表。

## 实施步骤

1. 原型：改 `evStepAttr` / CSS / 展开交互，更新 `design-v2.md` §7.1.1。
2. 原型：用 `capture.mjs` 在 1500×900 生成 before/after，逐张核对；截图上传 release 并写入本 issue。
3. 评审原型；确认字段、badge、虚线、展开行为与数据口径。
4. 生产实现 PR：按原型替换 `StepAttribution` 的表格与样式，补测试与 08/18 文档。
5. 生产 PR 在 1500×837 与 1366×768 下取 before/after，确认长描述不再撑高行、展开可用、反馈与深链不回归。

## 依赖与交付边界

- 依赖：无。
- 交付边界：原型 PR 只改 `plans/ui-prototype-v2/**`、`design-v2.md`、流程文件与证据脚本；生产 `apps/web/**` 由后续实现 PR 交付。控件只做展示层重排，不改归因/聚类算法与接口。

## 独立验证

```sh
cd plans/ui-prototype-v2/evidence/step4-attribution-layout
node capture.mjs after
```

- 产出 `after-step4-card.png` / `after-step4-list.png` / `after-step4-expanded.png`（以 `after-v2-*` 名称上传 release）；1500×900 视口下，每个 case 的组头结构一致；长描述显示 2 行 + 「展开全文」，展开后显示全文并出现「收起」；多成员组在组头显示 `2 份成员报告`，组内报告之间为虚线，组间为实线。

Before 基线：

```sh
git show 3ba4899a:plans/ui-prototype-v2/harness-evolution.html > /tmp/prototype-before.html
cd plans/ui-prototype-v2/evidence/step4-attribution-layout
PROTOTYPE_HTML=/tmp/prototype-before.html node capture.mjs before
```

```sh
pnpm verify:flow
pnpm lint:docs
```

- 全绿。

## 验收标准

- 失败/对象级/成员级报告仍分别显示原分类、来源、置信度、聚类状态与反馈；来源 bad case 与归因报告 ID 深链不变。
- 每个 case 都有一行组头（case ID、case 对象、固定 badge 槽），单报告不例外；1 份、多份、失败与无报告的组头结构一致；组内虚线只在报告之间出现，组前无横贯虚线。
- 长描述默认 2 行、可展开/收起；描述占整行宽度；1500×900 下不再出现生产截图里的数百像素空白带。
- 生产实现后 1500×837 / 1366×768 均无超高行，反馈、恢复、移出等交互不回归。

## 门禁与 CI

- `pnpm verify:flow`、`pnpm lint:docs`。
- 生产实现 PR 另跑 `pnpm typecheck:web`、`pnpm test:web`、`pnpm test:gates` 与聚焦 E2E。
- 原型 PR 不跑生产测试；截图证据以 release 附件提供，不提交图片。

## 非目标

- 不改第 4 步的数据口径、归因/聚类算法、接口契约、数据库。
- 不改第 5/6 步来源表、运行列表、向导。
- 不把生产截图或 Session 内容提交入库。
- 不重排整个运行详情页；只改第 4 步结果区。
