This is by an automated agent, not a human.

# 把潜在 bad case 关联与归因提升到进化对象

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

潜在 bad case 的关联要挂在**进化对象**上，而不是挂在进化对象的某个成员上；归因时要能说清是「进化对象 X 的成员 Y」，而不是一个脱离进化对象的成员 Y。同一成员被多个进化对象选择是这个模型的自然结果，不是目标本身。

### 数据库现状

数据库里没有 `evolution_objects` 表，也不需要新增：`evolution_targets` 就是进化对象表，`evolution_targets.id` 直接作为进化对象 ID。成员在 `evolution_target_members`，run 归属列是 `evolution_runs.target_config_id`，run 成员快照是 `evolution_run_targets`；`EvolutionObjectType` 只是成员对象类型（skill / agent / knowledge），不是表。因此本 issue 保留表名，只把外键/列名和归因记录统一到进化对象 id。

### 当前机制

`bad_cases` 是 workspace 维度的对象目录数据，按 `(workspace_id, object_type, object_name)` 标识，不持有进化对象 id；进化对象级关联发生在绑定/候选链——`binding_worker` 按进化对象的成员并集查 Session，`potential_cases` 用 `case.object_name ∈ 成员` 匹配，候选与 probe 挂在 run 上。成员的 `(workspace_id, object_type, object_name)` 唯一索引和 `MEMBER_ALREADY_CONFIGURED` 只是为了让旧的对象→进化对象反查有单值答案；它把身份压在了成员层。

### 问题

现在的潜在关联不是一个显式的进化对象级关系：候选行的归属由 run 间接表达，`probe_reports` 只有 `probe_object`，没有进化对象 id，也没有进化对象内成员 id，所以无法表达「同一个成员在不同进化对象下是不同归属」。同时，跨进化对象唯一约束把「同一成员被多个进化对象选择」直接封死。

### 结论

用 `evolution_targets.id` 作为进化对象 ID，在现有 `evolution_run_candidates` 与 `probe_reports` 上补 `evolution_object_id` 与 `member_id`：候选行以 `(evolution_object_id, bad_case_id)` 表达潜在关联，归因以 `(evolution_object_id, member_id, bad_case_id)` 表达归属；同一 case 可以同时成为多个进化对象的候选，同一成员可以出现在多个进化对象里。不新增进化对象表或关联表，不重命名 `evolution_targets`。

## 目标

- 用 `evolution_targets.id` 作为进化对象 ID；保留 `evolution_targets` 与 `evolution_target_members` 表名，不新增 `evolution_objects` 或关联表。
- `evolution_run_candidates` 增加 `evolution_object_id`、`member_id`；候选行以 `(evolution_object_id, bad_case_id)` 表达潜在关联，`member_id` 是命中的进化对象内成员，同一 case 可以出现在多个进化对象。
- `probe_reports` 增加 `evolution_object_id`、`member_id`；归因 manifest、缓存键与查询带两列；报告展示「进化对象 · 成员」，不同进化对象的报告互不覆盖。
- 现有 `target_config_id` 列统一为 `evolution_object_id`（保留一版别名/映射）；成员表的 `target_id` 作为进化对象外键保留，值即 `evolution_targets.id`；跨进化对象唯一约束删除，保留 `(target_id, object_type, object_name)` 与 `(target_id, seq)`。
- 旧的对象→进化对象入口改为 `evolutionObjectId`；`enabled_objects` 返回全部匹配，多条匹配返回 `EVOLUTION_OBJECT_AMBIGUOUS`，不再默认取第一条；新前端全部发进化对象 id。
- 绑定、候选、总览与潜在预览按进化对象读取；同一 case 在多个进化对象下分别计数，workspace 总数不默认去重。覆盖迁移、服务、API、契约、前端与回归测试。

## 设计依据

