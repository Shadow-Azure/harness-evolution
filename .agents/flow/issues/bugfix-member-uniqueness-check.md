This is by an automated agent, not a human.

# 确认进化对象成员唯一性检查，并让跨配置冲突可定位

[English](bugfix-member-uniqueness-check.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-94
milestone: bugfix
depends:
  - bugfix-68
priority: P2
status: ready
scope:
  - apps/web/src/pages/evolution/targets/**
  - plans/fullstack-design/18-multi-member-evolution-target.md
  - .agents/**
adr: []
github:
  number: 746
  url: https://github.com/Shadow-Azure/harness-evolution/issues/746
```

## 背景

### 现象

在「进化对象配置 → 新增进化对象」里把 `agent:code-generator` 和 `skill:codespec-subagent-driven-development` 填成同一条配置的两个成员，提交时两个成员行都报「该成员已属于另一条配置」，无法保存；这两个对象此时已经各自属于左侧的一条单成员配置。提问是：为什么同一成员不能出现在两条配置里，这个检查还有没有意义。

### 现有检查是两层

- 同一配置内重复：`_normalize_write` 按 `(objectType, objectName)` 去重，命中返回 422 `member_duplicated` 并定位到 `members[i].objectName`（`apps/api/app/service/evolution/targets.py:498-510`）；成员表另有 `uq_evolution_target_members_target_object`（`apps/api/app/db/models/domain.py:604-609`）。
- 跨配置归属：`EvolutionTargetService._ensure_members_free` 逐成员按工作空间查 `find_all`，发现对象属于别的配置就返回 409 `MEMBER_ALREADY_CONFIGURED`，details 带 `field`、`member` 和 `targetId`（`apps/api/app/service/evolution/targets.py:809-836`）；最终保证是成员表的 `uq_evolution_target_members_workspace_object`（`apps/api/app/db/models/domain.py:611-616`），并发写入由 `_member_conflict()` 兜底（`apps/api/app/service/evolution/targets.py:840-847`）。

### 为什么存在

这不是迁移顺手留下的校验，而是对象身份模型的直接结果：bad case 只按 `(workspace_id, object_type, object_name)` 归属对象，配置本身则要由对象反查。m28 的设计把「同一成员只能属于一条配置」列为两条硬约束之一，理由是否则 bad case 与归因报告会歧义。

### 必要性判断

不是没有意义：同一对象如果同时属于两条配置，所有「按对象找配置」的入口都会失去唯一答案。

- 旧版按 `targetType/targetName` 启动、探针和潜在预览仍然存在：`EvolutionTargetService.enabled_config` 遇到多条启用配置时，默认空间取其中一行、其他空间返回 409 `TARGET_NOT_CONFIGURED`，仓储层的 `find` 则静默取第一条（`apps/api/app/service/evolution/targets.py:742-783`、`apps/api/app/db/crud/evolution_targets.py:327-340`）；调用点包括 `apps/api/app/api/evolution_launch.py:60`、`apps/api/app/api/evolution_runs.py:195`、`apps/api/app/service/evolution/potential.py:1341`、`apps/api/app/service/evolution/probe_query.py:295`。
- 绑定归因按配置一批执行，成员快照是 `members[]`，每个 case 用自身对象或所属成员生成报告（`apps/api/app/service/evolution/attribution.py:757-768`）；同一 case 属于两条配置会被重复归因、重复进入候选、重复进化。
- run 的成员快照按 `UNIQUE (run_id, object_type, object_name)` 标识对象（`apps/api/app/db/models/evolution.py:165-180`），同一 run 内成员对象必须唯一；跨配置放开后，这条身份口径在配置层反而被打破。

所以放宽约束不是删掉一个 `if`：要么把对象身份收窄到配置，连 bad case 归属、启动解析、归因与总览统计一起改；要么引入主配置或优先级规则。两者都是设计变更，不属于这个 bug 的范围。

### 交互缺口

检查本身是对的，问题在提示：服务端已经返回 `targetId`，但前端 `targetErrors.ts` 只解析 `field`、`reason`、`command`、`output`，把 `targetId` 丢掉，于是用户只看到「另一条配置」，不知道是哪条，也没有直接打开它的入口；现有建议「调整成员名称或先移除原配置」要求用户自己去找。这就是截图里「被拦下但无路可走」的体验。

## 目标

- 保留跨配置唯一约束与 409 语义，不改表、不改接口、不做迁移。
- 冲突时在成员行与汇总里显示所属配置的名称；能直接打开那条配置继续处理，找不到时回退现有文案。
- 成员区帮助文案说明「同一对象只能属于一条配置」以及「先移除或删除原配置」的重组路径。
- 上述行为有单测覆盖，回退与竞态路径不出现错误名称。

## 设计依据

- [18 §1.3 决策](../../../plans/fullstack-design/18-multi-member-evolution-target.md#13-决策)：同一成员只能属于一条配置，否则 bad case 与归因报告歧义。
- [18 §3.1 新表](../../../plans/fullstack-design/18-multi-member-evolution-target.md#31-新表)：成员表的 `(workspace_id, object_type, object_name)` 唯一索引。
- [Agent Note 同仓多成员作为一个进化对象](../../notes/implemented/architecture/2026-11-26-multi-member-target.md)：唯一约束、409 错误码与按成员归因的实现决策。
- [#640](https://github.com/Shadow-Azure/harness-evolution/issues/640)：引入成员表与跨配置唯一性校验的原始 issue。

## 实现内容

### 前端提示

- `TargetServerError` 增加可选的 `targetId`；`targetServerError` 从 `details.targetId` 解析，保留现有字段映射。
- `Index.vue` 用已加载的 `targets` 按 id 找到所属配置，把名称传给 `TargetFormDialog`；名称找不到（已删除、不可见或竞态路径）时保留「该成员已属于另一条配置」原文案。
- `TargetFormDialog` 在成员行错误与顶部汇总显示「该成员已属于配置《名称》」，并提供「打开该配置」动作：关闭新建弹窗、切换到编辑该配置；动作不可用时只显示名称。
- 成员区帮助文案补充唯一性说明与「先移除或删除原配置」的重组路径。

### 保持不变

- 后端 `_ensure_members_free` 的 409、`details` 形状与竞态兜底不变；同配置内 `member_duplicated` 的 422 不变。
- 不新增 API、字段或迁移；数据模型与唯一索引不动。

## 实施步骤

1. 扩展 `targetErrors.ts` 的解析与单测，覆盖有/无 `targetId`、未知 id 的回退。
2. 在 `Index.vue` 组装「成员冲突 → 所属配置」的视图数据，补 `Index.test.ts` 的渲染与打开动作断言。
3. 调整 `TargetFormDialog.vue` 的错误展示与帮助文案，补组件测试。
4. 运行前端测试、类型检查与 docs 门禁，按 UI 变更要求附 Before/After 截图。

## 依赖与交付边界

- 依赖：bugfix-68（#640），成员表、唯一索引与 409 错误码已落地。
- 只改 `apps/web/src/pages/evolution/targets/**` 与对应测试；后端、契约、迁移不动。
- 不实现配置合并或成员移动；如果产品结论是允许同一成员属于多条配置，另开设计 issue，先改对象身份、bad case 归属与启动解析的模型。

## 独立验证

```sh
pnpm --filter @harness/web exec vitest run src/pages/evolution/targets/targetErrors.test.ts src/pages/evolution/targets/Index.test.ts --coverage=false
pnpm typecheck:web
node scripts/verify-md-wrap.mjs
node scripts/verify-md-links.mjs
```

- 单测通过，且新增用例覆盖：`details.targetId` 被解析；所属配置存在时显示名称；不存在时回退原文案；打开动作切到编辑该配置。
- `typecheck:web` 与两个 md 门禁通过。

## 验收标准

- 复现截图场景：提交后成员行与汇总显示所属配置名称；点击「打开该配置」进入该配置的编辑态。
- 所属配置不可见、已删除或来自竞态兜底时，仍显示原文案且不出现错误名称。
- 409 与 422 的错误码、details 字段、唯一索引与 API 契约均未变化。
- 前端单测、类型检查与 lint 通过；PR 提供同场景的 Before/After 截图（截图只留在 PR，不提交进仓库）。

## 门禁与 CI

- `pnpm test:web`、`pnpm typecheck:web`、`pnpm lint:web`。
- `pnpm lint:docs` 与文档门禁；实现 PR 的 UI 变更附 Before/After 证据。
- 实现 PR 的提交与 PR 标题引用本 issue（`(#NNN)`），diff 落在 scope 内。

## 非目标

- 不删除或放宽跨配置唯一约束；不允许同一成员属于多条配置。
- 不新增或修改表、迁移、索引、API 契约或错误码。
- 不做配置合并、成员移动或一键重组；需要时另开设计 issue。
- 不改同配置内重复校验、bad case 归属或历史数据。
