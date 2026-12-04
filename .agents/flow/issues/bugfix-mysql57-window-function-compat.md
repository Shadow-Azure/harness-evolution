# 支持 MySQL 5.7：替换窗口函数与 0900 排序规则依赖

[English](bugfix-mysql57-window-function-compat.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-112
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/**
  - .github/workflows/**
  - deploy/**
  - docs/**
  - .agents/**
  - plans/**
  - scripts/**
  - tests/**
adr: [../../notes/implemented/bug-fix/2026-12-04-mysql57-support.md]
github:
  number: 801
  url: https://github.com/Shadow-Azure/harness-evolution/issues/801
```

## 背景

提出人要求服务能在 MySQL 5.7 上运行。代码级核实确认问题存在：3 条运行期查询使用 `ROW_NUMBER() OVER`（`jobs.latest_interrupted`、`bad_cases.analysis_progress`、`attributions.latest_reports`），另有 2 处对对象名强制 `utf8mb4_0900_bin`（`candidate_sources.py`、`potential.py`）。窗口函数在 5.7 上直接以 1064 失败；0900 排序规则在 5.7 不存在（1273），即使只改窗口函数也会阻断候选源和潜在案例匹配。

影响：5.7 上启动恢复失败并把 `/api/health` 变成 503；bad case 进度会被 `analysis_progress` 吞成全 0；潜在案例/归因缓存读取失败。仓库此前把 MySQL 8 写成生产方言、CI 只跑 8.4，但维护者现在明确选择**支持 5.7**，因此不能采用“强制 8.0.17+、拒绝 5.7”的方案 B。

根因：运行期 SQL 使用了 8.0-only 能力，而支持矩阵只写在文档里；SQLite 单测和 8.4 lane 都不会暴露 5.7 的解析失败。

## 目标

- MySQL 5.7 上启动恢复、bad case 进度、归因缓存读取三条路径不再因窗口函数或 0900 排序规则失败。
- 查询结果与排序语义保持不变：最新行选择、空值、同时间戳 tie-break、工作空间/对象/版本过滤都不变。
- CI 同时覆盖 MySQL 5.7（正例）和 8.4（回归）；文档把最低版本改为 5.7+。
- 增加静态门禁，防止再次引入 `ROW_NUMBER` 或 `utf8mb4_0900`。

## 设计依据

- [06 §1 存储策略与跨库约定](../../../plans/fullstack-design/06-database-design.md#1-存储策略与跨库约定)：MySQL 主库、SQLite 测试；本 issue 把生产方言的最低版本扩展到 5.7。
- [04 §4.1 目标与边界](../../../plans/fullstack-design/04-backend-architecture.md#41-目标与边界)：业务只依赖 `db/crud/` 与 `Database`，SQL 兼容性属于 repository 边界。
- [01 §6 部署形态](../../../plans/fullstack-design/01-architecture.md#6-部署形态与扩展路径)：单实例 MySQL 部署；最低版本与 CI 必须一致。
- [docs/deployment.md](https://github.com/Shadow-Azure/harness-evolution/blob/main/docs/deployment.md)：部署前置与排障入口，需要同步 5.7+。
- [09 §R8 测试策略](../../../plans/fullstack-design/09-review-guide.md)：SQLite/MySQL 双库门禁；把 MySQL lane 扩成 5.7+8.4 矩阵。
- 提出人 2026-12-04 的澄清：目标环境是 MySQL 5.7，必须可运行，而不是启动时拒绝。

## 实现内容

1. **`jobs.latest_interrupted`（`apps/api/app/db/crud/jobs.py`）**：把 `ROW_NUMBER` 改为相关 `NOT EXISTS` 反连接，按 `kind`、null-safe `ref_id` 和 `(created_at, id)` 选出最新行；`status='interrupted'`、`cancel_requested=false`、`attempt < max_attempts` 过滤保留在外层。SQLite 与 MySQL 5.7 都可执行。
2. **`attributions.latest_reports`（`apps/api/app/db/crud/attributions.py`）**：在现有 500-case 分块内查询候选行，用 Python 按 `coalesce(analyzed_at, created_at)`、`probe_id` 折叠出每 case 最新报告；返回字典、Skill 回退文案和 conclusion 不变。
3. **`bad_cases.analysis_progress`（`apps/api/app/db/crud/bad_cases.py`）**：一次 JOIN 查询取出 case/verdict/updated_at/id，在 Python 中按 `verdict IS NULL`、`updated_at`、`id` 折叠后计数；保留 workspace 关联过滤、legacy 状态映射、空结果降级边界。
4. **名称精确匹配（`candidate_sources.py`、`potential.py`）**：MySQL 从 `utf8mb4_0900_bin` 改为 `utf8mb4_bin`；等值条件加 `CHAR_LENGTH` 守卫，避免 5.7 的 PAD SPACE 让尾随空格相等。`_name` 仍用于 SELECT/GROUP/IN；SQLite 路径不变。
5. **CI 与文档**：MySQL lane 改为 `mysql:5.7` + `mysql:8.4` 矩阵；`docs/deployment.md`、`docs/architecture.md`、`plans/fullstack-design/01/04/06` 的最低版本改为 5.7+；新增 Agent Note 记录决策与取舍。
6. **静态门禁**：新增测试扫描 `app/`，禁止 `row_number(` 与 `utf8mb4_0900` 再次出现。

## 实施步骤

1. 改写 `latest_interrupted` 为反连接。
2. 改写 `latest_reports` 与 `analysis_progress` 的排序为 Python 折叠。
3. 替换两处 0900 排序规则并加长度守卫。
4. 在 CI 增加 MySQL 5.7 lane，保留 8.4 lane。
5. 更新部署/架构/设计文档与 Agent Note。
6. 跑 SQLite 全量、5.7/8.4 MySQL lane、`verify:flow`/`verify:docs`/`test:gates`。
7. 提交 PR、CI、pr-review、冒烟测试。

## 依赖与交付边界

- 依赖：CI 的 `mysql:5.7` service container；不采购外部数据库。无其他前置 issue。
- 交付边界：只改 3 条查询、2 处名称匹配、CI MySQL lane、文档/Note、静态门禁；不改表结构、API/OpenAPI、前端、外部表所有权。
- 非目标：不承诺 MySQL 5.6、MariaDB 或 Aurora；不改归因/候选算法；不改前端 UI；不保留 8.0.17 版本门禁。

## 独立验证

```sh
# SQLite and focused repository behavior
cd apps/api && uv run pytest tests/bugfix-112-mysql57 tests/attribution/test_binding_retries.py tests/workspaces/test_scope_associations.py tests/m6-16-bad-case-catalog-sync/test_catalog_sync_repository.py tests/bugfix-49-shutdown-recovery/test_startup_recovery.py -q

# Full API regression
pnpm test:api

# MySQL 5.7 and 8.4 lanes (CI matrix; set HE_DB_URL locally)
HE_DB_DIALECT=mysql HE_DB_URL='mysql+asyncmy://root:harness-test@127.0.0.1:3306/harness_evolution_test?charset=utf8mb4' HE_REQUIRE_MYSQL=1 pnpm test:db:mysql

# Process and docs gates
pnpm verify:flow
pnpm verify:docs
pnpm test:gates
```

- 预期：5.7 上三条查询返回与 8.4/SQLite 一致的结果；启动恢复不再 503；`analysis_progress` 返回真实计数；候选源/潜在案例名称过滤可用。
- 静态门禁：`app/` 不含 `row_number(` 与 `utf8mb4_0900`。
- 8.4 lane 与 SQLite 全量不回归；5.7 lane 必须通过。

## 验收标准

- MySQL 5.7 上服务可启动，`/api/health` 为 200；三条查询路径执行成功。
- 最新行选择、空值/同时间戳 tie-break、名称大小写/重音/尾随空格语义有测试或明确证据。
- CI MySQL lane 同时跑 5.7 与 8.4；8.4 与 SQLite 不回归。
- 文档与设计文档的最低版本一致为 5.7+；Agent Note 记录“支持 5.7、移除 0900/窗口函数”的决策与否决方案。
- 静态门禁在重新引入 8.0-only SQL 时变红。

## 门禁与 CI

- `pnpm test:api`、`pnpm test:db`、`pnpm test:db:mysql`（5.7 + 8.4）。
- `pnpm verify:flow`、`pnpm verify:docs`、`pnpm test:gates`。
- PR diff 门禁；新增 MySQL 5.7 lane 的 CI 证据写入 PR。

## 非目标

- 不支持 MySQL 5.6、MariaDB、Aurora 或其他 MySQL 兼容分支。
- 不改表结构、迁移、OpenAPI、前端或现有归因/候选算法。
- 不引入新的版本门禁；5.7 以下不在支持范围，由文档与 CI 矩阵表达。
- 不把 5.7 的 EOL 风险隐藏为“默认支持”；Note 记录这是维护者明确要求。
