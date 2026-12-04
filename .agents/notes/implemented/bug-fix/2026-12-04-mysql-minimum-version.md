# Agent Note: MySQL 最低版本为 8.0.17

Status: implemented

[English](2026-12-04-mysql-minimum-version.en.md) | 中文

## Problem

生产方言只支持 MySQL 8，但代码实际依赖两个 8.0 才有的能力：`candidate_sources.py` 与 `potential.py` 在 MySQL 上使用 `utf8mb4_0900_bin`，而 `utf8mb4_0900_bin` 自 8.0.17 才提供；`jobs.latest_interrupted`、`bad_cases.analysis_progress`、`attributions.latest_reports` 使用 `ROW_NUMBER() OVER`。当环境实际是 MySQL 5.7 时，启动恢复的窗口函数查询以 1064 失败，`/api/health` 变成 503；`analysis_progress` 还会捕获异常并返回全 0，掩盖根因。文档只写“MySQL 8”，既没有写 8.0.17 的下限，也没有运行时校验，导致“支持矩阵”与真实行为不一致。

## Decision

应用的最低 MySQL 版本定为 **8.0.17+**，不支持 MySQL 5.7、8.0.0–8.0.16 和 MariaDB。`MySqlDatabase` 所在层提供只读的 `SELECT VERSION()` 检查；`main.py` 在 `database.start()` 之后、Alembic 迁移之前调用。同一校验也挂在 `alembic/env.py` 的迁移入口，覆盖 `deploy/release.sh` 在应用 lifespan 之外执行的裸 `alembic upgrade head`。版本不满足时抛出 `UnsupportedDatabaseVersionError`（`code=DATABASE_VERSION_UNSUPPORTED`），lifespan 把不含凭据的版本错误写入 `database_start_error`，`/api/health` 返回 503，后续 scheduler、poller 与 job 恢复不启动。`/api/health` 的 `db.error` 仍是自由字符串，因此不扩 OpenAPI 契约。SQLite 路径不执行该检查。`docs/deployment.md`、`docs/architecture.md` 与 `plans/fullstack-design/01/04/06` 的最低版本同步改为 8.0.17+。

## Alternatives considered

- **方案 A：改写窗口函数与 `0900` 排序规则以支持 5.7**：否决。设计文档把 MySQL 8 定为唯一生产主库，5.7 已退出支持；还要改写 3 条排序语义敏感的最新行查询、改变 `utf8mb4_bin` 的 PAD/重音行为，并新增 5.7 CI lane，收益与测试面不匹配。
- **只在文档写 8.0.17+**：否决。环境仍会在查询层抛 1064/1273，且 `analysis_progress` 会把错误降级成“没有数据”；没有启动期边界，问题会继续以误导性形式出现。
- **只在 CI 增加版本矩阵**：否决。CI 只能证明已覆盖的版本，不能阻止生产把 5.7 指过来；启动检查才是运行时契约。
- **在 `MySqlDatabase.start()` 里查版本**：否决。`start()` 的既有语义是只建 engine、不把数据库不可达变成启动崩溃；版本检查放在 lifespan 的独立 phase，保留“DB 不可达由 health 报告”的边界。

## Consequences

- MySQL 5.7/8.0.16 环境在启动阶段得到明确的“MySQL 8.0.17 or newer is required”，不再进入半启动或静默归零；升级数据库是运维动作。
- 每次启动多一次只读的 `SELECT VERSION()`；如果数据库不可达，该检查与后续迁移一样由 lifespan 记录失败，错误文案保持通用。
- MariaDB 被显式拒绝，避免 10.x 版本号被误判为满足 MySQL 8.0.17；MySQL 兼容分支（例如 Aurora）不在本支持矩阵内，若以后要接入需要另做版本格式/能力探测。
- 设计文档说“库与表统一 `utf8mb4_0900_ai_ci`”，而 bootstrap 实际建库使用 `utf8mb4_unicode_ci`；这是既有的 collation 漂移，本次只补最低版本契约，不改已有库的 collation。
- 后续代码可以安全使用 8.0.17+ 的 SQL 能力；若产品以后要恢复 5.7 支持，需要按 issue #801 的方案 A 单独实现，而不是放宽这里的检查。
- 关联：[issue #801](../../../flow/issues/bugfix-mysql57-window-function-compat.md)、[部署文档](../../../../docs/deployment.md)、[数据库设计 06 §1](../../../../plans/fullstack-design/06-database-design.md)。
