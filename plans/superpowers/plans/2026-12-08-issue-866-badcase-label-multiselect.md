# Badcase 类型改为数据库标签多选下拉实现计划（#866）

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 空间管理「Badcase 类型」的 label 添加入口从「输入 label + 添加」自由文本改为「常驻搜索框 + 下方多选列表」组合框；选项来自数据库公共 badcase `catalog_label` 的去重集合（新只读 options 端点），保存流程与历史重算保持不变。

**Architecture:** 后端在既有 `bad-case-labels` 路由旁新增 `GET /api/workspaces/{wid}/bad-case-labels/options`：路由只做 HTTP 编排（沿用 `require_workspace_role("viewer")` 与 `access.workspace_id`），业务规则在 `WorkspaceBadCaseLabelService.options()`，数据访问在 `WorkspaceBadCaseLabelRepository.options()`（`SELECT catalog_label, COUNT(*) … WHERE catalog_label IS NOT NULL GROUP BY catalog_label ORDER BY catalog_label`，SQLite/MySQL 通用，不在 SQL 中解析 JSON）。契约经 FastAPI OpenAPI 生成到 `packages/contracts`。前端 `BadCaseLabelsTab.vue` 手写组合框替换自由文本输入：点击/聚焦展开、输入实时过滤（大小写不敏感子串）、逐项勾选、过滤可见全选、清空、页脚计数、外点/Esc 收起；勾选写既有 draft，chips、dirty 跟踪与 PUT 保存流不变；viewer/member 保留只读门控。

**Tech Stack:** FastAPI + SQLAlchemy Core（async）+ Pydantic v2（camelCase 契约）+ openapi-typescript 生成类型 + Vue 3 `<script setup>` + @tanstack/vue-query + msw + Vitest/jsdom + Element Plus 仅保留既有 ElMessage。

**Spec:** `.agents/flow/issues/bugfix-badcase-label-multiselect.md`（GitHub #866，flow id bugfix-127）。

## Global Constraints

- 不改 `PUT /api/workspaces/{wid}/bad-case-labels` 契约、保存事务与历史重算语义；`GET` 响应字段不变。
- 不建持久 label 字典表；options 永远实时查询 `bad_cases.catalog_label`，不做分页/虚拟滚动。
- 不在下拉中提供自由新建 label；数据库没有的 label 不出现在选项里；移除「输入 label」「添加」入口。
- `packages/contracts/openapi.json` 与生成类型只由 `pnpm contract:generate` 产出，禁止手改。
- 分层：路由在 `apps/api/app/api/`，业务规则在 `service/`，存储在 `db/crud/` repository 之后。
- UI 视觉以原型 `plans/ui-prototype-v2/harness-evolution.html` 的 `.label-picker/.label-search/.label-menu/.label-options/.label-opt/.label-foot`（1418–1460 行）与 17 §7 线框为准，使用应用既有 design token。
- 保存成功提示「Badcase 类型已保存，历史数据已重新划分」不变；离开 Tab 丢弃草稿。
- 人工合并；agent 不 push、不建 PR。资源采购：无需外部资源（本地 SQLite/MySQL/浏览器即可）。

## Review Focus

- options 端点权限与既有 `GET /{wid}/bad-case-labels` 完全一致：成员（viewer/member/space_admin）可读；非成员 404 `WORKSPACE_NOT_FOUND`、未认证 401；`access.workspace_id` 来自同一 dependency。
- 排序与计数口径：`label` 字典序升序（fixture 用小写 ASCII，SQLite/MySQL 不分叉）；`count` 是携带该 `catalog_label` 的公共 case 数；NULL 不出现；空库返回 `{"items": []}`。
- 组合框交互逐条对齐原型：点击或聚焦展开；展开时输入保持焦点；勾选后重渲染并回焦输入框，不破坏输入中的文本；过滤命中子串大小写不敏感；无匹配显示「没有匹配的标签」（toggle 显示而非卸载列表）；「全选」只追加当前过滤可见项的并集；「清空」清空全部草稿；点击 picker 外部或 Esc 收起。
- draft 中存在但 options 里没有的 label（保存后公共仓库下架/改 label）不能破坏渲染——chips 仍从 draft 渲染，页脚 M 是 options 总数。
- viewer/member 不渲染搜索框、面板与保存按钮；`data-testid='save-bad-case-labels'`、`no-bad-case-labels` 等既有测试锚点保持可用。
- 契约生成物与 API 实际 OpenAPI 一致（`contract:check` 绿）。

