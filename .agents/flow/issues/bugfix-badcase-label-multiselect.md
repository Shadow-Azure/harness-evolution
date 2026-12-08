# Badcase 类型改为数据库标签多选下拉

[English](bugfix-badcase-label-multiselect.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-127
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/**
  - apps/web/**
  - packages/contracts/**
  - plans/**
  - tests/**
  - .agents/**
adr: []
github:
  number: 866
  url: https://github.com/Shadow-Azure/harness-evolution/issues/866
```

## 背景

2026-12-08 提出人诉求：在空间管理「Badcase 类型」选择 label 时，希望有一个多选的下拉框，下拉框的选项是当前数据库中能拿到的 bad case 标签；提出人截图为生产页面现状——「已配置 label」chips 下方是一个「输入 label」自由文本框加「添加」按钮。

现状把 label 配置当成纯手工输入：配置人需要自己知道公共仓库里有哪些 label，拼写错误或大小写不一致会静默产生一条永不命中的规则；数据库中公共 badcase 的 `catalog_label` 集合没有只读出口，前端无从展示可选范围。交互语言已有先例：[#723](https://github.com/Shadow-Azure/harness-evolution/issues/723) 在候选规则弹窗引入了「标签」下拉多选（搜索、全选/清空、逐项取消、限高滚动、选项带计数）。

提出人同日二次确认设计形态：顶部输入要做成一个搜索框，输入即实时过滤下方的多选勾选列表——即「常驻搜索框 + 下方多选框」的组合框，而不是「按钮触发后再在菜单里搜索」。V2 原型（`plans/ui-prototype-v2/harness-evolution.html`）已按该形态完成修改，本 issue 同时携带原型修改前后截图与最终设计方案；生产实现随后对齐。

## 目标

- V2 原型「Badcase 类型」的添加入口从「输入 label + 添加」改为「常驻搜索框 + 下方多选列表」的组合框：选项为数据库公共 badcase 已有 label 的去重集合，每项展示该 label 的公共 case 数。
- 点击或聚焦搜索框即在下方展开多选列表，输入实时过滤选项；支持逐项勾选、全选（只追加当前过滤可见项）、清空；勾选与取消即时写入草稿 chips，与 chips 上的逐项移除等价；页脚常显「已选 N / M · 标签来自公共 badcase 仓库」；点击外部区域或 Esc 收起。
- 移除自由文本输入入口；保存流程保持不变：仍是完整集合原子替换（`PUT /api/workspaces/{wid}/bad-case-labels`）并完成历史重算。
- 生产实现新增只读 options 端点与契约，前端 `BadCaseLabelsTab.vue` 按同一交互接入。

## 设计依据

- [17 §6 API](../../../plans/fullstack-design/17-workspace-bad-case-label-routing.md)：既有 GET/PUT bad-case-labels 契约；本 issue 新增 `GET /api/workspaces/{wid}/bad-case-labels/options` 只读端点，契约见同章。
- [17 §7 空间管理 UI](../../../plans/fullstack-design/17-workspace-bad-case-label-routing.md)：本 issue 已随原型修改同步该节线框与交互描述，「常驻搜索框 + 下方多选列表」是新的 UI 权威。
- [design-v2 §5.3](../../../plans/ui-prototype-v2/design-v2.md)：#723 候选规则标签下拉多选的交互先例（搜索 / 全选/清空 / 逐项取消 / 限高滚动 / 计数），本下拉沿用同一语言。
- [`bad_cases.catalog_label`](../../../plans/fullstack-design/06-database-design.md)：公共目录同步从 `meta_data.label` 验证后提取的查询投影，是 options 集合的数据源；不新建 label 字典表。

## 原型修改前后对照

同一 1500×900 CSS、2× clip、浅色主题；原型为打桩数据（8 个演示 label、`ws-harness` 预配 `code-review` 与 `tool-use`）。修改前为 main 原型的自由文本输入 + 添加按钮；修改后为「常驻搜索框 + 下方多选列表」：点击或聚焦搜索框展开列表，输入 `a` 即实时过滤出 4 个匹配项。

| 修改前 · 输入 label + 添加 | 修改后 · 搜索框（未展开） | 修改后 · 聚焦展开多选列表 | 修改后 · 输入 `a` 实时过滤 |
| --- | --- | --- | --- |
| [![修改前：自由文本输入加添加按钮](https://github.com/Shadow-Azure/harness-evolution/releases/download/badcase-label-multiselect-prototype-20261208/before-badcase-labels-tab.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/badcase-label-multiselect-prototype-20261208/before-badcase-labels-tab.png) | [![修改后：常驻搜索框未展开](https://github.com/Shadow-Azure/harness-evolution/releases/download/badcase-label-multiselect-prototype-20261208/after-badcase-labels-tab.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/badcase-label-multiselect-prototype-20261208/after-badcase-labels-tab.png) | [![修改后：聚焦搜索框展开多选列表](https://github.com/Shadow-Azure/harness-evolution/releases/download/badcase-label-multiselect-prototype-20261208/open-badcase-labels-tab.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/badcase-label-multiselect-prototype-20261208/open-badcase-labels-tab.png) | [![修改后：输入 a 实时过滤出 4 个匹配项](https://github.com/Shadow-Azure/harness-evolution/releases/download/badcase-label-multiselect-prototype-20261208/filtered-badcase-labels-tab.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/badcase-label-multiselect-prototype-20261208/filtered-badcase-labels-tab.png) |

V2 原型修改点：新增 `V2_CATALOG_LABELS` 打桩（生产由 options 端点返回）与 `v2LabelPicker` 渲染——顶部为常驻搜索框，菜单只含勾选列表与页脚（已选 N / M · 标签来自公共 badcase 仓库 + 全选/清空）；点击/聚焦搜索框展开列表，输入就地实时过滤（含「没有匹配的标签」空态），勾选改草稿并回焦搜索框，「全选」只追加当前过滤可见项，「清空」清空全部草稿，点击外部区域或 Esc 收起；`plans/ui-prototype-v2/evidence/badcase-label-multiselect/capture.mjs` 产出上述四张截图，`smoke.mjs` 冒烟勾选/搜索过滤/空态/过滤全选/清空/外点与 Esc 收起/保存全链路。设计文档 [17 §7](../../../plans/fullstack-design/17-workspace-bad-case-label-routing.md) 已同步新线框。

## 实现内容

1. 契约与 API：`packages/contracts` 新增 `GET /api/workspaces/{wid}/bad-case-labels/options` 响应（`items: { label, count }[]`，按 label 字典序）；`apps/api` 在空间 bad-case-labels 路由旁新增只读端点，空间成员可读，查询 `bad_cases.catalog_label` 去重并统计公共 case 数；改接口后运行 `pnpm contract:generate`。
2. 前端：`apps/web/src/api/workspaces.ts` 增加 options 查询与 `queryKeys` 键；`BadCaseLabelsTab.vue` 用「常驻搜索框 + 下方多选列表」替换自由文本输入——点击/聚焦展开，输入实时过滤，选项来自 options query，含逐项勾选、过滤可见全选/清空与页脚计数；勾选写入现有 draft，保存仍走既有 PUT 流。
3. 测试：API 测试覆盖权限（成员可读、非成员 403/404）、去重字典序、count 口径、空库返回空列表；web 组件测试覆盖选项渲染、勾选联动 chips 与 dirty、清空、只读角色不渲染下拉与保存按钮。
4. 文档与流程：17 §6/§7/§8 已随本 issue 原型 PR 更新；实现 PR 补 Agent Note 记录“options 实时查询、不建字典表”的决策。

## 实施步骤

1. 先写契约与 API 测试：options 权限、排序、去重与计数；实现端点并 `pnpm contract:generate`。
2. 前端接入 options query，改造 `BadCaseLabelsTab.vue` 为多选下拉，更新组件测试。
3. 对照原型截图与 17 §7 验收交互；跑门禁（contract:check、lint/typecheck、相关测试）。
4. 新增 Agent Note，提交 PR（标题带本 issue 编号）。

## 依赖与交付边界

- 依赖：无阻塞依赖；label 路由（17）已上线，`bad_cases.catalog_label` 与关联表已存在。
- 交付边界：契约生成物、API 端点与测试、`BadCaseLabelsTab.vue` 与 API client/queryKeys、V2 原型与证据脚本（已完成）、设计文档 17、流程三件套与 Agent Note。截图走 release 资产，不入库。
- 非目标：不改 PUT 保存契约、保存事务与历史重算；不建持久 label 字典或独立标签管理页；不在下拉中提供自由新建 label；不做 options 分页或虚拟滚动。

## 独立验证

```sh
pnpm contract:generate && pnpm contract:check
pnpm lint:api && pnpm typecheck:api
pnpm test:api -- tests/workspaces
pnpm --filter @harness/web exec vitest run src/pages/workspaces/components/BadCaseLabelsTab.test.ts
pnpm typecheck:web && pnpm lint:web
pnpm verify:flow && pnpm lint:docs
node plans/ui-prototype-v2/evidence/badcase-label-multiselect/smoke.mjs plans/ui-prototype-v2/harness-evolution.html
```

- fixtures:seed 后 `GET /api/workspaces/{wid}/bad-case-labels/options` 返回 fixtures 中出现的公共 label 去重集合；`PUT` 保存规则前后 options 不变（options 只读公共事实，不读规则表）。
- 原型冒烟输出 `SMOKE OK`：勾选即加 chip、搜索过滤（含无匹配空态）、全选 8 项、过滤后全选只追加可见项、清空回空态、外部点击与 Esc 收起、保存出现「Badcase 类型已保存，历史数据已重新划分」且收起列表。

## 验收标准

- 空间管理 → Badcase 类型：管理员看到常驻「搜索标签」框；点击或聚焦即在下方展开多选列表，选项为数据库公共 label 的字典序集合，每项带公共 case 数；输入实时过滤，无匹配显示「没有匹配的标签」；逐项勾选、过滤可见全选、清空与 chips 移除即时联动并显示「有未保存更改」。
- 页面不再出现「输入 label」自由文本与「添加」按钮；viewer/member 只读，无搜索框与保存按钮。
- 保存配置仍走既有 PUT 契约，成功提示与历史重算行为不变；点击外部区域或 Esc 收起列表；勾选未保存时离开 Tab 丢弃草稿。
- options 端点权限、去重与计数正确，契约与生成类型一致；Before/After 截图同视口（本 issue 已附）。
- 相关单测、`pnpm contract:check`、`pnpm verify:flow`、`pnpm lint:docs` 全绿。

## 门禁与 CI

- CI `api-static`：`pnpm lint:api`、`pnpm typecheck:api`、`pnpm contract:check`（本 issue 改契约）。
- CI `unit-tests-api` / `api-coverage`：options 端点测试纳入 `pnpm test:api`，覆盖率不低于阈值。
- CI web：`pnpm typecheck:web`、`pnpm lint:web` 与 `BadCaseLabelsTab` 组件测试。
- CI `docs-flow`：`pnpm test:gates`、`pnpm verify:docs`、`pnpm verify:flow --diff`；双语三件套用 `pnpm record:i18n` 重录。

## 非目标

- 不改 `PUT /api/workspaces/{wid}/bad-case-labels` 契约、保存事务与历史重算语义。
- 不建持久 label 字典表或标签管理页；options 永远实时来自 `bad_cases.catalog_label`。
- 不在下拉中提供“新建 label”的自由输入；数据库没有的 label 不出现在选项里。
- 不做 options 分页、虚拟滚动或跨空间标签对比。
