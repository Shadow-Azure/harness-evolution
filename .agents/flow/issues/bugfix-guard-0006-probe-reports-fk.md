# 0006 迁移无条件引用外部表 probe_reports，空 MySQL 库无法升级

[English](bugfix-guard-0006-probe-reports-fk.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-110
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/**
  - tests/**
  - scripts/**
  - docs/**
  - plans/**
  - deploy/**
  - .agents/**
adr: []
github:
  number: 797
  url: https://github.com/Shadow-Azure/harness-evolution/issues/797
```

## 背景

### 问题描述

在新 MySQL 环境（空库）上，如果迁移由应用启动或 fixture seed 触发，会以 `bootstrap_external_tables=False` 执行。此时 0004 跳过 `bad_cases`、`probe_reports`、`bad_case_analysis` 三张外部表，但 0006 创建的 `probe_cluster_probes` 仍无条件声明 `probe_id -> probe_reports.probe_id` 外键。MySQL 在建表时校验被引用表，报 `(1824, "Failed to open the referenced table 'probe_reports'")`（部分版本或场景显示 errno 150）；迁移停在 `0005 -> 0006`，日志里最后显示的 revision 是 0005。

MySQL 的 DDL 不是事务性的：失败前 0006 已建出 `evolution_runs` 和 `probe_clusters`，`alembic_version` 仍是 0005，而 `probe_reports` 与 `probe_cluster_probes` 都不存在。直接重跑 `alembic upgrade head` 会先撞上 `(1050, "Table 'evolution_runs' already exists")`，不会自动恢复。

SQLite 上同样的 `bootstrap_external_tables=False` 路径可以通过：SQLite 在建表时不校验外键目标，0006 能建出带悬空外键的 `probe_cluster_probes`，fixture 随后用 ORM 建出外部三表。开发与 seed 默认 SQLite，因此这条缺陷长期没有在本地或单测中暴露。

生产发布使用 `deploy/release.sh` 直接执行 `alembic upgrade head`，没有设置 `bootstrap_external_tables`；0004 取默认值 True，仍然创建外部三表，所以此前通过 release.sh 初始化的生产库没有触发 0006 失败。也就是说，“生产模式不建外部表”的假设只对应用启动路径成立，发布路径实际一直在建外部表，掩盖了 0006 对缺失外部表的依赖。

### 影响面

- 任何新的 MySQL 库只要通过应用启动迁移（`main.py` 的 lifespan）或 fixture seed 初始化，就会在 0006 失败，服务无法启动。
- 失败不是“重试即可”：半迁移状态需要删库重建，或手工清理 0006 已创建的部分表并补齐外部表后才能继续，恢复成本高。
- 外部表所有权契约没有被一致执行：应用运行时不建外部表，发布脚本却建；0006 又假设外部表一定存在。
- SQLite 测试与 MySQL 生产路径分叉：只跑 SQLite 的迁移测试无法发现该类跨外部表外键依赖。

### 分析过程

- 0004 在 `5d810ddb`（2026-10-26）引入 `bootstrap_external_tables` 开关；原本无条件创建的三张外部表改为条件创建（`apps/api/alembic/versions/0004_domain_fixtures.py:240`）。
- 0006 在 `d0631a59`（2026-10-27）加入，`probe_cluster_probes` 的外键未做存在性判断（`apps/api/alembic/versions/0006_evolution_state.py:172-176`）。
- 生产发布脚本在 `9cc6cd3e`（2026-11-09）加入，迁移步骤是裸 `alembic`（`deploy/release.sh:150`），不传开关，0004 默认 True。
- 0004 的开关只由 `upgrade_database()` 的调用方设置（`apps/api/app/db/migrate.py:24,33`）：应用启动传 False（`apps/api/app/main.py:718-721`），fixture seed 传 False（`apps/api/app/db/crud/fixtures.py:546`）。
- 后续 `0020` 对 `probe_reports` 的演进全部用 `_has_table` 保护，说明“外部表可能不存在”是已知前提。实现前静态审计只定位到 0006；补上 MySQL 空库门禁后继续升级，0034 的 `workspace_bad_cases` 对 `bad_cases` 的无条件外键成为下一个失败点，因此在本 issue 一并修复。
- 继续审计 0010/0014/0017/0020/0021/0022/0028a/0029/0032/0042：这些迁移对三张外部表的列、索引、回填都带 `has_table` 保护；0006 与 0034 是仅有的两处无守卫跨外部表外键。
- 本地 MySQL 8.4 复现：
  - 空库 + `bootstrap_external_tables=False`：0004→0005 成功，0005→0006 报 1824。
  - 空库 + 裸 `alembic`（不传开关）：成功到 0043，0004 建出 `probe_reports`。
  - 空 SQLite + False：成功到 0043，外部表不存在，`probe_cluster_probes` 带悬空外键。
  - 失败后的库重跑：版本停在 0005，报 1050 `evolution_runs` 已存在。

## 目标

- 空 MySQL 库在 `bootstrap_external_tables=False` 下能升级到 head，不依赖 `probe_reports` 先存在。
- 外部表存在时，0006 与 0034 继续建立 `probe_cluster_probes -> probe_reports`、`workspace_bad_cases -> bad_cases` 外键，不降低已有库的数据完整性。
- 增加一个 MySQL 空库迁移门禁，确保“False + 空库”组合进入 CI，而不是只被 SQLite 掩盖。
- 记录外部表所有权、两种迁移入口的差异，以及已失败环境的恢复方式。

## 设计依据

- [04 §4.4 切换步骤](../../../plans/fullstack-design/04-backend-architecture.md#44-切换步骤调试--上线)：启动期 `alembic upgrade head`、单版本树双方言、MySQL CI lane。
- [06 §1.2 切换与数据迁移](../../../plans/fullstack-design/06-database-design.md#12-切换与数据迁移)：问题侧数据由外部系统重新灌入，迁移只维护本服务结构。
- [06 §5.4 probe_cluster_probes](../../../plans/fullstack-design/06-database-design.md#54-probe_cluster_probes--簇--归因明细)：簇成员指向 `probe_reports.probe_id` 的既有设计。
- [06 §9 V2 迁移与回填](../../../plans/fullstack-design/06-database-design.md#9-v2-迁移与回填)：历史迁移与新库初始化的边界。
- [docs/deployment.md 发布与回滚](https://github.com/Shadow-Azure/harness-evolution/blob/main/docs/deployment.md#发布与回滚)：发布脚本执行 `alembic upgrade head` 的现状。
- [外部表只读边界 Agent Note](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/architecture/2026-10-26-external-read-models.md)：外部三表由外部 owner 或显式 fixture bootstrap 创建，应用启动迁移不写外部表。

## 实现内容

### 1. 0006 与 0034 的条件外键

- 在 0006 的 `upgrade()` 中用 `sa.inspect(op.get_bind()).has_table("probe_reports")` 判断外部表是否存在（与 0020 的 `_has_table` 同构）。
- 仅当 `probe_reports` 存在时，给 `probe_cluster_probes` 追加 `fk_probe_cluster_probes_probe`；不存在时创建不带该外键的表，保留 `ix_probe_cluster_probes_probe` 索引。
- 在注释中说明：外部表缺失表示该环境尚未接入问题侧数据，成员表仍可保存 probe id，外键完整性由外部表 owner 负责；这与 0020 对 `evolution_run_candidates.probe_id` 的处理一致。
- 0034 的 `workspace_bad_cases` 同样按 `inspector.has_table("bad_cases")` 条件追加 `bad_case_id -> bad_cases.bad_case_id` 外键；`workspace_id` 外键、成员列与索引保持不变。
- 修改历史迁移只影响尚未执行对应 revision 的库；已应用 0006/0034 的库保持现有外键，不需要回填或重跑。

### 2. MySQL 空库迁移门禁

- 在 `apps/api/tests/test_database.py` 增加 `@pytest.mark.mysql` 用例（`test:db:mysql` 已收集该文件）：
  - 从 `HE_DB_URL` 推导同一 MySQL 实例，创建唯一临时数据库（需要 CREATE/DROP 权限；CI 的 root 账号满足，本地无权限时在 `HE_REQUIRE_MYSQL=1` 下失败而不是静默跳过）。
  - 在独立进程中跑真实 Alembic `upgrade head`（覆盖与应用启动/发布相同的迁移链；独立进程避免测试进程内 asyncmy 与 Alembic 事件循环的差异），`bootstrap_external_tables=False`，断言 `alembic_version = 0043`、外部三表不存在、`probe_cluster_probes` 与 `workspace_bad_cases` 存在，且两者都没有指向外部表的外键。
  - 在第二个临时库上以默认路径（不传开关，等价于发布脚本的裸 alembic）升级，断言外部三表存在，且 `probe_cluster_probes` 与 `workspace_bad_cases` 的外键都存在。
  - 清理临时库；失败时也清理。
- 该用例在修复前必须红（0006 报 1824），修复后绿；用“临时移除 0006 守卫 → 测试失败”验证门禁有效。
- 保留并扩展现有 SQLite 用例：False 路径断言 `probe_cluster_probes` 不带该外键，True 路径断言外键存在，防止 SQLite 行为回归。

### 3. 文档与 Agent Note

- `docs/deployment.md` 及英文版补充：外部三表的所有权、两种迁移入口（发布脚本 vs 应用启动/fixture）、空库初始化建议，以及已失败环境的恢复（删库重建；不要用当前 ORM 的 `create_all` 在迁移前补建外部表）。
- 新增 Agent Note：记录“外部表可缺失时，运行期迁移跳过跨外部表外键；MySQL 空库由 CI 门禁看护”的决策与取舍。
- 不改变 `deploy/release.sh` 的现有行为；是否让发布脚本也传 False、由外部 owner 建表，单独决策。

## 实施步骤

1. 修改 `0006_evolution_state.py` 与 `0034_workspace_bad_case_labels.py`，按 `has_table` 条件构建外键；保留表、索引与其余约束不变。
2. 在 `test_database.py` 增加 MySQL 空库双路径迁移测试，并让 `test:db:mysql` 在 CI 中执行。
3. 扩展 SQLite 迁移测试，覆盖外键存在与缺失两种 schema。
4. 更新 `docs/deployment.md` 与英文版、Agent Note；按文档规则重录 i18n。
5. 本地用 MySQL 8.4 和 SQLite 各跑一遍复现与修复后路径，再跑聚焦门禁。

## 依赖与交付边界

- 依赖：无；复用现有 `test:db:mysql` CI lane 与 MySQL service container。
- 交付边界：只修 0006/0034 的外键守卫、迁移门禁与文档，不改外部表 schema、不改外部表写入边界、不改 release 脚本语义。
- 已失败的库不做自动修复；恢复步骤写入文档，由运维按新环境或存量环境分别处理。
- 修改历史迁移只对未执行 0006 的库生效；已升级库无需回填。

## 独立验证

```sh
pnpm test:db
pnpm test:db:mysql
pnpm test:api -- tests/test_database.py
pnpm verify:docs
pnpm verify:flow
```

- 空 MySQL + False：升级到 0043；外部三表不存在；`probe_cluster_probes` 与 `workspace_bad_cases` 存在且都没有指向外部表的外键。
- 空 MySQL + 默认/True：升级到 0043；外部三表存在；`probe_cluster_probes` 与 `workspace_bad_cases` 的外键都存在。
- 空 SQLite + False：升级到 0043；无外部表；无该外键；现有 fixture seed 仍能在迁移后补建外部表。
- 门禁负向验证：临时移除 0006 或 0034 的 `has_table` 守卫，`pnpm test:db:mysql` 必须在对应 revision 变红。
- 已应用 0006/0034 的库：`alembic upgrade head` 无变化，外键保持存在。

## 验收标准

- 新 MySQL 库在应用启动迁移路径（False）下无需人工干预即可升级到 head。
- 外部表存在时，0006 与 0034 仍建立外键；不存在时跳过外键但保留成员/关联表与索引。
- CI 的 MySQL lane 覆盖空库 + False，且缺少 0006 或 0034 守卫时该用例为红。
- SQLite 路径与现有测试不回归；fixture seed 顺序不变。
- 文档说明两种迁移入口、外部表所有权与失败环境恢复；不包含生产凭据或数据。

## 门禁与 CI

- `pnpm test:db`（SQLite 迁移与外键断言）、`pnpm test:db:mysql`（空库 MySQL 门禁）、`pnpm test:api`（迁移相关回归）。
- `pnpm verify:docs`（中英配对、链接）、`pnpm verify:flow`（issue 三件套与状态）。
- CI 的 `mysql` job 已存在；无需新增 service，只新增用例并确保 `HE_REQUIRE_MYSQL=1` 下不被跳过。
- 该门禁是 PR 级：任何让 0006 重新无条件引用外部表的改动都会在 MySQL lane 变红。

## 非目标

- 不在运行期自动创建 `bad_cases`、`probe_reports`、`bad_case_analysis`；外部表仍由外部 owner 或显式 fixture 创建。
- 不改外部表结构、写入边界或契约巡检逻辑。
- 不自动修复已经卡在 0005 半迁移状态的数据库；恢复由运维按文档执行。
- 不在本 issue 内改变 `deploy/release.sh` 是否创建外部表的语义；那是独立决策。
- 不新增迁移来回填 0006/0034 已跳过外键的库；如未来需要，另开 issue。
