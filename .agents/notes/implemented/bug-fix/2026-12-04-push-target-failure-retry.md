# Agent Note: push 阶段瞬时失败保留原因并自动重试

Status: implemented

[English](2026-12-04-push-target-failure-retry.en.md) | 中文

## Problem

2026-12-04 的生产 run `01M8ZE64EW3R0KTTQ490VWREQ4` 在 prepare 的 `_resolve_push_url` → `ensure_fork` 失败后进入 `blocked(push)`，但 run 详情和事件只剩 `run branch publication failed`：`_prepare_workspace` 写入的 `push fork preparation failed (HTTP ...)` 被 job 层第二次 `mark_blocked` 覆盖，`RunBlocked.detail` 又只取 `exc.detail`（provider 失败时为 None）。同时 `_prepare_workspace` 对 `stage=push` 一律直接 blocked，未按 07 §5.8.1 先做 3 次立即重试，也没有设置 `next_retry_at`，`EvolutionBlockedSweeper` 扫不到，run 只能人工重试。provider 的 REST 调用此前直连 `api.github.com`，而 git 子进程走 `HE_GIT_PROXY`，服务器直连出口抖动会单独打穿 fork 准备。

## Decision

- `_prepare_workspace` 对 `GitOperationError.retryable` 的 push 失败先做 3 次、间隔 5s 的立即重试；仍失败才 blocked，`next_retry_at = now + 1min`（attempts=0），与 §5.8.1 的 1/5/15 分钟退避接通。
- `RunBlocked.detail` 传安全化的 `exc.detail or str(exc)`；job 层的 `record_blocked` 用「阶段消息 + detail」写入 `error_message`/`push_error`/事件 `error.detail`，run 详情与日志面板沿用现有渲染。
- provider 的 REST 调用复用 `HE_GIT_PROXY`（loopback），代理传输失败回退直连一次；HTTP 状态原样交给现有分类（401/403/404 永久，429/5xx/网络可重试）。
- 不新增事件类型、数据库列、契约字段或环境变量；UI 继续用 blocked banner、日志 error detail 与 `nextRetryAt`。

## Alternatives considered

- 只保留详情：能定位下一次，但瞬时失败仍要人工。
- 只加重试：401/403 会进入无意义循环。
- provider 只走代理不回退直连：代理故障会把 fork 准备整体拖死。
- 所有 push 失败都自动重试：non-fast-forward、认证失败会被反复重试。
- 在 UI 新增独立的 push 失败卡片：现有 blocked banner 与日志已覆盖，新增层只会造成两套事实。

## Consequences

- 瞬时失败最多增加 2×5s 的准备延迟；永久失败立即 blocked，文案包含 provider 状态。
- provider 每个 REST 请求在代理失败时多一次直连尝试；客户端短生命周期，不改进程生命周期。
- PAT 过期/权限不足仍需人工更新后重试；本次不自动轮换凭据。
- 历史 blocked run 的 `next_retry_at` 不回填；只在新的失败上生效。
