# Agent Note: 第 4 步归因结果按 case 分组的两行布局

Status: implemented

[English](2026-12-05-step4-case-grouped-layout.en.md) | 中文

## Problem

生产第 4 步用 9 列表格同时承载 case 级信息与报告级信息：来源 bad case 用 `rowspan` 跨行，描述被压进约 390px 的窄列，长文本又会把整行撑到数百像素，左侧短列下方留出大片空白；多成员 case 的虚线横贯全表，与组前的 badge 一起悬空。原型的 2 行截断只掩盖症状，没有给长描述展开入口。数据里 `caseGroups`、`categoryLabel`、`sourceLabel`、`AttributionFeedback` 与深链都已存在，问题在展示编排。

## Decision

- 用 `.af-results` 分组列表替换 `table.rep`：每个 case 一行固定组头（来源 bad case 深链、case 对象、右侧 badge 槽），组内每份报告一行元信息 + 一行全宽描述。单报告、多报告、失败与无报告共用同一组头结构，badge 槽按状态显示「N 份成员报告」「1 份归因报告」「无报告」或失败数。
- 元信息行保留归因成员 / 联合归因 / 对象级 / 失败 chip、报告 ID 深链、分类、来源、置信度、本次聚类（含恢复）与 `AttributionFeedback`；失败详情与联合归因逐对象结论仍放在描述区。
- 新增 `AttributionDescription` 封装描述的两行 clamp 与展开/收起；用 `scrollHeight > clientHeight` 判断真实溢出，`ResizeObserver` 与 `document.fonts.ready` 在布局或字体变化后重测，避免短描述出现无意义的展开按钮。
- 组间用实线 `.af-case + .af-case`，组内报告之间用虚线 `.af-report + .af-report`；删除 `rowspan`、`multi-report-row` 与组前横贯虚线。
- 不改 `StepAttributionRow`、契约、API、归因/聚类算法与第 5/6 步来源表；同步更新 08 §10.1 与 18 §6.4 的展示口径。

## Alternatives considered

- **只给描述补 2 行截断**：长描述仍被限制在窄列里，且没有展开入口；多成员组前的横贯虚线仍在。拒绝。
- **保留表格，把描述改成 `colspan` 整行**：9 列与 `rowspan` 的语义会分裂成两种行结构，单报告和多报告仍然长得不一样。拒绝。
- **按报告数量切换单报告内联 / 多报告组头**：原型评审已否决，同一 bad case 的布局会随归因结果数量变化。拒绝。
- **始终显示「展开全文」按钮**：短描述也会出现无效控制，和原型「仅真实溢出时显示」不一致。拒绝。
- **用固定字符数判断溢出**：中英文、字号与列宽都会变，无法准确对应实际排版。拒绝。

## Consequences

- 描述测量依赖浏览器布局；jsdom 单测通过桩 `scrollHeight` / `clientHeight` 覆盖展开状态，真实溢出仍需浏览器 E2E 验证。
- 长描述不再参与列宽竞争，1500×837 / 1366×768 下不会再把行撑到数百像素；代价是描述与元信息分行，单屏可容纳的报告行数略少。
- 失败行与无报告行现在都从属于 case 组头，组头 badge 是判断该 case 是否产出报告的唯一入口；测试与 E2E 选择器需从 `td.*` 迁移到 `.af-*`。
- 没有数据或契约变化，历史 run 直接按同一投影渲染。
