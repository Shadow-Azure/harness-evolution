# 自进化任务并发可配：evolution 阶段拆出全局串行 lane

[English](bugfix-evolution-concurrency-lanes.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-83
milestone: bugfix
depends: []
priority: P2
status: ready
scope:
  - .agents/flow/issues/bugfix-evolution-concurrency-lanes*
  - .agents/notes/**
  - .env.example
  - apps/api/app/config.py
  - apps/api/app/main.py
  - apps/api/tests/**
  - docs/architecture.md
  - docs/architecture.en.md
  - docs/architecture.i18n.yaml
  - plans/fullstack-design/04-backend-architecture.md
  - plans/fullstack-design/07-backend-implementation.md
  - scripts/doc-budgets.manifest.json
  - .agents/flow/issues/bugfix-evolution-pause-resume*
  - plans/2026-12-01-pr698-review.md
  - .agents/flow/issues/bugfix-bounded-version-replay*
adr:
  - ../../notes/implemented/architecture/2026-12-01-evolution-concurrency-lanes.md
github:
  number: 697
  url: https://github.com/Shadow-Azure/harness-evolution/issues/697
```

## 背景

`JobRunner` 默认只用一把进程级 `asyncio.Lock`：没有单独注册 `concurrency_limit` 的 handler 全部落到这条串行 lane，一次只执行一个。当前 `pull`、`sync`、`bad_case_root_sync`、`bad_case_catalog_sync` 与 `evolution_advance/apply/finalize/retry` 共用它；只有 `evolution_prepare` 有独立车道，且并发硬编码为 2。因此自进化执行的实际并发是 1，还会排在 600 秒级的 bad case root 同步之后；生产单进程直接 `python -m app`，进程内锁就是实际上限。

上游讨论与完整分析见 [#697](https://github.com/Shadow-Azure/harness-evolution/issues/697) 与 [#612](https://github.com/Shadow-Azure/harness-evolution/issues/612)。直接调大全局 lane 会同时放开两条同步重放，触发 #612 已定位的重复重放、`source_records` 覆盖与唯一键冲突；安全路径是把 evolution 阶段拆到独立车道并做成可配 N。

## 目标

- 自进化执行阶段（`evolution_advance/apply/finalize/retry`）各自使用有界车道，共用 `HE_EVOLUTION_CONCURRENCY`，默认 4。
- `evolution_prepare` 使用独立有界车道，默认 4，可由 `HE_EVOLUTION_PREPARE_CONCURRENCY` 调整，去掉硬编码 2。
- 两个同步域（pull/sync/bad_case 两类同步）继续共用串行 lane，互相阻塞行为不变。
- 同一 run 同时只允许一个活跃阶段，`RUN_BUSY` 语义不变。
- 以本 issue 记录诉求、讨论过程与最终方案。

## 设计依据

- [04 §7 任务与进度](../../../plans/fullstack-design/04-backend-architecture.md)：`JobRunner` 串行执行与「未来并行/CI 时新增 executor 实现」的边界。
- [07 §5.4 执行引擎](../../../plans/fullstack-design/07-backend-implementation.md)：阶段方法是一个短 job，并发与崩溃恢复语义不变。
- [07 §6.1 串行执行器](../../../plans/fullstack-design/07-backend-implementation.md)：`submit` 落 `job_runs`、handler 注册与重启恢复。

## 实现内容

### 配置

- `Settings` 新增 `evolution_concurrency` 与 `evolution_prepare_concurrency`，均为 `Field(default=4, ge=1, le=8)`；空值视为默认，修改后重启 API 生效，不做运行期热更新。
- `.env.example` 在归因并发项旁登记两个可选配置及默认值。

### 装配

- `apps/api/app/main.py` 的 `evolution_prepare` 改用 `resolved_settings.evolution_prepare_concurrency`；`evolution_advance`、`evolution_apply`、`evolution_finalize`、`evolution_retry` 分别用 `resolved_settings.evolution_concurrency` 注册 `concurrency_limit`。
- 不改 `apps/api/app/service/jobs.py` 的车道实现：`register_handler(..., concurrency_limit=…)` 已支持 kind 级 semaphore。

### 测试

- Settings 默认值、1–8 边界与越界拒绝。
- 默认 4 时最多 4 个不同 run 的 `evolution_advance` 并行；设为 1 时严格串行。
- 默认 4 时最多 4 个 `evolution_prepare` 并行；设为 1 时串行。
- 一个慢 `sync` 运行期间 `evolution_advance` 能立即开始，不再排在全局 lane 之后。
- 同一 run 的第二阶段仍返回 `RUN_BUSY`；更新依赖旧默认值（prepare 2 / 其余 1）的测试与断言。

### 文档

- `docs/architecture.md` / `docs/architecture.en.md`：把「常规任务串行」更新为「同步域串行 + 自进化有界车道」，并运行 `pnpm record:i18n -- docs/architecture.md`。
- `plans/fullstack-design/04-backend-architecture.md` 与 `07-backend-implementation.md`：把执行拓扑更新为同步域串行、evolution 有界车道的现状。
- 新增 Agent Note，记录「为什么先隔离 evolution 而不是调大全局 lane」及与 #612 的边界。

## 实施步骤

1. 按仓库流程创建 flow issue，`github.number` 指向 #697。
2. 修改 `apps/api/app/config.py`、`apps/api/app/main.py`、`.env.example`，补 Settings 默认值/边界测试。
3. 补 JobRunner 车道隔离与并发测试，更新依赖旧默认值的断言。
4. 更新 `docs/architecture` 双语、`plans/fullstack-design` 执行拓扑与 Agent Note。
5. 运行独立验证命令，提交带 `(#697)` 的 PR，CI 通过后按流程交付。

## 依赖与交付边界

- 依赖：无。基于当前 `Settings`、`JobRunner.register_handler` 与 `main.py` 的装配。
- 交付边界：`.agents/**`（本 issue 三件套与 Agent Note）、`.env.example`、`apps/api/app/config.py`、`apps/api/app/main.py`、`apps/api/tests/**`、`docs/architecture.*`、`plans/fullstack-design/04-backend-architecture.md`、`plans/fullstack-design/07-backend-implementation.md`。
- 不改 `apps/api/app/service/jobs.py`、`db/crud/jobs.py`、同步域服务、前端、契约、SSE 与 run 状态机。
- 触发条件：自进化任务需要在同步任务之外独立并发，或需要按部署条件收紧并发。

## 独立验证

```sh
pnpm lint:api
pnpm typecheck:api
pnpm test:api
pnpm test:gates
pnpm verify:docs
pnpm verify:flow
```

- 默认配置（不设两个 env）下，prepare 与四个执行阶段各自默认 4；现有 job/evolution 测试按新默认更新后全部通过。
- 默认 4 时，最多 4 个不同 run 的 advance 同时进入 handler；设 1 时严格串行；同一 run 的第二个阶段仍返回 `RUN_BUSY`。
- 默认 4 时最多 4 个 prepare 同时运行；设 1 时 prepare 串行。
- 一个长时间 sync（模拟 600s）运行期间，`evolution_advance` 能立即开始，不再排在全局 lane 末尾。
- 文档双语配对门禁与 flow 门禁通过。

## 验收标准

- 两个配置默认值都是 4，范围为 1–8；越界值在 `Settings` 解析时被拒绝。
- `evolution_advance/apply/finalize/retry` 不再使用全局 `_worker_lock`，各自受 `HE_EVOLUTION_CONCURRENCY` 约束。
- `evolution_prepare` 不再硬编码 2，受 `HE_EVOLUTION_PREPARE_CONCURRENCY` 约束。
- 同步域仍严格串行，slow sync 不阻塞 evolution；同一 run 的第二阶段仍抛 `RUN_BUSY`。
- `docs/architecture` 双语文档、设计文档与 Agent Note 同步更新；`.env.example` 登记两个配置。
- 不新增 Secret、不改 API 契约、不改前端与评测流程。

## 门禁与 CI

- `pnpm lint:api`、`pnpm typecheck:api`、`pnpm test:api`、`pnpm test:gates`、`pnpm verify:docs`、`pnpm verify:flow` 由常规 CI lane 执行。
- 不涉及 OpenAPI 或前端，无需 `contract:generate`、`typecheck:web`、`test:e2e`。
- Agent Note 与流程三件套分别按 `.agents/notes/README.md`、`.agents/flow/README.md` 校验。

## 非目标

- 不拆分 bad case 上游同步与 session 轨迹上游同步（仍共用全局串行 lane）。
- 不改 replay claim、`trajectory_payloads` / `source_records` 的写入语义。
- 不改 attribution batch/case 默认值与评测平台并发。
- 不改前端、契约、SSE 事件与 run 状态机。
- 不做多实例 worker / `SKIP LOCKED`。
