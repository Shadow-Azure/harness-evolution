# MySQL 5.7 兼容实现计划（#801）

> `.agents/flow/issues/bugfix-mysql57-window-function-compat.md` 与 issue #801 是实现契约。提出人已明确要求 MySQL 5.7 可运行；开放问题从 `plans/fullstack-design/01/04/06` 取答案，不询问提出人。

**目标：** 去掉运行期 SQL 对 MySQL 8.0 窗口函数和 `utf8mb4_0900_bin` 的依赖，让 5.7 上的启动恢复、bad case 进度和归因缓存读取正常工作；CI 同时覆盖 5.7 与 8.4。

**架构：** 三条最新行查询改为 5.7 可执行的等价写法（反连接 / 分块 Python 折叠）；名称精确匹配改用 `utf8mb4_bin` + `CHAR_LENGTH` 守卫；不新增运行时版本门禁；文档最低版本改为 5.7+。

## 交互问题的设计答案

| 问题 | 答案来源 | 决定 |
|---|---|---|
| 是否支持 5.7？ | 提出人 2026-12-04 澄清；issue #801 | 支持；移除 8.0-only SQL，不采用“拒绝 5.7”的方案 B。 |
| 三条最新行查询怎么改？ | 05/06 语义 + 现有排序键 | `latest_interrupted` 用相关 `NOT EXISTS`；`latest_reports` 按 500-case 分块 Python 折叠；`analysis_progress` 一次 JOIN 后 Python 折叠。 |
| 0900 排序规则怎么办？ | MySQL 5.7 能力 | 改 `utf8mb4_bin`，并用 `CHAR_LENGTH` 保持 NO PAD 等值语义。 |
| 是否加版本门禁？ | 设计边界 | 不加运行时门禁；5.7+ 由文档和 CI 矩阵表达。 |
| CI 怎么覆盖？ | 09 R8 / 现有 mysql job | `mysql:5.7` + `mysql:8.4` 矩阵。 |
| 资源采购？ | 现有 GitHub Actions service container | 不需要外部 5.7；CI 自带。 |
| UI 影响？ | 原型没有 DB 版本面 | 无前端改动；冒烟只验证现有页面。 |

## Task 1: 查询改写

- [x] `jobs.latest_interrupted` 改为 null-safe 反连接。
- [x] `attributions.latest_reports` 改为分块 Python 折叠。
- [x] `bad_cases.analysis_progress` 改为一次 JOIN + Python 折叠。

## Task 2: 名称匹配

- [x] `candidate_sources.py` 用 `utf8mb4_bin` + `CHAR_LENGTH`。
- [x] `potential.py` 用 `utf8mb4_bin` + `CHAR_LENGTH`。
- [x] 静态测试禁止 `row_number(` 与 `utf8mb4_0900`。

## Task 3: CI 与文档

- [x] CI MySQL lane 改为 5.7 + 8.4 矩阵。
- [x] deployment/architecture/01/04/06 最低版本改 5.7+。
- [x] Agent Note `2026-12-04-mysql57-support`。
- [x] issue #801 标题/正文改为方案 A。

## Task 4: 验证

- [ ] SQLite 聚焦测试、全量 API、lint/typecheck。
- [ ] MySQL 5.7 + 8.4 CI 矩阵。
- [ ] `verify:flow`、`verify:docs`、`test:gates`。
- [ ] PR、CI、pr-review、冒烟、人工合并。
