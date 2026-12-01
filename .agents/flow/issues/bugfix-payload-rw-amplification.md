This is by an automated agent, not a human.

# 轨迹 payload 读写放大：upsert 改比 content_hash、重放复用已读 payload

[English](bugfix-payload-rw-amplification.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-85
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/**
  - .github/workflows/ci.yml
  - .agents/**
  - plans/**
  - docs/**
adr: []
github:
  number: 702
  url: https://github.com/Shadow-Azure/harness-evolution/issues/702
```

## 背景

`trajectory_payloads.payload`（LONGTEXT）逐字保存每条 Agent 轨迹的原始 JSONL，真实数据验收口径为均值 ≈750 KB/行。一条 payload 从下载到变成派生表，最少经历 1 次整段写入 + 3 次整段读取，其中两次读取是纯浪费：

- **R1 upsert 比对**：`write_local_payloads`（`apps/api/app/db/crud/local_sessions.py:57-61`、`:78-83`）对每条 payload 先 `SELECT *`（含 LONGTEXT），再在 Python 里逐字段比对是否变化——包括 `payload` 本身。而 `content_hash` 就是 `sha256(payload)`（`service/acquisition/upstream.py:45`、`bad_case_sync.py:509`、`local_sessions.py` 导入路径均如此派生），比对 hash 与逐字节比对完全等价。bad-case 根同步首轮会重拉所有已有 root（决策记录 `2026-10-30-bad-case-session-sync`），R1 的"读 750 KB 得出结论：没变"会发生成千上万次。
- **R3 重放二次读**：`replay_pending_payloads`（`service/acquisition/replay.py:115`）先经 `list_pending_payloads` 把全部 pending 原文读进内存并按 root 分组，随后每个 root 执行前（`:189`）又调 `list_root_payloads` 把同一批原文从库里再读一遍。数据库在这里只是内存的替代品。

本 issue 是"轨迹原文出库"方案的 Phase 0：不改表结构、不改契约、不改行为，只消掉这两处放大，可独立上线、独立回滚。

本仓库当前检出中不存在 issue 正文引用的 `plans/fullstack-design/19-trajectory-payload-offload.md`（`main` 与全部远端分支均无该文件），因此本 issue 以 GitHub issue #702 的正文为实现与验收口径；相关现状依据改用已存在的 04、06、07 设计文档与 Agent Note。

## 目标

- R1：upsert 只读 `content_hash / agent_kind / line_count / source_type / updated_at / agent_meta`，不读 `payload`；以 `content_hash` 判定内容是否变化——相同视为未变，不同才 UPDATE `payload`。
- R3：重放对本批 pending 已在内存的 root 直接构造 `TracePayload`；只有当某 root 存在"非 pending 但参与组树的 sibling agent"时才调 `list_root_payloads`，且只补缺的 agent。
- 语义零变化：`inserted / updated / unchanged` 计数、`sync_runs` 审计、progress 回调、错误码、游标推进规则全部与现状一致。

## 设计依据

- [06 §3 `trajectory_payloads`](../../../plans/fullstack-design/06-database-design.md)：payload 列、主键与 `content_hash` 的派生口径；hash 比对等价于逐字节比对。
- [07 §2 原始轨迹接入与归一化](../../../plans/fullstack-design/07-backend-implementation.md)：upsert 与重放的现状结构；本 issue 只改读取量，不改事务边界。
- GitHub issue [#702](https://github.com/Shadow-Azure/harness-evolution/issues/702)：在缺失 19 号设计文档时作为完整实现与验收口径。
- 幂等重放契约见 Agent Note `implemented/architecture/2026-10-25-idempotent-replay.md`：hash 与 parser_version 判定 pending；只推进本批 pending 游标，未变 sibling 的 `processed_at / last_sync_run_id` 保持不变——本 issue 不触碰这些规则。

## 实现内容

**R1 · `apps/api/app/db/crud/local_sessions.py`**

- 把 `select(trajectory_payloads).where(*key)` 改为显式列：`content_hash, agent_kind, line_count, source_type, updated_at, agent_meta`。
- 判定逻辑：
  - `existing is None` → INSERT（含 payload），`inserted += 1`；
  - `existing.content_hash == payload.content_hash` → payload 视为未变；其余列（`source_type / updated_at / agent_kind / line_count / agent_meta`）仍按原字段级 `_comparable` diff 决定是否 UPDATE，但 UPDATE 列表不再包含 `payload`；无任何 diff 则 `unchanged += 1`；
  - hash 不同 → UPDATE 含 payload，`updated += 1`。
- `source_records` 分支与事务边界不变。

**R3 · `apps/api/app/db/crud/acquisition_replay.py` + `apps/api/app/service/acquisition/replay.py`**

- `list_root_payloads(database, runtime_key, root_session_id, *, exclude_agent_ids: frozenset[str] = frozenset())`：新增可选参数，默认空保持现状；非空时在 `WHERE` 追加 `agent_id NOT IN (...)`，排序不变。
- `replay_pending_payloads` 在 `grouped` 中已持有每个 root 的全部 pending payload（含原文）。执行某 root 时：
  - 内存集合 = `grouped[(runtime_key, root_session_id)]`；
  - 调 `list_root_payloads(..., exclude_agent_ids=frozenset(p.agent_id for p in root_pending))` 只取非 pending 的 sibling；
  - `payloads = tuple(sorted(内存 + 补取, key=agent_id))`，后续 `MISSING_MAIN_AGENT / DUPLICATE_MAIN_AGENT / AMBIGUOUS_RUNTIME` 判定与 `pending_agent_ids` 传参不变。

## 实施步骤

1. 失败测试先行：
   - (a) 对同一 payload 重复 upsert 两次，第二次 `unchanged == 1、updated == 0`，且捕获到的 `SELECT` 列集合不含 `payload`；
   - (b) 重放一个 root（main + 1 subagent，两者均 pending）：`list_root_payloads` 被调用时返回 0 行，派生表与改前快照逐字一致；
   - (c) 重放一个 root（main pending、subagent 已处理且 hash 未变）：`list_root_payloads` 只返回 subagent 1 行；subagent 的 `processed_at / last_sync_run_id` 不变。
2. 实现 R1；运行 m2-02 本地导入测试，确认 `inserted / updated / unchanged` 计数与改前一致。
3. 实现 R3；运行 m2-05 幂等重放测试，确认派生行与游标逐字一致。
4. 在测试中统计一次 pull 的 `payload` 列读取次数：改前 = upsert N + 重放 2N；改后 ≤ 重放 N（upsert 路径 0 次）。
5. Agent Note 一条（`implemented/bug-fix/`）：记录 R1/R3 的放大事实与"hash 比对等价于逐字节比对"的论证，中英成对。

## 依赖与交付边界

- 依赖：无。
- 非目标：见下。

## 独立验证

```sh
pnpm test:api -- tests/m2-02-local-session-import tests/m2-05-idempotent-replay tests/m2-07-sync-scheduler tests/m2-08-upstream-contract tests/m6-15-bad-case-session-sync
pnpm test:db && pnpm test:db:mysql
pnpm contract:check
pnpm verify:flow
```

- 重复 upsert 同一 payload：第二次 `unchanged == N`、`updated == 0`，捕获的 `SELECT` 不含 `payload` 列。
- 重放"全部 pending"的 root：`list_root_payloads` 返回 0 行，派生表与改前快照逐字一致。
- 重放"部分 pending"的 root：只补取非 pending sibling，其游标字段不变。
- `contract:check` 无变化（本 issue 不改契约）。

## 验收标准

- 无表结构、契约、API 变化。
- 原文字节读取：upsert 路径 0 次；重放路径每 payload ≤ 1 次。
- 既有 m2-02 / m2-05 / m2-07 / m2-08 / m6-15 测试不改断言即通过。
- Agent Note 与本 issue 同 PR；`verify:flow`、`lint:docs` 全绿。

## 门禁与 CI

- API 单测、双方言数据库、契约、flow 与 docs 门禁；不新增门禁。

## 非目标

- 不改表结构、不加列、不改契约。
- 不做原文惰性取与按 root 流式（bugfix-83）。
- 不动 R2（`list_pending_payloads` 仍一次读入全部 pending 原文）。
- 不动 R4 归因路径。
- 不改 parser、组树与 `replace_normalized_root`。
