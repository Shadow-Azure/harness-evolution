# 重设计进化对象卡片的候选规则入口

[English](bugfix-candidate-rule-entry.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-89
milestone: bugfix
depends: []
priority: P2
status: ready
scope:
  - plans/ui-prototype-v2/**
  - plans/fullstack-design/**
  - .agents/flow/**
  - .agents/notes/**
adr:
  - ../../notes/proposed/feature/2026-12-02-candidate-rule-entry-redesign.md
github:
  number: 720
  url: https://github.com/Shadow-Azure/harness-evolution/issues/720
```

## 背景

进化对象总览右栏的每张对象卡末尾有一行候选规则摘要：左侧显示「默认规则」或「默认规则 + 自定义来源 · N 条」「仅自定义来源 · N 条」，右侧是一个描边按钮「候选规则」，点击打开该对象的潜在 bad case 候选规则。它来自 [#625](https://github.com/Shadow-Azure/harness-evolution/issues/625) 的对象级候选来源能力，是查看和调整规则的唯一入口。

这一行当前的呈现有三个问题。第一，文案没有主语：「默认规则」不说明它属于候选规则，和右侧按钮同名不同义，读起来像一个标签加一个跳转。第二，动作不是动词：「候选规则」复述名词，与上方「编辑 / 移除」并列时，用户无法判断它是查看、编辑还是切换。第三，状态没有层级：默认与自定义策略都是同一种弱文本，扫视对象时看不出哪些对象改过规则；整行又被分隔线压成卡片页脚，容易被漏看。

同时，当前 V2 原型尚未包含这个入口：[#625](https://github.com/Shadow-Azure/harness-evolution/issues/625) 的原型对照停在未合入的分支上，入口只存在于实现。因此本 issue 先把实现的现有形态补进原型作为对照基线，再给出重设计。只改原型与设计说明，不改实现。

## 目标

- 在原型中补齐候选规则入口，使进化对象总览右栏与当前实现一致。
- 保持信息架构与候选规则弹窗不变，重设计入口：入口紧贴对象标题，状态一眼可辨，动作明确为「调整」，整行可点。
- 用同一视口、同一主题、同一数据状态的前后截图记录差异，作为后续实现 issue 的设计依据。

## 前端原型对比

| 修改前 · 按当前实现回填的原型基线 | 修改后 · 重设计 |
| --- | --- |
| ![修改前 · 按当前实现回填的原型基线](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/da898ad520e957f3237867424d46d41904a8dbe8/plans/ui-prototype-v2/evidence/target-rule-entry/before-targets.png) | ![修改后 · 重设计](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/da898ad520e957f3237867424d46d41904a8dbe8/plans/ui-prototype-v2/evidence/target-rule-entry/after-targets.png) |

| 修改前 · 单卡（默认＋自定义） | 修改后 · 单卡（默认＋自定义） |
| --- | --- |
| ![修改前 · 单卡（默认＋自定义）](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/da898ad520e957f3237867424d46d41904a8dbe8/plans/ui-prototype-v2/evidence/target-rule-entry/before-card.png) | ![修改后 · 单卡（默认＋自定义）](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/da898ad520e957f3237867424d46d41904a8dbe8/plans/ui-prototype-v2/evidence/target-rule-entry/after-card.png) |

[下载单文件交互原型](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/harness-evolution.html?raw=true)。在浏览器打开下载的 HTML，在地址末尾追加 `?u=admin&page=overview&tab=targets`，右侧「进化对象」列表即包含默认、默认＋自定义与仅自定义三种入口状态；点击整行打开候选规则弹窗。

## 设计依据

- [前端设计 §6.2](../../../plans/fullstack-design/08-frontend-implementation.md#62-交互与-url)：进化对象总览右栏的组件与交互边界。
- [接口设计 §4.20](../../../plans/fullstack-design/05-api-design.md#420-自进化预览与启动v2)：对象候选规则的模式与来源契约。
- [数据库设计 §7.5](../../../plans/fullstack-design/06-database-design.md#75-v2-口径空间--触发点--潜在--归因三态)：空间、触发点与潜在 bad case 的判定口径。
- [V2 设计说明 §5.3](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/design-v2.md#53-双视角bad-case--进化对象)：进化对象总览的信息层级与停用对象规则。
- [候选来源 Agent Note](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/feature/2026-11-26-target-candidate-sources.md)：对象级候选来源的数据与交互边界。

## 实现内容

- 原型 `plans/ui-prototype-v2/harness-evolution.html`：
  - 启用与停用对象卡都渲染候选规则入口，紧贴对象标题，位于成员与统计之前，改为整行按钮：左侧滑杆图标、「候选规则」标签、状态 chip，右侧「调整 →」。
  - 状态 chip 区分三种模式：默认（中性）、默认＋自定义 · N 条（紫）、仅自定义 · N 条（蓝）。
  - 入口带 `title`（当前策略说明）与 `aria-label`（调整指定对象的候选规则），悬停、键盘聚焦与点击都有反馈。
  - 点击打开候选规则弹窗；弹窗在原型内只演示模式切换，来源明细编辑沿用既有实现，不在本次重设计范围。
  - 原型数据补充三种策略样例，覆盖单成员与多成员对象，用于状态展示。
- 设计说明 `plans/ui-prototype-v2/design-v2.md`：在进化对象总览小节记录入口的状态与动作。
- 新增 issue 三件套与一条 Agent Note，嵌入同视口前后截图。
- 不改 `apps/**`、`packages/contracts/**` 或任何生产实现。

## 实施步骤

1. 把实现当前的入口形态补进原型，按同一视口截取修改前基线。
2. 应用重设计，截取修改后对照，并验证默认、默认＋自定义、仅自定义与停用对象四种展示。
3. 补设计说明、Agent Note 与前后截图，同步 issue 正文。
4. 运行文档、流程与门禁自测试。

## 依赖与交付边界

- 依赖：无。[#625](https://github.com/Shadow-Azure/harness-evolution/issues/625) 已提供对象级候选规则与弹窗。
- 交付边界：只交付原型、设计说明与流程文档；前端实现由后续 issue 承接。
- 不把生产工作空间、上报记录或真实截图带入仓库。

## 独立验证

```sh
node plans/ui-prototype-v2/evidence/target-rule-entry/capture.mjs before
node plans/ui-prototype-v2/evidence/target-rule-entry/capture.mjs after
pnpm lint:docs
pnpm verify:flow
```

- `capture.mjs` 输出同视口、同主题的前后截图；修改前是原型按实现回填的基线，修改后是重设计。
- 打开 `?u=admin&page=overview&tab=targets`：三张对象卡的入口分别显示「默认＋自定义 · 2 条」「默认」「默认」；切到 `&ws=ws-agent` 可见「仅自定义 · 1 条」；点击入口打开候选规则弹窗，控制台无报错。
- 1280px 与 1440px 视口下入口不换行、不溢出；键盘 Tab 可聚焦入口，`aria-label` 与可见文案一致。

## 验收标准

- 启用与停用对象卡的入口均呈现「候选规则 + 状态 chip + 调整 →」，默认、默认＋自定义、仅自定义三种状态可区分。
- 入口是整行按钮，可点击、可键盘聚焦，`title` 与 `aria-label` 说明当前策略。
- 修改前后截图为同一视口、同一主题、同一数据状态，并明确标注基线与修改后。
- 设计说明记录入口规则；Agent Note 说明取舍与后续实现边界。
- `pnpm lint:docs`、`pnpm verify:flow` 通过，原型无控制台错误。
- 不修改生产实现文件。

## 门禁与 CI

- `pnpm verify:flow`：issue 三件套、状态机与 PR diff scope。
- `pnpm lint:docs`：issue 与 Agent Note 的双语配对、格式与链接。
- `pnpm verify:docs`：文档结构、死链与配对记录。
- `pnpm test:gates`：门禁脚本自测试（本次不改脚本，应保持绿）。
- CI 的 `docs-flow`、`flow-online` 与全量静态/测试 lane；没有实现改动，预期全部通过。

## 非目标

- 不改候选规则弹窗内的模式、来源编辑与逐来源上报查看。
- 不改对象卡其余信息、「编辑」「移除」动作与停用对象的启用流程。
- 不实现前端代码，也不改接口或数据模型；实现由后续 issue 承接。
- 不调整总览趋势图、分布图与潜在 bad case 列表。