- [18 §1.3 决策](../../../plans/fullstack-design/18-multi-member-evolution-target.md#13-决策)：一个进化对象含同仓多成员；进化对象是进化单位，成员是选择器。
- [18 §3.1 新表](../../../plans/fullstack-design/18-multi-member-evolution-target.md#31-新表)：成员表、旧列与现有唯一索引。
- [18 §5.2 绑定归因](../../../plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因)：按进化对象领 claim、成员并集匹配 Session 与潜在 case 的现状。
- [Agent Note 同仓多成员作为一个进化对象](../../notes/implemented/architecture/2026-11-26-multi-member-target.md)：成员模型、唯一约束、绑定代次与 run 快照的实现决策。
- [#640](https://github.com/Shadow-Azure/harness-evolution/issues/640)：引入成员表与跨进化对象唯一性校验的原始 issue。

## 实现内容

### 1 数据模型与迁移

- 不新增/重命名表：`evolution_targets.id` 就是进化对象 ID；`evolution_run_candidates` 增加 `evolution_object_id`、`member_id`，`probe_reports` 增加 `evolution_object_id`、`member_id` 与索引；`evolution_runs`、`evolution_run_targets` 的 `target_config_id` 统一改名为 `evolution_object_id`（保留一版数据库别名/兼容映射）；`evolution_target_members.target_id` 保留为进化对象外键，值即 `evolution_targets.id`；表名不变。
- 删除 `uq_evolution_target_members_workspace_object` 与 `uq_evolution_targets_workspace_object` 两条跨进化对象唯一约束；保留成员表的 `(target_id, object_type, object_name)` 与 `(target_id, seq)`。`target_id` 的值就是 `evolution_targets.id`，不再暗示「配置」。
- 回填：`probe_reports.evolution_object_id` 取 `created_run_id → evolution_runs.evolution_object_id`，`member_id` 取对应 run 的候选/快照成员；无 run 的历史 probe 保持 null；旧 `cache_key` 不迁移、不冲突。`evolution_run_candidates.evolution_object_id` 从 run 回填。
- 不新增 `evolution_object_cases` 之类的关联表：潜在关联由候选行表达，绑定阶段按进化对象计算，run 创建时物化；SQLite/MySQL 双方言迁移。

### 2 绑定与潜在关联

- `binding_worker` 已经按进化对象领 claim、按成员并集查 Session；在写候选时带上 `evolution_object_id` 与命中的 `member_id`，候选行以 `(evolution_object_id, bad_case_id)` 表达潜在关联；同一 case 可以写入多个进化对象的候选，这是期望行为。
- 潜在预览/总览按进化对象计算并读取候选/归因；成员只是过滤与比较的选择器，不再承担关联身份；同一 case 在两个进化对象下各有一条候选，不去重、不互相覆盖。
- 候选按 run/进化对象独立；run 创建时物化当前候选，历史 run 的候选快照不因后续绑定刷新而改变。
- 绑定代次/候选规则变化会重置进化对象的候选；cache key 带进化对象 id，同一配置重试仍复用，不同进化对象不共享候选归属。

### 3 归因与报告

- 归因目标改为「进化对象 + 成员」：`AttributionTarget`/manifest/cache key 带 `evolution_object_id` 与 `member_id`；`probe_reports` 写入两列，查询与 `bad_case_analysis` 按进化对象/成员过滤；同一 case 在两个进化对象下生成各自归属的报告。
- 单 case 的比较仍用命中成员的入口点与定义（比较单位 = 进化对象内成员），但报告、缓存与候选的归属是进化对象（归属单位 = 进化对象）；两者的区别写进契约与 UI。
- 旧 probe（无进化对象/成员）按 workspace/对象视图读取；新 probe 必须带进化对象与成员；缓存按进化对象+成员隔离，同一进化对象重试仍复用。
- 总览/问题卡按进化对象展示潜在数与归因结果；同一 case 在多个进化对象下分别计数，workspace 总数不默认去重。

### 4 进化对象解析与前端

- `enabled_objects`（现 `enabled_config`）返回全部启用匹配；多条时抛新错误 `EVOLUTION_OBJECT_AMBIGUOUS`（409，details 带候选 id/名称），不再默认取 default 行或第一条；`find`/`probe_query`/预览的旧对象路径单匹配兼容、多匹配报歧义。
- 移除服务层 `_ensure_members_free` 与 `MEMBER_ALREADY_CONFIGURED` 映射；`ErrorCode.MEMBER_ALREADY_CONFIGURED` 保留一版但不再产生；同一进化对象内 `member_duplicated` 422 不变。
- 前端领域词改为进化对象；新增/修改字段用 `evolutionObjectId`，旧 `targetId` 保留一版别名；移除「该成员已属于另一条配置」错误，允许新增进化对象复用成员；潜在/归因视图展示「进化对象 · 成员」。
- 启动向导已用进化对象 id；检查 `ClusterPreview`、问题卡、潜在预览等旧入口统一发 `evolutionObjectId`；收到 `EVOLUTION_OBJECT_AMBIGUOUS` 时提示选择进化对象，不静默取第一条。契约新增错误并重新生成。

### 5 兼容、迁移与回滚

- 迁移只加列/改名并删除两条跨对象唯一约束，不新增/重命名表、不新增关联表；已有单成员/多成员进化对象不受影响；约束删除不可逆，迁移不提供自动回滚。
- 旧 run/候选/probe 按快照与旧列读取；旧 `cache_key` 保留，新 key 带进化对象+成员；旧列名保留一版数据库别名/映射。
- 旧 API 字段 `targetId`/`targetType`/`targetName` 保留一版别名并映射到进化对象 id/成员；新字段用 `evolutionObjectId`。`MEMBER_ALREADY_CONFIGURED` 客户端行为变化：以前 409，现在成功；这是目标行为。
- 旧对象→进化对象路径在多匹配时返回 409 `EVOLUTION_OBJECT_AMBIGUOUS`；单匹配行为不变。代码/契约/UI 新增面不再使用「配置 id」作为实体名。

## 风险与取舍

- 列改名/新增波及迁移、仓储、契约与前端；需要全仓搜索和双方言迁移测试，旧列别名要有一版兼容窗口。
- 同一 case 在多个进化对象下重复候选与重复归因，成本和存储随进化对象数增长；这是「归属到进化对象」的代价，产品上要能看到每个进化对象的潜在数与共享成员。
- 潜在关联只在候选行上物化，run 前的预览是计算态；如果后续需要持久化「run 前潜在关联」，再单独设计关联表，本期不新增。
- 旧 probe 只能按 run 回填进化对象/成员；无 run 的历史数据保持 null，UI 要能区分 legacy。
- 同名对象在不同仓库/子目录仍按 `(workspace, type, name)` 视为同一目录对象；本 issue 不引入按仓库区分的对象身份，跨仓组合仍不支持。

## 实施步骤

1. 迁移：给 `evolution_run_candidates`/`probe_reports` 加 `evolution_object_id`/`member_id` 与索引，把 `target_config_id` 改为 `evolution_object_id`（保留别名），成员表 `target_id` 保留，删两条跨对象唯一约束，补回填与双方言测试。
2. 仓储/服务：候选写入带进化对象/成员；`enabled_objects` 列表与 `EVOLUTION_OBJECT_AMBIGUOUS`；移除成员自由校验；类名/字段机械改名。
3. 归因：manifest/cache key/probe 写入与查询带进化对象+成员；问题卡/总览按进化对象读取。
4. 前端/契约：移除唯一性错误、复用成员、进化对象+成员展示、`evolutionObjectId` 入口与歧义提示；生成 OpenAPI/类型。
5. 更新设计文档与 Agent Note，跑迁移/全量门禁，附同一成员在多个进化对象下的 Before/After 截图。

## 依赖与交付边界

- 依赖：bugfix-68（#640）的多成员模型、绑定代次与 run 快照。
- 交付边界：潜在关联与归因以进化对象为单位；成员是进化对象内身份；同一 workspace 的同一对象可被多个进化对象选择。跨仓成员、按仓库区分的对象身份、进化对象合并/移动不在本期。
- 迁移加列/改名并放宽约束，不新增/重命名表；不重写历史 run、不删除历史 probe。
- 旧 API 字段保留别名；旧对象路径只在唯一匹配时兼容，多匹配必须显式报歧义。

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

- 后端：同一成员进两个进化对象成功；两个进化对象各自写候选与 probe，进化对象/成员列不同且互不覆盖；同一 case 可同时属于两个进化对象；旧 `targetId` 别名与新的 `evolutionObjectId` 都可用，多匹配返回 409 `EVOLUTION_OBJECT_AMBIGUOUS`；列迁移与回填在 SQLite/MySQL 通过。
- 前端：复用成员不再报错；潜在/归因展示进化对象+成员；歧义选择与 `evolutionObjectId` 启动路径覆盖；类型、契约与 md 门禁通过。

## 验收标准

- 潜在 bad case 关联落在 `evolution_run_candidates` 的 `(evolution_object_id, bad_case_id)` 上；同一 case 可以同时属于多个进化对象，`member_id` 标明进化对象内成员。
- 归因报告与缓存带 `evolution_object_id` + `member_id`；同一 case 在两个进化对象下各有归属，互不覆盖；UI 显示「进化对象 · 成员」。
- 同一成员可以同时出现在多个进化对象，进化对象都能保存、启用、启动、绑定与归因；同一进化对象内重复成员仍被拒绝；不再出现 `MEMBER_ALREADY_CONFIGURED`。
- 不新增/重命名表；`evolution_targets.id` 直接作为进化对象 ID；旧 `targetId` 别名与旧配置/run/probe 可读；旧对象入口单匹配行为不变，多匹配 409 `EVOLUTION_OBJECT_AMBIGUOUS` 并列出候选；迁移在 SQLite/MySQL 通过。
- 前后端测试、类型检查、契约检查与文档门禁通过；PR 提供同一成员多进化对象与进化对象级潜在关联的 Before/After 截图。

## 门禁与 CI

- `pnpm test:api:serial`、`pnpm test:db` / `pnpm test:db:mysql`、`pnpm test:web`、`pnpm typecheck`、`pnpm contract:check`、`pnpm verify:flow`。
- 列迁移/双方言迁移、候选回填与绑定代次刷新测试；UI 变更附 Before/After 证据；契约生成物禁止手改。
- 实现 PR 的提交与标题引用本 issue（`(#NNN)`），diff 落在 scope 内。

## 非目标

- 不新增 `evolution_objects` 表、不重命名 `evolution_targets`、不新增潜在关联表。
- 不做跨仓成员、多仓 run 或多基线 commit；不引入按仓库/子目录区分的对象身份。
- 不做进化对象合并、成员移动或一键重组；同一成员被多个进化对象选择由候选/归因列自然支持。
- 不重写历史 run、不删除历史 probe、不迁移旧 cache_key。
