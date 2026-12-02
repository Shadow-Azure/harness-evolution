# 0041 迁移允许 source_locator 为 NULL，不阻塞删列

[English](bugfix-allow-null-source-locator.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-93
milestone: bugfix
depends:
  - bugfix-88
priority: P2
status: in-progress
scope:
  - apps/api/**
  - .agents/**
  - docs/**
adr:
  - ../../notes/implemented/architecture/2026-12-02-payload-column-offload.md
github:
  number: 718
  url: https://github.com/Shadow-Azure/harness-evolution/issues/718
```

## 背景

#701 的 `0041_drop_trajectory_payload` 在删除 `trajectory_payloads.payload` 前要求全表 `source_locator IS NOT NULL`，否则抛 `RuntimeError("run backfill-locators first")`。但历史数据中存在回填无法覆盖或无法执行的行（来源记录不满足推导条件、回填尚未或无法运行），`source_locator` 会保持 NULL。这些行会让迁移永久失败，数据库停在 0040，`payload` 列无法删除。

需求方确认：允许 `source_locator` 为 NULL，迁移不因这些历史行阻塞；这些行的原文放弃重拉能力，读取时按既有 `unresolved` 语义抛 `PAYLOAD_LOCATOR_UNRESOLVED`。

## 目标

- 0041 在存在 `source_locator IS NULL` 行时仍完成删除 `payload` 列，不再抛异常。
- NULL 行保持 NULL，不写入伪造的 locator，也不在迁移里做回填。
- 测试、Agent Note 与部署顺序说明与新行为一致。
- 迁移的表/列不存在幂等短路与降级路径保持不变。

## 设计依据

- [06 §3.0 `trajectory_payloads`](../../../plans/fullstack-design/06-database-design.md)：索引表边界；原文按定位符从上游回拉。
- Agent Note [`2026-12-02-payload-column-offload`](../../notes/implemented/architecture/2026-12-02-payload-column-offload.md)：删列决策与回退路径。
- GitHub issue [#701](https://github.com/Shadow-Azure/harness-evolution/issues/701)：删列与回填顺序的原始实现口径。

## 实现内容

**迁移 `apps/api/alembic/versions/0041_drop_trajectory_payload.py`**：删除 `SELECT COUNT(*) … WHERE source_locator IS NULL` 与对应的 `RuntimeError`；保留表不存在、`payload` 列已不存在的幂等短路，双方言删列逻辑不变。

**测试 `apps/api/tests/test_database.py`**：原 `test_drop_payload_migration_requires_backfilled_locators` 改为验证“存在 NULL locator 行时迁移成功”——同时插入一条 NULL locator 行与一条已回填行，升级到 0041 后断言 `payload` 列消失、NULL 行仍为 NULL、版本号为 `0041`。

**Agent Note `2026-12-02-payload-column-offload`（中英成对）**：Decision 段去掉前置断言描述，记录允许 NULL 的边界与代价；Alternatives 段把“迁移前置断言”改为被否方案并写明否决理由；Consequences 段把“升级前必须先回填”改为“回填只决定历史行是否保留重拉能力”。

**其它**：搜索并修正 `test_runtime_migration.py` 等仍以“先回填再迁移”为硬顺序的注释描述。

## 实施步骤

1. 新建本 issue 三件套并经 `pnpm flow:sync` 回填 GitHub 编号。
2. 修改 0041 迁移与 `test_database.py` 用例。
3. 更新 Agent Note 双侧与相关注释。
4. 运行迁移测试、API lint/typecheck、`pnpm verify:flow`、`pnpm lint:docs`。

## 依赖与交付边界

- 依赖：bugfix-88（#701 的删列实现）。
- 只调整 0041 的准入条件与描述，不改变 0040 的列定义、不改变回填接口 `backfill_source_locators` 的语义。
- 非目标：给无法回填的行恢复原文；在迁移内执行回填。

## 独立验证

```sh
cd apps/api && .venv/bin/python -m pytest tests/test_database.py -k drop_payload_migration -m "not mysql"
pnpm lint:api
pnpm typecheck:api
pnpm verify:flow
pnpm lint:docs
```

- 迁移测试通过：NULL locator 行存在时 0041 成功升级，`payload` 列被删除，`source_locator` 仍为 NULL。
- lint、typecheck 与流程/文档门禁无报错。

## 验收标准

- 含 `source_locator IS NULL` 行的库可从 0040 正常升级到 0041，迁移不再抛 `RuntimeError`。
- 迁移后 NULL 行仍为 NULL；读取路径按既有 `unresolved` 语义处理，不出现伪造 locator。
- 迁移的表/列不存在短路与降级路径行为不变，版本号断言仍为 `0041`。
- Agent Note 双侧描述与新行为一致，配对门禁通过。

## 门禁与 CI

- `pnpm verify:flow`：issue 编号、依赖、正文契约与 PR `(#N)` 关联。
- `pnpm lint:api` / `pnpm typecheck:api`：迁移与测试的静态检查。
- `pnpm test:db`（SQLite `not mysql`）：0041 迁移用例。
- `pnpm lint:docs`：Agent Note 骨架、双语配对与词数预算。

## 非目标

- 不回填无法推导的历史 locator，也不在迁移中联网补数据。
- 不保留 `payload` 列，不为 NULL 行保存本地原文副本。
- 不调整回填接口的鉴权、返回结构与 `unresolved` 语义。
