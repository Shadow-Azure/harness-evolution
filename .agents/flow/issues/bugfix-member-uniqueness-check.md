This is by an automated agent, not a human.

# 把潜在 bad case 关联与归因提升到进化对象（配置）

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

潜在 bad case 的关联要挂在**进化对象（配置）**上，而不是挂在进化对象的某个成员上；归因时要能说清是「配置 X 的成员 Y」，而不是一个脱离配置的成员 Y。同一成员被多条配置选择是这个模型的自然结果，不是目标本身。

### 当前机制

`bad_cases` 是 workspace 维度的对象目录数据，按 `(workspace_id, object_type, object_name)` 标识，不持有配置 id；配置级关联发生在绑定/候选链——`binding_worker` 按配置的成员并集查 Session，`potential_cases` 用 `case.object_name ∈ 成员` 匹配，候选与 probe 挂在 run 上。成员的 `(workspace_id, object_type, object_name)` 唯一索引和 `MEMBER_ALREADY_CONFIGURED` 只是为了让旧的对象→配置反查有单值答案；它把身份压在了成员层。

### 问题

现在的潜在关联不是一个显式的配置级关系：它每次按成员计算，成员相同就会被当成同一对象；归因报告只有 `probe_object`，没有配置 id，也没有配置内成员 id，所以无法表达「同一个成员在不同配置下是不同归属」。同时，跨配置唯一约束把「同一成员被多条配置选择」直接封死。

### 结论

把潜在 bad case 关联做成配置级的一等关系：新增 `evolution_target_cases`，以 `(target_config_id, bad_case_id)` 标识，成员、Session、证据与命中状态作为字段；归因报告与缓存以 `(target_config_id, member_id, bad_case_id)` 标识；同一 case 可以同时属于多条配置，由各配置的成员、候选规则与绑定决定。跨配置唯一约束随之删除，同一成员可以出现在多条配置里；这是结果，不是主线。

## 目标

- 新增配置级潜在关联 `evolution_target_cases`：每条关联属于一个配置、一个 bad case，并记录命中的配置内成员与 Session/证据；同一 case 可以有多条配置的关联行。
- 归因报告、manifest 与缓存键带 `target_config_id` 与 `member_id`；报告展示「配置 · 成员」，不同配置的报告互不覆盖。
- 成员表去掉 `(workspace_id, object_type, object_name)` 跨配置唯一，保留 `(target_id, object_type, object_name)` 与 `(target_id, seq)`；同一成员可被多条配置选择。
- 旧的对象→配置入口改为 targetId；`enabled_config` 返回全部匹配，多条匹配返回 `TARGET_AMBIGUOUS`，不再默认取第一条；新前端全部发 targetId。
- 绑定、候选、总览与潜在预览按配置读取 `evolution_target_cases`；同一 case 在多条配置下分别计数，workspace 总数不默认去重。
- 覆盖迁移、服务、API、契约、前端与回归测试。

## 设计依据

