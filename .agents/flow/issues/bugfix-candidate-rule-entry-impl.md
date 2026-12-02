This is by an automated agent, not a human.

# 按重设计实现进化对象卡片的候选规则入口

[English](bugfix-candidate-rule-entry-impl.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-97
milestone: bugfix
depends:
  - bugfix-89
priority: P2
status: ready
scope:
  - apps/web/**
  - tests/**
  - plans/ui-prototype-v2/**
  - .agents/**
adr: []
github:
  number: 735
  url: https://github.com/Shadow-Azure/harness-evolution/issues/735
```

## 背景

[#720](https://github.com/Shadow-Azure/harness-evolution/issues/720) 已完成候选规则入口的原型重设计并合入 main（PR #721）：整行按钮紧贴对象标题，左侧滑杆图标加「候选规则」标签，状态 chip 区分默认（中性）、默认＋自定义 · N 条（紫）、仅自定义 · N 条（蓝）三种策略，右侧「调整 →」动词动作，`title` 与 `aria-label` 齐备。该 issue 的交付边界明确「只改原型与设计说明，不改实现」，生产实现由本 issue 承接。生产现状仍是重设计前形态：`apps/web/src/pages/overview/components/TargetSideList.vue` 把入口画成对象卡末尾的页脚摘要行（「默认规则」「默认规则 + 自定义来源 · N 条」「仅自定义来源 · N 条」）加描边按钮「候选规则」，文案没有主语、动作不是动词、状态没有层级，与整卡其余动作并排时容易被漏看。2026-12-02 的闭环冒烟（工作区 `reports/2026-12-02/pr720-close-flow/`）在同视口对照了生产两张对象卡与原型三张对象卡，确认差异即本次要实现的范围。

## 目标

- 在生产实现重设计入口：启用与停用对象卡都渲染整行按钮（滑杆图标、「候选规则」标签、状态 chip、「调整 →」），位置紧贴对象标题、位于成员与统计之前，替换现有页脚摘要行。
- 状态 chip 三态可辨：默认（中性）、默认＋自定义 · N 条（紫）、仅自定义 · N 条（蓝），N 取自对象 `candidatePolicy` 的去重来源规则数。
- 入口带 `title`（当前策略说明）与 `aria-label`（调整指定对象的候选规则），悬停、键盘聚焦与点击都有反馈；点击整行打开既有候选规则弹窗，弹窗内行为不变。
- 按 `capture.mjs` 口径补三态对照截图入库（含 `&ws=ws-agent` 的蓝色 chip），补齐 #720 检视 DP3 登记的证据缺口。

## 设计依据

- [前端设计 §6.2 交互与 URL](../../../plans/fullstack-design/08-frontend-implementation.md#62-交互与-url)：进化对象总览右栏的组件与交互边界；本 issue 只替换入口呈现，不改页面结构。
- [接口设计 §4.20 自进化预览与启动（V2）](../../../plans/fullstack-design/05-api-design.md#420-自进化预览与启动v2)：对象候选规则的模式与来源契约，`candidatePolicy` 已存在，本 issue 不改契约。
- [V2 设计说明 §5.3 双视角 bad case 与进化对象](../../../plans/ui-prototype-v2/design-v2.md#53-双视角bad-case--进化对象)：入口的状态命名、配色与动作定稿。
- [原型 harness-evolution.html](../../../plans/ui-prototype-v2/harness-evolution.html)：重设计后的入口形态与三态数据样例（`?u=admin&page=overview&tab=targets` 与 `&ws=ws-agent`）。
- Agent Note `proposed/feature/2026-12-02-candidate-rule-entry-redesign.md`：重设计取舍与实现边界——实现必须复用设计 token，不新增颜色源。
- Agent Note `implemented/feature/2026-11-26-target-candidate-sources.md`：对象级候选来源的数据与交互边界。

## 实现内容

- `apps/web/src/pages/overview/components/TargetSideList.vue`：删除页脚 `.rule-entry` 摘要行，在标题行之后、成员与统计之前渲染整行按钮——滑杆图标、「候选规则」标签、状态 chip、「调整 →」；启用与停用卡都渲染，停用卡降低 chip 对比度；整行可点、可键盘聚焦，带 `title` 与 `aria-label`，悬停与 `focus-visible` 有可见反馈。
- 状态 chip 按对象 `candidatePolicy` 计算：`mode: default` 显示中性「默认」；`combined` 显示紫「默认＋自定义 · N 条」；`custom` 显示蓝「仅自定义 · N 条」；N 为去重后的来源规则数，与原型 `v2CandidateLabel` 的口径一致。
- `apps/web/src/pages/overview/components/TargetsOverview.vue`：入口点击仍打开既有候选规则弹窗（`CandidateRules`），弹窗内模式切换与来源编辑逻辑不变。
- 样式复用既有设计 token，不新增颜色源，`verify:web-style` 保持绿。
- 测试：组件测试或 `tests/e2e` 覆盖三态渲染、整行点击、键盘 Tab 聚焦、`aria-label` 与可见文案一致、1280 与 1440 视口不换行不溢出。
- `plans/ui-prototype-v2/evidence/`：按既有 `capture.mjs` 口径入库三态对照截图（含 `&ws=ws-agent` 蓝 chip），并在图注标注「实现后」与原型「定稿」的对照关系。
- Agent Note：把 `proposed/feature/2026-12-02-candidate-rule-entry-redesign.md` 移入 `implemented` 或新增一条实现记录，说明落地取舍与原型差异（如有）。

## 实施步骤

1. 失败测试先行：断言当前入口为旧形态（页脚摘要行 + 描边按钮），再写重设计断言（整行按钮、三态 chip、键盘可达）确认红。
2. 改造 `TargetSideList.vue` 与样式，`TargetsOverview.vue` 保持弹窗接线不变，组件测试到绿。
3. E2E 补三态、键盘可达与 1280/1440 视口断言；按 `capture.mjs` 口径截取三态对照截图入库。
4. 移动或新增 Agent Note，`pnpm record:i18n` 同步双语，跑独立验证与门禁自检。

## 依赖与交付边界

- 依赖：bugfix-89（#720 原型重设计）已合入；候选规则弹窗与 `candidatePolicy` 契约来自已合入的 [#625](https://github.com/Shadow-Azure/harness-evolution/issues/625)。
- 非目标：不改候选规则弹窗内的模式与来源编辑逻辑；不改对象卡其余信息与「编辑 / 移除」动作；不改接口与数据模型。

## 独立验证

```sh
pnpm typecheck:web && pnpm lint:web
pnpm test:web
pnpm test:e2e --pattern 候选规则
pnpm verify:web-style && pnpm verify:flow && pnpm lint:docs
```

- 打开 `?u=admin&page=overview&tab=targets` 对应的生产页面：三张对象卡入口分别显示「默认＋自定义 · 2 条」「默认」「默认」，`ws-agent` 工作空间出现「仅自定义 · 1 条」，与原型同视口对照形态一致。
- 键盘 Tab 可聚焦入口，`aria-label` 与可见文案一致；1280 与 1440 视口下入口不换行、不溢出。
- 点击整行打开既有候选规则弹窗，控制台无错误；`verify:web-style` 无新增颜色源。

## 验收标准

- 启用与停用对象卡的入口均呈现「候选规则 + 状态 chip + 调整 →」，默认、默认＋自定义、仅自定义三种状态可区分。
- 入口是整行按钮，可点击、可键盘聚焦，`title` 与 `aria-label` 说明当前策略。
- 与原型 `?u=admin&page=overview&tab=targets` 同视口对照，入口形态一致；三态对照截图入库（含蓝 chip）。
- 设计 token 无新增颜色源；`verify:web-style`、`verify:flow`、`lint:docs` 通过，E2E 与组件测试全绿。

## 门禁与 CI

- `pnpm test:web`、`pnpm test:e2e`、`pnpm typecheck:web`、`pnpm lint:web`、`pnpm verify:web-style`、`pnpm verify:flow`、`pnpm lint:docs`；不新增门禁。
- 入口样式进入首屏 bundle 边界时同步跑 `pnpm verify:bundle`。

## 非目标

- 不改候选规则弹窗内的模式切换、来源编辑与逐来源上报查看。
- 不改对象卡其余信息、「编辑」「移除」动作与停用对象的启用流程。
- 不改接口与数据模型；`candidatePolicy` 契约保持现状，不重跑 `contract:generate`。
- 不调整总览趋势图、分布图与潜在 bad case 列表。
