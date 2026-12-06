This is by an automated agent, not a human.

# 仅聚类页改为与完整自进化一致的 5 步详情

[English](bugfix-cluster-preview-waiting.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-120
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/web/**
  - plans/**
  - tests/e2e/**
  - .agents/flow/**
  - .agents/notes/**
adr: []
github:
  number: 842
  url: https://github.com/Shadow-Azure/harness-evolution/issues/842
```

## 背景

2026-12-06 生产仅聚类页在 `status=preparing`、第 4/5 步对象归因中时只有页头、模式说明和一条状态行，状态区以下整页空白；用户截图与复现截图见下。用户进一步明确设计方向：仅聚类页应与完整自进化详情一致，只是完整自进化有七步，仅聚类只有五步。

当前 V2 原型只有完整自进化的七步详情（`plans/ui-prototype-v2/harness-evolution.html`），没有仅聚类页；生产 `ClusterPreview.vue` 是另一套简化页面，与运行详情不一致。V2 原型已按此方向新增仅聚类五步详情（本 issue 的原型 PR），生产实现随后对齐。

## 目标

- V2 原型新增仅聚类详情：复用运行详情的页头、目标与输入面板、stepper 与步骤内容，只保留前五步（选择范围、Session 关联、潜在 bad case、对象归因、聚类与严重度），去掉迭代优化与测试集终评。
- 仅聚类页头使用「仅聚类」状态徽标与「五步详情」tab；工作区（分支 / 推送 / 评测）不展示。
- 页头下方保留紧凑中性模式说明与「以这批问题启动自进化 →」；聚类完成前禁用并提示，完成后用同一对象、版本、时间段与策略创建完整 run。
- 运行列表卡显示仅聚类状态、第 X/5 步进度与聚类数；完成态写「聚类完成 · N 个簇 · 未执行 patch / 评测迭代」。
- 第 4 步展示对象归因，第 5 步复用 `cluster-waiting`：等待中显示运行进度、三阶段清单与问题簇骨架，完成后显示簇列表；不伪造子进度。
- 生产 `ClusterPreview.vue` 按同一五步设计实现，替换当前「只有一条状态行、completed 后才渲染」的页面；完成后仍显示输入概况与聚类列表。

## 设计依据

- [08 §11 仅聚类页](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/08-frontend-implementation.md#11-仅聚类页pagesevolutionclusterpreviewvue)：输入概况、聚类列表、状态区与页级滚动契约。
- [08 §10.1 运行详情结构](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/08-frontend-implementation.md#101-结构)：页头、目标与输入、stepper 与步骤内容。
- [08 §10.2 进度实时更新](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/08-frontend-implementation.md#102-交互)：`run.progress` 的轮询/SSE 口径，页面不伪造后台进度。
- [V2 原型运行详情](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/harness-evolution.html)：完整自进化七步详情，仅聚类复用它并收为五步。
- [V2 原型仅聚类五步详情](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/harness-evolution.html)：本 issue 新增的 `mode=cluster_only` 页面。
- [#722](https://github.com/Shadow-Azure/harness-evolution/issues/722)：第 5 步聚类等待态的状态分工与组件。
- [#674](https://github.com/Shadow-Azure/harness-evolution/issues/674)：仅聚类页顶部排列与单一状态区的既有决定。

## 原型修改前后对照

同一 1500×900 CSS、2× DPR、浅色主题；原型为合成 fixture。修改前为 main 原型的完整自进化七步详情（示例 run `EV-20261110-10`），修改后为新增的仅聚类五步详情（示例 run `EV-20261206-01`）。

| 修改前 · 完整自进化七步详情 | 修改后 · 仅聚类五步详情 |
| --- | --- |
| [![修改前：完整自进化七步详情](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-5-step-prototype-20261206/before-full-7-step.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-5-step-prototype-20261206/before-full-7-step.png) | [![修改后：仅聚类五步详情](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-5-step-prototype-20261206/after-cluster-5-step.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-5-step-prototype-20261206/after-cluster-5-step.png) |

修改后 · 聚类等待态（同一五步页面，第 5 步；`clusterwait=1`）：

[![修改后：仅聚类五步详情在聚类等待时显示进度、三阶段清单与问题簇骨架](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-5-step-prototype-20261206/waiting-cluster-card.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-5-step-prototype-20261206/waiting-cluster-card.png)

V2 原型修改点：新增 `mode=cluster_only` run 与列表卡、五步 stepper、仅聚类模式说明与启动 CTA、按模式收起的步骤索引与内容、等待态复用；设计说明见 `plans/ui-prototype-v2/design-v2.md` §7.7，截图脚本见 `plans/ui-prototype-v2/evidence/cluster-only-5-step/capture.mjs`。

## 生产现状

生产复现（第 4/5 步 · 对象归因中…）与用户截图：状态区以下没有任何卡片，输入概况与聚类列表都只在 `status=completed` 后渲染。

| 生产现状 · 复现截图 | 生产现状 · 用户截图 |
| --- | --- |
| [![生产复现：仅聚类页只有一条状态行，其余整页空白](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/production-waiting.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/production-waiting.png) | [![生产现状：仅聚类页只有一条状态行，其余整页空白](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/user-production.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/user-production.png) |

## 实现内容

- 原型（本 issue 的原型 PR）：新增 `mode=cluster_only` run 与运行列表卡；`evStepper` 按模式只渲染五步；页头加「五步详情」tab 与模式说明/CTA；`evDetailSteps` 渲染五步内容；第 5 步复用 `cluster-waiting`；同步 `design-v2.md` §7.7 与截图脚本。
- 生产 `ClusterPreview.vue`：不再把整页 gate 在 `completed`；按 `run.status` 渲染五步详情或等待态，输入概况从 `run.stats` 读取，聚类阶段把 `run`、`attributedCount` 传给 `StepClusters`，复用其 `cluster-waiting`。
- 数据读取：按 step status 读取 `steps/range`、`steps/attribution`、`steps/clusters`，或扩展现有 `useEvolutionRunStep` 的 `enabled`；不改 API、契约或 SSE。
- 测试与文档：补 `ClusterPreview` 五步/等待态组件测试与聚焦 E2E；同步 08 §11 与 Agent Note，记录五步复用、模式说明与 CTA 的边界。

## 实施步骤

1. 原型 PR：新增仅聚类五步详情、列表卡、模式说明/CTA 与等待态，补设计说明和截图脚本，跑 `pnpm lint:docs` 与 `pnpm verify:flow`。
2. 生产实现 PR：先补 `ClusterPreview` 五步/等待态断言，再改页面与 step 读取，复用 `StepClusters` 的等待态。
3. 生产验证：等待中可见五步详情与输入概况，完成后自动出现簇卡，暂停/恢复文案正确，窄屏无横向溢出。
4. 采集同视口 Before/After 截图并同步设计文档、Agent Note 与流程状态。

## 依赖与交付边界

- 依赖：无阻塞依赖；复用 #722 的等待态组件与 #674 的页面布局。
- 交付边界：原型 PR 只改原型、设计说明、证据脚本与流程文件；生产 PR 只改仅聚类页、必要 step 读取、对应测试与文档；不改聚类算法、严重度公式、API、契约、SSE、数据库或运行状态机。
- 不恢复 #674 已删除的重复准备提示卡；生产截图与运行信息只放 issue / PR 证据，不把图片提交进仓库。

## 独立验证

```sh
pnpm --filter @harness/web exec vitest run src/pages/evolution/ClusterPreview.test.ts
pnpm --filter @harness/web exec vitest run src/pages/evolution/components
pnpm typecheck:web
pnpm lint:web
pnpm verify:web-style
pnpm test:e2e -- --pattern cluster
pnpm verify:flow
```

- 原型：`capture.mjs` 在 1500×900、2× DPR 下产出修改前/修改后/等待态三张图；浏览器复核五步 stepper、模式说明、CTA 禁用/启用与等待态切换。
- 生产：组件测试覆盖 preparing、running、paused、pause_requested、blocked、interrupted、completed 与 0 簇；等待态不出现伪造进度。
- E2E 覆盖：preparing 时五步详情与输入概况可见；完成后无需刷新出现簇卡；暂停后等待态标语与骨架冻结。

## 验收标准

- 仅聚类页与完整自进化详情使用同一页头、目标与输入面板、stepper 与步骤内容；仅聚类为五步，完整自进化为七步。
- 仅聚类页头显示「仅聚类」状态与「五步详情」；工作区不展示；模式说明与 CTA 位置、禁用规则符合设计。
- 第 4 步显示对象归因，第 5 步等待中显示进度、三阶段清单与骨架，完成后显示簇列表；不伪造子进度。
- 运行列表卡显示仅聚类状态、第 X/5 步进度与聚类数；完成态写「聚类完成 · N 个簇 · 未执行 patch / 评测迭代」。
- 生产完成后仍显示输入概况与聚类列表，自动刷新；窄屏无横向溢出；Before/After 截图同场景、同视口、同主题。

## 门禁与 CI

- 原型 PR：`pnpm lint:docs`、`pnpm verify:flow`、浏览器截图脚本与原型冒烟。
- 生产 PR：`pnpm test:web` 中仅聚类页与步骤组件用例。
- `pnpm typecheck:web`、`pnpm lint:web`、`pnpm verify:web-style`。
- `pnpm test:e2e -- --pattern cluster`。
- GitHub CI 全部通过后由维护者合并。

## 非目标

- 不修改聚类算法、相似度阈值、严重度公式或降级策略。
- 不新增 API 字段、契约、SSE 事件或持久化状态。
- 不重排运行详情、自进化列表或其他步骤，也不改全局壳层。
- 不在原型 PR 中修改生产 `apps/web`；生产实现单独 PR。
- 不使用假进度、固定高度或隐藏信息来掩盖等待。
