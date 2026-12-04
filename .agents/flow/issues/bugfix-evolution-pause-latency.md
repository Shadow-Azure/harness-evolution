This is by an automated agent, not a human.

# 自进化暂停需等待在跑的 AI 调用结束：同类长操作统一改为可取消中断

[English](bugfix-evolution-pause-latency.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-92
milestone: bugfix
depends:
  - bugfix-02
  - bugfix-11
priority: P2
status: done
scope:
  - .agents/flow/issues/bugfix-evolution-pause-latency*
  - .agents/notes/**
  - apps/api/app/service/jobs.py
  - apps/api/app/service/evolution/**
  - apps/api/app/db/crud/evolution_control.py
  - apps/api/app/api/evolution_workspace.py
  - apps/api/app/third_party_api/ai_agent/**
  - apps/api/app/third_party_api/git/**
  - apps/api/tests/**
  - apps/web/src/pages/evolution/**
  - packages/contracts/openapi.json
  - packages/contracts/src/generated/api.d.ts
  - plans/fullstack-design/05-api-design.md
  - plans/fullstack-design/07-backend-implementation.md
  - plans/fullstack-design/08-frontend-implementation.md
  - plans/ui-prototype-v2/harness-evolution.html
  - plans/2026-12-*-pr*-review.md
adr: []
github:
  number: 727
  url: https://github.com/Shadow-Azure/harness-evolution/issues/727
```

## 背景

### 问题现象

2026-12-02（+08）有人在使用自进化运行详情时报告：第 6 步「迭代优化」的轮次处于「生成 patch 中」时点击「暂停」，页面会立刻变成「暂停中 · 等待当前操作结束」，但要等很久才变成「已暂停」。等待期间 run 的 `control_state=pause_requested`、轮次 `status=patching`，日志里只有 `run_pause_requested`，没有 `run_paused`。报告人的判断是「要等 AI agent 执行完以后才能暂停」。

这个判断是成立的，不是偶发卡顿。当前暂停是**协作式检查点**：`pause()` 只把暂停意图写进 run 行；在跑的 job 只有执行到显式的 `checkpoint()` 时才会读取这个意图并退出。生成 patch 的 AI 调用是一个单独的 `await`，从上一个检查点一直执行到 CLI 返回，期间没有任何检查点，因此暂停确认被整体推迟到这次 AI 调用结束之后。该调用单次超时是 1800 秒；如果提交内容被判定为 invalid，`edit_workspace` 还会用同样的 1800 秒预算做一次反馈重试，最坏可等约 3600 秒。

### 复现路径与确认

本 issue 只在仓库内做静态定位，没有启动或暂停任何生产/测试 run，也没有读取生产 Session 内容。确认结论来自代码路径、既有测试和 #436 的设计契约；需要运行态复现时，应在测试环境用 fake Provider 构造「永不返回的 AI 调用」后按下述路径验证。

1. 用户点「暂停」：`POST /api/workspaces/{wid}/evolution/runs/{rid}/pause` 进入 `EvolutionControlService.pause`（`apps/api/app/service/evolution/control.py`），再进入 `EvolutionControlRepository.pause`（`apps/api/app/db/crud/evolution_control.py`）。该事务只做三件事：把 `control_state` 写成 `pause_requested`；把尚未开始的 queued job 退休为 `completed`/`yielded`；发一条 `run_pause_requested` 事件。它不取消在跑的 handler task，也不通知 AI 子进程（`evolution_control.py:220-243`）。
2. 在跑的 job 在 handler 内部只有 `checkpoint()` 这一个暂停观察点：它读取 run 行，发现 `control_state != "running"` 就抛 `PauseAtCheckpoint`（`control.py:39-46`）。`JobRunner._run` 只在 handler 开始前调用一次 `checkpoint`（`apps/api/app/service/jobs.py:535-536`），之后完全由 handler 自己决定何时再检查。
3. 生成 patch 的链路是 `EvolutionAdvanceService.handle` → `EvolutionCandidateService.publish`：`publish` 先在 `apps/api/app/service/evolution/git_candidate.py:336` 检查一次，随后把轮次标成 `patching`，再在 `git_candidate.py:349` 调 `patch_source.build_bundle`，最终在 `apps/api/app/service/evolution/patch_source.py:414` 调 `edit_workspace`。下一次检查点要到 AI 返回之后的 `git_candidate.py:379`。这中间的等待没有任何暂停观察点。
4. `edit_workspace` 的超时是 `EDIT_TIMEOUT_SECONDS = 1800`（`apps/api/app/third_party_api/ai_agent/base.py:33`），首次提交被判定为 invalid 时同一个方法内还有一次 `_call` 重试（`claude_code.py:487-517`），每次都是 1800 秒上限。`claude_cli` 本身支持在超时或 task 被取消时杀掉整个进程组（`claude_cli.py:126-152`），但暂停路径没有取消这个 task，所以这份清理能力没有被用上。
5. AI 返回后，`publish` 才走到下一个 `checkpoint`，`PauseAtCheckpoint` 冒泡到 `JobRunner._run`，job 以 `{"runId": ..., "yielded": true}` 完成（`jobs.py:539-542`）；终态回调触发 `acknowledge`，才把 run 写成 `paused`（`evolution_control.py:245-263`）。前端 `RunControl.vue` 在 `pause_requested` 期间显示「暂停中 · 等待当前操作结束」，不显示正在等哪一步。

### 根因定位过程与结论

1. **先排除「暂停接口失败」**：暂停事务成功返回 `pause_requested`，事件和 `pause_requested_at` 都已落库；页面也能进入「暂停中」。问题不在鉴权、路由或事务，而在确认时机。
2. **确认暂停的观察机制**：全局搜索 `control_state`/`pause_requested` 的读取点，`JobRunner` 只在一个地方检查（handler 前置检查点），其余全在 service 的显式 `checkpoint` 调用点；`checkpoint` 只读数据库并抛异常，没有取消任何 await 的能力。因此「暂停延迟」等于「当前不可分 await 的剩余时间」。
3. **确认报告中的具体 await**：按 `publish` 的检查点位置可以算出，AI edit 调用从 `git_candidate.py:336` 之后一直持续到 `git_candidate.py:379`，中间没有检查点；`edit_workspace` 单次 1800 秒且可能重试一次，与用户观察到的「等 AI 执行完」完全一致。
4. **确认同类结构不是单点**：继续检查 prepare/advance/apply/finalize/retry 和 attribution batch，发现聚类分析、归因单例（Skill CLI）、工作区 git 准备、候选推送重试、评测提交等也都是「一个大 await 外面才有检查点」。它们与 edit 是同一个协议问题，只是上限不同。
5. **确认现有机制可复用**：`JobRunner.cancel` 已经会 `task.cancel()` 并等待任务退出（`jobs.py:439-451`），`_drain_and_cancel` 停机时也走 task 取消（`jobs.py:488-508`）；`_run` 的 `CancelledError` 分支目前固定把 job 标成 `interrupted` 并写 `job interrupted during shutdown`（`jobs.py:543-561`）。也就是说，取消能力、子进程清理和恢复路径都在，缺的是「把暂停接到取消上，并区分暂停取消与停机取消」。
6. **确认 UI 放大体感**：`RunControl.vue` 只显示「等待当前操作结束」，没有操作名和可预期上限；30 分钟的 edit 看起来和永久卡死没有区别。

**结论**：问题存在且由协议决定，任何一次长 await 都会复现。根因不是 AI 慢，而是暂停只写意图、只靠检查点轮询，而检查点无法打断一个已经在跑的 await；`JobRunner` 已有的取消机制没有接入暂停，且取消分支只有「停机中断」一种语义，无法表达「暂停并保留进度」。

### 同类问题清单

下表的「单次上限」是代码常量或配置上限，不是实测值；实际等待取决于用户按下暂停时该操作还剩多久。

| 阶段/入口 | 在跑的长操作 | 单次上限 | 暂停在何处被观察 | 按下暂停后最多等 |
|---|---|---|---|---|
| advance · 生成 patch（本次报告） | `edit_workspace` 的 Claude CLI；invalid 时再重试一次 | 每次 1800s，最多 2 次 | `git_candidate.py:336` 之后、`379` 之前无检查点 | 约 30 分钟，最坏约 60 分钟 |
| prepare · 聚类（第 5 步） | `cluster.review`、`cluster.score`、`severity.score` 三次顺序 `analyze` | 每次 600s；超过 200 drafts 再按类别分批，每批加 600s | `prepare.py:369` 之后、`416` 之前无检查点 | 至少 30 分钟，分批时更长 |
| prepare · 归因批次 | 每个 bad case 一次 Skill CLI；父 prepare 在 `jobs.wait` 等批次 | `attribution_timeout_seconds` 默认 1200s | 每 case 前的 `before_case`（`attribution_jobs.py:268-269`）；单 case 内无检查点 | 单 case 最长约 20 分钟；#578 的生产同构批次中单例平均约 262s、p95 约 312s |
| prepare · 工作区 | clone/fetch、cat-file、remote 设置、run 分支推送等多次 git 进程 | 每次 git 60s；fetch 遇锁重试 1 次 | `workspace.py:330`（推送 run 分支前）与 `prepare.py:421/431` | 数分钟 |
| advance · 候选推送 | `git push` + 3 次重试 | 每次 60s，重试间隔 5s | `git_candidate.py:427/438`，每次 attempt 前 | 约 3 分钟 |
| retry · 重生成 patch | 再次走 `edit_workspace` | 同 edit，1800s × 最多 2 次 | `retry.py:238` 之后、`_regenerate_round` 内无检查点 | 约 30 分钟，最坏约 60 分钟 |
| apply/finalize · 合并与发布 | `accept_candidate`/`publish_run_branch` 的 git 操作 | 每次 git 60s，串行多次 | `apply_final.py:137`/`308`/`316` | 数分钟 |
| advance/finalize · 评测提交 | 一次或两次顺序 `httpx` submit | 每次 30s | 提交前有 `eval_poller.py:98`，提交后无检查点但随后 job 结束 | 约 30–60 秒 |
| prepare · 关联/潜在匹配 | Session/坏例查询与分页 | 每次 HTTP 20–60s | `prepare.py:229/281` 等步骤边界 | 数十秒到数分钟 |

共同模式是：暂停只在一个「安全边界」被观察到，边界内的所有等待都不可中断。只给 edit 一处加检查点不能解决这一类问题，而且未来新增一次 AI/HTTP/git 调用就会重新引入同样的延迟；这也是本 issue 要求「统一」而不是「逐点打补丁」的原因。

### 方案调研

业界的成熟做法不是让长调用自己轮询暂停标记，而是**把取消信号送到正在跑的单元，并保证单元清理后可恢复**；同时用持久检查点兜住恢复。

- [Python asyncio 的 task cancellation](https://docs.python.org/3/library/asyncio-task.html#task-cancellation)：`Task.cancel()` 会在下一个 `await` 点抛出 `CancelledError`，清理逻辑放在 `finally` 或显式捕获中；`asyncio.shield` 保护不能被打断的临界区，`TaskGroup`/`asyncio.timeout` 提供结构化传播。结论：Python 原生支持「取消在跑 await」，但要求每个 await 点可取消并会清理资源。
- [AnyIO 的 cancellation 与 cancel scope](https://anyio.readthedocs.io/en/stable/cancellation.html)：取消通过可嵌套的 cancel scope 传播，子任务在作用域被取消后每次到 yield 点都会收到取消；并明确区分 edge cancellation（asyncio）与 level cancellation（Trio/AnyIO）。结论：「暂停作用域」比散落的布尔检查更不容易漏；本仓库可以只用标准库 `asyncio` 实现等价语义，不必新增依赖。
- [Temporal 的 Cancellation 与 Termination](https://docs.temporal.io/encyclopedia/workflow/cancellation-and-termination)：Cancellation 是协作式的，会把请求送到运行中的单元并允许清理；Termination 是强制的、不跑清理，应优先用 Cancellation。文档同时指出：长 Activity 必须 Heartbeat 才能收到取消，否则会跑完或超时。结论：把「暂停」只做成数据库标记，相当于一个不 Heartbeat 的长 Activity，必然等它跑完；正确做法是把取消送到单元，而不是继续等它自查。
- 本仓库已有的实现正好提供了这套基础设施：`JobRunner.cancel`/`_drain_and_cancel` 使用 task 取消；`claude_cli` 在 `CancelledError` 时对 CLI 进程组先 SIGINT、宽限 5 秒再 SIGKILL；`git/workspace.py` 的 `_run_process` 在 `CancelledError` 时终止并回收 git 进程组；`httpx` 的请求会随 task 取消而关闭连接。暂停需要的不是新并发模型，而是把现有取消接进来并新增一种「暂停取消」语义。
- 反例：直接 `SIGKILL` 服务进程或工作线程（Python 线程不能被强制取消）会留下半成品、未知推送和不可回收的临时资源，#436 已经基于这一点否决了「强杀式立即停止」。本 issue 也不采用该方向。

**选型**：

- **方案 A（推荐，唯一主方案）结构化取消 + 持久检查点**：暂停事务提交后取消该 run 在跑的 stage job（以及同 run 的 attribution_batch 子 job）；取消沿 await 展开，由各 I/O 适配器清理；`_run` 把「暂停取消」映射为 `yielded` 正常完成，`acknowledge` 确认 `paused`；恢复完全复用现有 round/unit/commit/externalId 事实。检查点保留为协作兼容路径。
- **方案 B（可作为 A 的补充）暂停感知的 await 包装**：在少数「必须让副作用完成」的调用外用 `asyncio.wait` 竞速控制状态，或在取消后带超时地等待一个 shielded 的 push 任务完成。它粒度更细，但需要在每个调用点显式包裹，容易漏；只建议用于 push 这类无法撤回的副作用，不作为统一主机制。
- **方案 C（不采用）继续加检查点**：只能在调用之间增加边界，无法缩短单个 30 分钟 await 的等待上限，且无法覆盖未来新增调用。
- **方案 D（不采用）强制杀进程/线程**：无法保证清理与幂等，且会破坏 #474/#578 已建立的恢复契约。

## 目标

- 在测试环境的 fake 长调用下，点击暂停后不再等 AI/聚类/归因/推送跑完：目标在数秒内确认 `paused`（事件循环取消即时生效；CLI 进程组清理按现有 5 秒 SIGINT 宽限，最坏不超过约 6 秒）。
- 暂停取消只中止等待，不把 run/job 标成 `failed` 或 `interrupted`，不记录 `job interrupted during shutdown`；job 以 `yielded` 完成，run 事件只追加 `run_pause_requested` 与 `run_paused`，不出现 `run_interrupted`/`run_failed`。
- 同类长操作统一走同一机制：本次报告里的 edit、聚类分析、归因单例、工作区 git、候选推送、评测提交、retry 重生成都覆盖；未来新增的 await 也不需要逐个补检查点。
- 恢复沿用现有持久事实：已完成的 patch、candidate commit、远端 tag、评测 externalId 和 unit/round 状态不重做；未完成的单元允许重做一次，且不重复已确认的副作用。
- 保留现有语义：外部评测可继续运行并收集结果；暂停不等于 blocked/取消；blocked 重试、进程重启恢复和 `interrupted` 语义不变；其他 run 不被暂停 run 占住 worker。
- 页面在暂停期间能说明正在中断哪个操作；确认后显示「已暂停」，不再出现无上限的「等待当前操作结束」。

## 设计依据

- [07 §5.1.1 可取消暂停](../../../plans/fullstack-design/07-backend-implementation.md#511-可取消暂停)：实现前契约明确「当前不可分的模型调用、Git 操作或提交操作可结束；worker 在阶段及批次边界保存产物并退出」。本 issue 要修订这句话的后半段：只有已经提交、无法撤回的外部副作用（远端评测）可以继续；其余在跑的等待应能被取消，而不是等它自然结束。
- [05 §4.10 用户暂停与继续](../../../plans/fullstack-design/05-api-design.md#用户暂停与继续)：pause/resume 端点、`pause_requested`/`paused` 状态和「当前不可分操作结束并释放 worker 后确认」的现状；实现时同步改为取消语义，并保持重复请求幂等。
- [07 §6.1 执行器与车道](../../../plans/fullstack-design/07-backend-implementation.md#61-执行器与车道)：单进程 `JobRunner`、lease/heartbeat、停机 drain 与 `interrupted` 恢复；本 issue 复用同一 task 生命周期，不新增队列或 worker 类型。
- [06 §5.2 evolution_runs](../../../plans/fullstack-design/06-database-design.md#52-evolution_runs)：`control_state`、`pause_requested_at/paused_at/resumed_at` 与 `eval_paused_seconds` 的现有字段；本 issue 不新增 schema，只改变确认时机。
- 已实现的基线：bugfix-02（[#436](https://github.com/Shadow-Azure/harness-evolution/issues/436)）提供暂停/继续与安全检查点；bugfix-11（[#474](https://github.com/Shadow-Azure/harness-evolution/issues/474)）提供 lease/heartbeat/drain；bugfix-49（[#578](https://github.com/Shadow-Azure/harness-evolution/issues/578)）提供启动恢复接管 interrupted 行。恢复路径是本设计能安全取消的依据。
- 相关的未决问题：[#583](https://github.com/Shadow-Azure/harness-evolution/issues/583) 记录部署重启时 systemd 杀死 edit 子进程被误判为终态；[#691](https://github.com/Shadow-Azure/harness-evolution/issues/691) 记录 blocked run 缺少取消入口。本 issue 不解决这两项，但暂停取消必须与它们的取消/取消分类语义区分，不能回归。
- 方案依据：[Python asyncio task cancellation](https://docs.python.org/3/library/asyncio-task.html#task-cancellation)、[AnyIO cancellation](https://anyio.readthedocs.io/en/stable/cancellation.html)、[Temporal cancellation](https://docs.temporal.io/encyclopedia/workflow/cancellation-and-termination)；取舍见上文「方案调研」。

## 实现内容

### 一、把暂停接到结构化取消

1. 扩展暂停事务的返回值：`EvolutionControlRepository.pause` 在提交 `pause_requested` 的同时返回该 run 当前活跃的 job 信息（至少包含 stage job 的 id/kind；同时覆盖同 run 的 `attribution_batch` 子 job）。`_active` 目前只查 `EVOLUTION_JOB_KINDS`（不含 `attribution_batch`），需要单独把归因子 job 纳入暂停取消集合；否则父 prepare 被取消后，子批次仍会跑完当前 case。
2. 给 `JobRunner` 增加暂停入口（例如 `request_pause(run_id)`）：只取消本进程内 `ref_id` 等于该 run、且 kind 属于 evolution stage 或 `attribution_batch` 的 task；对没有活跃 task 的 run 是 no-op。`EvolutionControlService` 在 pause 事务提交后调用它，并保留现有 `checkpoint` 作为兜底。重复暂停幂等。
3. `_run` 的 `CancelledError` 分支区分取消原因：读取 run 的 `control_state` 与 job 的 `cancel_requested`。当 run 为 `pause_requested`/`paused` 且不是显式取消时，走 `yielded` 完成（复用现有 `PauseAtCheckpoint` 的完成路径），不调用 `interrupt`，不写 `job interrupted during shutdown`；停机、lease 丢失和显式 job 取消继续走现有 `interrupted` 分支。job 已经终态时忽略迟到的取消。
4. 终态收尾（`repository.complete`、`_notify_terminal`、`acknowledge`）要能在取消后继续跑：暂停确认本身不能被第二次取消吞掉；若确实在收尾阶段被停机取消，保持现有启动恢复兜底（`pending_acknowledgements` 会把 `pause_requested` 补成 `paused`）。
5. 检查点保留：`checkpoint()` 继续用于「取消粒度太粗」或「已经进入临界区」的少量边界；但它不再是唯一暂停入口。

### 二、取消安全边界与恢复

1. 逐项确认并测试现有 await 的取消清理：`claude_cli`（SIGINT→5s 宽限→SIGKILL 进程组）、git `_run_process`（终止并回收进程组）、`httpx`（取消请求）、`asyncio.sleep`/`wait_for`、`asyncio.to_thread`（线程无法中断，但 await 可立即取消；取消后线程的输出不得当作已提交事实）。
2. 数据库写入：取消发生在事务中时由上下文回滚；已经提交的 unit/round/patch/candidate/externalId 是恢复依据。不要在取消处理中再写新的业务事实，只写 job 的 `yielded` 终态和必要的 pause 事件。
3. 恢复路径沿用现有实现，不新增状态机：
   - patch：轮次 `patching` 且没有候选提交时走 `advance.py:117-136` 的重新生成；已经保存的 patch 不再付费重跑。
   - push：已持久化 candidate commit 时走 `repush_existing`/`push_candidate` 的远端对账；推送中途取消后先核实远端 tag，再决定是否重推。
   - 评测：沿用 externalId 与幂等键；提交请求已到远端但本地未记录时，恢复用同一 attempt 的 key 重提，不重复创建评测。
   - accept/finalize：`accept_candidate` 声明幂等；`publish_run_branch` 只发布 fast-forward，恢复时重放并校验 trailer/expected run id。
   - 归因：已完成 case 走缓存/既有结果，恢复只补未完成 case。
4. 对「不能取消的副作用」保持现状：已提交的外部评测不撤回，只继续观测；远端 push 的未知结果用对账解决，不用回滚或假设成功。
5. `ClaudeCliCancelled` 必须保持 `CancelledError` 子类语义：程序内暂停取消要能被 `_run` 识别为暂停，而不是被 provider 归一成不可重试的 `AgentProviderError`。外部 SIGTERM（143）的终态分类保持 #583 的现状；本 issue 不改变部署侧行为。

### 三、可观测性与前端

1. `run_pause_requested` 的事件 payload 增加正在中断的 job kind 与阶段（例如 `edit`/`cluster.review`/`attribution.case`/`push`），不写 Session 内容、prompt 或凭据。
2. `RunControl.vue` 的「暂停中」文案改为能说明当前操作的文本（例如「正在中断：生成 patch…」），确认后照常显示「已暂停 · 进度已保留」；没有操作名时保留现有兜底文案。
3. 不改变 pause/resume API 契约字段；暂停中的操作名取自现有运行详情或事件数据，不新增契约字段，也不手改生成文件。

### 四、测试

1. `JobRunner` 单元测试：handler 永不返回时调用暂停，job 在限定时间内以 `yielded` 完成，run 变 `paused`，没有 `run_interrupted`/`interrupted`；停机、lease 丢失、显式 attribution 取消仍走原分支。
2. Provider/git 单元测试：取消 `claude_cli` 与 git 子进程时进程组被回收；`ClaudeCliCancelled` 不被 provider 转成普通失败；取消后恢复的重放调用次数符合预期。
3. 跨栈集成测试（fake provider/git/gateway）：分别在 patch、cluster、attribution case、push、eval submit、retry 重生成处暂停；断言确认时间上限、暂停事件、恢复后的 round/unit/commit/externalId 与副作用次数。
4. 竞态测试：暂停与完成并发、暂停与停机并发、重复暂停、暂停后立刻恢复、暂停时恰好有 queued job、暂停归因批次时父 prepare 同时退出。
5. 前端/E2E：在「生成 patch 中」暂停，页面在限定时间内显示「已暂停」；继续后同一 run 完成，不新建 run。

### 五、文档

- 更新 07 §5.1.1 与 05 §4.10：把「当前不可分操作结束」改成「可取消的在跑等待 + 外部不可撤回副作用继续」；写明取消清理、恢复依据与 `paused` 确认语义。
- 更新 `.agents/notes/implemented/feature/2026-11-20-evolution-pause-resume.md` 的替代方案与后果：当时「强杀协程/进程可能产生半成品」的顾虑，由持久检查点 + I/O 清理 + 恢复对账解决；仍不采用进程强杀。
- 不需要部署文档或 `.env` 变更；若实现引入可调的确认上限，再按配置规则登记。

## 实施步骤

1. 先补失败测试：用 fake 永不返回的 handler 证明当前暂停会等到 handler 返回；作为修复前基线。
2. 扩展 pause 事务返回值与 `JobRunner.request_pause`，覆盖 stage job 与 attribution_batch；确认重复暂停、无活跃 job、queued job 的行为。
3. 在 `_run` 中区分暂停取消与停机/显式取消，复用 `yielded` 完成路径与 `acknowledge`；补竞态测试。
4. 逐个验证取消清理与恢复路径（edit、cluster、attribution、git push、eval submit、retry），补跨栈测试并记录每处的重放次数。
5. 更新 UI 文案与事件 payload，跑前端单测/E2E。
6. 修订 07 §5.1.1、05 §4.10 与 Agent Note，跑文档与流程门禁。
7. 用测试环境的 fake provider 做一次端到端验收；不使用生产 run 作为验证对象。

## 依赖与交付边界

- 依赖：bugfix-02（暂停/继续与检查点）、bugfix-11（lease/heartbeat/drain）；bugfix-49 的启动恢复路径是取消后兜底的依据。三者均已 done。
- 关联但不依赖：#583（部署侧子进程被杀的分类）与 #691（run 级取消入口）；本 issue 只改暂停确认时机，不实现取消功能，也不改部署 unit。
- 交付边界：`service/jobs.py`、`service/evolution/**`、`db/crud/evolution_control.py`、`third_party_api/ai_agent/**`、`third_party_api/git/**`、对应测试、`apps/web/src/pages/evolution/**` 的暂停文案，05/07/08 设计、pause 端点描述与重生成的契约、UI 原型中的暂停文案与 Agent Note；检视文档按 [docs/review.md](../../../docs/review.md) 落 `plans/`。
- 不改数据库 schema、冻结输入、评测平台、部署流水线或外部评测的暂停能力；不引入 anyio/trio 等新依赖，使用标准库 `asyncio`。
- 当前执行器是单进程本地 worker，暂停取消通过进程内 task 通知即可；若未来改为多进程/CI executor，需要把「取消」改为可跨进程传递的持久信号并增加轮询兜底，不在本次范围。

## 独立验证

```sh
pnpm test:api -- tests/bugfix-92-pause-cancel
pnpm test:api -- tests/m5-11-evolution-recovery
pnpm test:db
pnpm typecheck:api
pnpm test:web
pnpm test:e2e -- --pattern evolution-pause
pnpm verify:flow
pnpm lint:docs
```

- 失败基线：fake handler 永不返回时，暂停请求后 `run_paused` 不出现（或只在 handler 返回后出现），证明当前行为。
- 修复后：同一 fake handler 下，暂停请求后限定时间内出现 `run_paused`；job 终态为 `completed` 且 `result.yielded=true`；事件中无 `run_interrupted`，run 不是 `failed`/`interrupted`。
- edit 场景：暂停后恢复时 fake Provider 只重跑被中断的那一次 edit；已保存 patch 的轮次不再调用 Provider。
- push/eval 场景：暂停后恢复不重复推送同一个 candidate tag，不重复提交同一个评测；远端对账失败时进入既有 blocked 路径而不是静默成功。
- 竞态场景：暂停与完成、暂停与停机、重复暂停、暂停后立即恢复都只有一个有效结果；其他 run 的 worker 不被占住。
- 本 issue 只登记分析，以上为实现阶段的验证命令；发布本 issue 不声称已通过未来功能测试。

## 验收标准

- 在 fake 长调用（永不返回）下，点击暂停后目标 ≤5 秒看到 `run_paused`；CLI 进程组最坏不超过约 6 秒（现有 5 秒 SIGINT 宽限）。
- 暂停不再产生 `interrupted`/`failed`/`job interrupted during shutdown`；job 以 `yielded` 完成，run 只追加 `run_pause_requested` 与 `run_paused`。
- edit、聚类分析、归因单例、工作区 git、候选推送、评测提交、retry 重生成七类等待都被同一机制覆盖；新增测试逐类证明。
- 恢复从持久事实继续：已完成单元不重做，未完成单元最多重做一次；push 与 eval submit 的重复副作用为 0；已有 #474/#578 恢复测试不回归。
- blocked 重试、进程重启恢复、显式 attribution 取消和部署 SIGTERM 的现有分类不变；其他 run 不被暂停 run 阻塞。
- UI 在暂停期间显示正在中断的操作，确认后及时显示已暂停；无「无上限等待」文案。
- 05/07 设计、Agent Note 与实现一致，事件 payload 不含 Session 内容、prompt 或凭据。

## 门禁与 CI

- `pnpm test:api`（含新增聚焦测试与 m5-11 恢复回归）、`pnpm test:db`、`pnpm typecheck:api`、`pnpm test:web`、`pnpm test:e2e -- --pattern evolution-pause`。
- 涉及 API 契约时运行 `pnpm contract:generate` / `pnpm contract:check`；涉及前端类型时运行 `pnpm typecheck:web`。
- 文档与流程：`pnpm verify:flow`、`pnpm lint:docs`；Agent Note 按 `.agents/notes/README.md` 校验。
- 覆盖率不低于 80%；测试不得启动真实 Claude CLI、真实评测平台或访问生产 Session。

## 非目标

- 不暂停或回滚已经提交的外部评测；外部计算仍可能继续。
- 不做模型 token 级续写、流式输出的中途接力或 CLI 进程内部冻结。
- 不实现 #691 的运行级取消入口，也不改变 blocked/retry/interrupted 状态机。
- 不用 SIGKILL 杀 API 进程、线程或工作线程；不强杀服务来「立即暂停」。
- 不修改冻结输入、版本/对象匹配、评测门控或部署 systemd unit。
- 不引入新的队列、分布式 worker 或跨进程 executor；单进程 task 取消是本次边界。