## 交互问题的设计答案

| 问题 | 答案来源 | 决定 |
|---|---|---|
| options 响应结构？ | 17 §6「`GET /api/workspaces/{wid}/bad-case-labels/options`」 | `{ "items": [{ "label": "api-regression", "count": 41 }, …] }`；`items` 按 label 字典序；不分页 |
| options 权限？ | 17 §6 + 既有 `apps/api/app/api/workspaces.py` L121–135 | `require_workspace_role("viewer")`（viewer/member/space_admin 可读，全局 admin 通行），非成员与既有 GET 同样 404/403 |
| 计数怎么算？ | 17 §6 + `.agents/flow` 背景「每项展示该 label 的公共 case 数」 | `SELECT catalog_label, COUNT(*) FROM bad_cases WHERE catalog_label IS NOT NULL GROUP BY catalog_label ORDER BY catalog_label`；不解析 JSON，SQLite/MySQL 同构 |
| 交互形态？ | `.agents/flow` 目标第 2 条 + 17 §7 线框 + 原型 L8950–8962 | 「常驻搜索框 + 下方多选列表」：点击或聚焦展开，输入实时过滤，勾选/全选/清空/页脚计数，外点或 Esc 收起 |
| 搜索框与面板样式？ | 原型 CSS L1418–1460（`.label-search` 12px、`.label-menu` 圆角 8px 阴影、`.label-options` max-height 168px、`.label-opt` mono 11px、`.label-count` 9.5px、`.label-foot` 9.5px） | 生产 scoped CSS 逐条对齐，颜色/边框/字号全部走既有 token（`--border`、`--blue`、`--text-faint`、`--mono`、`--bg-card` 等） |
| 过滤规则？ | 原型 L8951–8952、L9427–9439 | 客户端大小写不敏感子串匹配 `option.label.includes(query.trim().toLowerCase())`；无匹配显示「没有匹配的标签」 |
| 「全选」语义？ | 原型 L9317–9326 | 只把当前过滤可见项并入草稿（union + sort），不覆盖草稿中已有而当前不可见的 label |
| 「清空」语义？ | 原型 L9327–9334 | `draft = []`，即 PUT 保存后显式清空全部规则 |
| 勾选怎么写草稿？ | 原型 L9414–9422 | checked 追加并整体排序，unchecked 移除；与 chips 逐项移除等价，dirty 跟踪不变 |
| 展开时机与收起？ | 原型 L9451–9480（focusin/click 展开，L9457 外点收起，L9481–9487 Esc 收起并清 query） | click 或 focus 展开；`focusout` 判定目标不在 picker 内即收起（含外点）；Escape 收起并清空搜索词 |
| 勾选后焦点？ | 原型 L9420、L9324、L9332 | 变更后 `nextTick` 回焦搜索输入；caret 保持为原型 nicety，不回退输入中的文本 |
| 页脚文案？ | 原型 L8960 + 17 §7 | 「已选 N / M · 标签来自公共 badcase 仓库」（N=draft 长度，M=options 总数）+ 右侧「全选」「清空」 |
| 保存流程？ | 17 §6 PUT + 既有组件 | 不变：完整集合原子替换 `PUT /api/workspaces/{wid}/bad-case-labels`，成功 toast「Badcase 类型已保存，历史数据已重新划分」 |
| 只读角色？ | 17 §7「viewer/member 可查看但不能编辑」 | 不渲染 picker/面板/保存按钮，chips 无移除按钮 |
| 测试锚点？ | 既有 `BadCaseLabelsTab.test.ts` + 本计划 | 保留 `save-bad-case-labels`、`no-bad-case-labels`；新增 `badcase-label-search`、`badcase-label-options`、`badcase-label-option`、`badcase-label-select-all`、`badcase-label-clear`、`badcase-label-footer` |
| Agent Note？ | `.agents/notes/README.md` | `implemented/bug-fix/2026-12-08-badcase-label-options.md` 三件套 + `record:i18n` |
| 资源采购？ | 无外部依赖 | 无需外部资源（本地 SQLite/MySQL/浏览器即可） |
| 合并方式？ | 交付规则 | 人合并；agent 不 push、不建 PR |

## File Structure

