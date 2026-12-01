This is by an automated agent, not a human.

# 修复进化对象总览页在未开启名称匹配时因逐版本重复聚合导致的加载慢

[English](bugfix-overview-targets-load-slow.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-81
milestone: bugfix
depends: []
priority: P2
status: ready
scope:
  - apps/api/**
  - .agents/**
  - plans/**
adr: []
github:
  number: 692
  url: https://github.com/Shadow-Azure/harness-evolution/issues/692
```

## 背景

2026-12-01 下午，提出人打开生产「进化对象总览」的「进化对象」页签（[http://8.149.232.63/workspaces/01M7KJ05ENF9784GPBDV544VB0/overview?tab=targets&range=90&grain=week](http://8.149.232.63/workspaces/01M7KJ05ENF9784GPBDV544VB0/overview?tab=targets&range=90&grain=week)），反馈首屏经常要等数秒；在空间里存在未开启名称匹配（成员 `matchByName=false`）的启用对象时更明显。复测时该空间有 3 个启用对象，全部 `matchByName=false`，三者的版本行数分别为 17、2、1；汇总为 28 个 Session、46 条 potential、24 条 attributed、6 条 nonTarget、16 条 unanalyzed，没有停用对象。页面只加载这几条数据，却稳定需要约 2 秒，说明瓶颈不是数据量，而是同一条数据被反复计算。

### 现象与测量

- 页签同时发出的 4 个目标读请求（对象列表、趋势、潜在 case、详情）并发执行时，整页墙钟 2.11～2.37 秒，5 轮复测一致；单个请求在并发下也要 2.1～2.4 秒。
- 单独串行测量：对象列表 0.66～0.95 秒、趋势 0.79～0.80 秒、潜在 case 0.83～1.05 秒、17 版本对象的详情 0.69～0.73 秒。
- 用同一个趋势端点按对象过滤：17 个版本的对象 0.74～0.80 秒，2 个版本的对象 0.13～0.27 秒，1 个版本的对象 0.10～0.12 秒，耗时随版本行数近似线性增长。
- 空闲超过 30 秒后第一次请求会多出固定 2 秒：`code-generator`（唯一使用裸 ref 的对象）详情从 2.059 秒回落到紧接其后的 0.063 秒；只含 `digest:` 的 17 版本对象在同样等待后仍是 0.69～0.73 秒。
- 把窗口缩到只有 1 条 case 的 1 天，对象列表仍出现 2.107 秒、随后 0.103 秒的同样形状，说明这 2 秒与 case 数量无关，来自版本内容解析。

### 复现方式

使用管理员登录后直接请求这 4 个读端点，记录 `time_total`；窗口固定 `range=90`，详情取 17 个版本的对象。凭据只在本机环境变量里使用，不写入仓库。该复现只读，不修改生产配置。

## 目标

- 在现有数据量下把页签首屏墙钟压到 1 秒以内，并消除空闲 30 秒后固定出现的 2 秒尖峰。
- 让匹配输入的数据库往返次数只随对象数增长，不随版本行数增长；每个对象在一次聚合内只装载一次窗口快照。
- 让页签的 4 个读端点共享同一次聚合，而不是各自完整重算。
- 名称匹配开启与关闭走同一条批量化路径，返回值、过滤语义与三态口径保持逐字不变。
- 不新增或修改 API 契约、不改前端交互、不改数据库结构。

## 设计依据

- [05 §4.18 总览与空间 Session 列表（V2）](../../../plans/fullstack-design/05-api-design.md#418-总览与空间-session-列表v2)：对象卡版本身份、`versionOptions`、`byVersion` 与名称匹配折叠为单个 `defaultRef` 行的既有契约，本 issue 的响应形状以此为准。
- [06 §7.5 V2 口径](../../../plans/fullstack-design/06-database-design.md#75-v2-口径空间--触发点--潜在--归因三态)：对象出现与进入点、潜在匹配与归因三态的唯一定义，批量化不得改变任何过滤规则。
- [07 §5.12 潜在匹配（service/evolution/potential.py）](../../../plans/fullstack-design/07-backend-implementation.md#512-潜在匹配serviceevolutionpotentialpy)：`PotentialMatcher` 负责关联、潜在策略与触发点排序；本 issue 只把「装载输入」与「按版本求值」拆开，规则仍留在共享匹配器。
- [Agent Note：成员级名称匹配开关](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/architecture/2026-11-27-member-name-match-switch.md)：解释 `matchByName=true` 为何把版本行折叠为 1 行，以及关闭时保留每个 body hash 版本行的原因；这是本 issue 与版本数关联的直接依据。

## 实现内容

### 定位过程

1. 前端 `TargetsOverview.vue` 在页签挂载时同时建立 4 个查询：对象列表（`listAllOverviewTargets`，`pageSize=50`）、目标趋势、潜在 case、选中对象详情；详情目标取自列表第一项，所以详情请求在列表返回后才发出，天然串行。
2. 4 个端点分别落到 `apps/api/app/api/overview.py` 的 `/overview/targets`、`/overview/targets/trend`、`/overview/targets/cases`、`/overview/targets/{targetId}/detail`。
3. 4 个端点最终都调用 `TargetOverviewService._analyses`；`_analyse_target` 先取该对象的 versions、runs、attribution links，然后对每个版本调用 `_evaluate_resolved`，逐个版本进入共享匹配器。
4. `PotentialMatcher.associated_sessions` 每次都会重新查询窗口 case、Session 元数据与对象事件；`potential_cases` 接着重新查询 Agent 节点与锚点事件。这 5 次查询与版本无关，但每个版本都会重复一遍；`_analyses` 顶层已经取过一次窗口 case，却没有传给下游复用。
5. `_analyse_target` 的 `match_by_name` 分支决定版本行数：开启时走 `_name_matched_version`，只产生 1 行；关闭时走 `_build_version_labels`，按观测到的 body hash 与历史报告版本产生 17 行。逐版本重复装载因此只在关闭名称匹配时被放大。
6. 版本解析还有第二条独立路径：`_resolve_version` 对每个版本套 `OVERVIEW_RESOLVE_TIMEOUT_SECONDS=2.0` 的超时；`TargetContentResolver` 只缓存成功结果，`SubprocessGitContent._ensure_commit` 对可复用缓存仍会联网刷新，而 `TargetOverviewService._failed_versions` 只把失败记住 30 秒。于是裸 ref 在每次 30 秒过期后重新尝试并稳定吃掉 2 秒；17 个 digest 版本不触发内容读取，所以详情耗时不变。
7. 按调用次数估算：一次全量 `_analyses` 为每个对象 3 次对象级查询，再加 `5×版本数` 次匹配查询；对象列表、趋势、潜在 case 各做一次全量（17+2+1 共 20 个版本），详情再做一次 17 个版本，整页约 400 次 SQL 往返，其中绝大部分来自同一窗口快照的重复读取。

### 根因

- **根因一（主因）**：逐个版本重复装载同一份匹配输入。匹配器的窗口 case、Session、对象事件、Agent、锚点本可在一次聚合里只读一次，再在内存中按版本过滤；现在却是 `版本数 × 5` 次查询加 `版本数 × case 数` 次求值，`_analyses` 已取得的 `facts` 也没有复用。
- **根因二（放大器）**：页签的 4 个读端点各自调用一次完整 `_analyses`，服务端没有请求级合并或单飞；详情还依赖列表结果串行发出。同一空间的同一窗口被完整计算 4 次，且单进程下互相争抢事件循环与数据库连接，四次计算相互叠加，页签墙钟达到单次请求的约 2～3 倍。
- **根因三（与名称匹配的关联）**：`matchByName=false` 时版本行等于观测到的所有 body hash（本空间 17 行）；`matchByName=true` 时折叠为 1 行。根因一、二的成本与版本行数成正比，所以关闭名称匹配的对象越多、body 变化越多，页面越慢。
- **根因四（「有时候」的固定 2 秒）**：裸 ref 的版本解析超过 overview 的 2 秒预算就按失败处理，失败只缓存 30 秒；因为成功缓存不覆盖失败、且下次仍会联网刷新目标内容，每次过期后的首个请求都会重新等待 2 秒。hash 模式还会因此把该版本静默算作未解析，版本不再贡献匹配关联的 Session（只剩历史报告别名命中的 case）；名称模式则退化为按名称关联。
- **根因五（附带浪费）**：详情卡片默认只展示最新 5 个版本（`versionLimit=5`），但 `_analyses` 仍先算完全部版本再切片；对象超过 50 个时，`listAllOverviewTargets` 的翻页会重复全量聚合，成本再乘页数。

### 解决方案

- **S1 匹配快照批量化（根因一）**：给共享 `PotentialMatcher` 增加显式的「装载一次、按版本求值」接口。一次装载得到窗口 case、Session 元数据、对象事件、Agent 节点与锚点事件；`associated_sessions` 与 `potential_cases` 保留现有签名作为兼容包装，内部先用同一装载器取快照。总览的 `_analyse_target` 对每个成员装载一次，然后在内存里按版本的 `observed_revisions` 过滤并求值；名称匹配开关、候选策略、触发点排序仍由共享匹配器决定。
- **S2 一次聚合、四处共享（根因二）**：在 `TargetOverviewService` 内按 `(workspace_id, 窗口起止, 启用对象集合与其配置指纹)` 缓存 `_analyses` 结果，并用单飞让并发请求等待同一个 Future；缓存 TTL 取与前端 `staleTime` 同量级的短值，作为安全网，同时在对象配置、bad case 上报、归因写入后显式失效。对象列表、趋势、潜在 case、详情因此共享一次计算；窗口或对象筛选不同的请求仍各自成键，不改变契约。
- **S3 详情按版本裁剪（根因五）**：详情先只构建版本标签（廉价，不跑匹配器），再只对 `versions[]` 显式请求的版本或最新 `versionLimit` 个版本求值；`versionLimit=0` 仍表示全部。列表与趋势继续覆盖全部版本，语义不变。
- **S4 版本解析预算（根因四）**：同一次聚合内按 `(repo, sub_dir, version)` 去重解析；overview 用「每个对象一个总预算」替代「每个版本 2 秒」，避免预算随版本数线性叠加；失败结果至少覆盖一次页面停留时间，不再每 30 秒重付；对已经是 `digest:`、`tag:`、`provider:` 的身份跳过内容读取，对可复用缓存不做无条件的联网刷新。preview 的 20 秒上限（见 #391）不在本 issue 调整范围内。
- **通用性边界**：批量化发生在共享匹配器而不是总览私有分支，启动向导、运行准备等调用方可以逐步接入同一快照接口且行为不变；缓存键由分析输入决定，不针对页签写死；两种名称匹配模式都走同一路径；不新增仅总览可用的版本过滤捷径。

## 实施步骤

1. 在 `PotentialMatcher` 增加快照装载与基于快照的求值入口，保留现有公开方法作为兼容包装；补「同一输入下快照路径与逐次装载路径结果逐字一致」的单测，覆盖名称匹配开/关、多成员与 knowledge。
2. 重构 `TargetOverviewService._analyse_target`：每个成员只装载一次快照，复用 `_analyses` 已取的 `facts`，在内存中按版本完成关联与潜在求值；保持 `TargetAnalysis` 的字段与排序不变。
3. 在 `TargetOverviewService` 增加带单飞和短 TTL 的 `_analyses` 缓存，接入对象配置、bad case 上报、归因写入的失效点；补并发合并与失效测试。
4. 让详情把请求的版本范围下推到求值阶段，补默认 5、显式 `versions[]`、`versionLimit=0` 三种路径的测试，确认 `stats` 与 `byVersion` 结果不变。
5. 收敛版本解析：一次聚合内去重、按对象总预算、失败缓存覆盖页面停留时间、可复用缓存避免无条件联网刷新；用假 resolver 与假内容源补超时和失败路径测试，不触碰 preview 的 20 秒常量。
6. 增加计数型仓储测试：断言窗口 case、Session、事件、Agent、锚点装载次数只随对象数增长，不随版本数增长；断言 4 个端点并发请求只触发一次聚合。用生产同数据量复测并记录墙钟与查询次数。
7. 补 Agent Note，记录生产证据、快照与缓存的取舍、失效范围及未覆盖的残余风险；跑门禁后提交 PR（标题带 `(#N)`）。

## 依赖与交付边界

- 依赖：无。#391 已记录 preview 冷克隆会触发 20 秒上限；本 issue 只在 overview 侧增加总预算与缓存，不修改该上限或启动向导文案。
- 交付边界：代码改 `apps/api/**` 与 `.agents/**`，检视文档按 [docs/review.md](../../../docs/review.md) 落 `plans/**`；不改 OpenAPI、前端、数据库结构或总览响应字段。若实现需要新增诊断字段（例如未解析版本计数），另开 issue，不在本 issue 夹带。

## 独立验证

```sh
pnpm test:api -- tests/m11-03-target-overview tests/m10-02-potential-matcher
pnpm test:api:serial -- tests/m11-03-target-overview
pnpm typecheck:api
pnpm lint:api
pnpm verify:flow
```

- 计数断言：单次 `_analyses` 中匹配输入装载次数与版本数无关；同一窗口的 4 个端点并发请求只产生一次装载（单飞命中）。
- 等价断言：名称匹配开/关、多成员、knowledge 场景的列表、趋势、case、详情响应与改动前 fixture 完全一致；缓存失效后重新计算的结果与关闭缓存一致。
- 生产复测：同数据量下页签墙钟小于 1 秒；空闲 30 秒后的首个请求不再固定多 2 秒；17 版本对象与 1 版本对象的耗时差收敛到常数倍以内，而不是版本数倍。
- 契约断言：`pnpm contract:check` 无 diff；不涉及前端构建与视觉对比。

## 验收标准

- 根因一、二被移除：数据库往返与匹配装载次数只随对象数增长；4 个目标读端点共享一次聚合，不再各自完整重算。
- 页面性能达到目标：当前数据量下首屏墙钟小于 1 秒，空闲 30 秒后无固定 2 秒尖峰；名称匹配关闭时不再出现 17 倍放大。
- 行为不变：名称匹配开/关、hash 模式、多成员、knowledge 的计算结果与改动前一致；不改变候选策略、三态口径或触发点排序。
- 版本解析：一次聚合内去重，失败缓存不再每 30 秒重付；未解析版本在名称模式下仍按名称关联，在 hash 模式下保持现有可见行为。
- 测试与门禁：快照等价、缓存单飞与失效、详情版本裁剪、解析预算均有单测；`pnpm test:api`、`pnpm typecheck:api`、`pnpm lint:api`、`pnpm verify:flow`、`pnpm contract:check` 全绿；Agent Note 已新增并记录生产复测数据。

## 门禁与 CI

- `pnpm verify:flow`：校验 issue 与 PR 标题的 `(#N)`、scope 覆盖和流程状态。
- `pnpm lint:api`、`pnpm typecheck:api`、`pnpm test:api`：常规 API lane；涉及数据库的用例按仓库约定补 `pnpm test:api:serial` 或 `pnpm test:db`。
- `pnpm contract:check`：本 issue 不改 OpenAPI，预期无 diff；若出现 diff 说明实现越界，需要回退而不是更新快照。
- `pnpm test:e2e -- --pattern overview`：仅当实现意外改变了用户可见行为时需要；纯后端性能修复不把它作为前置门禁。

## 非目标

- 不修改对象关联、潜在匹配、候选策略、触发点排序或名称匹配开关的语义。
- 不新增或修改 API 契约、前端页面、数据库表结构，也不改总览响应字段。
- 不调整 #391 的 preview 20 秒超时，不改启动向导的加载与报错交互。
- 不引入全局 HTTP 缓存、CDN、跨空间共享缓存或持久化聚合结果。
- 不迁移、回填或重算历史版本与归因报告。
- 不顺带优化无关的 summary、sources 等总览端点；它们不在本 issue 的验收范围。
