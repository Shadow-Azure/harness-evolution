# 自进化第 5 步聚类等待态：显示运行进度与结果预期，消除空白卡住

[English](bugfix-cluster-waiting-state-ux.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-90
milestone: bugfix
depends: []
priority: P2
status: ready
scope:
  - plans/ui-prototype-v2/**
  - apps/web/**
  - tests/e2e/**
  - .agents/flow/**
  - .agents/notes/**
adr:
  - ../../notes/implemented/feature/2026-12-02-cluster-waiting-state.md
github:
  number: 722
  url: https://github.com/Shadow-Azure/harness-evolution/issues/722
```

## 背景

生产「自进化 → 运行详情 → 第 5 步 · 聚类与严重度」在运行已进入聚类、问题簇尚未生成时，整张步骤卡只有一句「当前运行还没有生成问题簇」。页面不说明运行仍在继续、当前处于哪个阶段、聚类完成后会出现什么，也不区分运行中、暂停、受阻与真正的零结果；用户看到长时间不变化的空白卡，容易判断为卡死并反复刷新或重进页面。

当前 V2 原型没有建模这个中间态：第 5 步激活时 `run.clusters` 已经一次性存在；数据为零时只渲染「没有可聚类的归因结论」与 0/0/0%/0.0 的统计，和「聚类完成但没有结论」共用同一形态。生产侧 `StepClusters.vue` 的 `waiting` 也是普通虚线框；`RunDetail.vue` 只在 run 快照更新时重取第 4 步归因，第 5 步的 step query 不随运行推进重取，因此聚类完成后页面还可能停在旧空态，直到切换步骤、手动刷新或重进。

## 目标

- 原型把第 5 步的「等待中（运行中 / 暂停 / 暂停中）/ 未到达 / 零结果 / 失败」分开建模，等待中显示状态、整体运行进度、三阶段清单、问题簇骨架与后台继续说明，不再是一句空白提示；受阻态在实现 PR 中接入同一状态区。
- 生产实现在同一信息结构上使用现有 `run.status`、`run.controlState`、`run.progress`、step status 与第 4 步归因行数，不新增 API 字段或契约。
- 第 5 步的 step query 在运行推进到聚类完成时自动重取，聚类完成后无需手动刷新即可看到问题簇。
- 提供同场景、同视口、同主题的修改前 / 修改后截图；本 PR 只落原型、设计说明、issue 与 Agent Note，不改实现。

## 设计依据

- [08 §10.1 结构 / §10.2 交互](../../../plans/fullstack-design/08-frontend-implementation.md#101-结构)：运行详情页层级、第 5 步展示要点与默认选中步。
- [08 §10.2 进度实时更新](../../../plans/fullstack-design/08-frontend-implementation.md#102-交互)：`run.progress` 经 SSE / 轮询更新，页面不伪造后台进度。
- [V2 设计 §7.1.1 聚类等待态](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/design-v2.md#711-聚类等待态与零结果)：等待、暂停与零结果的状态分工。
- [V2 原型](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/harness-evolution.html)：`demo=clustering` 的等待态演示与 `cw-*` 组件。
- [Agent Note](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/feature/2026-12-02-cluster-waiting-state.md)：为什么区分等待与零结果，以及被否方案。

## 原型截图对照

同一 V2 原型、同一运行（`EV-20261109-01`，progress=4、clusters 为空）、1440×1400 CSS 视口、2× DPR、浅色主题；数据为原型合成 fixture。修改前取基线 main 原型（`0ab9c3c5`），修改后取本 issue 原型。点击图片可查看原尺寸。

| 修改前（main 原型） | 修改后（本 issue 原型） |
| --- | --- |
| [![修改前：0 个聚类问题、0% 平均置信度，虚线框只有「没有可聚类的归因结论」](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-waiting-ux-evidence-20261202/cluster-waiting-before.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-waiting-ux-evidence-20261202/cluster-waiting-before.png) | [![修改后：显示运行进度 67%、归因→聚类→严重度三阶段清单、两张问题簇骨架与日志/刷新入口](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-waiting-ux-evidence-20261202/cluster-waiting-after.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-waiting-ux-evidence-20261202/cluster-waiting-after.png) |

左图是基线原型的零簇形态：统计全部为 0（0/0/0%/0.0），没有运行进度、没有阶段说明，也没有内容形态提示；右图保留同一页头、信息面板与 stepper，只把步骤卡改为等待态。生产同位置当前显示的是「当前运行还没有生成问题簇」，与本原型左侧是同一类空白等待。

## 实现内容

- 原型（本 PR）：`plans/ui-prototype-v2/harness-evolution.html` 新增 `cluster-waiting` / `cw-*` 状态与 `demo=clustering` 演示入口，`design-v2.md` §7.1.1 记录等待态规则，`index.html` 增加演示入口；等待态不伪造聚类子进度，只消费 `run.progress`。
- 生产实现（后续 PR）：`RunStepContent.vue` 把 `run` 传给 `StepClusters`；`StepClusters` 在 `clusters` 为空且无 `failure` 时按 `run.status`、`run.controlState`、`step.status` 与 `run.progress` 渲染运行中、暂停、受阻、未到达、零结果与失败状态；归因条数取第 4 步 rows 或 `run.stats.attributed`。
- 数据刷新（后续 PR）：`RunDetail.vue` 在 run 快照推进或收到 `run.progress` / `run.completed` 时失效第 5 步 step query；保留既有第 4 步归因重取逻辑，不改 SSE 协议。
- 测试与边界（后续 PR）：组件覆盖运行中 / 暂停 / 暂停中 / 受阻 / 零结果 / 失败与 0 簇，E2E 覆盖等待态自动刷新到簇卡片；保留 `degraded`、`failure`、簇深链与 missing-focus 现有行为。

## 实施步骤

1. 本 PR 先落原型状态、`design-v2.md` 说明、issue 与 Agent Note，并用同一运行状态采集修改前 / 修改后截图。
2. 实现 PR 先补 `StepContent.test.ts` 的状态断言，覆盖运行中、暂停、零结果与失败，再改 `StepClusters` 渲染。
3. 接入 run / step 数据：`RunStepContent` 传递运行状态与归因条数，按 `run.progress` 展示整体进度与三阶段清单。
4. 补第 5 步 step query 的失效与 E2E，回归簇深链、暂停与失败，重新采集同视口截图。

## 依赖与交付边界

- 依赖：无阻塞依赖；视觉与测试沿用 #674 的仅聚类状态区、#669 的空态布局与既有 token。
- 关联：Agent Note `2026-12-02-cluster-waiting-state.md` 记录状态分工与被否方案。
- 交付边界：本 PR 不改 `apps/**`；实现 PR 只改运行详情第 5 步、第 5 步 step 重取与对应测试，不改聚类算法、严重度公式、API、契约、SSE 或其他步骤。

## 独立验证

```sh
python3 -m http.server 4173 --directory plans/ui-prototype-v2
pnpm lint:docs
pnpm verify:docs
pnpm verify:flow
```

- 打开 `http://127.0.0.1:4173/harness-evolution.html?u=admin&page=evo&demo=clustering`，第 5 步显示运行进度 67%、三阶段清单、两张问题簇骨架与「查看执行日志 / 刷新」；点「模拟推进一轮」后出现 3 个簇卡片，console 无 error。
- 暂停后状态头变为「聚类已暂停」且骨架停止闪动；把 progress 推到 5 且 clusters 为空时显示「聚类完成，没有生成问题簇」。
- `pnpm lint:docs`、`pnpm verify:docs`、`pnpm verify:flow` 全绿；issue 内两张截图链接可访问且为同一视口。

## 验收标准

- 第 5 步等待态显示运行状态、整体进度、三阶段清单、问题簇骨架与后台继续说明，不再只有一句空白提示。
- 运行中 / 暂停 / 暂停中 / 受阻 / 未到达 / 零结果 / 失败在视觉与文案上可区分；零结果不会被误写成等待中，暂停不会继续闪动。
- 生产第 5 步在运行推进后自动重取；聚类完成后无需手动刷新或重进即可看到簇卡片。
- `degraded`、`failure`、簇深链与 missing-focus 行为不回归，其他步骤与页面布局不变。
- Before / After 截图同场景、同视口、同主题，修改前明确标注当前 main 原型基线。

## 门禁与 CI

- 本 PR 命中 `pnpm lint:docs`、`pnpm verify:docs`、`pnpm verify:flow` 与 CI docs-flow；因不改代码，不新增 Web / API 测试。
- 实现 PR 命中 Web 单测覆盖率 ≥80%、`pnpm typecheck:web`、`pnpm lint:web`、`pnpm verify:web-style` 与聚焦 E2E。

## 非目标

- 不修改聚类算法、相似度阈值、严重度公式或降级策略。
- 不新增 API 字段、契约、SSE 事件或持久化状态。
- 不改其他步骤的内容、其他页面布局或全局壳层。
- 不用假进度、固定卡片高度或隐藏信息来掩盖等待。
