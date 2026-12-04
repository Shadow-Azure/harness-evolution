# MySQL 最低版本门禁实现计划（#801）

> `.agents/flow/issues/bugfix-mysql57-window-function-compat.md` 与 issue #801 是实现契约。开放问题从 `plans/fullstack-design/01/04/06` 取答案，不询问提出人。

**目标：** 把 issue #801 的“MySQL 5.7 与 0900 排序规则”问题收敛为可执行的版本契约：不承诺 5.7，启动时要求 MySQL 8.0.17+；低于该版本时以明确错误进入健康检查失败，而不是在启动恢复、归因进度或名称过滤路径抛 1064/1273。

**架构：** `MySqlDatabase` 仍是唯一 MySQL 适配器；新增一个只读的 `SELECT VERSION()` 检查，由 `main.py` 的 lifespan 在 `database.start()` 之后、Alembic 迁移之前调用。检查失败抛出 `UnsupportedDatabaseVersionError`，lifespan 把可公开的版本错误写入 `database_start_error`；`/api/health` 用该消息返回 503。SQLite 路径不执行该检查。业务 CRUD 不改，因为 5.7 不在支持矩阵内。

## 交互问题的设计答案

| 问题 | 答案来源 | 决定 |
|---|---|---|
| 是否支持 MySQL 5.7？ | 01 §6 部署形态（`MySQL 8 主库`）、04 §4.1（`MySQL 8 是生产主库`）、06 §1（`默认 MySQL 8 主库`） | 不支持。设计文档把 MySQL 8 定为唯一生产方言；5.7 不在支持矩阵内。 |
| 实际最低版本是多少？ | 代码 `utf8mb4_0900_bin`（`candidate_sources.py:21`、`potential.py:226`）+ MySQL 8.0 文档（该排序规则 8.0.17 加入） | 8.0.17+。文档里的“MySQL 8”不够精确，必须写出 patch 下限。 |
| 5.7 上如何失败？ | 04 §4.1/§4.3（`Database.health()` 供 `/api/health`，API 进程仍可启动并给出明确错误） | 启动阶段做版本检查；失败写 `database_start_error`，`/api/health` 503，后续 scheduler/poller 不启动。 |
| 检查放在哪里？ | 04 §4.3（`Database` 只管连接/方言/事务/健康；`MySqlDatabase` 适配器） | 检查函数放 `app/db/mysql.py`；lifespan 调用；不把版本 SQL 散到业务 CRUD。 |
| 是否改窗口函数/0900 排序规则？ | 上述支持矩阵 | 不改。方案 B 保留现有 8.0-only SQL，只把“跑在 5.7”变成启动期明确错误；改写窗口函数属于方案 A，不在本计划。 |
| 是否涉及资源采购？ | 现有 CI `mysql:8.4` + 单测 mock 版本字符串 | 不需要买 MySQL 5.7。版本解析用单测覆盖 5.7/8.0.16/8.0.17/8.4；真实 MySQL 8.4 lane 继续验证。 |
| 是否涉及前端 UI？ | `plans/ui-prototype-v2/harness-evolution.html` 没有数据库版本/启动错误页面；本变更只改 `/api/health` 的错误文案 | 不改前端。冒烟测试只验证现有页面仍可加载，并与原型做无差异记录。 |
| 是否改迁移？ | 06 §1.2（启动自动 Alembic upgrade head） | 不改迁移；版本检查在迁移前，5.7 不会进入半迁移状态。 |

## Task 1: 版本检查与适配器边界

- [x] `app/db/mysql.py` 增加 `MINIMUM_MYSQL_VERSION = (8, 0, 17)`、`UnsupportedDatabaseVersionError`、版本解析与 `ensure_supported_mysql_version(database)`。
- [x] 解析 `SELECT VERSION()` 的 `major.minor.patch`，允许 `8.0.36-log` 一类后缀；显式拒绝 MariaDB，避免把 10.x 误判为通过。
- [x] 检查函数只读，使用 `database.session()`，不引入新连接或凭据日志。

## Task 2: lifespan 与 health

- [x] `main.py` 在 `database.start()` 后、`upgrade_database` 前调用检查；SQLite 路径跳过。
- [x] 失败时 lifespan 把版本错误写入 `database_start_error`；`/api/health` 使用该消息返回 503，不再固定为 `startup or migration failed`。
- [x] 现有启动/迁移失败的通用文案保持不变；版本错误不泄露连接串或凭据。
- [x] `alembic/env.py` 的迁移入口复用同一校验，覆盖 `deploy/release.sh` 在 lifespan 之外执行的 `alembic upgrade head`。

## Task 3: 测试

- [x] 新增版本解析/检查单测：`5.7.44`、`8.0.16`、`8.0.17`、`8.0.36-log`、`8.4.0`、MariaDB、无法解析。
- [x] 新增 health 集成测试：版本检查抛 `UnsupportedDatabaseVersionError` 时 `/api/health` 为 503，错误含 `8.0.17`，不含敏感连接信息。
- [ ] 确认 MySQL 8.4 现有 `test:db:mysql` 真库路径通过；SQLite 路径不执行检查（等待 CI mysql lane）。

## Task 4: 文档与 Agent Note

- [x] `docs/deployment.md` / `.en.md`、`docs/architecture.md` / `.en.md`、`plans/fullstack-design/01/04/06` 的 MySQL 版本表述改为 `8.0.17+`。
- [x] 新增 Agent Note `implemented/bug-fix/2026-12-04-mysql-minimum-version`（中英 + i18n），记录“不支持 5.7、最低 8.0.17、启动期失败”的决策与否决方案。
- [x] 更新 issue #801 的 flow 文件：`status: in-progress`、`adr` 指向上面的 Note。

## Task 5: 验收

- [x] `pnpm lint:api`、`pnpm typecheck:api`、聚焦 API 测试。
- [x] `pnpm verify:flow`、`pnpm verify:docs`、`pnpm test:gates`。
- [ ] `pnpm test:db:mysql`（或 CI mysql lane）。
- [ ] PR、CI、`pr-review`、`pr-review-fix`、`computer-use-smoke-reporting`/浏览器冒烟、截图对比原型、PR 描述附证据。

## 开发后的设计/原型校验

- **代码 vs 设计**：选择方案 B，与 01 §6、04 §4.1、06 §1 的“MySQL 8 生产主库”一致；把实际下限显式化为 8.0.17+，未改表结构、API/OpenAPI、迁移或前端。`04 §4.3` 的 `utf8mb4_0900_ai_ci` 与 bootstrap 的 `utf8mb4_unicode_ci` 是既有 collation 漂移，已在 Agent Note 记为独立事项，不在本 PR 改动。
- **UI vs 原型**：无前端改动；`plans/ui-prototype-v2/harness-evolution.html` 没有数据库版本/启动错误表面，原型对齐不适用。冒烟测试只验证现有 shell 与页面不回归，并记录与原型截图的无差异/不适用说明。
- **已知限制**：本机没有 MySQL 5.7；版本边界由单测覆盖，真实 8.4 lane 由 CI 验证，5.7/8.0.16 真库负例未执行。发布路径已由 Alembic env 预检查覆盖。
