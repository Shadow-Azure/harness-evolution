# 多成员归因一律无条件整对象联合：取消预绑定、命中门槛与 object 兜底

[English](bugfix-unconditional-joint-attribution.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-129
milestone: bugfix
depends:
  - bugfix-118
  - bugfix-121
priority: P2
status: in-progress
scope:
  - apps/api/app/service/evolution/**
  - apps/api/app/third_party_api/**
  - apps/api/app/api/**
  - apps/api/app/db/**
  - apps/api/tests/**
  - apps/web/src/pages/evolution/**
  - packages/contracts/**
  - tests/e2e/**
  - tests/support/**
  - plans/**
  - .agents/**
  - attribute-badcases/**
  - docs/**
adr: []
github:
  number: 867
  url: https://github.com/Shadow-Azure/harness-evolution/issues/867
```

## 背景

#829（bugfix-118）落地了多成员联合归因，但保留三条"平台预先决定归属"的规则：`_candidate_scope`（`apps/api/app/service/evolution/attribution.py`）先把"声明对象命中冻结成员"的 case 短路到 member——self case 的上报对象必然是成员之一，所以全部 self case 都在归因前被绑定到上报成员，输入 `object_members=()`，Skill 物理上看不到其他成员；discovery case 声明对象恰好是成员名时同样被预绑定。joint 只对多成员 EvolutionRunRecord 的 discovery 且 Session 行有成员命中时开放。BindingBatch 与无命中的 case 落 object 级兜底。

提出人确认：多成员进化对象的归因不应由平台预决定成员归属。self case 的上报成员与 Session 命中清单都是证据和提示，不是结论；跨成员根因（如 agent 上报的 self case 真实根因在其调用的 skill 成员）在 member-scope 输入下结构性不可见，这个信息通道不该按 bad case 类型关闭。因此多成员场景下 self 与 discovery 必须同规则：一律无条件整对象联合分析，预绑定、命中门槛、object 兜底全部退场。本 issue 显式修订 #829 中"self case 仍只归上报成员"的非目标。

无命中分支在正常数据里不可达：候选只会从"至少出场过一个冻结成员"的关联 Session 产生（`potential.py` 的 `associated_sessions_from` 只收有成员事件的 Session），`run.stats.sessionRows[].members` 必然非空。无命中只剩历史快照缺失、成员名漂移、BindingBatch、stats 结构异常四类数据形态场景；为此保留 object 兜底会把携带最强线索（上报成员）的 case 放进最粗粒度的对象桶。

## 目标

- 多成员（≥2 个冻结成员）场景下，self 与 discovery case 一律无条件走联合归因：不再按声明对象或 `member_id` 预绑定成员，不再要求 Session 命中，BindingBatch 同样走 joint；每个 case 只执行一次 Skill 调用，输入携带全部冻结成员。
- 上报成员与 Session 命中都降级为提示：`candidate.member_id` 在候选阶段继续按声明对象匹配写入，但仅作为上报成员提示随输入下发（from_bad_cases 保留 reporter），`hit_members` 保留 Session 命中提示；两者都不构成输出白名单，Skill 可归因到冻结集合内任意成员或判定无法归因。
- 联合输出沿用 #829/#121 契约：0..N 个 findings 加 case 级结论；0 个成员写 case 级 `unattributed`（`member_id=null`，不进成员/对象簇），1 个写成员行，多个写 N 份成员行加联合行；三种结果由 Skill 证据决定。
- 单成员 run/batch 保持 member 路径与缓存键字节兼容；object scope 不再产生新报告，历史 object 报告保持可读、对象桶继续服务旧数据。
- 第 3 步候选展示与第 4 步归因投影同步：多成员 run 的 self 行显示联合形态（联合行/逐对象行/未归因行），不再显示预绑定成员；统计口径把 self 纳入 joint 计数。

## 设计依据

- [`plans/fullstack-design/18-multi-member-evolution-target.md` §5.2 绑定归因](../../../plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因)：多成员候选归属与对象级兜底的既有描述，本 issue 合并后需同步修订该节"self 仍归上报成员"的表述。
- [`plans/fullstack-design/18-multi-member-evolution-target.md` §6.4 run 详情](../../../plans/fullstack-design/18-multi-member-evolution-target.md#64-run-详情)：第 4 步联合行/成员行/未归因行的展示契约。
- [`plans/fullstack-design/07-backend-implementation.md`](../../../plans/fullstack-design/07-backend-implementation.md)：归因 runner、执行器与报告持久化分层。
- [Agent Note：多成员联合归因按对象拆分](../../notes/implemented/feature/2026-12-05-joint-member-attribution.md)：#829 落地记录与联合输入/报告契约。
- [Agent Note：多成员对象级归因报告与存量修复](../../notes/implemented/feature/2026-12-04-object-level-attribution-reports.md)：object scope 的既有实现与对象桶语义。
- 流程 issue：bugfix-118（#829 联合归因拆分）、bugfix-121（0 finding 空结论合法化）、bugfix-117（#828 case 级失败）。

## 实现内容

### 1. 路由：多成员一律 joint

- `_candidate_scope` 重写为：`len(_batch_targets(run)) <= 1` 返回 `member`，其余一律返回 `joint`；删除 `_target_for` 短路、`bad_case_type == "discovery"` 条件与 `_session_hit_targets` 门槛检查，docstring 同步"多成员一律联合、self 与 discovery 同规则"。
- `_candidate_targets` 对多成员返回全部冻结成员；`_member_target` 只保留单成员回退（`targets[0] if len(targets) == 1`），不再被多成员路径消费。
- BindingBatch 多成员同样返回 joint：删除 `isinstance(run, EvolutionRunRecord)` 限制；`_session_hit_targets` 降级为提示装配函数（batch 无 Session 快照时提示为空，不阻断 joint）。
- `required_keys`/`missing`/work item 循环按 joint 键 `(bad_case_id, None)` 判断整组完成；核对 BindingBatch 的 `linked_probe_ids` 缺口（当前 batch 不读 junction 表），补齐绑定批次的联合整组补跑语义或明确其复用规则。
- `object` scope 分支与 `object_cases` 通道退场：多成员不再产生 `scope="object"` 新报告；`_build_input` 的 object/joint 共享分支保留 joint，object 死代码与对象桶新写入一并移除（读路径保留兼容历史行）。

### 2. 输入与提示语义

- `_build_input` 的 member 分支只剩单成员 run；joint 分支对 run 与 batch 统一生效，`probe_object=evolution_object_id`、`object_version=成员清单 hash`、`object_members=全部成员`。
- `AttributionInput`/`input_badcase.json`/manifest 增加上报成员提示（复用 `candidate.member_id` 或新增 `reported_by` 字段，契约先改 `packages/contracts`），并保留 `hit_members` 提示；两字段都标注"hint, not whitelist"。
- `local_attribution.py` 的平台 `INSTRUCTIONS` 删除 "A self case keeps the reporting member"，改为"self 与 discovery 一样基于全部成员定义与案例证据联合分析，0/1/N 均合法；上报成员与 Session 命中只是提示"；additive/neutral 保持：legacy `--conclusion` 单报告路径与 v2 归一化不动。
- 默认 `attribute-badcases/SKILL.md` 的 self 步骤改为联合分析（读取全部成员定义、输出 findings 或 case 级未归因），保留"上报成员提示可优先验证"的说明；writer/`make_probe_report.py` 无 schema 变化（v3 findings 已支持 0/1/N）。

### 3. 候选与第 3 步展示

- 候选阶段 `potential.py` 继续按声明对象写入 `candidate.member_id`（作为上报成员提示），但不改变路由；第 3 步 `_v2_potential_rows` 对多成员 run 的所有行显示联合口径（`object_level` 字段退役为仅历史 run 展示），hit_members 提示照旧。

### 4. 第 4 步投影、聚类与统计

- 第 4 步 self case 按 joint 行展开（联合行 + 逐对象 findings 行，或未归因行），与 discovery 无差别；统计卡 `joint_cases`/`unattributed_cases` 口径把 self 纳入，`AttributionRunSummary` 与 job observation 字段同步。
- 聚类只消费有成员归属的 findings 行；unattributed 不进簇；对象桶只读历史 object 报告；patch 允许范围仍按 findings 成员的 `subDir`。

### 5. 测试与契约

- `tests/attribution/`：self joint 0/1/N 三种持久化、discovery 声明对象为成员名仍 joint、无 Session 命中/历史快照缺失仍 joint、BindingBatch 双成员 joint 与单成员 batch member、单成员 run 缓存键字节不变、重试按整组补缺。
- `packages/contracts`：提示字段（reported_by/hit_members）跨端契约与 OpenAPI 重生成；`pnpm contract:generate`。
- Web：第 3/4 步组件测试覆盖 self 联合行、未归因行与旧 member/object 行兼容展示。

## 实施步骤

1. 先写失败测试：双成员 run 的 self case 0/1/N findings、BindingBatch 双成员 joint、单成员不变、无命中仍 joint。
2. 改 `_candidate_scope`/`_candidate_targets`/`_build_input`/`required_keys` 路由与 batch 链路，删除 object 新报告通道；改 `INSTRUCTIONS` 与默认 `SKILL.md`；改 contracts 提示字段并 `contract:generate`。
3. 改第 3/4 步投影、聚类与统计口径；补 web 组件测试。
4. 修订 plans/fullstack-design/18 §5.2/§6.4、新增 Agent Note（中英成对）、`pnpm record:i18n`。
5. 跑门禁与多成员 E2E（fake provider 断言一次执行、逐对象问题、self 与 discovery 同构），浏览器截图对照（不入库）。

## 依赖与交付边界

- 依赖：bugfix-118（#829 联合输入/报告契约、拆分持久化与缓存键已合入）、bugfix-121（0 finding 空结论合法化）。
- E2E 运行基建：`tests/support/runtime.mjs` 的 Windows 修复（pnpm.cmd spawn 的 shell 门控、taskkill 树终止、rm 重试护栏）是本 issue E2E 独立验证的必要伴随改动，随本 issue 一并交付。
- 自定义 Skill：self case 输入形态从 member 变为 joint，legacy v2 单报告由 runner 归一化，不强制迁移、不要求 v3 上传或 schema 选择。
- 缓存：self case 从 member 键变为 joint 键，历史 self 报告不再被新 run 复用，属预期行为，不做兼容回填。
- 不重跑、不回填历史 run；历史 member/object 报告在第 3/4 步与对象桶保持原样可读。
- 不改聚类算法本身、报告 schema v3、patch 允许范围并集规则、评测平台资产契约、归因 Skill 模型/Provider 选择。
- 不把生产 Session、截图或凭据写入仓库。

## 独立验证

```sh
pnpm test:api -- tests/attribution tests/attribution_jobs
pnpm test:web -- src/pages/evolution/components/StepAttributionJobs.test.ts src/pages/evolution/components/StepContent.test.ts
pnpm typecheck:api
pnpm typecheck:web
pnpm lint:api
pnpm lint:web
pnpm test:gates
pnpm verify:flow
pnpm contract:check
```

- 双成员 run 的 self case：fake provider 恰好被调用一次，`scope="joint"`，输入含全部成员与上报成员提示；0/1/N findings 分别落库为未归因行、单成员行、两成员行加联合行。
- discovery case 声明对象为成员名：仍 joint，不被预绑定。
- `run.stats` 无 `sessionRows` 或 members 名字漂移：仍 joint，输入提示为空，不落 object 报告。
- BindingBatch 双成员：joint；单成员 batch：member；单成员 run 的 self 缓存键与改造前逐字节一致。
- 第 4 步：self 显示联合行展开逐对象问题；聚类只见 findings 成员行；unattributed 不进簇；历史 object 报告仍在对象桶可读。
- 全部命令通过；浏览器截图覆盖 self 联合行、未归因行与单成员 run 行（截图不入库）。

## 验收标准

- 多成员场景下 self 与 discovery 路由无差别：一律一次联合执行，平台不再有任何归因前成员绑定。
- 平台共享输入、`INSTRUCTIONS`、默认 `SKILL.md` 不再包含"self 归上报成员"的强制语义；上报成员与 Session 命中仅作提示下发。
- object scope 不再产生新报告；BindingBatch 与无命中 case 均走 joint；单成员 member 路径与缓存键不变。
- 0/1/N 三种 Skill 结果对 self 同样合法，分别持久化、展示、聚类（unattributed 不进簇）。
- API/Web/契约测试与门禁全部通过；多成员 E2E 证据覆盖 self 联合行。

## 门禁与 CI

- `pnpm test:api`、`pnpm test:web`、`pnpm typecheck:api`、`pnpm typecheck:web`、`pnpm lint:api`、`pnpm lint:web`、`pnpm test:gates`、`pnpm verify:flow`、`pnpm contract:check`。
- 覆盖率不低于 80%；同一 PR 内新增 Agent Note（中英成对）并 `pnpm record:i18n` 重录本 issue 配对。

## 非目标

- 不改变单成员 run/batch 的 member 路径、缓存键与展示语义。
- 不改报告 schema v3、联合缓存键结构、聚类算法与 patch 允许范围；self 键变化不做兼容回填。
- 不迁移、不重跑历史 run；不删除历史 object 报告读路径与对象桶展示。
- 不重写/强制升级自定义 Skill 包，不新增 v3 上传或管理页 schema 选择；v2 单报告继续归一化。
- 不改变 #117 的 case 级失败语义；联合执行失败仍按 case 记录、不写 findings。
- 不改进化对象配置、评测平台资产契约、归因 Skill 的模型/Provider 选择。
- 不把生产 Session、截图或凭据写入仓库。
