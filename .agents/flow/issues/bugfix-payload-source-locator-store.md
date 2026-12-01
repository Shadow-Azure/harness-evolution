This is by an automated agent, not a human.

# 轨迹来源定位符与 PayloadStore：索引行可按 locator 重拉，session-query 并发 5 共享预算

[English](bugfix-payload-source-locator-store.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-86
milestone: bugfix
depends: [bugfix-85]
priority: P2
status: in-progress
scope:
  - apps/api/**
  - packages/contracts/**
  - .agents/**
  - plans/**
  - docs/**
adr: []
github:
  number: 703
  url: https://github.com/Shadow-Azure/harness-evolution/issues/703
```

## 背景

讨论确定的方案是：数据库只存索引与来源定位符，原文按需从上游重拉。三个前提已由提出人确认——上游长期保留原文；归因 `cache_key` 不含 trace 字节，不要求重拉内容与当初一致；session-query 轨迹接口可放开到并发 5。

要让索引行"可重拉"，今天缺三样东西：

- **定位符**：`trajectory_payloads.source_type` 只有 `script | http_api`，不记 URL 或文件路径；只有 bad-case 路径在 `bad_case_root_sync.source_snapshot` 里冻结了来源（report URL 模板 / 全局 provider）。pull 与本地导入无法重建来源。
- **收口重拉的抽象**：R2/R3/R4 三个读者今天直接读 `payload` 列；切到重拉前需要统一的 `PayloadStore`，带 hash 校验与 report URL 回退。
- **并发预算**：`HttpSessionQuerySource._trajectory_lock` 是 `asyncio.Lock`（`third_party_api/session_query/http.py`，"calls never overlap"）。全局 bad-case provider 也走同一个 `fetch_trajectory`（`bad_case_sync_source/claude_upstream.py`），所以放开到 5 必须做成**所有调用方共享**的一个信号量，而不是各自 5。

本 issue 只"加"不改读：`payload` 列继续写、继续被现有读者读取；它为切读（issue #704）铺路。

本仓库当前检出中不存在 issue 正文引用的 `plans/fullstack-design/19-trajectory-payload-offload.md`（`main` 与全部远端分支均无该文件），因此本 issue 以 GitHub issue #703 的正文为实现与验收口径；相关现状依据改用已存在的 04、06、07、11 设计文档与 Agent Note。

## 目标

- `trajectory_payloads` 新增 `source_locator JSON NULL`；`SourceLocator` 严格模型覆盖四条来源 + `unresolved`。
- 三条写路径各自填 locator；`LocalAgentPayload` 新增 `source_path`。
- 新增 `PayloadStore`（`service/acquisition/payload_store.py`，upstream 后端）：`put` 只算 hash / line_count 不存字节；`get` / `get_root` 按 locator 重拉、校验 sha256、不一致时更新索引行；`report_url` 失败回退 `session_query`。
- 存量回填：`http_api` 行按 `bad_case_root_sync.source_snapshot` 推导；`script` 行标 `unresolved`。
- `HttpSessionQuerySource` 的 Lock 换成 `Semaphore(N)`，`HE_SESSION_QUERY_CONCURRENCY` 默认 5、范围 1–16。
- 测试夹具 `FakeUpstreamPayloadStore`。

## 设计依据

- [06 §3 `trajectory_payloads`](../../../plans/fullstack-design/06-database-design.md)：索引行主键与 `content_hash` 口径；本 issue 只追加 `source_locator` 列。
- [07 §2 原始轨迹接入与归一化](../../../plans/fullstack-design/07-backend-implementation.md)：pull / 导入 / bad-case 三条写路径现状。
- [11 §3 外部查询服务契约](../../../plans/fullstack-design/11-bad-case-session-sync.md#3-外部查询服务契约)：现有串行锁与限额语义，本 issue 只替换锁的形状。
- Agent Note `implemented/feature/2026-10-30-bad-case-session-sync.md`：`source_snapshot` 的冻结与"重试不换源"——回填推导复用它。
- GitHub issue [#703](https://github.com/Shadow-Azure/harness-evolution/issues/703)：在缺失 19 号设计文档时作为完整实现与验收口径。

## 实现内容

**迁移**：Alembic 双方言新增 `trajectory_payloads.source_locator JSON NULL`；`db/models/domain.py` 同步加列。

**`SourceLocator`**（`service/acquisition/payload_store.py`）：Pydantic `extra="forbid"`，按 `kind` 判别联合：

```json
{"kind": "local_file",     "path": "/abs/.../abc.jsonl", "fetchedAt": "…"}
{"kind": "trajectory_api", "baseUrl": "https://host", "sessionId": "<root>", "agentId": "<id|root>"}
{"kind": "session_query",  "baseUrl": "https://host", "sessionId": "<agent>"}
{"kind": "report_url",     "template": "https://…/{sessionId}", "runtime": "claude-code"}
{"kind": "unresolved"}
```

校验：`baseUrl` 必须是 http/https 的 origin（无 path/query/userinfo）；`template` ≤ 2048、`{sessionId}` 恰出现一次；任何 locator 不得含 `token / authorization / headers / signature` 字段或查询串（模型层拒绝）。

**写路径填 locator**：

- `LocalAgentPayload` 新增 `source_path: Path | None = None`；`local_sessions.py` 导入填入；`write_local_payloads` 新增 `locator: SourceLocator | None` 参数，为空且 `source_type == "script"` 时写 `unresolved`。
- pull：`package_to_payloads` 为每条 transcript 产出 `trajectory_api{baseUrl=origin(settings.upstream_base_url), sessionId=package.session_id, agentId}`（main 的 `agentId == sessionId`）。
- bad-case 同步：`_payload_from_info` 按 `selection.kind` 产出 `report_url{template, runtime}` 或 `session_query{baseUrl=origin(settings.session_query_base_url), sessionId=session_id}`。

**`PayloadStore`**：

```python
class PayloadStore(Protocol):
    async def put(self, content: bytes, *, locator: SourceLocator) -> PutResult  # content_hash, line_count, locator
    async def get(self, identity: PayloadIdentity) -> str
    async def get_root(self, root: RootIdentity) -> tuple[RootPayload, ...]
```

- `UpstreamPayloadStore` 持有 `database`、`TrajectorySource`、bad-case 的 `SessionFetcher`、文件读取函数。
- `get`：按 kind 路由——`trajectory_api` 调 `fetch(sessionId)` 取整包后按 `agentId` 选 transcript；`session_query` / `report_url` 复用 `BadCaseRootSyncService` 的 fetcher；`local_file` 读文件；`unresolved` 抛新错误码 `PAYLOAD_LOCATOR_UNRESOLVED`。
- 取回后 `sha256(content)` 与索引行 `content_hash` 比较：一致直接返回；不一致（会话仍在追加）则更新索引行 `content_hash / line_count / updated_at` 后返回新内容——`source_records.processed_hash` 随之失配进入 pending，复用现有重放语义。
- `report_url` 4xx / 超时 → 回退 `session_query{sessionId}` 重拉，记日志事件 `payload.refetch_fallback {runtime, reason}`。
- 本 issue 里 `put` 仍由 `write_local_payloads` 写 `payload` 列（双写）；`get` 尚无生产调用方。

**存量回填** `backfill_source_locators(database)`：对 `source_locator IS NULL` 或 `source_type == "http_api"` 且 locator 为 unresolved / 缺关键字段的行重新推导——`source_type == "http_api"`：查 `bad_case_root_sync.source_snapshot`，`kind=report` → `report_url`，否则 → `session_query{sessionId=agent_id}`；`source_type == "script"` → `unresolved`。幂等：已正确推导的行不动；由 `POST /api/acquisition/backfill-locators`（全局管理员）触发，返回 `{updated, unresolved, skipped}`。

**并发预算**：`Settings.session_query_concurrency: int = Field(default=5, ge=1, le=16)`（`HE_SESSION_QUERY_CONCURRENCY`）；`HttpSessionQuerySource.__init__(..., concurrency=5)` 把 `_trajectory_lock` 改为 `asyncio.Semaphore(concurrency)`，`fetch_trajectory` 的 `async with` 不变。`HttpTrajectorySource.fetch_many` 保持顺序。

**测试夹具** `apps/api/tests/support/fake_payload_store.py`：`FakeUpstreamPayloadStore` 按 hash 返回预置字节，可注入"内容漂移"与"404"。

## 实施步骤

1. 失败测试先行：locator 模型拒绝（缺占位符 / 多占位符 / 非 http(s) / 带 path 的 baseUrl / 含 token 字段）；`write_local_payloads` 对三条路径写入正确的 `kind`。
2. 迁移 + 模型列 + `LocalAgentPayload.source_path` + 三条写路径填 locator；`test_database.py` 加列断言。
3. `UpstreamPayloadStore` 单测（httpx `MockTransport`）：hash 一致 / 不一致更新索引 / 404 → 稳定错误码 / report 4xx 回退 session_query / unresolved。
4. 并发测试：6 个协程同时 `fetch_trajectory`，instrumented client 记录最大在途数 == 配置值；配置 1 时退化为串行。
5. 回填：预置 `http_api` 行 + `source_snapshot`，跑回填断言 locator 形状；二次运行 0 更新。
6. 新错误码进入 `ErrorCode`；若出现在 OpenAPI 则 `pnpm contract:generate`。
7. Agent Note 一条：定位符形状、为何不存凭据、并发预算放在客户端实例。

## 依赖与交付边界

- 依赖：bugfix-85（R1 已改比 hash，本 issue 的 upsert 只需把 locator 一并写入；对应 GitHub issue #702，已合入）。
- 非目标：见下。

## 独立验证

```sh
pnpm test:api -- tests/m6-15-bad-case-session-sync tests/m2-08-upstream-contract tests/m9-07-report-session-source tests/m2-02-local-session-import
pnpm test:db && pnpm test:db:mysql
pnpm contract:generate && pnpm contract:check
pnpm verify:flow
```

- pull 一个 root 后该 root 各行 `source_locator.kind == "trajectory_api"`，`baseUrl` 为 origin 且不含凭据。
- bad-case 同步后 report 来源为 `report_url`、全局来源为 `session_query`；本地导入为 `local_file`。
- `PayloadStore.get` 对内容漂移的重拉返回新内容，索引行 `content_hash` 被更新，该 root 随后进入 pending。
- 6 并发 `fetch_trajectory` 的最大在途数为 5。
- 回填后 `http_api` 行 `source_locator IS NULL` 计数为 0；`script` 行全部 `unresolved`。

## 验收标准

- `payload` 列继续写、继续被 R2/R3/R4 读取；现有读者零改动；m2-05 / m6-15 / m9-07 测试不改断言通过。
- 所有 locator 不含 token / headers / 签名查询串（测试断言）。
- 并发预算全局共享：bad-case 同步与重放同时请求 session-query 时在途 ≤ 配置值。
- `contract:check`、`verify:flow`、`lint:docs` 全绿；Agent Note 同 PR。

## 门禁与 CI

- API 单测、双方言数据库、契约（再生成）、flow 与 docs 门禁；不新增门禁。

## 非目标

- 不把任何读者切到 `PayloadStore`（issue #704）。
- 不删除 `payload` 列（issue #701）。
- 不做本地读缓存、不给 pull 路径的 Trajectory API 加并发、不做跨进程信号量。
- 不改 report URL / session-query 的上游契约。
