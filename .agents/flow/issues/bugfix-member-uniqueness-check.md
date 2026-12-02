This is by an automated agent, not a human.

# 允许同一成员属于多条进化对象：把归属与归因提升到配置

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
  - apps/api/alembic/**
  - apps/api/app/db/**
  - apps/api/app/service/**
  - apps/api/app/api/**
  - apps/api/app/errors.py
  - apps/api/tests/**
  - apps/web/src/**
  - packages/contracts/**
  - tests/**
  - plans/fullstack-design/18-multi-member-evolution-target.md
  - .agents/**
adr: []
github:
  number: 746
  url: https://github.com/Shadow-Azure/harness-evolution/issues/746
```

## 背景

### 诉求

同一成员（同一 workspace 的 skill / agent 对象）需要能出现在多条进化对象配置里：例如同一 skill 分别用不同基线、测试工程或候选规则进化。当前保存被 `409 MEMBER_ALREADY_CONFIGURED` 拒绝；这条跨配置唯一性约束必须去掉。

### 当前机制

是的，bad case 的关联就是「配置关联 Session，Session 再匹配潜在 bad case」：`bad_cases` 是 workspace 维度的对象目录数据，按 `(workspace_id, object_type, object_name)` 标识，不持有配置 id；配置级关联发生在绑定/候选/归因链——`binding_worker` 按配置的成员并集查 Session 的对象触发，`potential_cases` 用 `case.object_name ∈ 成员` 匹配，run 的 candidates 与 probe 报告挂在 run 上。成员唯一性主要服务于旧的对象→配置反查（`enabled_config` / `find`）和「同一对象只由一条配置拥有」的假设。

### 为什么现在被禁止

m28 把「同一成员只能属于一条配置」列为硬约束，理由是 bad case 与归因报告会歧义；服务层 `_ensure_members_free` 与成员表 `(workspace_id, object_type, object_name)` 唯一索引共同保证。这个假设在「按 targetId 启动」的新链路上已经不必要：配置已经是绑定、候选与归因的单位，成员只是选择器。

### 结论

支持同一成员属于多条配置，但要把归属从成员提升到配置：去掉跨配置唯一约束；按对象找配置的旧入口改为 targetId 或返回歧义；probe/归因记录补配置 id；同一 bad case 可以同时成为多条配置的候选，由各配置自己的绑定与候选规则决定。这不是只删一个约束：启动解析、报告归属与缓存键都要一起改。

## 目标

- 允许同一 `(workspace_id, object_type, object_name)` 出现在多条配置；同一配置内仍拒绝重复成员。
- 删除成员表与配置旧列上的跨配置唯一约束；保留 `(target_id, object_type, object_name)` 与 `(target_id, seq)`。
- 配置成为会话/bad case 关联与归因报告的所有者：probe 报告、缓存键与查询带 `target_config_id`；`bad_cases` 仍是 workspace 目录数据，不复制。
- 所有按对象发起的入口优先使用 targetId；旧 `targetType/targetName` 路径只在唯一匹配时兼容，多条匹配返回明确歧义错误。
- 同一 bad case 被多条配置同时选中是允许的；每条配置独立候选、独立归因、独立 run，总览按配置计数。
- 覆盖迁移、服务、API、契约、前端与回归测试。

## 设计依据

- [18 §1.3 决策](../../../plans/fullstack-design/18-multi-member-evolution-target.md#13-决策)：一条配置含同仓多成员，成员是选择器，配置是进化单位。
- [18 §3.1 新表](../../../plans/fullstack-design/18-multi-member-evolution-target.md#31-新表)：成员表、旧列与现有唯一索引。
- [18 §5.2 绑定归因](../../../plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因)：按配置领 claim、成员并集匹配 Session 与潜在 case 的现状。
- [Agent Note 同仓多成员作为一个进化对象](../../notes/implemented/architecture/2026-11-26-multi-member-target.md)：成员模型、唯一约束、绑定代次与 run 快照的实现决策。
- [#640](https://github.com/Shadow-Azure/harness-evolution/issues/640)：引入成员表与跨配置唯一性校验的原始 issue。

## 实现内容

### 1 数据模型与迁移

- 新迁移删除 `uq_evolution_target_members_workspace_object` 与 `uq_evolution_targets_workspace_object`（旧列写首个成员，同一首成员可属于多条配置）；保留 `uq_evolution_target_members_target_object`、`uq_evolution_target_members_target_seq`。SQLite/MySQL 双方言。
- `probe_reports` 增加可空 `target_config_id` 与索引；回填：`created_run_id → evolution_runs.target_config_id`，无 run 的历史 probe 保持 null（按 workspace/对象读取的旧视图继续可用）。
- 归因清单与缓存键加入 `target_config_id`：`AttributionExecutionManifest` 的 content hash 与 legacy `attribution_cache_key` 都包含配置 id；新 probe 的 cache_key 因此按配置隔离，旧 key 不迁移、不冲突。`ProbeWrite` 与仓储写入新列。
- `bad_case_analysis` 不新增列，按 probe 的 `target_config_id` 过滤；`evolution_run_candidates` 已有 run_id，不需改动。

### 2 配置解析与旧入口

- `EvolutionTargetService.enabled_config` 改为返回全部启用匹配；多条时抛新错误 `TARGET_AMBIGUOUS`（409，details 带候选 id 与名称），不再默认取 default 行或第一条。
- `find` / `probe_query` / 预览的旧对象路径：单匹配沿用；多匹配返回 `TARGET_AMBIGUOUS`；新前端全部发 targetId。
- `api/evolution_launch.py`、`api/evolution_runs.py`、`service/evolution/potential.py` 的 type/name 分支接入同一解析；`launch.py` 的 `enabled_config` 协议同步。
- 移除服务层 `_ensure_members_free` 与 `_member_conflict` 的 `MEMBER_ALREADY_CONFIGURED` 映射；`ErrorCode.MEMBER_ALREADY_CONFIGURED` 可保留一版但不再产生。同配置内 `member_duplicated` 422 不变。
- API 契约新增 `TARGET_AMBIGUOUS` 错误并更新 OpenAPI/生成类型；旧客户端收到 409 而不是静默错误配置。

### 3 绑定、候选与归因

- `binding_worker` 已经按配置领 claim、按成员并集查 Session；算法不变。同一成员被两条配置选中时，两条配置各自产生 candidate 批次；同一 bad case 可以同时是两条配置的候选，这是期望行为。
- 归因把 run/配置的 `target_config_id` 传到 manifest、cache key、probe 写入与查询；同一 case 在两条配置下产生各自归属的 probe 报告，不会互相覆盖。
- 单 case 的对比目标仍是命中成员（对象类型/名称/定义），因为比较需要具体入口点；但报告、缓存与候选的归属是配置。明确区分「比较单位 = 成员，归属单位 = 配置」。
- 总览/问题卡按配置维度展示；同一 case 出现在多条配置时按配置分别计数，workspace 总数不默认去重。
- 归因缓存：配置 id 进入 key 后，不同配置不再复用同一 probe；相同配置的重试仍复用。

### 4 前端

- 移除 `targetErrors.ts` 的 `MEMBER_ALREADY_CONFIGURED` 映射与「已属于另一条配置」文案；新增配置可以复用任何成员。
- 成员行可提示「该成员也被 N 条配置使用」但不阻塞（可选、非必须）；配置列表/详情展示共享成员。
- 启动向导已用 targetId；检查 `ClusterPreview`、问题卡、潜在预览等旧入口，统一发 targetId；收到 `TARGET_AMBIGUOUS` 时提示选择配置，不静默选第一条。
- 表单保存后不再出现跨配置冲突错误；同配置内重复仍按 `member_duplicated` 提示。

### 5 兼容、迁移与回滚

- 迁移只放宽约束、增加可空列与索引；已有单成员/多成员配置不受影响。约束删除不可逆，迁移说明不提供自动回滚。
- 旧 probe 回填配置 id；`created_run_id` 缺失的 probe 保持 null，按 workspace/对象读取的旧视图继续可用。
- `MEMBER_ALREADY_CONFIGURED` 客户端行为变化：以前 409，现在成功；这是本 issue 的目标，错误码保留一版避免契约断裂。
- 旧 `targetType/targetName` 调用方在多配置匹配时收到 409 `TARGET_AMBIGUOUS`；单匹配行为不变。

## 风险与取舍

- 同一对象被多条配置重复进化会增加 run 与归因成本；这是按配置独立的代价，产品上应能看到每条配置的候选数与共享成员。
- 同名对象在不同仓库/子目录的配置仍按 `(workspace, type, name)` 视为同一对象目录；本 issue 不做按仓库区分的对象身份，跨仓组合仍不支持。
- 报告/缓存按配置隔离后，相同输入的配置不再共享 cache，存储与调用增加，换取配置级归属。
- 约束删除不可逆；原本就不允许重复，删除约束不会产生现网重复数据。
- 旧入口歧义是行为变化；必须给前端明确选择，不允许静默取第一条。

## 实施步骤

1. 迁移：删两个唯一约束，加 `probe_reports.target_config_id` 与索引，回填；双方言测试。
2. 模型/仓储：ProbeWrite、缓存键与 manifest 加配置 id；`enabled_config` 改列表与 `TARGET_AMBIGUOUS`；移除成员自由校验；补服务/仓储测试。
3. API/契约：`TARGET_AMBIGUOUS`、targetId 入口、OpenAPI/类型；HTTP 测试覆盖多配置同成员与旧对象路径。
4. 前端：移除唯一性错误、复用成员、targetId 入口与歧义提示；补组件/页面测试。
5. 更新设计文档与 Agent Note，跑全量门禁与迁移测试，附多配置同成员的 Before/After 截图。

## 依赖与交付边界

- 依赖：bugfix-68（#640）的多成员模型与绑定代次。
- 交付边界：同一 workspace 的同一对象可属于多条配置；跨仓成员、按仓库区分的对象身份、配置合并/移动不在本期。
- 迁移只放宽约束并加可空列；不重写历史 run、不删除历史 probe。
- 旧对象路径只在唯一匹配时兼容；多匹配必须显式报歧义。

## 独立验证

```sh
pnpm test:api:serial -- tests/m28-01-multi-member
pnpm test:db
pnpm --filter @harness/web exec vitest run src/pages/evolution/targets --coverage=false
pnpm typecheck:web
pnpm contract:check
node scripts/verify-md-wrap.mjs
node scripts/verify-md-links.mjs
```

- 后端：同一成员保存进两条配置成功；同配置重复 422；两条配置各自产生 candidate 批次与 probe，`target_config_id`/cache_key 不同；旧 type/name 多匹配 409 `TARGET_AMBIGUOUS`，targetId 正常；迁移双方言通过、回填正确。
- 前端：复用成员不再报错；同配置重复仍提示；歧义选择与 targetId 启动路径覆盖；类型、契约与 md 门禁通过。

## 验收标准

- 同一 skill/agent 可以同时出现在两条配置中，两条配置都能保存、启用、启动、绑定与归因；不再出现 `MEMBER_ALREADY_CONFIGURED`。
- 同一 bad case 可以同时成为两条配置的候选；两条配置的 probe 报告各自带 `target_config_id`，互不覆盖，缓存键不同。
- 旧对象入口在唯一匹配时行为不变；多匹配返回 409 `TARGET_AMBIGUOUS` 并列出候选，不静默选第一条。
- 迁移在 SQLite/MySQL 通过；旧配置、旧 run、旧 probe 可读；同配置内重复成员仍被拒绝。
- 前后端测试、类型检查、契约检查与文档门禁通过；PR 提供多配置同成员的 Before/After 截图。

## 门禁与 CI

- `pnpm test:api:serial`、`pnpm test:db` / `pnpm test:db:mysql`、`pnpm test:web`、`pnpm typecheck`、`pnpm contract:check`、`pnpm verify:flow`。
- 迁移双方言与回填测试；UI 变更附 Before/After 证据；契约生成物禁止手改。
- 实现 PR 的提交与标题引用本 issue（`(#NNN)`），diff 落在 scope 内。

## 非目标

- 不做跨仓成员、多仓 run 或多基线 commit。
- 不引入按仓库/子目录区分的对象身份；同名对象仍按 workspace/type/name 归属。
- 不做配置合并、成员移动或一键重组；本 issue 允许成员被多条配置直接复用。
- 不重写历史 run、不删除历史 probe、不迁移旧 cache_key。
