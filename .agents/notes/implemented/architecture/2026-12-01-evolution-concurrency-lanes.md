# Agent Note: 自进化有界车道与可配并发

Status: implemented

[English](2026-12-01-evolution-concurrency-lanes.en.md) | 中文

## Problem

`JobRunner` 默认把没有注册 `concurrency_limit` 的 kind 全部放到一把进程级 `asyncio.Lock` 后面：`pull`、`sync`、`bad_case_root_sync`、`bad_case_catalog_sync` 与四个推进阶段共用这条串行 lane，只有 `evolution_prepare` 有独立车道且并发硬编码为 2。自进化执行的实际并发因此是 1，还要排在分钟级的同步任务之后；生产单进程部署时，进程内锁就是实际上限。直接调大全局锁会同时放开两条同步重放，触发 #612 已定位的重复重放、`source_records` 覆盖与唯一键冲突。

## Decision

- 同步域（`pull`、`sync`、`bad_case_root_sync`、`bad_case_catalog_sync`）继续共用全局串行 lane，行为不变。
- `evolution_prepare` 使用独立有界车道，`HE_EVOLUTION_PREPARE_CONCURRENCY`，默认 4，范围 1–8。
- `evolution_advance`、`evolution_apply`、`evolution_finalize`、`evolution_retry` 各自注册一条有界车道，共用 `HE_EVOLUTION_CONCURRENCY`，默认 4，范围 1–8。
- 只在装配处把配置传给 `register_handler(..., concurrency_limit=…)`；`JobRunner` 的 kind 级 semaphore 实现不动，也不改 `find_active` / `RUN_BUSY` 的同一 run 阶段互斥。
- 两组车道默认即放开；部署可用 `.env` 回落到 1–3，修改后重启 API 生效，不做热更新。

## Alternatives considered

- **直接调大全局 lane**：会同时放开 bad case 与 session 轨迹两条同步重放，重复重放、覆盖 `source_records` 与唯一键冲突的风险不可接受。
- **五个 evolution kind 共用一条车道**：prepare 与推进阶段的耗时、外部调用和资源占用差异大；共用会让 prepare 排队等待推进，或相反，无法独立调参。
- **保留 prepare 硬编码 2**：默认值与另一条车道不一致，也无法在不改代码的情况下收紧到 1。
- **在本 issue 一并拆分两条同步域**：需要 replay claim、payload/source_records 原子 upsert 与同步域拆分，超出「只放开自进化」的边界，留在 #612。

## Consequences

- 默认 4 相对原来的 1/2 是明显放大：AI agent 调用、git 克隆/推送、外部评测提交与数据库连接池会同时承压；上线后观察评测平台队列与连接池等待，必要时用配置回落。
- 同一 target/ref 的 prepare 仍被 git 缓存锁串行；只有不同 target/ref 才能并行。
- 两个同步域仍互相阻塞，本决策不改变该正确性边界。
- 四个执行阶段的 kind 级 semaphore 各自计数，跨阶段合计最多可达 4×4；需要跨阶段总上限时应改用命名 lane（#612），本 issue 按 #697 的装配约束不修改 `JobRunner`。
- 新增 evolution kind 必须显式注册 `concurrency_limit`，否则仍落到全局串行 lane；车道归属是装配期事实，不随 run 变化。
