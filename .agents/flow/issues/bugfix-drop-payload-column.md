This is by an automated agent, not a human.

# 删除 trajectory_payloads.payload 列并收口契约、测试与文档

[English](bugfix-drop-payload-column.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-88
milestone: bugfix
depends: [bugfix-87]
priority: P2
status: in-progress
scope:
  - apps/api/**
  - packages/contracts/**
  - scripts/**
  - .github/workflows/ci.yml
  - .agents/**
  - plans/**
  - docs/**
adr: []
github:
  number: 701
  url: https://github.com/Shadow-Azure/harness-evolution/issues/701
```

## 背景

前序 issue 完成后，生产代码路径对 `trajectory_payloads.payload` 的读取已归零（bugfix-87 切读完成），但该列仍在双写、仍占据表体积、仍随 binlog 与备份复制。本 issue 把它删掉，并收口三处残留：直接 `INSERT … payload=…` 的测试、fixture seed、以及契约与常驻文档里对"payload 表"的描述。

讨论确定的最终形态是：数据库只存索引与来源定位符，原文按需从上游重拉；上游长期保留、归因不要求匹配、session-query 并发 5 三个前提已确认。决策记录 `2026-10-26-upstream-trace-contract` 要求"同一轨迹只有一份原文"——这一份现在在上游，数据库不再持有副本。

本仓库当前检出中不存在 issue 正文引用的 `plans/fullstack-design/19-trajectory-payload-offload.md`（`main` 与全部远端分支均无该文件），因此本 issue 以 GitHub issue #701 的正文为实现与验收口径；相关现状依据改用已存在的 04、06、07 设计文档与 Agent Note（`implemented/feature/2026-12-01-payload-source-locator-store.md`、`implemented/feature/2026-12-02-root-streaming-replay-passthrough.md`）。

## 目标

- 双方言迁移删除 `trajectory_payloads.payload`；迁移前断言所有行 `source_locator IS NOT NULL`，否则失败并提示先跑回填。
- fixture seed 不再写 `payload`；`LocalAgentPayload.content` 只用于计算 hash / line_count 与内存直通（bugfix-86 起 fixtures 已写 `local_file` 定位符指向 fixture 路径，demo 环境由 `PayloadStore` 的 `local_file` 分支直接读取）。
- `RootPayload` 的内容来自 `PayloadStore` 或内存（bugfix-87 已完成，本 issue 仅收口残留引用）。
- 直接插入 `payload` 的测试文件改用 `seed_payload()` helper（写索引行并注册到 fake store / 或经 `local_file` 定位符）。
- `AcquisitionStatusResponse.payload_table` 字段描述更新并 `contract:generate`；`docs/architecture.md` 数据层策略同步（中英成对）。
- Agent Note 一条记录整体方案与回退路径。

## 设计依据

- [06 §3 `trajectory_payloads`](../../../plans/fullstack-design/06-database-design.md)：索引表边界；本 issue 后该表不含原文字段。
- [07 §2 原始轨迹接入与归一化](../../../plans/fullstack-design/07-backend-implementation.md)：pull / 重放现状（bugfix-87 后无原文读取）。
- Agent Note `implemented/feature/2026-12-01-payload-source-locator-store.md`：`local_file` 分支让 fixtures 不需要 fake。
- Agent Note `implemented/feature/2026-12-02-root-streaming-replay-passthrough.md`：切读完成现状与部署顺序。
- GitHub issue [#701](https://github.com/Shadow-Azure/harness-evolution/issues/701)：在缺失 19 号设计文档时作为完整实现与验收口径。

## 实现内容

**迁移 `drop_trajectory_payload.py`（双方言）**：前置检查 `SELECT COUNT(*) FROM trajectory_payloads WHERE source_locator IS NULL` > 0 → `raise RuntimeError("run backfill-locators first")`；MySQL `ALTER TABLE … DROP COLUMN payload`；SQLite 走 `batch_alter_table` 重建表并保留索引与主键。

**`db/models/domain.py`**：删除 `payload` 列；若 `LONGTEXT` 不再被引用则移除 import。

**`db/crud/local_sessions.py`**：`values` 去掉 `payload`；`inserted / updated / unchanged` 按 bugfix-85 的 hash 判定（现状保留）；`source_type` 校验不变。

**`db/crud/acquisition_replay.py`**：确认 `list_root_payloads` / `_joined_payload_query` 已在 bugfix-87 迁出；本次仅清理残留的 payload 投影或导入（如无则跳过）。`RootPayload` 保留 `payload: str` 字段但只由 `PayloadStore` / 内存直通填充。

**fixtures（`db/crud/fixtures.py`）**：seed 不再写 `payload` 值（索引行 + `local_file` 定位符已就位，demo 由 `PayloadStore` 的 `local_file` 分支读取）。

**测试**：新增 `apps/api/tests/support/seed_payload.py`——`seed_payload(session, *, runtime_key, root_session_id, agent_id, agent_kind, content, locator=None) -> str`：计算 hash/line_count、写 `trajectory_payloads` 索引行（`source_locator` 默认按临时文件 `local_file` 落盘或调用方给定 locator）、并按需注册到测试 store。改造所有直接插入 `payload` 的测试文件（以 `grep "payload=" apps/api/tests` 实测清单为准，#701 正文列了 17 个文件的参考清单；断言对象是派生行与游标的，不改断言）。保留一个 grep 型单测：`apps/api/app` 下 `trajectory_payloads.c.payload` 零出现、写入 values 不含 `"payload"` 键。

**契约**：`AcquisitionStatusResponse.payload_table` 的 `Field(description=…)` 改为"索引表名；原文按定位符从上游重拉，不在此表"；值不变；`pnpm contract:generate` → `contract:check`；web 侧 fixture 值不变。

**文档**：`docs/architecture.md` 数据层策略把"pull 先写 `http_api` payload 再共享重放"一类描述改为"pull 先写索引行与定位符，同批内存直通重放；原文按需从上游重拉并校验 hash"；`architecture.en.md` 同步；`pnpm record:i18n -- docs/architecture.md`；`pnpm lint:docs` 过预算。

**Agent Note** `implemented/architecture/<date>-trajectory-payload-offload.md`（中英成对）：三个事实（读路径归零、定位符与 PayloadStore 就绪、fixtures local_file）、删列决策、回退路径（方案 B：从上游重灌的重建迁移不在本 issue 实现，仅记录）、部署影响：顺序为 backfill-locators → 部署 → 本迁移 → 低峰 `OPTIMIZE TABLE trajectory_payloads` 回收空间；备份体积预期显著下降。

## 实施步骤

1. 失败测试：`test_database.py` 断言 `trajectory_payloads.c` 不含 `payload`；grep 型单测（如尚无）。
2. 迁移（含前置断言）+ 模型 + `write_local_payloads` 清理。
3. fixtures seed 去掉 `payload` 写入；`pnpm fixtures:check && pnpm fixtures:seed` 后派生表与改前一致（`local_file` 分支可读）。
4. 新增 `seed_payload()`；改造直接插 `payload` 的测试文件；全量 `pnpm test:api`。
5. 契约描述 + `contract:generate`；web 测试。
6. `docs/architecture.md` 双侧 + `record:i18n`；Agent Note 双侧 + `record:i18n`。
7. `pnpm performance:report` 不强制；如跑 `--local` 对照 `trajectory_payloads` 体积变化并记录。

## 依赖与交付边界

- 依赖：bugfix-87（读者切换完成，对应 GitHub issue #704，已合入）。
- 非目标：见下。

## 独立验证

```sh
pnpm test:api
pnpm test:db && pnpm test:db:mysql
pnpm fixtures:check && pnpm fixtures:seed
pnpm contract:generate && pnpm contract:check
pnpm test:gates
pnpm typecheck && pnpm typecheck:web && pnpm lint:web
pnpm test:e2e
pnpm lint:docs && pnpm verify:docs
pnpm verify:flow
```

- `trajectory_payloads` 无 `payload` 列；`apps/api/app` 内无 `trajectory_payloads.c.payload` 引用。
- 测试文件无 `payload=` 直接插入；`test:api` 全绿。
- fixtures seed 后派生表与改前一致（`local_file` 分支可读）。
- `docs/architecture.md` 中英配对记录已重录；`lint:docs` / `verify:docs` 全绿。

## 验收标准

- 列已删；写入路径不再产生 LONGTEXT；派生表与 bugfix-87 后快照逐字一致。
- 契约、fixtures、测试、文档、Agent Note、流程门禁全绿。
- 运维顺序（backfill-locators → 部署 → 迁移 → OPTIMIZE）写入 Agent Note。

## 门禁与 CI

- 全量 `test:api`、双方言数据库、fixtures、契约、`test:gates`、TS 类型、web lint、E2E、docs（quick + full）、flow 门禁；grep 型单测，不新增脚本门禁。

## 非目标

- 不做本地读缓存、不改 `traces.json` 冻结格式、不做慢补、不调有界重放参数。
- 不改上游契约与 `PayloadStore` 接口。
- 不回填或迁移任何原文内容到其他存储（回退重建仅为记录，不在本 issue 实现）。