- 改 `apps/api/app/service/workspaces/schemas.py`：新增 `WorkspaceBadCaseLabelOption`、`WorkspaceBadCaseLabelOptions`（camelCase 契约模型）。
- 改 `apps/api/app/db/crud/workspace_bad_case_labels.py`：新增 `options()` 聚合查询与 `WorkspaceBadCaseLabelOptionRecord`。
- 改 `apps/api/app/service/workspaces/bad_case_labels.py`：新增 `options()` 方法。
- 改 `apps/api/app/api/workspaces.py`：新增只读路由 `GET /{wid}/bad-case-labels/options`。
- 生成 `packages/contracts/openapi.json` + `packages/contracts/src/generated/api.d.ts`（`pnpm contract:generate`）；`packages/contracts/src/workspaces.ts` 增加稳定再导出。
- 改 `apps/web/src/api/workspaces.ts`：新增 `listWorkspaceBadCaseLabelOptions()`。
- 改 `apps/web/src/api/queryKeys.ts`：新增 `adminBadCaseLabelOptions`。
- 改 `apps/web/src/composables/useWorkspaces.ts`：新增 `useWorkspaceBadCaseLabelOptions()`。
- 改 `apps/web/src/pages/workspaces/components/BadCaseLabelsTab.vue`：自由文本输入替换为搜索组合框。
- 改 `apps/web/src/pages/workspaces/components/BadCaseLabelsTab.test.ts`：msw mock options 端点并覆盖新交互。
- 新增 API 测试：`apps/api/tests/workspaces/test_bad_case_labels_options_api.py`；改 `apps/api/tests/workspaces/test_bad_case_labels_service.py` 补 service 级覆盖。
- 改 `.agents/flow/issues/bugfix-badcase-label-multiselect.md` + `.en.md`：`status: ready` → `in-progress`。
- 新增 `.agents/notes/implemented/bug-fix/2026-12-08-badcase-label-options.md` 三件套。
- 新增本计划 `plans/superpowers/plans/2026-12-08-issue-866-badcase-label-multiselect.md`。

### Task 1: 契约模型 + repository + service + 路由

**Files:**
- Modify: `apps/api/app/service/workspaces/schemas.py`、`apps/api/app/db/crud/workspace_bad_case_labels.py`、`apps/api/app/service/workspaces/bad_case_labels.py`、`apps/api/app/api/workspaces.py`

**Interfaces:**
- `GET /api/workspaces/{wid}/bad-case-labels/options` → `200 {"items": [{"label": str, "count": int}, …]}`
- `WorkspaceBadCaseLabelService.options(workspace_id: str) -> WorkspaceBadCaseLabelOptions`
- `WorkspaceBadCaseLabelRepository.options() -> tuple[WorkspaceBadCaseLabelOptionRecord, …]`（不按空间过滤：公共 label 集合是全局事实）

- [ ] **Step 1: 写失败 API 测试**：成员可读；非成员 404 `WORKSPACE_NOT_FOUND`；排序字典序；去重；count 正确（含重复与 NULL）；空库 `{"items": []}`；PUT 保存前后 options 不变。
- [ ] **Step 2: 实现模型与查询**：schemas 新增两个 camelCase 模型；repository 聚合查询（`func.count` + `GROUP BY` + `ORDER BY`，`IS NOT NULL`）；service 透传；路由挂到既有 `bad-case-labels` 路由旁（viewer 依赖）。
- [ ] **Step 3: `pnpm contract:generate`，再 `pnpm contract:check`。**
- [ ] **Step 4: 跑** `pnpm test:api -- tests/workspaces`、`pnpm lint:api`、`pnpm typecheck:api`。
- [ ] **Step 5: Commit**: `feat(api): badcase label options endpoint (#866)`。

### Task 2: Web 数据层（fetcher + query key + composable）

**Files:**
- Modify: `apps/web/src/api/workspaces.ts`、`apps/web/src/api/queryKeys.ts`、`apps/web/src/composables/useWorkspaces.ts`

**Interfaces:**
- `listWorkspaceBadCaseLabelOptions(workspaceId): Promise<WorkspaceBadCaseLabelOptions>`
- `queryKeys.adminBadCaseLabelOptions(wid) = ["ws", wid, "admin", "bad-case-labels-options"]`
- `useWorkspaceBadCaseLabelOptions(workspaceId, enabled?)`（默认仅 canManage 时启用由调用方传入）

- [ ] **Step 1: 类型从 `@harness/contracts` 稳定再导出并接入 fetcher/composable；JSDoc 齐全。**
- [ ] **Step 2: `pnpm typecheck:web` 通过。**

### Task 3: BadCaseLabelsTab 组合框 + 组件测试

