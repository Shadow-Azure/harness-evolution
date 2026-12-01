This is by an automated agent, not a human.

# 有界版本重放：parser_version 升级只重放每空间最新 200 个 root，其余豁免

[English](bugfix-bounded-version-replay.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-84
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/**
  - apps/web/**
  - packages/contracts/**
  - .agents/**
  - .env.example
  - plans/**
  - docs/**
  - tests/**
adr: []
github:
  number: 700
  url: https://github.com/Shadow-Azure/harness-evolution/issues/700
```

## 背景

parser 版本是类常量（`apps/api/app/service/acquisition/parsers/claude_code.py` 的 `parser_version`），pending 判定按版本比较而不管内容是否变化（`apps/api/app/db/crud/acquisition_replay.py` 的 `_pending_condition`）。每 60 秒一次的同步调度会把该 runtime 的全部历史 payload 重新解析；过去一个月版本从 1 升到 8，每次 bump 都是整库重读。在"原文按需从上游重拉"的方向下，整库重读等于整库从上游重下，按并发 5、单请求约 1 秒估算，1 万条约 33 分钟，10 万条约 5.6 小时、约 75 GB。

本仓库当前检出中不存在 issue 正文引用的 `plans/fullstack-design/19-trajectory-payload-offload.md`（`main` 与全部远端分支均无该文件），因此本 issue 以 GitHub issue #700 的正文为实现与验收口径；相关现状依据改用已存在的 04、06、07 设计文档与 Agent Note。

## 目标

- `source_records` 新增 `version_waived Integer NULL`；pending 的版本条件变为 `parser_version < current AND COALESCE(version_waived, 0) < current`。
- bump 时一次性豁免：eligible 为每空间按 `session_families.started_at DESC` 取前 200 个有 bad case 的 root，取并集后按 `started_at DESC` 截全局前 1000；其余 stale 行写 `version_waived = 新版本`，只做索引写、不读原文。
- 解豁免三条路径：bad case 指向被豁免 root、归因请求该 root、管理员 `POST /api/acquisition/replay {rootIds}`；手动 sync 不解豁免。
- D3（空间改知识根 → 重放该空间上报的 root）同样有界：只清最新 `per_workspace` 个 root 的 `parser_version`，其余该空间 stale root 写 `version_waived`。
- 状态接口新增 `waived` 与 `parserVersions`；Session 详情新增 `parserVersion`；前端对旧版本显示"派生口径 vN"。
- parser 类可声明 `replay_scope = recent | all | none`（默认 `recent`），仅"修老格式"类升级选择 `all`。

## 设计依据

- [04 §2 后端架构](../../../plans/fullstack-design/04-backend-architecture.md)：`api → service → db` 的依赖方向与事务边界。
- [06 §3.1 source_records](../../../plans/fullstack-design/06-database-design.md)：处理索引不存 payload，版本按 runtime 解释；本 issue 只追加 `version_waived` 与小表 `parser_version_state`。
- [07 §2 原始轨迹接入与归一化](../../../plans/fullstack-design/07-backend-implementation.md)：pending 判定、根级原子重放与 60 秒调度。
- Agent Note `implemented/architecture/2026-10-25-idempotent-replay.md`：pending 由 `processed_hash` 与 `parser_version` 判定；本 issue 只在版本分支追加 `version_waived`，hash 分支与 root 级原子事务不变。
- GitHub issue [#700](https://github.com/Shadow-Azure/harness-evolution/issues/700)：在缺失 19 号设计文档时作为完整实现与验收口径。

## 实现内容

**迁移**：双方言新增 `source_records.version_waived Integer NULL` 与小表 `parser_version_state(runtime_key String(32) PK, last_version Integer NOT NULL, updated_at DateTime)`。

**`acquisition_replay.py`**：`_pending_condition` 的 stale 分支追加 `COALESCE(version_waived, 0) < parser_version`；新增 `_waived_condition` 与 `count_waived_payloads`；状态快照新增 `waived`；新增版本状态读写、每空间 bad-case root 查询、waive/unwaive、root 豁免判断、D3 清游标等存储原语。

**`ReplayWaiverService`**：`detect_and_apply` 比较 `TraceParserFactory.versions()` 与 `parser_version_state.last_version`，某 runtime 上升时按 `replay_scope` 执行 waive 并更新状态；首启只记录当前版本。`eligible_roots`、`waive`、`unwaive`、`root_waived`、`bound_workspace` 分别承载 frontier、豁免、解豁免与 D3。

**调度接入**：`SyncCoordinator.start_scheduler` 与每次 `run_once` 前调用 `detect_and_apply`（幂等）。

**解豁免钩子**：`BadCaseIngestService.ingest`、`BadCaseCatalogSyncService` 落页后、`BadCaseRootSyncService.run` claim 成功后、`LocalAttribution._session_evidence` 取证据前；管理员 `POST /api/acquisition/replay` 显式解豁免后复用 `SyncCoordinator.trigger("manual")`。

**契约**：`AcquisitionStatusResponse` 新增 `waived` 与 `parserVersions`；`SessionTree` 新增 `parserVersion`；`pnpm contract:generate` 生成 `openapi.json` 与 TS 类型。

**前端**：Session 头部当 `parserVersion < parserVersions[runtimeKey]` 时显示 `ElTag` "派生口径 vN"；顶栏状态 popover 的归一化行显示 `已豁免` 计数。

**配置**：`Settings.replay_waiver_per_workspace = 200`、`replay_waiver_global_cap = 1000`，环境变量 `HE_REPLAY_WAIVER_PER_WORKSPACE` / `HE_REPLAY_WAIVER_GLOBAL_CAP`。

## 实施步骤

1. 失败测试先行：250 root / 50 有 bad case 的库，bump 后 pending 恰为 50、waived 为 200；第二 tick 不再捞到被豁免行；bad case 指向豁免 root → unwaive → 该 root 重放；`replay_scope=all` 时 waive 0 行；D3 只清 eligible 的 `parser_version`；跨空间重叠 root 只算一次且超全局上限时截掉最旧。
2. 迁移、模型与 `_pending_condition` / `_waived_condition`。
3. `ReplayWaiverService`、`replay_roots`、调度器接入与 `replay.waived` 日志事件。
4. 解豁免钩子、`POST /api/acquisition/replay`、D3 有界。
5. 契约生成、前端标记与 E2E 用例。
6. Agent Note 一条，更新 `2026-10-25-idempotent-replay` 的现状描述。

## 依赖与交付边界

- 依赖：无。issue #700 原文声明依赖 bugfix-83；本仓库 `bugfix-83` 实际指向 #697（自进化并发 lane），与 payload 流式重放无关，且本仓库没有该流式实现，因此本 issue 直接复用现有 `replay_pending_payloads` / `replay_roots` 结构，不引入新依赖。
- 非目标：不做低优先级慢补；不做本地读缓存；不改 `parser_version` 的按 runtime 比较语义；不改 `replace_normalized_root` 与 root 级原子事务；不做跨进程信号量或多实例协调。

## 独立验证

```sh
pnpm test:api -- tests/bugfix-84-bounded-version-replay tests/m2-05-idempotent-replay tests/m2-07-sync-scheduler tests/m6-15-bad-case-session-sync tests/m9-02-trace-metadata-completion-parser tests/m9-03-session-relation tests/m9-05-knowledge-document-triggers
pnpm test:db && pnpm test:db:mysql
pnpm contract:generate && pnpm contract:check
pnpm test:gates
pnpm typecheck:web && pnpm lint:web
pnpm test:e2e -- --pattern session
pnpm verify:flow && pnpm lint:docs
```

- 250 root / 50 有 bad case 的库：bump 后 `pending == 50`、`waived == 200`；第二个 tick `pending == 50` 且不再新增豁免。
- `POST /api/acquisition/replay {rootIds:[x]}` 后 `x` 的 `version_waived` 为 NULL 且进入下一个 sync job。
- 手动 `POST /api/acquisition/sync` 不改变任何 `version_waived`。
- Session 详情响应含 `parserVersion`；旧版本会话页面出现"派生口径 vN"标记。
- `contract:check` 通过；生成类型未手改。

## 验收标准

- bump 后进入重放的 root 数 ≤ `min(空间数 × per_workspace, global_cap)`，且每个都来自 eligible 的 bad-case 集合。
- 被豁免行的 `parser_version` 保持旧值（不撒谎）；状态接口 `waived` 计数与 `_waived_condition` 一致。
- 三条解豁免路径生效；手动 sync 不解豁免。
- 既有 bump 触发重放的测试在补 fixture 后全部通过。
- 契约、双方言迁移、flow、docs、web 门禁全绿；Agent Note 同 PR。

## 门禁与 CI

- API 单测、双方言数据库、契约（再生成）、`test:gates`、web typecheck/lint、E2E（session 模式）、flow 与 docs 门禁；不新增门禁。

## 非目标

- 不做低优先级慢补；不做本地读缓存。
- 不删除 `trajectory_payloads.payload` 列（bugfix-85）。
- 不改 `parser_version` 的按 runtime 比较语义，不改 `replace_normalized_root` 与 root 级原子事务。
- 不做跨进程信号量或多实例协调。
