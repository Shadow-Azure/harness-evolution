# 自进化运行列表紧凑列表生产实现

[English](bugfix-evolution-run-compact-list-impl.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-106
milestone: bugfix
depends:
  - bugfix-103
priority: P2
status: in-progress
scope:
  - .agents/flow/issues/bugfix-evolution-run-compact-list-impl*
  - .agents/notes/**
  - apps/api/app/api/evolution_workspace.py
  - apps/api/app/service/evolution/runs.py
  - apps/api/tests/**
  - packages/contracts/**
  - apps/web/src/api/evolutionRuns*
  - apps/web/src/composables/useEvolutionRuns*
  - apps/web/src/pages/evolution/**
  - apps/web/src/pages/shell-pages.test.ts
  - apps/web/src/test/server.ts
  - tests/e2e/**
  - plans/fullstack-design/**
  - plans/ui-prototype-v2/**
adr:
  - ../../notes/proposed/feature/2026-12-04-evolution-run-compact-list-impl.md
github:
  number: 789
  url: https://github.com/Shadow-Azure/harness-evolution/issues/789
```

## 背景

#757 只交付了原型、前后截图、设计说明与 Agent Note，生产 `pages/evolution/Index.vue` 仍然是「正在执行」与「历史记录」两组约 150px 的运行卡片：没有统一时间轴，也没有按状态、对象、时间或策略缩小范围的入口。运行数到十几条时，确认某次运行状态或找某个对象的历史运行只能在两组之间滚动。V2 原型已经给出单列表、四类筛选、10 条/页与约 80px 紧凑行的完整设计，本 issue 把该设计落到生产页面与运行列表接口。

## 目标

- 合并进行中与历史运行为一个列表，按创建时间倒序，默认每页 10 条，不再渲染分组标题。
- 列表头提供创建时间范围、状态、对象、策略四个筛选项与「重置」；任一筛选变化回到第 1 页；底部显示总数、页码与上一页/下一页；无命中显示空态。
- 行内保留标题、状态徽标、开始时间、对象 chip、对象数、bad case 时间段、工作空间、潜在策略、缓存开关、六项统计、进度/终评、暂停/继续；单条约 80px，标题单行省略并用 `title` 保留全文。
- 工作空间运行列表接口承接 `from` / `to` / `status` / `object` / `policy` / `page` / `pageSize` 参数，返回 `items`、`total`、`page`、`pageSize` 与可筛选对象名 `objects`；旧 `/api/evolution/runs` 的 `running` / `history` 形状保持不变，避免破坏既有调用方。
- 行为边界不变：运行详情、启动向导、归因、聚类、评测与暂停/继续状态机不重写，只改列表的读取与呈现。

## 设计依据

- [08 §8 自进化列表页](../../../plans/fullstack-design/08-frontend-implementation.md#8-自进化列表页pagesevolutionindexvue)：现有组件树、空态与页级滚动；本 issue 把分组卡片替换为单列表 + 筛选 + 分页。
- [05 §3.5 自进化运行](../../../plans/fullstack-design/05-api-design.md#35-自进化运行)：`RunCard` 字段与 `policy` / `cacheEnabled` 口径；本 issue 新增列表分页响应。
- [V2 设计说明 §7.6 自进化运行列表](../../../plans/ui-prototype-v2/design-v2.md#76-自进化运行列表)：单列表、四类筛选、10 条/页与紧凑行结构。
- [交互原型 `plans/ui-prototype-v2/harness-evolution.html`](../../../plans/ui-prototype-v2/harness-evolution.html)：`evRenderList`、`evRunCard` 与筛选/分页交互是生产实现的视觉与行为基线。
- [issue #757](https://github.com/Shadow-Azure/harness-evolution/issues/757)：已交付的原型、证据脚本与前后截图。
- [Agent Note](../../notes/proposed/feature/2026-12-04-evolution-run-compact-list-impl.md)：生产实现的范围、状态映射与客户端/服务端分页取舍。

## 实现内容

- `EvolutionRunPage` 契约：`items: RunCard[]`、`total: int`、`page: int`、`pageSize: int`、`objects: string[]`；`pageSize` 默认 10、允许 1..50。
- `GET /api/workspaces/{wid}/evolution/runs` 增加查询参数：`from` / `to`（自然日闭区间）、`status`（`active | paused | done | failed | all`）、`object`（成员名，多对象命中任一）、`policy`（`default | custom | all`）、`page`、`pageSize`。
- `EvolutionRunService.list_page`：读取工作空间内运行、投影为卡片、按 `createdAt` 倒序；状态映射为「正在执行（含准备中/运行中/已阻塞）」「已暂停」「已完成（含已中断）」「失败」；对象取运行快照成员名；策略取 `policy.preset`；筛选后计算 `total` 与去重对象名，再按页切片；越界页收敛到最后一页。
- 旧 `GET /api/evolution/runs` 继续返回 `EvolutionRunList` 的 `running` / `history`，服务层的 `list()` 不改签名；工作空间页面使用新分页响应。
- 前端 `Index.vue` 持有筛选与页码状态，`useEvolutionRuns` 把条件拼进 query key 并请求工作空间接口；新增 `RunList.vue`（列表卡、筛选头、分页足）与 `RunRow.vue`（紧凑行、状态徽标、错误 tooltip、暂停/继续），删除列表对 `RunGroup` / `RunCard` 的使用。
- 行内保持原卡片的全部信息与交互：点击进入详情；失败/中断的错误摘要用 tooltip；暂停/继续调用 `RunControl`，不触发行跳转。
- 筛选栏在对象下拉中使用接口返回的 `objects`；任一筛选变化把 `page` 重置为 1；「重置」恢复全部默认值；空态提供重置入口。
- 更新 `plans/fullstack-design/05-api-design.md` 与 `08-frontend-implementation.md` 的生产口径；`plans/ui-prototype-v2/design-v2.md` 补「生产由工作空间运行列表接口承接」一句；新增 Agent Note。
- 测试覆盖：服务层筛选/分页/状态映射、工作空间 API 查询参数、页面筛选与翻页、行交互、空态与旧接口兼容；E2E 覆盖合并列表、筛选、重置、翻页、暂停/继续、失败 tooltip 与窄视口无横向溢出。

## 实施步骤

1. 在 `apps/api/app/service/evolution/runs.py` 增加分页/筛选投影与 `EvolutionRunPage`，在工作空间路由暴露查询参数；补服务与 API 测试。
2. 运行 `pnpm contract:generate` 更新 OpenAPI 与生成类型，确认旧 `EvolutionRunList` 形状不变。
3. 改造 `apps/web/src/api/evolutionRuns.ts`、`useEvolutionRuns.ts` 与 `pages/evolution/Index.vue`，新增 `RunList.vue` / `RunRow.vue`，保留启动向导与 focus case 行为。
4. 更新 Web 单测、页面测试与 E2E；删除仅服务旧分组列表的组件测试。
5. 更新设计文档与 Agent Note；用同一组 fixture 截取修改前/修改后真实页面截图，并与原型同视口对照。
6. 跑聚焦门禁、类型检查、契约检查与文档门禁，处理 CI。

## 依赖与交付边界

- 依赖：bugfix-103（#757 原型、设计说明与证据脚本，已 done）。
- 交付：分页/筛选接口与契约、紧凑列表 UI、筛选与分页交互、测试、设计文档、Agent Note 与真实页面截图。
- 不删旧 `/api/evolution/runs`，不改 `RunDetail` / `LaunchWizard` / 归因/聚类/评测/控制状态机，不改数据库 schema，不做移动端专用交互重排。

## 独立验证

```sh
pnpm test:api -- tests/m5-04-run-list tests/m7-07-evolution-workspace-scope
pnpm test:web -- evolution
pnpm lint:web
pnpm typecheck:web
pnpm typecheck:api
pnpm lint:api
pnpm contract:check
pnpm verify:flow
pnpm verify:flow -- --diff origin/main
pnpm verify:docs
```

- 服务/API：`GET /api/workspaces/{wid}/evolution/runs?status=done&page=1&pageSize=10` 只返回终态运行，`total` 为筛选后总数；`object=Explore` 命中多对象运行的任一成员；`from/to` 为闭区间；越界页收敛。
- 页面：默认第一页 10 行、无分组标题；状态/对象/策略筛选与时间范围组合取交集；任一筛选后回第 1 页；重置恢复 10 行；无命中显示空态；行点击、暂停/继续与失败 tooltip 正常。
- 旧接口：`GET /api/evolution/runs` 仍返回 `running` / `history`，既有调用方与测试不回归。
- 视觉：修改前/修改后为同一组 fixture、同一 1440×1100 视口、同一 `admin` 角色；修改后与原型同视口对照，页面无 console error。

## 验收标准

- 进行中与历史在同一列表，无分组标题；按创建时间倒序，每页 10 条；底部有总数、页码与上一页/下一页。
- 创建时间、状态、对象、策略四类筛选与重置可用，组合取交集，筛选后回第 1 页，无命中显示空态。
- 行内保留全部字段，单条约 80px；运行中显示进度，已完成显示终评，失败行不塌陷且错误摘要可见。
- 工作空间接口返回 `items/total/page/pageSize/objects`，参数校验与越界页行为稳定；旧 `/api/evolution/runs` 不变。
- Web/API 测试、类型检查、lint、契约与文档门禁通过；E2E 覆盖核心交互且无 console error。
- PR 描述包含修改前/修改后真实页面截图与原型对照，截图不提交到仓库。

## 门禁与 CI

- API：`pnpm lint:api`、`pnpm typecheck:api`、`pnpm test:api -- tests/m5-04-run-list tests/m7-07-evolution-workspace-scope`、契约生成/检查。
- Web：`pnpm lint:web`、`pnpm typecheck:web`、`pnpm test:web -- evolution`。
- E2E：`pnpm test:e2e -- --pattern m5-run-list`（或 CI 对应分片）。
- 流程与文档：`pnpm verify:flow`、`pnpm verify:flow -- --diff origin/main`、`pnpm verify:docs`；提交与 PR 标题含 `(#N)`。
- 证据：修改前基线来自 `origin/main` 的真实页面，修改后来自本 PR；截图作为 PR 附件，不进入仓库。

## 非目标

- 不改运行详情、七步 stepper、执行日志、启动向导、进化对象配置与归因反馈。
- 不改潜在匹配、聚类、评测、patch 生成与运行控制状态机。
- 不新增数据库列或迁移，不重算历史运行。
- 不移除旧 `/api/evolution/runs` 或旧分组组件之外的其他兼容接口。
- 不做移动端专用交互重排；只保证窄视口下筛选可换行且无横向溢出。