**Files:**
- Modify: `apps/web/src/pages/workspaces/components/BadCaseLabelsTab.vue`、`BadCaseLabelsTab.test.ts`

- [ ] **Step 1: 改写测试（失败先行）**：msw 增加 options handler；覆盖选项渲染带计数、点击/聚焦展开、输入过滤、勾选联动 chips 与 dirty、过滤后全选只加可见项、清空、空 options 优雅渲染、只读角色无搜索框、保存 PUT payload 不变。
- [ ] **Step 2: 实现 combobox**：结构/类名对齐原型（`label-picker/label-search/label-menu/label-options/label-opt/label-foot`），交互按 Review Focus 清单；draft 逻辑保留既有 `sameLabels`/watch/save 流。
- [ ] **Step 3: 跑** `pnpm --filter @harness/web exec vitest run src/pages/workspaces/components/BadCaseLabelsTab.test.ts`、`pnpm typecheck:web`、`pnpm lint:web`。
- [ ] **Step 4: Commit**: `feat(web): badcase type tab search combobox (#866)`（测试可并入或独立 `test(web): cover badcase label combobox (#866)`）。

### Task 4: 流程、Agent Note 与完整验证

**Files:**
- Modify: `.agents/flow/issues/bugfix-badcase-label-multiselect.md` + `.en.md`
- Create: `.agents/notes/implemented/bug-fix/2026-12-08-badcase-label-options.md` 三件套

- [ ] **Step 1: 两侧 fence `status: ready` → `in-progress`；`node scripts/verify-translation-pairing.mjs --write -- .agents/flow/issues/bugfix-badcase-label-multiselect.md`。**
- [ ] **Step 2: Agent Note**：Problem（自由输入产生永不命中的规则；无只读 label 源）、Decision（options 实时查询、不建字典表；手写搜索组合框；全选=过滤可见并集）、Alternatives（持久字典表、ElSelect multiple、保留自由文本）、Consequences（选项永远最新；库里没有的 label 选不到；量级无需分页）。`pnpm record:i18n -- <pair>`。
- [ ] **Step 3: 全量验证**：`pnpm contract:check`、`pnpm lint:api`、`pnpm typecheck:api`、`pnpm test:api -- tests/workspaces`、组件测试、`pnpm typecheck:web`、`pnpm lint:web`、`pnpm test:gates`、`pnpm verify:flow`、`pnpm lint:docs`。
- [ ] **Step 4: 本地冒烟**：`pnpm fixtures:seed` + 本地栈，admin 登录进空间管理 → Badcase 类型，对照原型交互与 17 §7。
- [ ] **Step 5: Commit**: `chore(flow): bugfix-127 in progress (#866)`、`docs(notes): record badcase label options decision (#866)`。

## Risks

- SQLite 与 MySQL 对非 ASCII 排序可能有差异；测试 fixture 全用小写 ASCII label，生产 label 由 label 契约约束为无空白字符串，字典序由 SQL `ORDER BY` 保证一致语义。
- jsdom 里 `focusin`/`focusout` 与真实浏览器行为可能有出入：组件用 `focus`/`blur` + `relatedTarget` 判定 picker 内焦点迁移，必要时以 `pointerdown` 外点收起兜底。
- 勾选触发重渲染会让输入框失焦；必须 `nextTick` 后回焦并保持 `inputValue` 不被清空（Esc 收起才清空 query，与原型一致）。
- msw `onUnhandledRequest: "error"`：每个挂载可管理角色的测试都要显式 mock options，否则测试误红。
- fixtures 若不含公共 `catalog_label`，冒烟时 options 为空属预期，UI 空态必须可渲染，不算缺陷。

## 验证基线

```sh
pnpm contract:generate && pnpm contract:check
pnpm lint:api && pnpm typecheck:api
pnpm test:api -- tests/workspaces
pnpm --filter @harness/web exec vitest run src/pages/workspaces/components/BadCaseLabelsTab.test.ts
pnpm typecheck:web && pnpm lint:web
pnpm test:gates
pnpm verify:flow
pnpm lint:docs
```

- 期望：options API 测试覆盖权限/排序/去重/计数/空库；组件测试覆盖展开、过滤、勾选、全选/清空、空态、只读与保存 payload；契约生成物一致；文档与流程门禁全绿。
- 冒烟：admin 打开 Badcase 类型 → 常驻搜索框，聚焦展开多选列表（选项带公共 N 条），输入实时过滤，全选/清空/页脚计数正确，保存走既有 PUT 并提示历史重算。
