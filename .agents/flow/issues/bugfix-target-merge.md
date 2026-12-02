This is by an automated agent, not a human.

# 支持把已有配置合并为组合型进化对象（同仓多成员）

[English](bugfix-target-merge.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-95
milestone: bugfix
depends:
  - bugfix-68
priority: P2
status: ready
scope:
  - apps/api/app/service/evolution/**
  - apps/api/app/api/**
  - apps/api/app/db/crud/**
  - apps/api/app/errors.py
  - apps/api/tests/**
  - apps/web/src/pages/evolution/targets/**
  - apps/web/src/composables/**
  - packages/contracts/**
  - tests/**
  - plans/fullstack-design/18-multi-member-evolution-target.md
  - .agents/**
adr: []
github:
  number: 748
  url: https://github.com/Shadow-Azure/harness-evolution/issues/748
```

## 背景

### 现象

在「进化对象配置」里把 `agent:code-generator` 与 `skill:codespec-subagent-driven-development` 填成一条配置的两个成员时，两个成员行都报「该成员已属于另一条配置」；这两个对象此时已经各自属于一条单成员配置。提问方期望的是「一条进化对象 = 多个 skill / agent 成员」，并要求分析支持这种组合型对象是否可行。

### 组合型对象已经支持

m28 的多成员模型（bugfix-68 / #640）已经支持一条配置包含同一仓库的多个 skill / agent：仓库、基线、验证/测试工程、主指标与归因 Skill 共享，成员各自冻结定义并关联 bad case，启动按 `targetId` 走整条配置，patch 与评测覆盖全部成员目录。截图里的成员行本身就是这个模型，报错不是因为组合型对象不支持，而是这些成员已经被其他配置占用。

### 为什么不能复制成员

成员唯一性不是无效校验：bad case 只按对象身份 `(workspace_id, object_type, object_name)` 归属，旧版启动、探针、潜在预览与绑定归因都由对象反查配置；同一对象属于两条配置会失去唯一答案、重复归因、重复进化。成员表上的 `(workspace_id, object_type, object_name)` 唯一索引把这条口径固定下来。

### 缺口

当前没有「把已有配置组合起来」的操作：要复用成员，只能先删除原配置，再重建一条多成员配置；删除会丢掉原配置的共享字段、候选规则与绑定关系，用户只能重填。截图里的死路就来自这里。

## 可行性结论

可行，但前提是「移动成员」而不是「复制成员」：把若干已有配置的成员合并到一条保留的配置里，成员在配置间转移，唯一性约束不变；需要一条事务化的合并操作、新 API、契约与前端入口，不需要改表或迁移。允许同一成员属于多条配置（复制）需要改对象身份、bad case 归属与启动解析，属于设计重做；跨仓组合需要多仓 run 模型，当前不可行。

## 目标

- 提供「合并其他配置到当前配置」：选择若干源配置，把它们的全部成员并入目标配置，成功后删除源配置。
- 保留目标配置的共享字段（仓库、基线、验证/测试工程、主指标、归因 Skill、候选规则）；源配置的共享字段与候选规则在确认后丢弃。
- 合并前校验：目标与源在同一工作空间且互不相同；目标与源都没有进行中 run；每个被移动成员在目标仓库/基线下能解析到定义；任一失败返回明确错误且不产生部分写入。
- 合并后目标配置的归因绑定代次重置，被移动成员的 bad case 按目标绑定重新归因；历史 run 通过 `run_targets` 快照保持可读，`target_config_id` 置空。
- 前端提供合并入口，展示目标/源共享字段差异与成员并集，明确源配置将被删除。

## 设计依据

- [18 §1.3 决策](../../../plans/fullstack-design/18-multi-member-evolution-target.md#13-决策)：一条配置含同仓多成员，同一成员只能属于一条配置。
- [18 §3.1 新表](../../../plans/fullstack-design/18-multi-member-evolution-target.md#31-新表)：成员表与 `(workspace_id, object_type, object_name)` 唯一索引。
- [18 §5.1 保存配置](../../../plans/fullstack-design/18-multi-member-evolution-target.md#51-保存配置)：逐成员定义冻结与保存校验的现有链路。
- [Agent Note 同仓多成员作为一个进化对象](../../notes/implemented/architecture/2026-11-26-multi-member-target.md)：成员模型、唯一约束、绑定代次与 run 快照的实现决策。
- [#746](https://github.com/Shadow-Azure/harness-evolution/issues/746)：成员唯一性检查的原因与冲突提示分析。

## 方案对比

### A 合并/移动（推荐）

成员行改挂到目标配置，源配置删除；唯一约束不变；事务内先删源成员再写目标成员；目标共享字段胜出。代价是需要 active run 检查、逐成员定义校验、绑定重置与前端确认；不改 schema。

### B 允许同一成员属于多条配置（不采用）

复制会让同一对象的 bad case 同时属于多条配置，启动按对象解析时失去单值答案，归因与候选重复；要支持必须把对象身份收窄到配置或引入主配置优先级，牵动 bad case、启动、归因、总览，不是小改动。

### C 跨仓组合（当前不可行）

一条 run 只有一个 `base_commit` 和一个评测模板；跨仓成员需要多仓 clone、多个基线 commit、跨仓 patch 与资产路径。m28 明确不支持跨仓成员，本 issue 不改变这一边界。

## 实现内容

### 后端

- `EvolutionTargetService.merge(target_id, source_ids, workspace_ids)`：读取并锁定目标与源配置；校验同一工作空间、互不相同、无 active run；按目标配置的仓库/基线逐成员重新解析 `sub_dir` 定义，任何成员解析失败按 `members[i]` 定位报错；构造目标成员并集（目标成员在前，源成员按配置顺序追加）。
- 新增 repository 合并事务：在同一个事务里删除源配置（级联成员）、删除目标旧成员、按新顺序插入并集成员、更新目标旧列（首个成员）、重置目标归因绑定代次；任一步失败整体回滚。复用现有 `_prepare_write` 的共享字段与定义冻结逻辑。
- 复用 `TARGET_IN_USE` 表示 active run 阻塞；成员定义不可解析延续 `TARGET_CONTENT_UNRESOLVED`，并按成员定位。

### API 与契约

- 新增 `POST /api/evolution/targets/{targetId}/merge`，body `{ "sourceTargetIds": ["..."] }`，返回合并后的目标配置（含成员）。
- 更新 `packages/contracts` 的请求/响应类型并跑 `pnpm contract:generate`；OpenAPI 由 FastAPI 生成，禁止手改生成物。
- 错误语义：目标/源不存在 404 `TARGET_NOT_FOUND`；active run 409 `TARGET_IN_USE`；定义不可解析 422 `TARGET_CONTENT_UNRESOLVED`；成员字段定位沿用 `members[i].objectName`。

### 前端

- 配置列表给每条配置提供「合并其他配置」入口；弹窗选择源配置（排除自身），展示目标/源的共享字段差异、成员并集与「源配置将被删除」提示。
- 提交调用合并端点；成功刷新列表与总览，目标显示并集，源消失；失败按字段/成员展示错误。
- 合并前先确认共享字段差异；不提供「新建配置时导入已有配置」的入口（本期只支持并入一条现存配置）。

### 兼容与历史

- 源配置删除后，历史 run 的 `target_config_id` 置空、`run_targets` 快照保留，详情与总览按快照读。
- 目标绑定代次重置后，被移动成员的 bad case 走目标归因；源配置已有的归因报告与缓存作为历史保留，不迁移、不删除。
- 无数据库迁移；旧配置/旧 run 的读语义不变。

## 实施步骤

1. 在 `EvolutionTargetRepository` 增加合并事务，在 `EvolutionTargetService` 增加校验与编排，补 API 路由与错误映射。
2. 更新 contracts 并生成 OpenAPI/类型，补后端服务与 HTTP 测试（成功、active run、跨仓/定义缺失、空源、唯一性回滚）。
3. 前端增加合并入口、确认弹窗与错误展示，补组件/页面测试。
4. 更新设计文档 §5.1/§6.1 与 Agent Note，运行门禁并附 Before/After 截图。

## 依赖与交付边界

- 依赖：bugfix-68（#640）的多成员模型、唯一索引与绑定代次。
- 交付边界：只支持同仓（能在目标仓库/基线解析到成员定义）的配置合并；不支持跨仓、不支持同一成员属于多条配置、不改历史。
- 允许目标与源的验证/测试工程、主指标、归因 Skill、候选规则不同；合并后以目标为准，源的相关配置丢弃，前端必须先提示。
- 目标或源有 active run 时拒绝合并；等待 run 结束再重试。

## 独立验证

```sh
pnpm test:api:serial -- tests/m28-01-multi-member
pnpm --filter @harness/web exec vitest run src/pages/evolution/targets --coverage=false
pnpm typecheck:web
pnpm contract:check
node scripts/verify-md-wrap.mjs
node scripts/verify-md-links.mjs
```

- 后端用例覆盖：两个单成员配置合并成双成员目标、源被删除、唯一约束不冲突；active run 拒绝且无部分写入；成员在目标仓库/基线不存在时 422 且源/目标不变；空 `sourceTargetIds` 被拒绝。
- 前端用例覆盖：合并入口、共享字段差异提示、成功刷新、失败消息；`typecheck:web`、`contract:check` 与 md 门禁通过。

## 验收标准

- 截图场景可走通：把两条单成员配置合并成一条同仓双成员配置，目标展示两个成员，源配置消失，不需要先删除再重填。
- 目标共享字段与候选规则保留；源配置的共享字段/候选规则在确认后丢弃，历史 run 与归因报告仍可读。
- active run、跨仓/定义缺失、空源列表均返回明确错误且不产生部分写入；成员唯一性约束仍然成立。
- 合并后目标绑定代次重置，被移动成员的 bad case 能在目标配置下重新归因；测试、类型检查、契约检查与文档门禁通过，PR 提供合并前后的 UI 截图。

## 门禁与 CI

- `pnpm test:api:serial`、`pnpm test:web`、`pnpm typecheck`、`pnpm contract:check`、`pnpm verify:flow`。
- UI 变更附 Before/After 证据；契约变更由 `pnpm contract:generate` 生成，禁止手改生成物。
- 实现 PR 的提交与标题引用本 issue（`(#NNN)`），diff 落在 scope 内。

## 非目标

- 不删除跨配置唯一约束；不允许同一成员属于多条配置。
- 不支持跨仓成员、多仓 run 或多基线 commit。
- 不做「新建配置时导入已有成员」的入口；本期只支持并入一条现存配置。
- 不迁移、不改写历史 run 或历史归因报告；不新增数据库迁移。
