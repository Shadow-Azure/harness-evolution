# Agent Note: Badcase 类型下拉选项实时取自公共 catalog_label，不建字典表

Status: implemented

[English](2026-12-08-badcase-label-options.en.md) | 中文

## Problem

空间管理「Badcase 类型」的 label 添加入口长期是自由文本「输入 label + 添加」：配置人必须自己知道公共仓库里有哪些 label，拼写错误或大小写不一致会静默生成一条永不命中的 `workspace_bad_case_labels` 规则——保存成功但公共 badcase 永远进不来；同时数据库中 `bad_cases.catalog_label` 的去重集合没有任何只读出口，前端无从展示可选范围（2026-12-08 提出人诉求，[GitHub #866](https://github.com/Shadow-Azure/harness-evolution/issues/866)）。

## Decision

新增只读 `GET /api/workspaces/{wid}/bad-case-labels/options`：路由沿用既有 `require_workspace_role("viewer")` 的空间成员读边界，业务规则在 `WorkspaceBadCaseLabelService.options()`，存储在 `WorkspaceBadCaseLabelRepository.options()` 的单条 SQL 聚合（`SELECT catalog_label, COUNT(*) … WHERE catalog_label IS NOT NULL`，GROUP BY 与 ORDER BY 走 `binary_key` 字节键——MySQL 下 `CAST(catalog_label AS BINARY)`，SQLite 保持原列——使仅大小写不同的 label 保持独立行，与「匹配区分大小写」契约一致；该列是同步验证后的 VARCHAR 投影，不在 SQL 中解析 JSON，不需要分页）。不建持久 label 字典表：options 每次实时查询公共事实，不读规则表。前端 `BadCaseLabelsTab.vue` 移除自由文本入口，改为对齐 V2 原型（`plans/ui-prototype-v2/harness-evolution.html` 的 `v2LabelPicker` 与 `.label-picker` CSS）的手写搜索组合框：常驻搜索框点击或聚焦展开多选列表，输入实时大小写不敏感过滤，「全选」只把当前过滤可见项并入草稿，「清空」清空全部草稿，草稿与服务端快照按多重集比较（序不敏感、重复度敏感，两端排序键不同不产生虚假脏状态），勾选写既有 draft 后保存仍走完整集合替换的 PUT。不使用 `ElSelect`：原型要求勾选后回焦搜索框、页脚常显计数等细节，组件库多选无法贴合。

## Alternatives considered

- **持久 label 字典表**：引入同步与治理成本，字典与 `catalog_label` 事实必然漂移；实时聚合查询在公共目录的量级下足够快；拒绝。
- **`ElSelect` multiple + `filterable`**：交互形态（搜索框常驻、面板内勾选回焦、页脚「已选 N / M · 标签来自公共 badcase 仓库」）与原型不一致，需要大量样式覆盖才能逼近；拒绝。
- **保留自由文本输入并附加下拉**：两条入口并存会继续产生永不命中的规则，违背本 issue 的核心动机；拒绝。

## Consequences

- options 永远与数据库公共事实一致：目录同步产生新 label 后立即可选，删除 label 后立即消失；不需要字典维护。
- 数据库没有的 label 永远选不到：存量草稿中已保存但已从公共仓库消失的 label 仍以 chips 展示并可保存，但不再出现在选项里。
- 保存语义未变：仍是完整集合原子替换加历史重算；options 只读，保存规则不会反向影响选项。
- 公共 label 集合以公共仓库大类为量级，单条聚合查询不分页；若未来 label 数量爆炸，需要另行引入分页或虚拟滚动。
