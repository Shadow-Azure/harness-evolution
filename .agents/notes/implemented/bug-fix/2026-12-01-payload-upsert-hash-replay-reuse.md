# Agent Note: payload upsert 改比 content_hash、重放复用已读原文

Status: implemented

[English](2026-12-01-payload-upsert-hash-replay-reuse.en.md) | 中文

## Problem

`trajectory_payloads.payload` 是 LONGTEXT，真实数据验收口径为均值 ≈750 KB/行，但它在一次同步里被整段读写多次，其中两次读取是纯浪费。其一，`write_local_payloads` 对每条 payload 先 `SELECT *`（含 LONGTEXT 原文），再在 Python 里逐字段比对是否变化——包括 `payload` 本身；bad-case 根同步首轮会重拉所有已有 root，于是"读 750 KB 只为得出没变"会成千上万次发生。其二，`replay_pending_payloads` 已经通过 `list_pending_payloads` 把全部 pending 原文读进内存并按 root 分组，随后每个 root 执行前又调 `list_root_payloads` 把同一批原文从库里再读一遍——数据库在这里只是内存的替代品。

## Decision

upsert 的行存在性查询改为显式列 `content_hash / agent_kind / line_count / source_type / updated_at / agent_meta`，不再读 `payload`；以 `content_hash` 判定内容是否变化——hash 相同视为未变（其余字段仍按原字段级 diff 决定是否 UPDATE，但 UPDATE 列表不含 `payload`），hash 不同才 UPDATE 含 `payload`。该判定是安全的：`content_hash` 在所有写入路径都由 `sha256(payload)` 派生（`local_sessions` 导入、upstream 拉取、bad-case 同步三处一致），sha256 视为抗碰撞，hash 相同等价于逐字节相同，逐字节不同则 hash 必不同；绕过这些派生路径手工写库的行不属于本仓库支持范围。重放路径上，`list_root_payloads` 新增可选 `exclude_agent_ids`（默认空保持现状），`replay_pending_payloads` 用内存里已持有的 pending payload 直接构造 `TracePayload`，只对非 pending sibling 调 `list_root_payloads(exclude_agent_ids=…)` 补缺；pending agent 的 `source_id / received_at` 由不读原文的轻量游标查询 `list_root_payload_cursors` 补齐，保证 `_ensure_sources` 与改前完全一致。计数、`sync_runs` 审计、progress 回调、错误码与游标推进规则全部不变。

## Alternatives considered

- **继续整段读回 payload 做逐字节比对**：判定逻辑最"直观"，但每条未变 payload 多读一次 750 KB，纯浪费；用 hash 判定后语义不变而读取归零。
- **R2 顺手改成按 root 流式读 pending**：会连带改 `list_pending_payloads` 的内存模型，超出本 bugfix 的独立上线/独立回滚边界；留给原文出库方案的后续阶段（bugfix-83 方向）。
- **复用 `_joined_payload_query` 只查游标列给 pending agent**：看似省一个查询函数，但该查询含 `payload` 列，改列清单会让两处语义耦合；独立的小查询更清晰。
- **让 `_ensure_sources` 对重复 cursor 行容错**（in-memory `source_id=None` 时盲目 INSERT 再捕获唯一约束冲突）：靠异常控制流掩盖事实来源缺失，且改变事务内行为；改为显式补齐游标事实。

## Consequences

- upsert 路径不再产生任何 `payload` 字节读取；重放路径每个 payload 至多读一次（仅非 pending sibling 从库读，本批 pending 全部复用内存）。
- 任何绕过标准派生路径的手工写库都会产生双向偏移：改 `payload` 不改 `content_hash` 的行，upsert 将把坏原文判为未变并静默留存（此前逐字节比对能察觉并修复，改后这类行也不会被判 pending）；改 `content_hash` 不改 `payload` 的行则会触发一次带 payload 的 UPDATE（计数从 unchanged 变为 updated，但结果反而与声明一致）。仓库所有写入路径都同步维护两者，实际风险趋零，但该边界是单向收窄：坏原文的自动修复能力被移除。
- 与规格措辞的一处偏差：实现为"无条件调用 `list_root_payloads` + `exclude_agent_ids` 排除集合"，而非规格的"只有存在非 pending sibling 才调用"——全 pending 时该查询返回 0 行空结果，行为与读取量完全等价，只是调用形态不同。
- `list_root_payloads` 的新参数默认为空，既有调用方与契约不受影响；`test:db`、`contract:check`、m2-02 / m2-05 / m2-07 / m2-08 / m6-15 全绿。
- 原文出库（惰性取、按 root 流式）仍属后续阶段，本改动是它的 Phase 0。
