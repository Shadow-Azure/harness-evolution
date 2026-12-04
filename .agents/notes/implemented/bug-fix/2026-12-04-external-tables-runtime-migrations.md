# Agent Note: 运行期迁移容忍外部表缺失

Status: implemented

[English](2026-12-04-external-tables-runtime-migrations.en.md) | 中文

## Problem

`bad_cases`、`probe_reports`、`bad_case_analysis` 由外部 owner 或显式 fixture bootstrap 创建；应用启动迁移以 `bootstrap_external_tables=False` 运行，空 MySQL 库上外部表还不存在。0006 的 `probe_cluster_probes` 无条件引用 `probe_reports.probe_id`，0034 的 `workspace_bad_cases` 无条件引用 `bad_cases.bad_case_id`；MySQL 在 CREATE TABLE 时校验被引用表，迁移直接失败。SQLite 不校验 DDL 外键，开发与单测一直通过；发布脚本用裸 Alembic 的默认 True，又会创建外部表，掩盖了运行期路径的缺口。

## Decision

所有跨外部表外键在运行时迁移中都按 `inspect(connection).has_table(...)` 条件创建：外部表存在时保留外键，缺失时只建成员/关联表、列与索引，迁移继续到 head。0006 与 0034 按此处理；0020 的候选表外键此前已是同一模式。MySQL 空库门禁在 `test:db:mysql` 中用独立进程分别运行 `bootstrap_external_tables=False` 与默认/True 两条迁移路径，断言 head、外部表存在性与外键存在性。

## Alternatives considered

运行期自动创建外部三表：违反外部表所有权，也会把本服务变成外部 schema 的 owner。要求外部表先于迁移存在：让新 MySQL 环境的部署依赖外部系统的准备时序，空库无法自举。只修 0006：实际跑门禁后 0034 立刻成为下一个失败点，不能只修一个外键。只在 SQLite 上补断言：SQLite 不校验 DDL 外键，无法看护 MySQL 的失败模式。

## Consequences

- 外部表缺失时 `probe_cluster_probes` 与 `workspace_bad_cases` 不带对应外键，之后也不会补建；引用完整性由外部表 owner 在接入数据后负责，服务读取外部表时已有契约漂移降级。
- 外部表存在时行为不变，已有库无需回填；修改只影响尚未执行这些 revision 的空库路径。
- 任何再次无条件引用外部表的迁移都会被 `test:db:mysql` 的空库门禁拦下。
- 发布脚本仍会创建外部三表；是否让发布路径也传 False 是独立决策，不在本 Note 的范围。
- 迁移入口（应用启动/fixture False 与发布脚本默认 True）及 MySQL 在 0006 中途失败后的恢复步骤见[部署 · 外部表迁移入口与恢复](../../../../docs/deployment.md#外部表迁移入口与恢复)。
