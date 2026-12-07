# MySQL utf8/utf8mb4 对象名精确匹配与字符集门禁

[English](bugfix-utf8-charset-object-name.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-124
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/**
  - scripts/**
  - docs/**
  - plans/**
  - .agents/**
adr: [../../notes/implemented/bug-fix/2026-12-07-utf8-charset-name-matching.md]
github:
  number: 810
  url: https://github.com/Shadow-Azure/harness-evolution/issues/810
```

## 背景

生产环境的 MySQL 5.7 使用 `utf8`（utf8mb3）库与表，测试环境使用 utf8mb4，同一套对象名匹配查询在两种字符集上都必须可执行。`candidate_sources.py` 与 `potential.py` 把对象名列显式指定为 utf8mb4 的二进制排序规则：utf8mb3 列无法套用其他字符集的排序规则，MySQL 直接报 1253，命中候选源计数与报告、候选规则保存时的来源校验、bad case 按来源筛选、潜在案例与归因事件匹配。表编码不由迁移显式声明，而是继承数据库默认值；连接串里的 `charset=utf8mb4` 只是客户端字符集，不是库表要求。#801 只移除了 0900 排序规则，没有解决字符集绑定。

## 目标

- utf8mb3 与 utf8mb4 库表上，对象名精确匹配查询都正常执行，不再出现 1253/1273。
- 精确语义不变：大小写、重音、尾随空格都区分，返回值仍是字符串。
- 不改库、不改表、不改外部表归属，也不引入表结构或 API 变更。
- 把 utf8mb3 纳入 MySQL 5.7/8.4 的 CI 用例与静态、编译期门禁，防止回退。
- 文档写清字符集支持矩阵与 utf8mb3 的 4 字节限制。

## 设计依据

- [06 §1 存储策略与跨库约定](../../../plans/fullstack-design/06-database-design.md#1-存储策略与跨库约定)：MySQL 主库、SQLite 测试，跨库差异收敛在 repository。
- [04 §4.1 目标与边界](../../../plans/fullstack-design/04-backend-architecture.md#41-目标与边界)：业务只依赖 `db/crud/` 与 `Database`。
- [09 §R8 测试策略](../../../plans/fullstack-design/09-review-guide.md)：SQLite/MySQL 双库门禁。
- [docs/deployment.md](https://github.com/Shadow-Azure/harness-evolution/blob/main/docs/deployment.md)：部署前置与排障，需要写清字符集支持矩阵。

## 实现内容

1. 新增 `db/crud/name_match.py`：`binary_key` 用字节转换做分组与排序键，`name_equals` 对列与值两侧都做字节比较；SQLite 保持原列。
2. `candidate_sources.py`：来源筛选改用 `name_equals`；`validate_sources` 按字节分组取 `MIN` 后在 Python 做精确集合比较；`counts` 用 `MIN(object_name)` 配合字节分组与排序。
3. `potential.py`：`exact_name` 改用 `name_equals`，不再对裸列套排序规则。
4. 测试：MySQL 上分别创建 utf8mb3 与 utf8mb4 临时库，迁移后覆盖四个入口与大小写、重音、尾随空格、中文和返回类型。
5. 门禁：扩展静态扫描到 `app/` 与 `alembic/`（大小写不敏感），禁止字符集绑定的排序规则；新增编译期断言，要求生成的 SQL 含 `CAST(... AS BINARY)` 且值侧按文本绑定。
6. CI 与文档：`test:db:mysql` 收集新用例；部署与设计文档补字符集支持矩阵。

## 实施步骤

1. 写 helper 与编译期断言。
2. 替换四个入口并保持返回类型与排序不变。
3. 写双字符集集成测试。
4. 扩展静态门禁与 `test:db:mysql` 收集面。
5. 更新文档与 Agent Note。
6. 跑 `pnpm test:api`、`pnpm test:db`、`pnpm test:db:mysql`、`pnpm verify:docs`、`pnpm verify:flow`、`pnpm test:gates`。
7. 提交 PR 并在 5.7/8.4 lane 上验证。

## 依赖与交付边界

- 依赖：无；#801 已提供 5.7 的窗口函数与 0900 修复。
- 交付边界：`db/crud/` 的名称匹配表达式、对应测试、CI 收集面、文档与 Agent Note；不动表结构、迁移、API/OpenAPI、前端与外部表所有权。
- 非目标：本 issue 不支持 MySQL 5.6 或 MariaDB；不自动迁移生产字符集；不承诺 utf8mb3 存 4 字节字符。

## 独立验证

```sh
HE_DB_DIALECT=mysql HE_DB_URL='mysql+asyncmy://root:harness-test@127.0.0.1:3306/harness_evolution_test?charset=utf8mb4' HE_REQUIRE_MYSQL=1 pnpm test:db:mysql
cd apps/api && uv run pytest tests/bugfix-810-utf8-charset -q
pnpm test:api && pnpm verify:flow && pnpm verify:docs
```

- 预期：两种字符集都不报 1253/1273；`Foo`/`foo`、`café`/`cafe`、`a`/`a ` 分别匹配；返回值是字符串；SQLite 与 8.4 不回归。

## 验收标准

- 5.7 的 utf8mb3 与 utf8mb4 临时库都完成迁移并跑通四个入口。
- 精确语义有测试锁定；去掉字节比较后用例变红。
- 静态与编译门禁在本仓库为绿，重新引入字符集绑定排序规则时变红。
- 文档写明支持矩阵、4 字节限制与现状检查命令。

## 门禁与 CI

- `pnpm test:db:mysql`（5.7 + 8.4，含双字符集用例）、`pnpm test:api`、`pnpm test:gates`。
- `pnpm verify:flow`、`pnpm verify:docs`、`pnpm lint:api`、`pnpm typecheck:api`。

## 非目标

- 不把生产库或外部表转成 utf8mb4，不写数据迁移脚本。
- 不改变接口字段、分页与排序口径。