- [18 §1.3 决策](../../../plans/fullstack-design/18-multi-member-evolution-target.md#13-决策)：一条配置含同仓多成员；配置是进化单位，成员是选择器。
- [18 §3.1 新表](../../../plans/fullstack-design/18-multi-member-evolution-target.md#31-新表)：成员表、旧列与现有唯一索引。
- [18 §5.2 绑定归因](../../../plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因)：按配置领 claim、成员并集匹配 Session 与潜在 case 的现状。
- [Agent Note 同仓多成员作为一个进化对象](../../notes/implemented/architecture/2026-11-26-multi-member-target.md)：成员模型、唯一约束、绑定代次与 run 快照的实现决策。
- [#640](https://github.com/Shadow-Azure/harness-evolution/issues/640)：引入成员表与跨配置唯一性校验的原始 issue。

## 实现内容

### 1 数据模型与迁移

- 新增 `evolution_target_cases`：`id`、`workspace_id`、`target_config_id`、`bad_case_id`、`session_id`、`member_id`、成员对象类型/名称、`object_revision`、`binding_generation`、`order_state`、`included`、`source_evidence`、`created_at`、`updated_at`；唯一 `(target_config_id, bad_case_id)`，索引 `(target_config_id, included)`、`(bad_case_id)`、`(workspace_id, updated_at)`。`member_id`/对象字段是命中成员的配置内身份，不是全局身份。
- `probe_reports` 增加可空 `target_config_id`、`member_id` 与索引；`evolution_run_candidates` 增加 `target_config_id`、`member_id`（可选 `association_id` 追溯配置级关联），旧 run 回填。
- 迁移删除 `uq_evolution_target_members_workspace_object` 与 `uq_evolution_targets_workspace_object`，保留 `uq_evolution_target_members_target_object`、`uq_evolution_target_members_target_seq`；SQLite/MySQL 双方言。
- 回填：`probe_reports.target_config_id` 取 `created_run_id → evolution_runs.target_config_id`，`member_id` 取对应 run 的 `run_targets`/候选成员；无 run 的历史 probe 保持 null；旧 `cache_key` 不迁移、不冲突。

### 2 绑定与潜在关联

- `binding_worker` 在按配置领 claim、算完 Session/潜在 case 后，把包含与排除的 case 写入 `evolution_target_cases`：`target_config_id` 是配置，`member_id` 是命中的配置内成员，`order_state`/`included`/`source_evidence` 沿用现有判定；同一 case 可以写入多条配置的行。
- 关联按 `binding_generation` 刷新：配置成员或候选规则变化时，新代次覆盖/替换旧行；`overview` 与潜在预览按当前代次读取配置级关联，不再把成员身份当成关联键。
- run 创建从 `evolution_target_cases` 取 `included` 行物化为 `evolution_run_candidates`（保留 run 快照与证据）；run 之后即使配置关联刷新，历史候选仍按快照读取。
- 同一成员被两条配置选择时，两条配置各自写关联行、各自出候选；同一 case 同时出现在两条配置是期望行为，不去重、不互相覆盖。

### 3 归因与报告

- 归因目标改为「配置 + 成员」：`AttributionTarget`/manifest/cache key 带 `target_config_id` 与 `member_id`；`probe_reports` 写入两列，查询与 `bad_case_analysis` 按配置/成员过滤；同一 case 在两条配置下生成各自归属的报告。
- 单 case 的比较仍用命中成员的入口点与定义（比较单位 = 配置内成员），但报告、缓存与候选的归属是配置（归属单位 = 配置）；两者的区别写进契约与 UI。
- 旧 probe（无配置/成员）按 workspace/对象视图读取；新 probe 必须带配置与成员；缓存按配置+成员隔离，同配置重试仍复用。
- 总览/问题卡按配置展示潜在数与归因结果；同一 case 在多条配置下分别计数，workspace 总数不默认去重。

### 4 配置解析与前端

- `EvolutionTargetService.enabled_config` 返回全部启用匹配；多条时抛新错误 `TARGET_AMBIGUOUS`（409，details 带候选 id/名称），不再默认取 default 行或第一条；`find`/`probe_query`/预览的旧对象路径单匹配兼容、多匹配报歧义。
- 移除服务层 `_ensure_members_free` 与 `MEMBER_ALREADY_CONFIGURED` 映射；`ErrorCode.MEMBER_ALREADY_CONFIGURED` 保留一版但不再产生；同配置内 `member_duplicated` 422 不变。
- 前端移除「该成员已属于另一条配置」错误，允许新增配置复用成员；潜在/归因视图展示「配置 · 成员」，配置列表/总览按配置分组。
- 启动向导已用 targetId；检查 `ClusterPreview`、问题卡、潜在预览等旧入口统一发 targetId；收到 `TARGET_AMBIGUOUS` 时提示选择配置，不静默取第一条。契约新增 `TARGET_AMBIGUOUS` 并重新生成。

### 5 兼容、迁移与回滚

- 迁移新增表/列并删除两个唯一约束；已有单成员/多成员配置不受影响；约束删除不可逆，迁移不提供自动回滚。
- 旧 run/候选/probe 按快照与旧列读取；新表只承载当前配置级关联；旧 `cache_key` 保留，新 key 带配置+成员。
- `MEMBER_ALREADY_CONFIGURED` 客户端行为变化：以前 409，现在成功；这是目标行为，错误码保留一版避免契约断裂。
- 旧 `targetType/targetName` 调用方在多配置匹配时收到 409 `TARGET_AMBIGUOUS`；单匹配行为不变。

## 风险与取舍

- 配置级关联会让同一 case 在多条配置下重复存储与重复归因，成本和存储随配置数增长；这是「归属到配置」的代价，产品上要能看到每配置的潜在数与共享成员。
- 关联表按 binding generation 刷新，清理/覆盖逻辑必须与绑定代次一致，否则总览会读到旧关联。
- 旧 probe 只能按 run 回填配置/成员；无 run 的历史数据保持 null，UI 要能区分 legacy。
- 同名对象在不同仓库/子目录仍按 `(workspace, type, name)` 视为同一目录对象；本 issue 不引入按仓库区分的对象身份，跨仓组合仍不支持。
- 旧对象入口歧义是行为变化；必须给前端明确选择，不允许静默取第一条。

## 实施步骤

1. 迁移：新增 `evolution_target_cases`、`probe_reports.target_config_id`/`member_id`、run candidate 的配置/成员列；删两个唯一约束；补回填与双方言测试。
2. 仓储/服务：绑定 worker 写配置级关联；run 创建物化候选；`enabled_config` 列表与 `TARGET_AMBIGUOUS`；移除成员自由校验。
3. 归因：manifest/cache key/probe 写入与查询带配置+成员；问题卡/总览按配置读取。
4. 前端：移除唯一性错误、复用成员、配置+成员展示、targetId 入口与歧义提示。
5. 更新设计文档与 Agent Note，跑迁移/全量门禁，附同一成员在多配置下的 Before/After 截图。

## 依赖与交付边界

- 依赖：bugfix-68（#640）的多成员模型、绑定代次与 run 快照。
- 交付边界：潜在关联与归因以配置为单位；成员是配置内身份；同一 workspace 的同一对象可被多条配置选择。跨仓成员、按仓库区分的对象身份、配置合并/移动不在本期。
- 迁移新增表/列并放宽约束；不重写历史 run、不删除历史 probe。
- 旧对象路径只在唯一匹配时兼容；多匹配必须显式报歧义。

## 独立验证

```sh
pnpm test:api:serial -- tests/m28-01-multi-member
pnpm test:db
pnpm test:db:mysql
pnpm --filter @harness/web exec vitest run src/pages/evolution/targets --coverage=false
pnpm typecheck:web
pnpm contract:check
node scripts/verify-md-wrap.mjs
node scripts/verify-md-links.mjs
```

- 后端：同一成员进两条配置成功；两条配置各自写 `evolution_target_cases`、候选与 probe，配置/成员列不同且互不覆盖；同一 case 可同时属于两条配置；旧 type/name 多匹配 409 `TARGET_AMBIGUOUS`，targetId 正常；迁移双方言与回填通过。
- 前端：复用成员不再报错；潜在/归因展示配置+成员；歧义选择与 targetId 启动路径覆盖；类型、契约与 md 门禁通过。

## 验收标准

- 潜在 bad case 关联落在 `evolution_target_cases` 的 `(target_config_id, bad_case_id)` 上；同一 case 可以同时属于多条配置，成员字段标明配置内成员。
- 归因报告与缓存带 `target_config_id` + `member_id`；同一 case 在两条配置下各有归属，互不覆盖；UI 显示「配置 · 成员」。
- 同一成员可以同时出现在多条配置，配置都能保存、启用、启动、绑定与归因；同配置内重复成员仍被拒绝；不再出现 `MEMBER_ALREADY_CONFIGURED`。
- 旧对象入口唯一匹配行为不变，多匹配 409 `TARGET_AMBIGUOUS` 并列出候选；旧配置/run/probe 可读；迁移在 SQLite/MySQL 通过。
- 前后端测试、类型检查、契约检查与文档门禁通过；PR 提供同一成员多配置与配置级潜在关联的 Before/After 截图。

## 门禁与 CI

- `pnpm test:api:serial`、`pnpm test:db` / `pnpm test:db:mysql`、`pnpm test:web`、`pnpm typecheck`、`pnpm contract:check`、`pnpm verify:flow`。
- 迁移双方言、关联表回填与绑定代次刷新测试；UI 变更附 Before/After 证据；契约生成物禁止手改。
- 实现 PR 的提交与标题引用本 issue（`(#NNN)`），diff 落在 scope 内。

## 非目标

- 不做跨仓成员、多仓 run 或多基线 commit。
- 不引入按仓库/子目录区分的对象身份；同名对象仍按 workspace/type/name 归属。
- 不做配置合并、成员移动或一键重组；同一成员被多条配置选择由配置级关联自然支持。
- 不重写历史 run、不删除历史 probe、不迁移旧 cache_key。
