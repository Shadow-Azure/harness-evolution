# MySQL 5.7 无法运行：窗口函数与 0900 排序规则等 8.0-only SQL 未兜底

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
adr: [../../notes/implemented/bug-fix/2026-12-04-mysql-minimum-version.md]
github:
  number: 801
  url: https://github.com/Shadow-Azure/harness-evolution/issues/801
```

## 背景

### 现象与结论

提出人反馈：服务接入 MySQL 5.7 时，查询因“不支持窗口函数”报错。本次先做代码级核实，不预设 5.7 一定在支持范围内。

结论：**在 MySQL 5.7 上问题存在，而且不是单条 SQL 的偶发问题。** 代码中有 3 条运行期查询使用 `ROW_NUMBER() OVER`，另有 2 处查询强制使用 `utf8mb4_0900_bin` 排序规则；两者都是 MySQL 8.0 才有的能力。仓库当前把 MySQL 8 写成生产方言（`docs/deployment.md:5,12`、`docs/architecture.md:35`、`plans/fullstack-design/04-backend-architecture.md:126`），CI 只跑 MySQL 8.4（`.github/workflows/ci.yml:355`），因此 5.7 不在声明矩阵内；但代码没有最低版本门禁，5.7 会在启动、列表和归因路径上以 1064/1273 的形式失败。严格说，这不是 MySQL 8 矩阵内的回归，而是**版本契约缺口**：代码隐含要求 MySQL 8.0.17+，文档只写“MySQL 8”，运行时也不校验。

### 分析过程

1. 全局检索 `row_number|rank|dense_rank|lag|lead|ntile|percent_rank|nth_value|first_value|last_value|over (`，排除测试后定位到 3 处生产查询：
   - `apps/api/app/db/crud/jobs.py:438-465`，`JobRepository.latest_interrupted`；窗口函数在 `:448`。
   - `apps/api/app/db/crud/bad_cases.py:303-398`，`BadCaseRepository.analysis_progress`；窗口函数在 `:337`。
   - `apps/api/app/db/crud/attributions.py:454-521`，`AttributionRepository.latest_reports`；窗口函数在 `:495`。
2. 用 SQLAlchemy 的 MySQL 方言编译这三条查询，确认生成 SQL 直接包含窗口函数，例如：
   - `row_number() OVER (PARTITION BY job_runs.kind, job_runs.ref_id ORDER BY job_runs.created_at DESC, job_runs.id DESC) AS recency`
   - `row_number() OVER (PARTITION BY anon_2.bad_case_id ORDER BY CASE ... IS NULL, bad_case_analysis.updated_at DESC, bad_case_analysis.id DESC) AS rank`
   - `row_number() OVER (PARTITION BY bad_case_analysis.bad_case_id ORDER BY coalesce(probe_reports.analyzed_at, probe_reports.created_at) DESC, probe_reports.probe_id DESC) AS rank`
3. 追踪调用链：
   - `latest_interrupted` 由 `JobsService.recover`（`apps/api/app/service/jobs.py:199-202`）调用，而 `recover` 在 `main.py` 的 lifespan `job-recovery` 阶段（`:734-737`）执行。该查询没有局部异常兜底，异常会跳到 lifespan 的通用 `except`，把 `database_start_error` 置为 `"startup or migration failed"`（`:770`），`/api/health` 随即返回 503（`apps/api/app/api/health.py:74-83`），后续 scheduler、poller、dispatch 都不会启动。部署健康检查会因此回滚。
   - `analysis_progress` 由 `ProblemService.analysis_progress` / `BadCaseService.analysis_progress` 调用（`apps/api/app/service/problems/service.py:58`、`apps/api/app/service/bad_cases/service.py:193`）。它捕获 `DBAPIError` 后记录 warn 并返回全 0 的 `AnalysisProgress`（`apps/api/app/db/crud/bad_cases.py:368-397`）；在 5.7 上不会崩，但会把“语法错误”伪装成“没有数据”。
   - `latest_reports` 由 `EvolutionAttributionService` 与 `latest_candidate_reports` 调用（`apps/api/app/service/evolution/attribution.py:1167,1181`、`apps/api/app/service/evolution/potential.py:713`），异常会向上抛，导致 potential / attribution 阶段失败，run 进入 blocked/failed。
4. 继续审计 MySQL 8.0-only 语法，发现第二类同样会阻断 5.7 的问题：
   - `apps/api/app/db/crud/candidate_sources.py:19-22` 在 MySQL 上把对象名表达式设为 `COLLATE utf8mb4_0900_bin`。
   - `apps/api/app/db/crud/potential.py:224-228` 对 `agent_events.name` 做同样处理。
   - `utf8mb4_0900_bin` 是 MySQL 8.0.17 才加入的排序规则（见 [8.0 Unicode Character Sets](https://dev.mysql.com/doc/refman/8.0/en/charset-unicode-sets.html)）；5.7 只有 `utf8mb4_bin` 等旧排序规则，执行时会报 1273 `Unknown collation`。因此即使把 3 条窗口函数改写掉，5.7 仍然会在候选源和潜在案例匹配上失败。
5. 检查运行矩阵与门禁：
   - `deploy/bootstrap-server.sh` 在 Ubuntu 22.04/24.04 上 `apt install mysql-server`，实际得到 MySQL 8.0；账号使用 `caching_sha2_password`（`:80`），同样是 8.0 的能力。
   - CI 的 MySQL lane 固定 `mysql:8.4`（`.github/workflows/ci.yml:355`），SQLite 单测也支持窗口函数，因此两类 8.0-only 构造都不会在现有测试中暴露。
   - 设计文档与部署文档只写“MySQL 8”，没有写出 `8.0.17+` 这个由 `utf8mb4_0900_bin` 决定的实际下限。
6. 复现限制：本次执行环境只有 MySQL 8.4，没有可用的 5.7 实例（Docker daemon 未运行），因此没有做真实 5.7 的端到端复现。但窗口函数与 `0900` 排序规则是 5.7 明确不具备的语法/元数据能力，编译出的 SQL 已足以确定解析失败；实现阶段应补上真实的 5.7 门禁。

### 影响面

- 5.7 环境启动即进入 `database_start_error`，`/api/health` 503，部署健康检查失败；服务即使进程还在，也不会恢复 job、不会启动同步/归因调度。
- 5.7 环境的 bad case 归因进度静默变成 0，用户看到的是“没有数据”而不是“数据库不支持”。
- 5.7 环境的潜在案例/归因缓存读取失败，自进化 run 无法推进。
- 5.7 环境的对象名过滤（候选源、潜在事件匹配）因未知排序规则报 1273。
- MySQL 8.0.0–8.0.16 也不满足 `utf8mb4_0900_bin`；文档的“MySQL 8”没有覆盖这个 patch 边界。

### 根因

根因不是某一条 SQL 写错，而是**代码使用了 8.0-only 的 SQL 能力，却没有把最低版本作为可执行的契约**：

1. 窗口函数与 `utf8mb4_0900_bin` 分别由 #417/#578/#625 引入；引入时只验证了 SQLite 与 MySQL 8.4。
2. 支持矩阵只存在于文档和部署脚本的默认行为中，启动、CI、迁移都没有最低版本断言。
3. SQLite 支持窗口函数且不校验排序规则，MySQL lane 又是 8.4，导致兼容性缺口在测试中不可见。
4. 当环境实际为 5.7 时，代码把“环境不符合声明”翻译成了难以定位的 1064/1273，而不是启动时的明确错误；`analysis_progress` 还会吞掉异常，进一步掩盖根因。

## 目标

- 明确 MySQL 5.7 是否属于支持矩阵；无论答案是什么，都让行为可预期，不再以随机 1064/1273 暴露。
- 若 5.7 必须支持：移除 3 条窗口函数和 2 处 `utf8mb4_0900_bin`，保持现有查询结果与排序语义不变，并在 5.7 上验证启动、进度、潜在案例与归因缓存路径。
- 若不支持 5.7：增加启动最低版本检查，明确要求 MySQL 8.0.17+，让 5.7 在启动阶段以可操作的错误失败，而不是进入半启动状态。
- 给最低版本边界加 CI/单测门禁，避免后续再引入 8.0-only SQL。
- 更新部署文档与 Agent Note，记录支持矩阵、5.7 的恢复方式和 `utf8mb4_0900_bin` 的 patch 下限。

## 设计依据

- [06 §1.2 切换与数据迁移](../../../plans/fullstack-design/06-database-design.md#12-切换与数据迁移)：MySQL 8（utf8mb4）为生产主库，SQLite 仅测试/本地开发；方言差异由 `Database` 适配器吸收。
- [04 §3 分层与目录](../../../plans/fullstack-design/04-backend-architecture.md#3-分层与目录)：业务只依赖 `db/crud/` 与 `Database`，SQL 兼容性属于 repository 边界。
- [01 §6 部署架构](../../../plans/fullstack-design/01-architecture.md)：生产 MySQL 8 单机部署；最低版本与部署前置应在文档中一致。
- [docs/deployment.md](https://github.com/Shadow-Azure/harness-evolution/blob/main/docs/deployment.md)：当前部署前置写 MySQL 8，bootstrap 安装 MySQL 8。
- [MySQL 8.0 Window Functions](https://dev.mysql.com/doc/refman/8.0/en/window-functions.html)：窗口函数只在 MySQL 8.0 提供；5.7 函数清单没有 `ROW_NUMBER` / `OVER`。
- [MySQL 8.0 Unicode Character Sets](https://dev.mysql.com/doc/refman/8.0/en/charset-unicode-sets.html)：`utf8mb4_0900_bin` 自 8.0.17 起提供，旧版本只有 `utf8mb4_bin` 等。
- [docs/review.md](https://github.com/Shadow-Azure/harness-evolution/blob/main/docs/review.md)：数据库行为变更需要在双方言测试中验证，不能只靠 SQLite。

## 实现内容

本次实现按设计文档选择方案 B：`01 §6`、`04 §4.1` 与 `06 §1` 都把 MySQL 8 定为唯一生产主库，5.7 不在支持矩阵内；因此不采购 5.7 资源，也不改写 8.0-only SQL。方案 A 保留为将来明确要求 5.7 时的参考。

### 方案 A：支持 MySQL 5.7（推荐，如果 5.7 是必须支持的目标环境）

1. **改写 `JobRepository.latest_interrupted`（`apps/api/app/db/crud/jobs.py:438`）**
   - 用反连接（anti-join）取每个 `(kind, ref_id)` 的最新一行：`NOT EXISTS (SELECT 1 FROM job_runs newer WHERE newer.kind = job.kind AND <null-safe ref_id 相等> AND (newer.created_at > job.created_at OR (newer.created_at = job.created_at AND newer.id > job.id)))`。
   - 保留 `status='interrupted'`、`cancel_requested=false`、`attempt < max_attempts` 过滤；`ref_id` 可为 NULL，需用双方言都可用的 IS NULL/相等组合，不能直接用 `=`。
   - 结果仍按现有 `created_at`、`id` 降序语义返回；补测试覆盖同 `(kind, ref_id)` 多行和 `ref_id IS NULL`。
2. **改写 `AttributionRepository.latest_reports`（`apps/api/app/db/crud/attributions.py:454`）**
   - 用同一类反连接，partition 键为 `bad_case_analysis.bad_case_id`，排序键为 `coalesce(probe_reports.analyzed_at, probe_reports.created_at) DESC, probe_reports.probe_id DESC`；保留 workspace、probe_type/object/version、conclusion、generation、evolution_object_id、member_id 过滤。
   - 现有 `_QUERY_CHUNK=500` 的 `IN` 分块保留；如果反连接在 5.7 上的执行计划不可接受，可改为“先按 case 查候选行，再在 Python 中按排序键折叠”，但必须保持结果字典与 tie-break 不变。
   - 补测试覆盖 `analyzed_at` 为空、同时间戳、同 probe 前缀等排序边界。
3. **改写 `BadCaseRepository.analysis_progress`（`apps/api/app/db/crud/bad_cases.py:303`）**
   - 用反连接取每个 `bad_case_id` 的最新一行，排序键保持 `verdict IS NULL, bad_case_analysis.updated_at DESC, bad_case_analysis.id DESC`；随后按 `verdict` 分组计数。
   - 保留 workspace 关联过滤、probe_reports 的 workspace 过滤与 legacy 状态映射。
   - 不要再把 `ProgrammingError` 一律降级为全 0；5.7 语法错误应作为版本不兼容暴露（或在版本门禁阶段提前失败），只有明确的外部读失败才降级。
4. **移除 `utf8mb4_0900_bin` 的硬依赖**
   - `candidate_sources.py:19-22`、`potential.py:224-228` 在 MySQL 5.7 改用 `utf8mb4_bin`（或等价的 `BINARY` 比较），并保留“精确名称匹配”的语义。
   - `utf8mb4_0900_bin` 是 NO PAD，`utf8mb4_bin` 是 PAD SPACE；不能只做字符串替换。用测试锁定大小写、重音、尾随空格的匹配行为；如果必须保持 NO PAD，使用 `BINARY`/`TRIM` 或在写入侧规范化，而不是依赖 0900 排序规则。
5. **版本门禁与部署**
   - 启动 `MySqlDatabase` 后执行 `SELECT VERSION()`，解析主次版本；5.7 路线要求 `>= 5.7`，不满足时抛出明确的启动错误，不进入半启动。
   - `deploy/bootstrap-server.sh` 继续安装 MySQL 8；如果 5.7 是外部实例，文档补 `utf8mb4`、账号认证插件（5.7 没有 `caching_sha2_password`，需 `mysql_native_password`/`sha256_password`）、时区与连接参数的前置检查。
   - 把 `docs/deployment.md` / `.en.md` 的支持矩阵写成明确下限（A：5.7+；B：8.0.17+），并说明升级/降级的边界。

### 方案 B：不支持 5.7，强制 MySQL 8.0.17+

1. 在 `MySqlDatabase.start()` 或统一的启动检查中读取 `VERSION()`，低于 `8.0.17` 时抛出带 `ErrorCode` 的明确错误；`/api/health` 返回 503 且错误文案指出最低版本，不再让查询抛 1064/1273。
2. 保留现有窗口函数与 `utf8mb4_0900_bin`；文档把“MySQL 8”改为“MySQL 8.0.17+”，bootstrap 的账号创建、部署前置和排障文档同步。
3. 增加版本检查的单测（mock `SELECT VERSION()` 返回 5.7、8.0.16、8.0.17），覆盖启动失败与健康响应；在部署文档中给出 5.7 环境的升级/迁移建议。
4. 若只能短期保留 5.7，至少先实现本方案的门禁，再单独排期方案 A；不要让 5.7 继续以 1064 的形式运行。

### 推荐

如果提出人的 5.7 实例是必须支持的生产/交付环境，按方案 A 做；如果产品确认 5.7 已退出支持范围，按方案 B 做。无论选哪个，**版本门禁和 CI 覆盖必须同时落地**，否则同类问题会在下一次引入 8.0-only SQL 时复发。

## 实施步骤

1. 在 issue/PR 中确认支持矩阵：5.7 必须支持（A）或仅支持 8.0.17+（B）；把结论写入 `docs/deployment.md` 与 `.en.md`。
2. 按选定方案改写/保留 3 条窗口函数查询；保持返回形状、排序和空值语义不变。
3. 处理 `candidate_sources.py` 与 `potential.py` 的 `utf8mb4_0900_bin`；补精确名称匹配的双方言测试。
4. 增加最低版本检查（A 为 5.7，B 为 8.0.17），让不满足时启动失败且错误可读。
5. 在 CI 增加对应的 MySQL 版本 lane（A 增加 `mysql:5.7`，B 至少保留 `mysql:8.4` 并补版本检查测试）；补一个编译期兼容测试，断言这 4 条查询的 MySQL 编译结果不含 `OVER (` 与 `utf8mb4_0900`（A）或断言版本门禁生效（B）。
6. 更新部署文档、迁移说明和 Agent Note；记录 5.7/8.0.17 边界、恢复方式和测试证据。
7. 本地跑 5.7（或 B 的 8.4）与 SQLite 双方言回归，再跑门禁。

## 依赖与交付边界

- 依赖：方案 A 需要可用的 MySQL 5.7 测试实例（CI service container 或外部实例）；方案 B 不需要。无其他前置 issue。
- 交付边界：只改 `db/crud/` 的 3 条查询与名称过滤、最低版本检查、对应测试、CI 版本 lane、部署文档与 Agent Note；不改表结构、不改 API/OpenAPI、不改前端、不改外部表所有权、不迁移生产数据。
- 修改历史迁移只影响未升级的库；本 issue 不要求改写已应用迁移。
- 非目标：不承诺 5.6/MariaDB；不重构归因/候选算法；不把生产库升级动作写进代码；不改 `analysis_progress` 的对外 DTO。

## 独立验证

```sh
# A: verify startup and the three query paths against a 5.7 instance
# (example; credentials come from the environment)
HE_DB_DIALECT=mysql \
HE_DB_URL='mysql+asyncmy://harness:${HE_DB_PASSWORD}@127.0.0.1:3306/harness_evolution?charset=utf8mb4' \
pnpm dev:api
curl -fsS http://127.0.0.1:8787/api/health

# A: MySQL 5.7 database tests (CI service container)
HE_DB_DIALECT=mysql \
HE_DB_URL='mysql+asyncmy://root:harness-test@127.0.0.1:3306/harness_evolution_test?charset=utf8mb4' \
HE_REQUIRE_MYSQL=1 \
pnpm test:db:mysql

# B: version-guard tests (5.7/8.0.16 must fail startup, 8.0.17 passes)
cd apps/api && uv run pytest tests/bugfix-112-mysql57/test_mysql_version.py tests/test_database.py -q

# General regression
pnpm test:api
pnpm verify:flow
pnpm verify:docs
pnpm test:gates
```

- A 的预期：5.7 上启动完成到 `job-dispatch`，`/api/health` 返回 200；bad case 进度返回真实计数；潜在案例/归因缓存路径不再出现 `ROW_NUMBER`/`0900` 错误；MySQL 8.4 lane 结果不变。
- B 的预期：5.7、8.0.16 启动在版本检查处失败，错误文案包含最低版本；8.0.17+ 与现有 MySQL 8.4 lane 通过；不再出现 1064/1273。
- 编译期断言：A 下这 4 条查询的 MySQL 编译 SQL 不含 `OVER (` 与 `utf8mb4_0900`；B 下版本检查覆盖三个边界值。
- 排序/空值断言：`latest_reports` 覆盖 `analyzed_at` 为空、同时间戳、同 probe 前缀；`analysis_progress` 覆盖 `verdict IS NULL` 和 legacy 状态；`latest_interrupted` 覆盖 `ref_id IS NULL`。

## 验收标准

- 5.7（A）或 8.0.17+（B）的支持矩阵在文档、启动检查和 CI 中一致，不再出现“文档写 8、运行报 5.7 语法错误”的状态。
- A：5.7 上服务健康，3 条查询返回与 MySQL 8.4/SQLite 一致的结果；`analysis_progress` 不再把语法错误吞成全 0。
- B：5.7/8.0.16 在启动阶段以明确错误失败，不会进入半启动；8.0.17+ 行为不变。
- 现有 MySQL 8.4 与 SQLite 测试不回归；名称精确匹配的大小写/重音/尾随空格语义有测试锁定。
- 新增/更新的门禁在缺少对应版本或引入 8.0-only SQL 时变红。
- 文档包含支持矩阵、5.7 的处理方式和 `utf8mb4_0900_bin` 的 8.0.17 下限；Agent Note 记录决策。

## 门禁与 CI

- `pnpm test:db:mysql`（A 需要新增 `mysql:5.7` lane；B 保留 8.4 并补版本边界测试）。
- `pnpm test:api`、`pnpm test:db`、`pnpm test:gates`。
- `pnpm verify:flow`、`pnpm verify:docs`（部署文档中英配对与链接）。
- 如果新增 Agent Note，按 `.agents/notes/README.md` 登记并跑对应文档门禁。

## 非目标

- 不承诺 MySQL 5.6、MariaDB 或 Percona 分支的兼容性。
- 不在本 issue 内做归因/候选算法重构、表结构变更、API 契约变更或前端改动。
- 不把生产库升级/降级动作自动化进代码；方案 B 的数据库升级由运维按部署手册执行。
- 不删除或改写已应用的历史迁移；迁移兼容性只在新的 5.7/8.0.17 门禁中验证。
- 不用“捕获异常后返回空数据”掩盖版本不兼容；`analysis_progress` 的降级边界只保留给明确的外部读失败。
