# Agent Note: 删除 trajectory_payloads 原文列，数据库只存索引与定位符

Status: implemented

[English](2026-12-02-payload-column-offload.en.md) | 中文

## Problem

`trajectory_payloads.payload` 曾以 LONGTEXT 双写：读路径归零后（[2026-12-02-root-streaming-replay-passthrough](../feature/2026-12-02-root-streaming-replay-passthrough.md) 已把 `RootPayload` 切到 `PayloadStore` / 内存直通），该列仍占据表体积、仍随 binlog 与备份复制，且"同一轨迹只有一份原文"的决策记录（`2026-10-26-upstream-trace-contract`）如今由上游单独满足，数据库副本成了纯冗余。三个前提已确认：上游长期保留轨迹原文、归因不要求上游内容与导入时逐字匹配、session-query 并发预算为 5。残留的原文写入只有三处：fixture seed、直接 `INSERT … payload=…` 的测试、以及契约与常驻文档里"payload 表"的措辞。

## Decision

迁移 `0041_drop_trajectory_payload` 双方言删列，不因历史行缺 locator 而阻塞：`source_locator` 保持可空，无法回填的行以 NULL 落库，删列后这些行放弃重拉能力，读取按既有 `unresolved` 语义抛 `PAYLOAD_LOCATOR_UNRESOLVED`；MySQL 走 `ALTER TABLE … DROP COLUMN`，SQLite 走 `batch_alter_table` 重建表并保留主键与索引。模型删列后 `trajectory_payloads` 只剩索引字段与 locator；`write_local_payloads` 与 fixture seed 的 values 去掉 `payload` 键（hash 判定沿用 bugfix-85 的 content_hash 比较）。grep 型单测锁定两条红线：`app/` 源码零 `trajectory_payloads.c.payload` 引用、INSERT 语句不绑定 `payload` 列。测试直插改走 `tests.support.seed_payload`：写索引行并把原文落到进程级临时文件，经 `local_file` 定位符指回；`tests.support.root_payloads` 读侧按 locator 还原字节，供 `DbSeededFakeStore` 惰性播种。契约 `AcquisitionStatusResponse.payload_table` 描述改为"索引表名；原文按定位符从上游重拉，不在此表"，字段值不变。

## Alternatives considered

删列前先做"从上游重灌"的重建迁移被否：重灌要为每个 root 调上游并逐字比对，失败模式（404、并发限流）会把一次 DDL 变成一次数据迁移事故；前提已确认上游长期保留，原文从未真正离开，无需重灌。该回退路径仅记录：若未来需要本地副本，新增一张重建迁移从上游拉回并写新列，不在本 issue 实现。迁移不做 `OPTIMIZE` 被否成"迁移内做"：MySQL 的 `DROP COLUMN` 只标删除，空间回收靠低峰 `OPTIMIZE TABLE trajectory_payloads`，属于运维动作而非 schema 变更，放进迁移会让升级在低峰外长时间锁表。迁移前前置断言 `source_locator IS NULL` 行数为 0、要求先完成回填被否：历史数据确实可能存在回填无法覆盖或无法执行的行，断言会让升级永久失败。把回填挪进迁移同样被否：回填依赖 `session_query_base_url` 配置与 snapshot 形状，必须是管理员显式触发的独立步骤。部署顺序因此改为：可选先跑 backfill-locators（保留历史行的重拉能力）→ 部署 → 迁移删列 → 低峰 `OPTIMIZE TABLE trajectory_payloads` 回收空间，备份体积预期随 LONGTEXT 副本消失显著下降。

## Consequences

fixture seed 后派生表与改前逐字一致（仅 `trajectory_payloads` 由原文变定位符）；demo 环境由 `PayloadStore` 的 `local_file` 分支直接读 fixture 文件，无需 fake store。`local_file` 定位符指向开发机绝对路径的行在服务迁移后等价 `unresolved`，重拉会抛 `PAYLOAD_LOCATOR_UNRESOLVED`——这是既有语义，不是本列删除新增的风险。历史部署升级不再强制先跑 `POST /api/acquisition/backfill-locators`：未回填的行以 NULL locator 跑完 0041，原文不可重拉；回填只决定这些行是否保留重拉能力。迁移对 NULL 行的放行由数据库测试锁定。源码内不再有任何 LONGTEXT 轨迹副本的写路径，新增写路径若想恢复原文列会先被 grep 型单测拦截。
