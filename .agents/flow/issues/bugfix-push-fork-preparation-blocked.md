# push 阶段 fork 准备失败：详情被通用文案覆盖，run 停在 blocked

[English](bugfix-push-fork-preparation-blocked.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-112
milestone: bugfix
depends:
  - bugfix-09
  - bugfix-11
priority: P2
status: in-progress
scope:
  - apps/api/**
  - apps/web/**
  - packages/contracts/**
  - tests/**
  - docs/**
  - plans/**
  - reports/**
  - .agents/**
adr: []
github:
  number: 795
  url: https://github.com/Shadow-Azure/harness-evolution/issues/795
```

## 背景

2026-12-04 10:29:58（+08），生产空间 `OpenSpec-cn_SWE-bench` 的 run `01M8ZE64EW3R0KTTQ490VWREQ4` 启动，目标为 `code-generator` 与 `codespec-subagent-driven-development`（版本 `openspec-cn-main-copy-ar-a7ec200-claude-core`），仓库 `https://github.com/Shadow-Azure/openspec-cn-snapshots.git`。10:41:34，run 以 `blocked(push)` + `run branch publication failed` 结束；prepare 已写入 `clusters_created`，但没有 `workspace_prepared`，run 详情只显示通用文案。

### 现场证据

- run：`status=blocked`、`blockedStage=push`、`pushStatus=failed`、`retryAttempts=0`、`nextRetryAt=null`；`error={stage:push, message:run branch publication failed, at:2026-12-04T10:41:34+08:00}`。`workspace` 的 `repoPath`、`branchName`、`workspacePath` 全为 null。
- prepare job：`01M8ZE64EVKN6ADF35QDBY5EV1`，`attempt=1`、`maxAttempts=3`，10:29:59 开始、10:41:34 结束，`status=failed`，`error` 也是通用文案。
- 事件：共 11 条；10:41:33 记录 `clusters_created`（1 个簇），10:41:34 直接记录 `run_blocked`；没有 `workspace_prepared`，`run_blocked` 的 `error.detail` 同样只剩通用文案。
- 远端：fork `ZTGolem/openspec-cn-snapshots` 的最后 push 时间是 `2026-12-04T02:19:51Z`（10:19:51 +08，属于上一 run）；fork 与上游都没有 `evo/20261204-01M8ZE64EW3R0KTTQ490VWREQ4` 分支。`git push` 没有到达远端。
- 凭据：生产 environment 的 `HE_GIT_PUSH_TOKEN` 最后更新于 `2026-11-21T13:35:19Z`，`HE_GIT_PUSH_PROVIDER` 为 `2026-11-21T06:29:05Z`；事故期间没有轮换 token，同一 token 在 10:19:51 的上一 run 刚成功推送。
- 部署：Deploy run `47253110678` 于 02:38:09Z 开始；02:40:54Z Git 出网代理就绪；02:41:19–02:41:28Z 注入 `.env`；02:41:28–02:41:49Z 执行 release；02:41:49Z 重启 `harness-api`；02:41:50Z 健康检查。本 run 失败于 02:41:34Z，比重启早 15 秒。
- 同一发布窗口还影响另一个 run：`01M8ZE9F3MVTQ0H9B8EXF3S4RJ`（10:31:48 创建）在 10:41:50 以 `attribution failed` 进入 blocked，时间与重启同秒，指向发布重启导致在跑归因调用失败；这与本 run 的 fork 准备失败不是同一失败点。

### 根因分析

1. run 不是挂在 `git push` 上。`prepare_with_checkpoint` 在推送前先写 workspace checkpoint（`branch_name`、`workspace_path`、`push_repo_url` 等）；失败时这些列仍为 null，异常发生在 checkpoint 之前。
2. blocked 阶段是 `push`。checkpoint 之前能产生该阶段的路径主要是 push 目标解析（`_resolve_push_url` → `ensure_fork`）与远端 ref 查询；后者会把 stderr 作为 `GitOperationError.detail` 写进事件。本次 `run_blocked` 的 detail 为空，事件按 `str(error)` 回退成通用消息，和 `ensure_fork` 失败（`GitOperationError` 不带 stderr）一致。
3. `ensure_fork` 失败时，`_prepare_workspace` 先以 `mark_blocked(message=str(exc))` 写入 `push fork preparation failed (HTTP ...)`；随后 job 层把同一个 run 再次 `mark_blocked`，用 `RunBlocked("run branch publication failed")` 覆盖 `error_message` 与 `push_error`。`RunBlocked.detail` 取 `exc.detail`，而 provider 失败时为 None，事件按 `str(error)` 回退，也只剩通用文案。精确的 HTTP 状态（401/403/404/429/5xx）或网络错误因此丢失。
4. 候选原因：`ensure_fork` 走直连 `httpx` 时的一次瞬时失败（provider API 不经 `HE_GIT_PROXY`，只有 git 子进程经代理，服务器直连 `api.github.com` 的出口可能间歇失败），或 GitHub API 的 401/403/429/5xx。token 在事故期间没有轮换（secret 最后更新 2026-11-21，且 10:19:51 同一 token 刚推送成功），因此不是轮换撤销；仍不能完全排除按计划过期。发布重启晚于失败 15 秒，不能解释本次失败；`inject-config.py` 只改 `.env`，不会改变运行中进程的 token。现有数据无法在 401/403/429/5xx/网络之间定案，因为第 3 步把证据覆盖掉了，但「直连出口抖动」与「无自动重试」是最符合时间线的组合。
5. 失败后没有自动重试：`retryAttempts=0`、`nextRetryAt=null`。自动重试由 `EvolutionBlockedSweeper` 驱动，只扫描 `blocked_stage=push` 且 `next_retry_at` 非空的 run；`classify_git_failure` 对 `stage=push` 一律返回 blocked，`_prepare_workspace` 的 `RunBlocked` 没有设置 `next_retry_at`，所以本次即使属于瞬时失败也不会被扫到，只能人工重试。

### 为什么需要独立 issue

- #457 解决了 provider 抽象与 PAT 注入，#474 解决了部署中断的租约与恢复，但都没有覆盖「fork 准备失败」这一类：错误原因在 job 边界被覆盖，瞬时失败没有自动重试。
- 只修「保留详情」能定位下一次，但瞬时失败仍要人工；只修「重试」则 401/403 会进入无意义循环。两者需要在同一个错误边界里区分。

## 目标

- 保留 push 阶段失败的原始原因：HTTP 状态、provider 错误类别或 git stderr 必须进入 run 的 `error_message`、`push_error`、事件 `error.detail` 与 run 详情/日志，不再被通用文案覆盖。
- 区分可重试与不可重试：网络错误、429、5xx 与可重试的 git 传输失败按现有退避自动重试；401/403/404 保持 blocked 并给出可操作文案（例如 PAT 过期或无权限）。
- 让 run 详情能直接回答「失败在 fork 准备、ref 查询还是 git push」，并显示下一次自动重试时间。
- 用测试固定错误传播链，避免后续在 job 边界再次丢失 detail。

## 设计依据

- [07 §5.6 单轮执行](../../../plans/fullstack-design/07-backend-implementation.md#56-单轮执行candidate--push--提交评测fullevolutionengineadvance_one_round)：prepare/candidate/final 的 push 语义与失败分类。
- [07 §5.8.1 阻塞重试策略](../../../plans/fullstack-design/07-backend-implementation.md#581-阻塞重试策略)：blocked/retry 的既有语义；本 issue 在其上补 push 阶段可重试失败的退避。
- [06 §5.7 evolution_run_events](../../../plans/fullstack-design/06-database-design.md#57-evolution_run_events--执行过程与异常追加)：`run_blocked` 与 `error_detail` 的落库口径。
- [04 §3 分层与目录](../../../plans/fullstack-design/04-backend-architecture.md#3-分层与目录)：provider 错误留在 third_party_api，状态机留在 service。
- [docs/git-workspace.md](../../../docs/git-workspace.md)：工作区、push remote 与凭据策略现状。
- [bugfix-git-push-provider.md](bugfix-git-push-provider.md)（#457）与 [bugfix-deploy-interrupt-recovery.md](bugfix-deploy-interrupt-recovery.md)（#474）：provider 与部署中断的前置修复。

## 实现内容

### 1. 失败原因贯穿 blocked 路径

- `_prepare_workspace` 捕获 `GitOperationError` 时，把 `str(exc)`（或 `exc.detail or str(exc)`）作为 `RunBlocked.detail` 传给 job 层，而不是只传 `exc.detail`。
- `record_blocked` 用「通用阶段消息 + detail」组装 run 的 `error_message`/`push_error`；同一次失败中，job 层不得用不含 detail 的短文案覆盖已写入的具体原因。
- `run_blocked` 事件的 `error.type/message/detail` 保留 provider 的状态映射，例如 `push fork preparation failed (HTTP 401: token rejected or expired)`。
- 所有第三方 detail 继续走 `sanitize_message`/`sanitize_detail`，不写 token、完整 URL 或原始 stderr 中的凭据。

### 2. 可重试分类与退避

- `_prepare_workspace` 在 `GitOperationError.retryable` 为真时，以 `backoff.next_retry_at(now, run.retry_attempts)` 设置 `RunBlocked.next_retry_at`；这覆盖 provider 网络/429/5xx（`ensure_fork` 的 `GitPushProviderError.status_code` 为 `None` 或 `{429, 500, 502, 503, 504}`）以及可重试的 git 传输失败。blocked sweeper 按既有 1/5/15 分钟阶梯自动重试；401/403/404 仍直接 blocked，不设置退避。
- 重试沿用现有 `evolution_retry` 与 job 租约语义，不新增调度器；prepare 的 checkpoint 保留已完成的 session/potential/attribution/cluster 结果。
- `ensure_fork` 的 HTTP 客户端复用 git 的出网代理（`HE_GIT_PROXY`），或在直连失败时回退到代理并做有界重试；代理仍只允许 loopback 地址，token 不进入 URL。

### 3. 可观测与 UI

- run 详情的 blocked 卡片与日志面板显示 `pushError`/`error.message` 的完整原因；存在 `nextRetryAt` 时显示下一次自动重试时间。
- provider 状态映射为面向人的提示：`401` →「Git 推送 token 过期或被撤销，请更新 HE_GIT_PUSH_TOKEN 后重试」；`403/429` →「权限不足或触发限流」；`5xx/网络` →「Git 托管服务暂时不可用，系统将自动重试」。
- `run_blocked` 事件保留失败阶段与 provider 类别，但不记录 token、完整 remote URL 或未经净化的 stderr。

### 4. 测试与文档

- 新增 provider 失败映射、prepare blocked detail、job 层不覆盖 detail、重试退避与 UI 展示的测试。
- 在 `docs/git-workspace.md` 补齐 fork 准备失败与 PAT 过期的排障步骤；按仓库规则新增一条 Agent Note，记录「push 目标瞬时失败自动重试、永久失败保留原因」的决策。

## 实施步骤

1. 给 `RunBlocked` 的 push 分支补 detail 传播，调整 `_prepare_workspace` 与 job 层的 `record_blocked`，补单测覆盖「通用文案不得覆盖 detail」。
2. 在 `_prepare_workspace` 的 push 失败分类上补 `next_retry_at`（复用 `backoff.next_retry_at`），并通过 `GitOperationError.retryable` 覆盖 provider 网络/429/5xx 与 git 传输失败，补 401/403 与可重试分支的测试。
3. 调整 run 详情与日志面板的展示，补前端单测；确认 `pushError` 与 `nextRetryAt` 都能渲染。
4. 更新文档与 Agent Note，补齐 PAT 过期排障步骤。
5. 用本地 fake provider 复现 401/403/429/网络四类失败，断言 API、事件与 UI 的输出。
6. 在生产验证：确认 PAT 有效期与权限；如果已过期，轮换 `HE_GIT_PUSH_TOKEN` 并重试；修复上线后重试本 run，预期出现 `workspace_prepared` 与 fork 分支。

## 依赖与交付边界

- 依赖：bugfix-09（provider 与 PAT 注入）、bugfix-11（部署中断恢复）。
- 交付边界：只改 push 目标失败的诊断与重试路径，以及对应的 API/事件/UI 展示；不改变 candidate/final 的 push 语义，不改 provider 抽象，不新增部署 Secret，不在代码里执行 PAT 轮换。
- 本 issue 不修复发布重启取消在跑 job 的问题（同窗口的 `01M8ZE9F...` 归因失败）；那属于 #474/#578 的后续，可在独立 issue 跟踪。

## 独立验证

```sh
pnpm test:api
pnpm test:web
pnpm typecheck:api
pnpm typecheck:web
pnpm test:gates
pnpm verify:flow
pnpm lint:docs
```

- provider：fake 客户端分别返回 401、403、429、500 与连接异常；断言 429/5xx/网络生成 `next_retry_at`，401/403 不重试。
- prepare：`ensure_fork` 抛 401 时，run 的 `error_message` 包含 `push fork preparation failed (HTTP 401`，`push_error` 与事件 `error.detail` 一致；job 结束后 detail 不被通用文案覆盖。
- UI：run 详情与日志面板显示完整原因；有 `nextRetryAt` 时显示自动重试时间；无 detail 时不伪造内容。
- 生产：确认 PAT 有效期与权限；如未过期直接重试本 run，事件出现 `workspace_prepared`，fork 出现 `evo/20261204-01M8ZE64EW3R0KTTQ490VWREQ4` 分支。
- provider 出网：断言 `ensure_fork` 使用与 git 相同的代理配置（或直连失败后的代理回退），并覆盖代理不可用时的直连回退。

## 验收标准

- push 阶段失败时，run 的 `error_message`、`push_error`、事件 `error.detail` 与 UI 展示同一份具体原因，至少包含 provider 状态或 git stderr 的关键信息。
- 401/403/404 不会被自动重试，并给出「更新 token / 权限」的可操作提示；网络、429、5xx 与可重试 git 传输失败会按退避自动重试，不再永久停在 blocked。
- 重试不重复已完成阶段，prepare 的 checkpoint 保留 session/potential/attribution/cluster 结果。
- `ensure_fork` 与 git 的出网路径一致，代理故障或直连抖动不会直接让 run 进入永久 blocked。
- 新增测试覆盖错误传播、退避分类与 UI 展示；文档与 Agent Note 同 PR 落地。

## 门禁与 CI

- `pnpm test:api`、`pnpm test:web`、`pnpm typecheck`、`pnpm test:gates`、`pnpm verify:flow`、`pnpm lint:docs`。
- `verify:flow --diff` 校验提交与 PR 标题的 `(#N)` 及 scope 覆盖。
- 涉及契约字段时补 `pnpm contract:generate` 与 `pnpm contract:check`。

## 非目标

- 不修改 `GitPushProvider` 的抽象或伪造 fork/PR 流程；不新增第二个托管平台。
- 不把 PAT 写入代码、日志、URL 或事件，不在服务端自动轮换凭据。
- 不修复 #474/#578 的部署中断恢复，也不改变 candidate/final 阶段的 push 语义。
- 不做与本次失败无关的评测、归因或聚类逻辑调整。
