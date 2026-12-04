# Agent Note: 评测异步启动句柄由 eval_poller 解析

Status: implemented

[English](2026-12-04-eval-async-launch-handle.en.md) | 中文

## Problem

生产 no-acceptance run 的 test_final 提交在 30 秒处失败：HE 用固定的 30 秒客户端超时同步调用评测平台的 launch 接口，而平台在返回 202 前要解析并冻结资产、检查镜像并创建 run；结果 commit 是终评时刚创建的空 commit，平台资产缓存未命中，总耗时超过 30 秒。评测平台已提供 `Prefer: respond-async` 与 `GET /api/v1/eval-launches/{id}`，但 HE 仍然走同步路径。

设计约束互相牵制：`plans/fullstack-design/07-backend-implementation.md` §5.7 规定评测等待不能放进 JobRunner handler；§5.8 规定 no-acceptance 的 test_final 必须使用空结果 commit，不能回退 base_commit；2026-10-28 的《自进化阻塞恢复》Note 明确否决 eval 自动重试。因此不能靠“在 finalize 里多等一会”“换成 base_commit”或“自动重提”来修。

## Decision

- `AiEvalPlatformGateway.submit` 发送 `Prefer: respond-async`。202 带 `launch_id` 时立即返回 `EvalSubmission(eval_id="launch:<uuid>", launch_id=<uuid>)`，不在 finalize job 里等待；没有 `launch_id` 的旧同步响应仍按 `run_id` 处理。
- `get_status` / `get_result` 识别 `launch:` 前缀：读取 `GET /api/v1/eval-launches/{id}`，准备阶段映射为 `queued`（沿用既有 6 小时排队预算），失败阶段映射为 `EvalStatus(status="failed", message=...)`，`done` 后使用平台 `run_id` 走既有 run status/results 端点。
- `EvalStatus` 增加 `resolved_eval_id`。`eval_poller` 在状态轮询后，用新的 `promote_round_eval_external_id` / `promote_run_eval_external_id` 做条件更新，把 `eval_external_id` 从 launch 句柄替换为 run id；替换后本轮及重启后的轮询直接使用 run id，不再依赖 launch 记录长期保留。
- `EvalSubmission` 增加可选 `launch_id`，`eval_submitted` 事件 payload 在存在时带 `launchId`；`BaseEvalGateway._send` 的传输错误消息保留 httpx 异常类名，便于区分读超时与连接失败。
- 不改变 no-acceptance 的评测目标、评测门控/终评语义与 eval 失败路径；失败仍 `blocked(stage=eval)`，只接受人工 `/retry`。

## Alternatives considered

- **在 `submit` 里轮询 launch 到 done**：最省事，但会让 finalize handler 最多占住 worker 数分钟，直接违反 §5.7；test_baseline 与 test_final 还是顺序提交，最坏等待会叠加。
- **只把 30 秒超时调大**：能覆盖这次 31 秒，但同步 launch 仍受平台入口 60 秒读超时约束，且把“等待”留在 worker；问题会以更长延迟复现。
- **新增 `eval_launch_id` 列与 `launching` 状态**：语义最干净，但需要 migration、due 查询与 poller 分支，为一个本可复用的句柄引入第二套状态机；当前方案在不加列的前提下获得同样的耐久性。
- **不提升 external id，永远用 launch id 轮询**：实现更小，但正确性依赖平台保留 launch 记录直到评测结束（最长 6 小时），这是未验证的平台保留策略；提升到 run id 后只剩首次解析依赖 launch 记录。
- **先请求 launch 端点、404 再回退 run 端点**：不需要 `launch:` 前缀，但每次 legacy run id 轮询都多一次 404，且“launch 已被清理”与“这是 run id”无法区分；前缀把类型判断留在 HE 内部。
- **eval 自动重试 / 改用 base_commit**：分别被 2026-10-28 Note 与 §5.8 否决，不在本变更范围。

## Consequences

- `evolution_rounds.eval_external_id` / `evolution_evaluations.eval_external_id` 在首次解析成功前可能形如 `launch:<uuid>`；事件与调试输出会短暂显示这个内部句柄，解析后变为平台 run id。没有数据库 schema、OpenAPI 或前端契约变化。
- 首次 launch 状态轮询发生在既有的 5 分钟轮询节奏上；平台在 600 秒 launch 预算内失败时，HE 最迟在下一次轮询看到 `failed` 并进入既有 blocked 路径。launch 准备阶段不计入执行预算，仍按排队预算兜底。
- 如果平台在首次轮询前删除了 launch 记录，`get_status` 会得到 404 并走既有非重试失败路径；这是提升 external id 之前唯一新增的依赖。平台目前没有暴露 launch 清理策略，已作为未验证风险记录。
- 旧同步响应与 fake gateway 不需要迁移；`Prefer` 头对旧平台会被忽略，仍返回 `run_id`，保持向后兼容。
- 异步 submit 的 202 可能还没有 warnings；`done` 后 `EvalStatus` 不携带 warnings，因此异步路径不会把平台警告写进 `eval_completed` 事件。同步响应与已完成的 replay 仍保留 warnings；如果 warnings 需要成为可诊断事实，后续在 `EvalStatus` 增加字段。
- 回滚只需移除 `Prefer` 与 `launch:` 分支；已写入 `launch:` 句柄的历史行需要重新轮询解析，回滚前应确认没有在途 run。
