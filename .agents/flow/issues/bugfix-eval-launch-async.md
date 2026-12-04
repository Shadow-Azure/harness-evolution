# 评测提交改用平台异步启动，消除同步 launch 超时阻塞

[English](bugfix-eval-launch-async.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-108
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/app/third_party_api/eval_gateway/**
  - apps/api/app/service/evolution/**
  - apps/api/app/db/crud/evolution.py
  - apps/api/tests/**
  - .agents/**
  - plans/fullstack-design/07-backend-implementation.md
adr: [../../notes/implemented/bug-fix/2026-12-04-eval-async-launch-handle.md]
github:
  number: 791
  url: https://github.com/Shadow-Azure/harness-evolution/issues/791
```

## 背景

生产 no-acceptance run（`01M8XDKWTK8KB7GAMBFCGMVPCF`、`01M8Z3G45B3V5PYHMN7J1SZC86`）都在第 7/7 步以 `test_final evaluation submission failed: evaluation platform submission request failed` 阻塞。分析结论见 [#791](https://github.com/Shadow-Azure/harness-evolution/issues/791)：HE 用固定的 30 秒客户端超时同步调用评测平台的 `POST /api/v1/eval-templates/{id}/launch`；平台在返回 202 前要解析并冻结资产、检查镜像并创建 run，遇到刚创建的结果 commit（资产缓存未命中）时总耗时超过 30 秒。评测平台已提供 `Prefer: respond-async` + `GET /api/v1/eval-launches/{id}` 的异步启动契约（平台 #467，2026-12-02 部署），但 HE 没有使用。

本 issue 补齐异步启动的消费路径，让启动资产解析不再受 30 秒 HTTP 超时约束。按设计文档，no-acceptance 的 test_final 仍以空结果 commit 为对象，评测失败仍走 `blocked(stage=eval)` + 人工 `/retry`；本 issue 不改变这两条语义。

## 目标

- 所有 `ai-eval-platform` 的 launch 请求携带 `Prefer: respond-async`，把返回的 `launch_id` 作为 durable 的 `launch:` 评测句柄持久化；`eval_poller` 解析该句柄，并在拿到平台 `run_id` 后一次性把 `eval_external_id` 提升为 run id。
- 保持 `EvalGateway.submit` 的对外契约不变：调用方仍只拿到 `EvalSubmission`，失败仍抛 `EvalGatewayError`，由现有提交路径写入 blocked 事件。
- 兼容旧平台/旧部署的同步响应：响应里没有 `launch_id` 时继续按 `run_id` 处理，不破坏 fake 与现有测试。
- 所有失败都保留平台阶段、错误码、可重试标记与 `launch_id`，便于 blocked 事件和 `/retry` 诊断。

## 设计依据

- [`plans/fullstack-design/07-backend-implementation.md` §5.7 评测接入与轮询](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/07-backend-implementation.md)：`BaseEvalGateway` 承载超时与错误边界、`EvalSubmission` 只暴露外部 id 与 warnings；评测失败 `blocked(stage=eval)`，不自动重提。
- [`plans/fullstack-design/07-backend-implementation.md` §5.8 应用评测结果、重试与终评](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/07-backend-implementation.md)：no-acceptance run 仍以空结果 commit 作为 test_final 对象；本 issue 不改该目标。
- [Agent Note：自进化阻塞恢复](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/architecture/2026-10-28-evolution-recovery.md)：eval 失败不进入自动退避，只接受人工 `/retry`；本 issue 沿用。
- [评测平台 #467](https://github.com/Shadow-Azure/ai-eval-platform/issues/467)：同步 launch 的成本与异步 202 契约；平台 `eval_launches.py` 的 `launch_view` 提供 `phase`、`run_id`、`error.code/message/retryable`。

## 实现内容

- `AiEvalPlatformGateway.submit` 发送 `Prefer: respond-async` 与既有 `Idempotency-Key`；202 带 `launch_id` 时立即返回 `EvalSubmission(eval_id="launch:<id>", launch_id=<id>)`，不在 finalize job 里等待资产解析。没有 `launch_id` 的旧同步响应保持现有 `run_id`/`asset`/`warnings` 路径。
  - `get_status`/`get_result` 识别 `launch:` 前缀，读取 `GET /api/v1/eval-launches/{id}`：准备阶段映射为 `queued`，失败阶段返回 `EvalStatus(status="failed", message=...)`，`done` 后用 `run_id` 走既有 run status/results 端点。
  - `EvalStatus` 增加 `resolved_eval_id`；poller 通过新的 repository 方法把 `eval_external_id` 从 launch 句柄条件更新为 run id，后续轮询与重启直接使用 run id。
- `EvalSubmission` 增加可选 `launch_id`；run 级/轮次级 `eval_submitted` 事件 payload 增加 `launchId`（存在时），不改数据库列与 API 契约。
- `BaseEvalGateway._send` 的传输错误消息保留 httpx 异常类名（例如 `ReadTimeout`），避免所有传输失败都塌缩成同一句文本。
- 不实现 #791 建议中的 `base_commit` 回退与 eval 自动重试：前者与 §5.8 的“空结果 commit”设计冲突，后者被 2026-10-28 Agent Note 明确否决。

## 实施步骤

1. 在 `AiEvalPlatformGateway.submit` 增加异步 accept 分支，保留同步回退；不改 `BaseEvalGateway` 的超时。
2. 增加 `EvalSubmission.launch_id`，在 `EvolutionEvalSubmitter` 的事件 payload 中透出。
3. 更新 `apps/api/tests/m12-03-real-patch-eval/test_http_eval_gateway.py`：异步句柄返回、launch status/result 解析、准备阶段映射为 queued、失败信封、旧同步响应与 `Prefer` 头。
4. 增加 poller 测试，证明 launch 句柄只提升一次为 run id；更新提交/事件断言并补充 `launchId`。
5. 运行聚焦测试、`pnpm lint:api`、`pnpm typecheck:api`、`pnpm verify:flow`；提交 PR，等待 CI。
6. 按 `pr-review` skill 检视；对确认要修的意见调用 `pr-review-fix`；必要时重跑 CI。

## 依赖与交付边界

- 依赖：无。平台异步契约已上线；本改动只消费它。
- 交付边界：`apps/api/app/third_party_api/eval_gateway/**`、`apps/api/app/service/evolution/eval_poller.py`、`apps/api/app/service/evolution/engine/contracts.py`、对应测试与流程/说明文件；不改数据库 schema、OpenAPI、前端、平台仓或部署配置。
- 非目标：不改 no-acceptance 的 test_final 目标；不引入 eval 自动重试；不改评测门控/评分/终评语义；不为 launch 增加新的部署配置项。

## 独立验证

```sh
cd apps/api && uv run pytest tests/m12-03-real-patch-eval/test_http_eval_gateway.py tests/m12-03-real-patch-eval/test_real_loop_evidence.py tests/bugfix-63-real-eval/test_submission_attempts.py -q
cd ../.. && pnpm lint:api && pnpm typecheck:api && pnpm verify:flow
```

- 网关测试覆盖：launch 请求带 `Prefer: respond-async`；异步句柄返回 `launch:<id>`；`get_status` 把准备阶段映射为 `queued`、把 `done` 解析为 run id 并带 `resolved_eval_id`、把 `failed` 映射为平台错误码；`get_result` 先解析 launch 再读 run results；旧同步响应仍成功。
- `test_submission_attempts` 证明提交失败仍按既有 blocked/手动重试语义处理，不会自动重提。
- `test_real_loop_evidence.py` 的异步模式用真实 HTTP stub 跑通候选→终评：提交存 launch 句柄、poller 解析并提升为 run id、终评完成。
- lint/typecheck/flow 门禁全绿。

## 验收标准

- 所有真实平台（`ai-eval-platform`）launch 请求都带 `Prefer: respond-async`；finalize handler 在 30 秒内返回 `launch:` 句柄，不等待资产解析；`eval_poller` 在后续轮询中解析出 `run_id` 并提升 `eval_external_id`。
- 平台 launch 失败时，blocked 事件包含平台错误码与 `launch:` 句柄（`externalId`），run 仍停在 `blocked(stage=eval)` 等人工 `/retry`；不自动重试。
- 无 `launch_id` 的旧同步响应、fake gateway、现有提交与轮询测试全部保持通过。
- 设计文档 §5.7/§5.8 与 2026-10-28 Agent Note 的语义未被改变。

## 门禁与 CI

- `pnpm lint:api`、`pnpm typecheck:api`、`pnpm test:api`（聚焦测试）、`pnpm verify:flow`。
- 不涉及 OpenAPI/契约字段，无需 `pnpm contract:generate`；不涉及前端，无需 E2E/UI 截图。

## 非目标

- 不把 no-acceptance 的 test_final 改为 `base_commit`。
- 不为 eval 增加自动退避或自动 `/retry`。
- 不修改 `ai-eval-platform` 的资产解析、镜像 readiness、nginx 超时或部署。
- 不改前端运行详情页；本 issue 的失败仍由既有 blocked 展示。
