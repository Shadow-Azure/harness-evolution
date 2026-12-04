# Agent Note: 支持 MySQL 5.7 运行期查询

Status: implemented

[English](2026-12-04-mysql57-support.en.md) | 中文

## Problem

服务此前把 MySQL 8 写成生产方言，但代码实际依赖两项 8.0 能力：`jobs.latest_interrupted`、`bad_cases.analysis_progress`、`attributions.latest_reports` 使用 `ROW_NUMBER() OVER`，`candidate_sources.py` 与 `potential.py` 在 MySQL 上使用 `utf8mb4_0900_bin`。接入 MySQL 5.7 时，窗口函数直接以 1064 失败；启动恢复路径会让 `/api/health` 变成 503，`analysis_progress` 还会把异常吞成全 0。0900 排序规则在 5.7 不存在（1273），即使改写窗口函数也仍会阻断候选源与潜在案例匹配。维护者明确要求 5.7 可运行，因此不能沿用“强制 8.0.17+”的版本门禁方案。

## Decision

- 三条最新行查询改为 MySQL 5.7 可执行的等价写法：`latest_interrupted` 用相关 `NOT EXISTS` 反连接保留 `(kind, ref_id)` 的最新行；`latest_reports` 在 500 个 case 的分块内按 `coalesce(analyzed_at, created_at)`、`probe_id` 折叠；`analysis_progress` 按 `verdict IS NULL`、`updated_at`、`id` 折叠后计数。三者的排序、空值和 tie-break 语义保持不变。
- MySQL 名称精确匹配从 `utf8mb4_0900_bin` 改为 `utf8mb4_bin`，并在等值条件上加 `CHAR_LENGTH` 守卫，避免 5.7 的 PAD SPACE 把尾随空格当成相等；SQLite 路径不变。
- CI 的 MySQL lane 改为 `mysql:5.7` + `mysql:8.4` 矩阵；5.7 负责正例，8.4 负责回归。
- `docs/deployment.md`、`docs/architecture.md` 与 `plans/fullstack-design/01/04/06` 的最低版本改为 5.7+；不再保留 8.0.17 门禁。
- 不新增版本门禁；5.7 以下不在支持范围，文档与 CI 矩阵是边界。

## Alternatives considered

- **强制 MySQL 8.0.17+ / 启动拒绝 5.7**：否决。这是 issue #801 初版的方案 B，但提出人明确要求 5.7 可运行，版本门禁只会把失败提前，不能满足交付目标。
- **只改窗口函数，保留 0900 排序规则**：否决。5.7 没有 `utf8mb4_0900_bin`，候选源和潜在案例匹配仍会报 1273。
- **只把 `utf8mb4_0900_bin` 换成 `utf8mb4_bin`，不处理 PAD 差异**：否决。5.7 的 `utf8mb4_bin` 是 PAD SPACE，尾随空格会改变“精确名称”语义；用 `CHAR_LENGTH` 守卫保持 NO PAD 等值。
- **在 Python 中对所有 case 全量折叠**：部分采用。`latest_reports` 本来按 500 case 分块，折叠成本可控；`analysis_progress` 仍走一次 JOIN 查询后在 Python 折叠，避免在 5.7 上写复杂的自连接。
- **新增 MySQL 5.6/MariaDB 支持**：不在本 issue 范围；只承诺 MySQL 5.7 与 8.4 的 CI 矩阵。

## Consequences

- MySQL 5.7 上三条查询不再产生窗口函数语法错误；启动恢复、bad case 进度、归因缓存读取都能执行。
- 5.7 的 0900 collation 依赖被移除；`utf8mb4_bin` + `CHAR_LENGTH` 保留大小写、重音与尾随空格的精确匹配语义，SQLite 路径不受影响。
- `analysis_progress` 和 `latest_reports` 把排序工作放到 Python，单次请求的行数由 case/chunk 约束；如果未来观测到热点，可再改为 5.7 兼容的派生表反连接，保持同样的排序键。
- MySQL 5.7 已 EOL；本次支持是维护者明确要求，CI 矩阵会持续覆盖 5.7 与 8.4，避免只验证一端。
- 后续代码不得再引入窗口函数或 `utf8mb4_0900`；新增静态测试会守住这个边界。
- 关联：[issue #801](../../../flow/issues/bugfix-mysql57-window-function-compat.md)、[部署文档](../../../../docs/deployment.md)、[数据库设计 06 §1](../../../../plans/fullstack-design/06-database-design.md)。
