# Agent Note: 自进化运行列表紧凑列表的生产实现

Status: proposed

[English](2026-12-04-evolution-run-compact-list-impl.en.md) | 中文

## Problem

#757 只把单列表、四类筛选与分页做进了原型；生产 `pages/evolution/Index.vue` 仍然渲染「正在执行」和「历史记录」两组卡片，后端 `GET /api/evolution/runs` 也只返回 `running` / `history`。运行数到十几条时，用户无法按状态、对象、时间或策略缩小范围，页面级滚动还要同时容纳页头、两组标题和卡片。原型已经把信息密度、筛选与分页交互验证过，缺的是生产页面与运行列表接口的落地。

## Decision

生产实现采用「工作空间接口分页 + 前端紧凑列表」：`GET /api/workspaces/{wid}/evolution/runs` 增加 `from/to/status/object/policy/page/pageSize`，返回 `items/total/page/pageSize/objects`；旧的 `GET /api/evolution/runs` 继续返回 `running` / `history`，服务层 `list()` 不变。服务层新增 `list_page`：按 `createdAt` 倒序，状态映射为「正在执行（preparing/running/blocked）」「已暂停（controlState=paused）」「已完成（completed/interrupted）」「失败」，对象取运行快照成员名（多成员命中任一），策略取 `policy.preset`；筛选前计算去重对象名，筛选后计算总数，再切片，越界页收敛到最后一页。前端 `Index.vue` 持有筛选与页码，新增 `RunList.vue` / `RunRow.vue`，行内保留原卡片的全部字段、错误 tooltip 与暂停/继续，默认每页 10 条。

## Alternatives considered

前端对全量 `running + history` 做筛选与分页：改动最小，但列表接口本来已经返回全部运行，运行数增长时第一屏仍要拉全量；而且 `design-v2 §7.6` 已明确「页大小与筛选参数由列表接口承接」，前端分页会让原型与生产口径分叉。直接把 `/api/evolution/runs` 改成单一分页形状：契约更干净，但启动向导、安全矩阵与 E2E 都消费 `running/history`，会破坏既有调用方；在 bugfix 范围内不值得扩大破坏面。新增独立 endpoint：能保持旧形状，但会让「同一个资源两个列表入口」长期并存，文档和调用方都更难收敛。只在旧接口加筛选、不返回分页元数据：前端只能知道当前页，无法画出总数和页码。

## Consequences

工作空间列表接口与页面绑定为分页契约；旧接口保留，后续若要统一，需要另开 issue 迁移调用方。`objects` 是该空间全部运行的去重成员名，而不是当前页或筛选后的对象名，否则筛选器会在翻页时丢失选项。状态映射把 `interrupted` 归入「已完成」，因为它已经是终态；`blocked` 归入「正在执行」，与现有徽标语义一致。每页 10 条是默认值，接口允许 1..50，前端暂不暴露页大小选择。前端筛选条件进入 query key，任一筛选变化重置页码；暂停/继续等控制状态仍由 15 秒兜底刷新，列表查询不接管控制状态。截图仍只作为 GitHub 附件，不进入仓库；修改前基线来自 `origin/main` 的真实页面，修改后来自本 PR，同 fixture、同视口、同角色。
