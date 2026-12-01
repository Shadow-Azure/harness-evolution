This is by an automated agent, not a human.

# 重放按 root 流式与同 job 内存直通，归因证据经 PayloadStore

[English](bugfix-root-streaming-replay.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-87
milestone: bugfix
depends: [bugfix-86]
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
  number: 704
  url: https://github.com/Shadow-Azure/harness-evolution/issues/704
```

## 背景

上一 issue（bugfix-86）提供了来源定位符与 `PayloadStore`，但还没有任何读者使用它。本 issue 把三个历史读者切过去，并把"写入 → 重放"改为同一 job 内的内存直通：

- **R2 一次性读入全部 pending 原文**（`service/acquisition/replay.py`）：历史越大，一次 sync 驻留内存的原文字节越多，是一个潜在的 OOM 点。
- **写入后立刻回读**：pull 与 bad-case 同步都在同一个 job 内先 `write_local_payloads` 再 `replay_pending_payloads`，刚从 HTTP 拿到、刚写进库的原文马上被原样读回来。
- **R4 归因直读 payload 列**（`service/evolution/local_attribution.py`）。

切读完成后，`payload` 列在生产代码路径上无人读取，删列（issue #701）才能安全进行。

本仓库当前检出中不存在 issue 正文引用的 `plans/fullstack-design/19-trajectory-payload-offload.md`（`main` 与全部远端分支均无该文件），因此本 issue 以 GitHub issue #704 的正文为实现与验收口径；相关现状依据改用已存在的 04、06、07 设计文档与 Agent Note。

## 目标

- 写路径内存直通：pull 与 bad-case 同步把 fetch 到的 `LocalAgentPayload` 直接交给重放；该批次 root 不从任何存储读取原文。
- 重放按 root 流式：pending 只读索引行；每个 root 执行前才经 `PayloadStore.get_root` 补齐不在内存里的 sibling；处理完即释放。
- 归因 R4 `_session_evidence` 改调 `PayloadStore.get_root`；`trace_coverage` 语义不变，`CaseInputArchive` 冻结不变。
- `acquisition_replay` 的查询不再选 `payload` 列；生产代码路径对该列的读取归零。

## 设计依据

- [06 §3 `trajectory_payloads`](../../../plans/fullstack-design/06-database-design.md)：索引行与原文的边界；本 issue 后生产读路径不触原文列。
- [07 §2 原始轨迹接入与归一化](../../../plans/fullstack-design/07-backend-implementation.md)：pull / 同步 / 重放的现状结构；本 issue 只改数据来源，不改判定与事务。
- Agent Note `implemented/feature/2026-12-01-payload-source-locator-store.md`：`PayloadStore.get_root` 的 hash 校验与"内容漂移时更新索引行并返回新内容"。
- Agent Note `implemented/architecture/2026-11-17-session-attribution-context.md`：bundle 不含原文；`traces.json` 只作冻结证据。
- GitHub issue [#704](https://github.com/Shadow-Azure/harness-evolution/issues/704)：在缺失 19 号设计文档时作为完整实现与验收口径。

## 实现内容

**`apps/api/app/db/crud/acquisition_replay.py`**

- 新增 `PendingIndex`（无 `payload` 字段：runtime_key / root_session_id / agent_id / agent_kind / content_hash / line_count / source_type / source_locator）与 `list_pending_index(database, parser_versions)`；`_pending_condition` 不变，只是不再 JOIN 出 `payload`。
- `list_pending_payloads` 删除（生产无调用方后）；`list_root_payloads` 保留给 fixtures 与测试，不在重放路径使用。

**`apps/api/app/service/acquisition/replay.py`**

- `replay_pending_payloads(database, *, store: PayloadStore, in_memory: Mapping[tuple[str, str], tuple[RootPayload, ...]] | None = None, on_progress=None, sync_run_id=None, source_type=None)`。
- 流程：`list_pending_index` → 按 root 分组 → 对每个 root：`memory = in_memory.get(key, ())`；该 root 在 `source_records` 中的全部 agent id 减去内存中的，得到缺失集合；非空则 `store.get_root(runtime_key, root)` 并只保留缺失的 agent；合并后按 `agent_id` 排序，构造 `TracePayload`；后续 parser / `assemble_agent_trees` / `replace_normalized_root` / 错误码 / progress / `sync_runs` 全部不变。
- `MissingPayloadSource` 巡检（`list_missing_payload_sources`）不变。

**内存直通**

- `UpstreamPullService.handle`：`package_to_payloads` 的结果按 `(runtime_key, root_session_id)` 分组，连同上一 issue 产出的 locator 转成 `RootPayload` 传入 `in_memory`。
- `BadCaseRootSyncService.run`：`_sync_root` 把本 root 逐 agent fetch 到的 `LocalAgentPayload` 累积到 `progress.payloads`；run 末尾按 root 合并传入 `in_memory`。`RootSyncProgress` 新增 `payloads: list`，不改返回计数。

**归因 R4 · `apps/api/app/service/evolution/local_attribution.py`**

- `__init__` 注入 `payload_store: PayloadStore`；`_session_evidence` 改为 `payloads = await self._payload_store.get_root(tree.session.runtime_key, item.session_id)`；`with_trace / missing / status` 与 `traces.json` 生成逻辑不变。

**装配 · `apps/api/app/main.py`**（lifespan）：构造 `UpstreamPayloadStore`，注入 `UpstreamPullService`、`BadCaseRootSyncService`、归因 runner。

## 实施步骤

1. 失败测试先行：(a) 重放期间捕获 SQL，`SELECT` 不含 `payload`；(b) pull 一个新 root：`get_root` 调用 0 次；(c) 重放"部分 pending + 一个非 pending sibling"的 root：`get_root` 调用 1 次且只补 1 个 agent；(d) 归因经 fake store 取 traces，上游 404 时 `trace_coverage.status == "partial"`。
2. 拆出 `PendingIndex` 与 `list_pending_index`，重放流式化；m2-05 测试改用 `FakeUpstreamPayloadStore` 预置字节。
3. pull / bad-case 内存直通；m2-08 / m6-15 测试断言 `get_root` 调用次数。
4. 归因接入；attribution 测试用 fake store。
5. lifespan 装配；启动 smoke 断言 store 已注入三个消费者。
6. Agent Note 一条：按 root 流式的动机（OOM 隐患）、内存直通、hash 校验下"内容漂移"的处理。

## 依赖与交付边界

- 依赖：bugfix-86（locator、`PayloadStore`、`FakeUpstreamPayloadStore`；对应 GitHub issue #703，已合入）。
- 非目标：见下。

## 独立验证

```sh
pnpm test:api -- tests/bugfix-87-root-streaming-replay tests/m2-05-idempotent-replay tests/m2-07-sync-scheduler tests/m2-08-upstream-contract tests/m6-15-bad-case-session-sync tests/attribution_jobs
pnpm test:db && pnpm test:db:mysql
pnpm contract:check
pnpm verify:flow
```

- 重放期间捕获的 SQL 不含 `trajectory_payloads.payload`。
- pull 新 root：`get_root` 0 次；重放无内存的历史 root：`get_root` 每 root 1 次。
- 归因 traces 来自 store；`trace_coverage.status` 对 404 为 `partial`。
- 派生表与上一 issue 合入后的快照逐字一致；`contract:check` 无变化。

## 验收标准

- 生产代码路径对 `payload` 列的读取为 0：`trajectory_payloads.c.payload` 仅出现在写入；`PendingIndex` 类型级不含原文字段。
- m2-05 / m2-07 / m2-08 / m6-15 / attribution 测试全部通过；契约无变化。
- pull 与 bad-case job 的返回计数（`payloadsInserted / replayed / skipped …`）与改前一致。
- Agent Note 同 PR；`verify:flow`、`lint:docs` 全绿。

## 门禁与 CI

- API 单测、双方言数据库、契约、flow 与 docs 门禁；不新增门禁。

## 非目标

- 不删除 `payload` 列、不改契约（issue #701）。
- 不做本地读缓存、不给 pull 路径的 trace API 加并发。
- 不改 parser、组树与 `replace_normalized_root`。
- 不改 report URL / session-query 的上游契约。
