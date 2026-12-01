# Agent Note: 重放按 root 流式与同 job 内存直通

Status: implemented

[English](2026-12-02-root-streaming-replay-passthrough.en.md) | 中文

## Problem

bugfix-86 交付了来源定位符与 `PayloadStore`，但三个历史读者仍在直读 `trajectory_payloads.payload`。最大的隐患在重放：`list_pending_payloads` 一次性把全部 pending 行的原文读进内存——历史越大，一次 sync 驻留的字节越多，是潜在 OOM 点。其次是写后回读：pull 与 bad-case 同步在同一个 job 里刚从 HTTP 拿到原文、写进库，随即被重放原样读回。归因 `_session_evidence` 也用 `list_root_payloads` 直读 payload 列。不切掉这些读，#701 的删列就永远不安全。

## Decision

`acquisition_replay` 的 pending 查询改成只选索引列（`PendingIndex`，无 `payload`/`agent_meta`），`list_pending_payloads` 删除；`list_root_payloads` 只留给 fixtures 与测试。`replay_pending_payloads` 新签名接收 `store: PayloadStore` 与可选 `in_memory: Mapping[(runtime_key, root_session_id), tuple[LocalAgentPayload, ...]]`：pending 只读索引行，按 root 分组；每个 root 先取内存直通的 payload，再算"该 root 全部 agent id − 内存 agent id"得到缺失集合，非空才 `store.get_root` 一次并只保留缺失 agent；合并后按 agent_id 排序进入既有 parser / 组树 / 错误码 / progress / sync_runs 流程，处理完一个 root 其原文即随作用域释放。同 job 直通：`UpstreamPullService.handle` 把 `package_to_payloads` 结果按 root 分组传入；`BadCaseRootSyncService` 在 `RootSyncProgress.payloads` 累积本 root 逐 agent fetch 到的 `LocalAgentPayload`，run 末尾合并传入——两条路径对新 root 均零存储回读，返回计数不变。归因 `_session_evidence` 改经 `store.get_root` 取 traces，`trace_coverage` 语义与 `traces.json` 冻结不变。生产 `UpstreamPayloadStore.get_root` 对单个 agent 的 refetch 失败降级为跳过该 agent（记 `payload.refetch_skip {runtime, agent, reason}` 警告日志），只要拿到至少一个 agent 即返回，全部失败才原样抛出——归因对上游 404 得到 `partial` 而非整案失败，重放侧缺失 agent 走 MISSING 分支，`ROOT_REPLAY_FAILED` 等既有错误码路径不变。`create_app` 的 lifespan 构造一个 `UpstreamPayloadStore` 注入 pull、bad-case 同步、归因与 sync 调度器四个消费者。legacy 行无 locator（`unresolved`）时 `get_root` 抛 `PAYLOAD_LOCATOR_UNRESOLVED`，该 root 保持 pending 并记 `ROOT_REPLAY_FAILED`——待回填或手动触达，不再静默直读列兜底。

## Alternatives considered

在 store 的 `get_root` 里对 `unresolved` locator 回读 payload 列兜底被否：那会让删列后的代码路径死灰复燃，验收红线（生产读列为零）直接破防；正确路径是回填或显式重放，错误码让缺口可见。把整个 batch 的缺失原文一次性读齐再按 root 分发被否：只是把 OOM 从 pending 全集缩小到缺失集，没有消除驻留；按 root 取、用完即弃才把峰值从"全库 pending 字节"压到"单 root 字节"。给 `PayloadStore.get_root` 加 `exclude_agent_ids` 参数被否：排除集是重放内部语义，store 的契约是"返回 root 全部 agent"，调用方自己过滤更简单，也避免两个调用方各自发明排除规则。in_memory 复用 `PendingPayload` 数据类被否：pending 行的游标字段（`source_id`/`received_at`）由 `list_root_payload_cursors` 统一补齐，直通载荷只需要 `LocalAgentPayload`，不需要再造一个影子类型。

## Deviations

缺失集身份基准用 `trajectory_payloads`（索引行的全部 agent id）而非规格写的 `source_records` 全部 agent id——正常路径两公式等价，索引行有而游标行缺的脏数据会被 `get_root` 重拉并自愈补建游标，比规格公式更自愈。部署顺序：升级前先跑一次 `POST /api/acquisition/backfill-locators` 回填存量 locator，否则无 locator 行的重放首轮会 `ROOT_REPLAY_FAILED`（imported→failed 计数位移，回填后自愈）。

## Consequences

生产读路径对 `payload` 列的读取归零，`trajectory_payloads.c.payload` 只出现在写入——#701 删列的前提成立。每个历史 root 的重放多一次 `store.get_root` 的上游往返（每 root 恰好一次），上游不可用时该 root 从"照常重放"变为"失败待重试"，可用性从数据库字节转移到上游可达性。内容漂移沿用 #703 语义：`get_root` 发现 hash 不一致就地更新索引行，`processed_hash` 随之失配把 root 送回下一轮 pending，同一批次内不重放两遍。m2-07 里直插裸行、无 locator 的旧测试改用 `local_file` locator 预置字节；`DbSeededFakeStore`（tests/support）仅供测试从库播种 fake store，绝不许接入 `app.main`。pull 与 bad-case 的 job 返回计数与改前逐字一致，契约无变化。
