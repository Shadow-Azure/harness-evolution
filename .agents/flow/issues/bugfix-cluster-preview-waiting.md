This is by an automated agent, not a human.

# 仅聚类页在对象归因期间大片空白，缺少与运行详情一致的等待态

[English](bugfix-cluster-preview-waiting.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-120
milestone: bugfix
depends: []
priority: P2
status: backlog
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

2026-12-06 在生产工作空间 OpenSpec-cn_SWE-bench 对两个成员（agent:code-generator 与 skill:codespec-subagent-driven-development）启动了一次 `mode=cluster_only` 运行。运行进入 `status=preparing`、进度 60%（第 4/5 步 · 对象归因中…）时，仅聚类页只有页头、紧凑模式说明和一条状态行，状态区以下整页空白；输入概况、当前步骤内容和聚类列表都没有出现。用户在准备阶段看到空白页，容易判断为卡死。

对照 V2 原型可以确认这不是「结果没渲染出来」的单一偶发问题：

- `plans/14-15-ui-prototype` 中的仅聚类结果页（`plans/14-15-ui-prototype/evolution.html#/cluster`）有「输入概况」与「聚类列表」两块主体，但它只建模了完成态，没有等待态。
- 当前 V2 原型（`plans/ui-prototype-v2/harness-evolution.html`）没有独立仅聚类页；运行详情第 4 步展示对象归因内容，第 5 步有 `cluster-waiting` 等待态（#722），等待时仍显示运行进度、三阶段清单、问题簇骨架与日志/刷新入口。
- 生产 `ClusterPreview.vue` 把输入概况、聚类列表和 step 查询全部 gate 在 `status=completed` 之后，准备/归因/聚类等待期间没有等价内容，只剩 `progress.stageLabel` 一行。这个「单一状态区」来自 #674 为避免重复准备提示卡的决定；用户反馈该形态在数分钟的准备阶段仍像卡死，也没有说明后台在做什么。

## 目标

- 仅聚类页在 `preparing` / `running` 时展示与运行详情一致的等待信息：输入概况（关联 Session、问题报告、潜在 bad case、当前聚类数）与当前步骤的等待态，不再整页空白。
- 等待态阶段感知：第 4 步归因时说明归因进行中；第 5 步聚类时复用 `cluster-waiting` 的进度、三阶段清单与问题簇骨架；暂停、暂停中、受阻、中断、失败与零结果分别可辨。
- 等待不伪造子进度，只消费 `run.progress`、`run.status`、`run.controlState`、step status 与第 4 步归因条数。
- 保持 #674 的顶部排列、页级滚动、单一状态区与紧凑模式说明；完成后继续显示输入概况 + 聚类列表，并自动刷新。

## 设计依据

- [08 §11 仅聚类页](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/08-frontend-implementation.md#11-仅聚类页pagesevolutionclusterpreviewvue)：输入概况、聚类列表、状态区与页级滚动契约。
- [08 §10.1 运行详情结构](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/08-frontend-implementation.md#101-结构)：第 4/5 步的内容层级与等待态。
- [08 §10.2 进度实时更新](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/08-frontend-implementation.md#102-交互)：`run.progress` 的轮询/SSE 口径，页面不伪造后台进度。
- [早期融合原型的仅聚类结果页](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/14-15-ui-prototype/evolution.html)：输入概况与聚类列表的完成态视觉基准。
- [V2 原型运行详情](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/harness-evolution.html)：`demo=clustering` 的 `cluster-waiting` 信息结构。
- [#722](https://github.com/Shadow-Azure/harness-evolution/issues/722)：第 5 步聚类等待态已实现的状态分工与组件，本 issue 复用而非重造。

## 原型与生产截图对照

同一 1408×788 CSS、2× DPR、浅色主题；生产为真实运行，原型为合成 fixture。

| V2 原型 · 第 4 步对象归因（对应生产第 4/5 步） | V2 原型 · 第 5 步聚类等待态 |
| --- | --- |
| [![V2 原型第 4 步对象归因：统计条、归因成员分布与来源 case 结果表](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/v2-step4-active.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/v2-step4-active.png) | [![V2 原型第 5 步等待态：运行进度 67%、三阶段清单、问题簇骨架与刷新入口](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/v2-cluster-waiting.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/v2-cluster-waiting.png) |

| 早期融合原型 · 仅聚类完成态 | 生产现状 · 复现截图（第 4/5 步 · 对象归因中…） |
| --- | --- |
| [![早期融合原型仅聚类完成态：输入概况与按严重程度降序的簇卡](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/v2-cluster-only.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/v2-cluster-only.png) | [![生产复现截图：仅聚类页只有一条状态行，其余整页空白](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/production-waiting.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/production-waiting.png) |

生产现状（用户提供的截图，同一运行、同一阶段）：

[![生产现状：仅聚类页只有一条状态行，其余整页空白](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/user-production.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/cluster-only-waiting-evidence-20261206/user-production.png)

生产截图显示：状态区之后没有任何卡片；输入概况与聚类列表都只在 `status=completed` 后渲染，准备阶段整页留白。V2 原型在对应步骤有明确的进度与内容结构，两者不一致。

## 实现内容

- `apps/web/src/pages/evolution/ClusterPreview.vue`：把「整页只在 completed 后渲染」改为按运行状态渲染；`preparing` / `running` 时用 `run.stats` 与 range 条件渲染输入概况（聚类数允许为 0），并把等待态放进同一 1720px 内容列。
- 第 5 步：把 `run`、`attributedCount` 传给 `StepClusters`，复用其 `cluster-waiting` 分支；第 4 步：复用运行详情的归因步骤内容，或至少显示归因进行中的阶段摘要（潜在 case 数、已完成/归因中、失败数），不复制第二套等待组件。
- 数据读取：`useEvolutionRunStep` 的 `enabled` 从 `completed` 扩到准备/运行阶段可读的步骤（range / attribution），或按 step status 读取；不改 API、契约或 SSE。
- 测试与文档：补齐 `ClusterPreview` 等待态组件测试与聚焦 E2E；同步 08 §11 的等待态口径，并新增 Agent Note 记录为何在 #674 之后重新引入等待内容。

## 实施步骤

1. 先用合成 run 数据补 `ClusterPreview` 等待态断言，覆盖 preparing、running、paused、pause_requested、blocked、interrupted、completed 与 0 簇。
2. 调整 `completed` gate 与 step 查询 enabled，渲染输入概况与当前步骤等待态；第 5 步复用 `StepClusters` 的 `cluster-waiting`。
3. 冒烟验证：等待中可见进度与输入概况，完成后自动出现簇卡，暂停/恢复文案正确，窄屏无横向溢出。
4. 采集同视口 Before/After 截图，同步设计文档与 Agent Note，跑聚焦单测、类型、lint、样式、E2E 与流程门禁。

## 依赖与交付边界

- 依赖：无阻塞依赖；复用 #722 的等待态组件与 #674 的页面布局。
- 交付边界：只改仅聚类页、必要的 step 读取、对应测试与文档；不改聚类算法、严重度公式、API、契约、SSE、数据库或运行状态机。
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

- 组件测试覆盖 preparing、running、paused、pause_requested、blocked、interrupted、completed 与 0 簇，等待态不出现伪造进度。
- E2E 覆盖：preparing 时输入概况可见且聚类区显示等待态；完成后无需刷新出现簇卡；暂停后等待态标语与骨架冻结。
- 1408×788、2× DPR 下截图与 V2 原型信息结构一致；无横向溢出，页级滚动可到最后一簇。

## 验收标准

- 仅聚类页在 `preparing` / `running` 时展示输入概况与可读的等待态，不再整页空白；等待态与 V2 原型 `cluster-waiting` 的信息结构一致。
- 运行中、暂停、暂停中、受阻、中断、零结果与失败可区分；零结果不被写成等待中。
- 完成后仍显示输入概况 + 聚类列表；聚类完成后自动刷新，无需手动重进。
- 保留 #674 的顶部排列、页级滚动、单一状态区与紧凑模式说明；窄屏无横向溢出。
- Before/After 截图同场景、同视口、同主题；生产与 V2 原型对照清晰。

## 门禁与 CI

- `pnpm test:web` 中仅聚类页与步骤组件相关用例。
- `pnpm typecheck:web`、`pnpm lint:web`、`pnpm verify:web-style`。
- `pnpm test:e2e -- --pattern cluster`。
- `pnpm verify:flow`、`pnpm lint:docs`。
- GitHub CI 全部通过后由维护者合并。

## 非目标

- 不修改聚类算法、相似度阈值、严重度公式或降级策略。
- 不新增 API 字段、契约、SSE 事件或持久化状态。
- 不重排运行详情、自进化列表或其他步骤，也不改全局壳层。
- 不使用假进度、固定高度或隐藏信息来掩盖等待。
