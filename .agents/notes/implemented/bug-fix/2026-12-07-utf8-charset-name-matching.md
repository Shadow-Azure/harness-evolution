# Agent Note: 对象名精确匹配与字符集解耦

Status: implemented

[English](2026-12-07-utf8-charset-name-matching.en.md) | 中文

## Problem

生产环境的 MySQL 5.7 用 `utf8`（utf8mb3）库表，测试环境用 utf8mb4。运行期有三处把对象名列显式指定为 utf8mb4 的二进制排序规则（`candidate_sources.py` 两处、`potential.py` 一处）：utf8mb3 列不能套用其他字符集的排序规则，MySQL 直接报 1253，候选源计数与报告、候选规则保存的来源校验、bad case 按来源筛选、潜在案例与归因事件匹配全部 500。表编码由数据库默认值决定，外部表更不由本服务掌管，所以不能靠改库改表解决。#801 只把 0900 排序规则换成 `utf8mb4_bin`，既没有解除字符集绑定，还把 `counts`/`validate_sources` 的等值语义从 NO PAD 降成 PAD SPACE，尾随空格开始被合并，且没有测试。

## Decision

- 用 `CAST(column AS BINARY)` 做字节比较：MySQL 5.7 就支持，对任何字符集都成立，天然区分大小写、重音与尾随空格；SQLite 继续用原列（TEXT 默认就是 BINARY 比较）。
- 等值比较两侧都转字节：只转列会让绑定参数按 BLOB 处理，驱动收到 str 直接 TypeError；值侧用 `CAST(%s AS BINARY)`，绑定类型仍是文本，由服务端转换。
- 分组与排序也走同一个字节表达式，返回列用 `MIN(object_name)` 保持字符串，避免 bytes 漏进 DTO；`validate_sources` 按字节分组后仍在 Python 里做精确集合比较。
- 门禁两层：静态扫描 `app/` 与 `alembic/`，大小写不敏感地禁止字符集绑定排序规则；编译期断言生成的 SQL 含 `CAST(... AS BINARY)`、值侧不是 BLOB，并覆盖 SQLite 不变。
- CI 在 MySQL 5.7 与 8.4 上分别建 utf8mb3 与 utf8mb4 临时库跑同一组语义用例；文档写清支持矩阵与 utf8mb3 的 4 字节限制。

## Alternatives considered

- **继续用 `utf8mb4_bin` + `CHAR_LENGTH` 守卫**：否决。它只在 utf8mb4 列上成立，utf8mb3 列仍然 1253；#801 的守卫没有覆盖分组与 IN。
- **`CONVERT(col USING utf8mb4) COLLATE utf8mb4_bin`**：否决。5.7 能执行，但逐行转码，且 `utf8mb4_bin` 仍是 PAD SPACE，尾随空格语义继续丢失。
- **只把列侧转 BINARY**：否决。SQLAlchemy 会把值绑定成 BLOB，asyncmy 报 `string argument without an encoding`。
- **要求库表统一 utf8mb4**：否决。生产是既有 5.7 utf8mb3 库，外部表由别的系统拥有；把代价转嫁给运维和外部 owner 不符合“不改库不改表”的目标。

## Consequences

- utf8mb3 与 utf8mb4 上四个入口都能执行，大小写、重音、尾随空格保持精确；返回仍是字符串。
- 字节表达式让这些谓词用不上 `object_name` 索引，与原来套排序规则时一致；`counts` 与 `validate_sources` 仍是工作空间范围内的分组扫描。
- #801 引入的 PAD SPACE 回退被消除：`a` 与 `a ` 重新分成两组、分别匹配。
- 仍有一个已知不一致：`overview_targets.py` 与 `evolution_targets.py` 的对象名比较沿用表默认排序规则（`utf8mb4_unicode_ci` 下大小写、重音不敏感）。改它们会同时改变唯一键语义，超出本 issue 的边界，留作独立决策。关联：[issue #810](../../../flow/issues/bugfix-utf8-charset-object-name.md)、[部署文档](../../../../docs/deployment.md)。
