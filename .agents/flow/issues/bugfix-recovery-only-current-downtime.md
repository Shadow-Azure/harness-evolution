# 启动恢复只接管本次停机写入的 interrupted job

[English](bugfix-recovery-only-current-downtime.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-102
milestone: bugfix
depends:
  - bugfix-49
  - bugfix-11
priority: P2
status: ready
scope:
  - apps/api/**
  - apps/web/**
  - packages/contracts/**
  - tests/**
  - docs/**
  - plans/**
  - .agents/**
  - deploy/**
adr: []
github:
  number: 770
  url: https://github.com/Shadow-Azure/harness-evolution/issues/770
```

## 背景

### 问题现象

2026-12-03（+08），一次只改 CI 的 PR 合入 main 后，Deploy 按既有流程重启了服务；随后评测平台出现了新的调用。排查确认 PR 合入门禁和 Deploy 本身都不提交评测：`ci.yml` 的 `ci-ok` 只汇总测试、构建、文档与流程门禁，Deploy 只发布并重启服务，不做 eval launch。真正能触达评测平台的是进化 run 生命周期：服务启动时 `JobRunner.recover()` 重新入队被中断的作业，`start_queued()` 立即分发，`EvolutionEvalPoller.start()` 先跑一轮轮询（`apps/api/app/main.py:686`、`:696`、`:698`）。如果恢复选中了旧的中断作业，prepare/advance/finalize 会补提交 baseline、candidate 或轮询在途评测，于是平台在这些与 run 无关的重启后仍然收到调用。

当前启动恢复没有“本次停机”的持久边界，这是问题的直接来源：只要某条 `interrupted` 行仍是其 `(kind, ref_id)` 的最新一行，它就可能在任何一次后续启动中被重新接管。用户因此看到“合并 PR → 重启 → 评测平台启动”的关联，但根因不在 PR 合入门禁，而在启动恢复的选择条件过宽。

### 用户诉求

- 自动恢复只接管前一个进程在本次停机中写入的 `interrupted` job；更早的旧中断不得自动重新入队或重跑，尤其不得再次调用评测平台。
- 旧中断不能静默卡死：页面不能继续无条件承诺“系统将自动恢复”，需要明确的停留态和人工恢复入口。
- 崩溃遗留的 `running` 行仍要在本次启动被标记为 `interrupted` 并按既有语义接管，不能因为收紧边界而丢失。
- 修复必须幂等，不重复创建 replacement job，不重复执行已完成的归因、评测或推送。

### 分析过程与定位

1. 先排除 PR 门禁和部署链路：`ci.yml` 与 Deploy workflow 只做测试、构建、发布与重启，不提交评测；评测调用只能来自服务内的进化阶段。
2. 读启动顺序：`JobRunner.recover()`（`apps/api/app/service/jobs.py:157`）先用 `mark_running_interrupted()` 处理崩溃残留，再对 `latest_interrupted(...)` 的结果做第二轮接管；随后 `start_queued()` 立即调度，eval poller 立即轮询。
3. 读 `JobRepository.latest_interrupted`（`apps/api/app/db/crud/jobs.py:438`）：按 `(kind, ref_id)` 取最新一行，只筛 `status=interrupted`、`cancel_requested=false`、`attempt < max_attempts`，没有 `finished_at` 与上次启动/本次启动的时间边界，也没有停机代际字段。因此更早停机写入的行只要仍是该 `(kind, ref_id)` 的最新行，就会被每次启动重新视为可恢复。
4. 读唯一剩下的控制栅栏 `EvolutionControlRepository.requeue_interrupted`（`apps/api/app/db/crud/evolution_control.py:409`）：它会跳过暂停、完成、失败、blocked、已有活跃 job，并用 `run.resumed_at >= job.finished_at` 挡住“暂停后继续”的旧行；但这个比较不能表达“本次停机”。同时 `EvolutionRepository.mark_resumed`（`apps/api/app/db/crud/evolution.py:330`）在 blocked → retry 恢复时没有写 `resumed_at`，使这条栅栏在 retry 路径上失效。
5. 读既有测试：`apps/api/tests/bugfix-49-shutdown-recovery/` 覆盖“优雅停机写入后下一次启动接管”，但没有覆盖“更早的 interrupted 行在一次无关启动中仍是最新行”的场景，因此这个缺口没有被回归测试锁住。
6. 结论：是恢复选择条件过宽，不是评测平台误触发，也不是 PR 门禁越权。PR 合入只是通过 Deploy 重启服务，把旧中断行暴露给了启动恢复。

限制：没有生产 journal、run id 或评测平台请求日志，无法指认本次具体被接管的是哪一条 job；上面的因果链来自代码路径与时间线。`latest_interrupted` 缺少本次停机边界本身可以通过测试稳定复现，因此根因结论不依赖对单次事故的指认。

### 根因

- 主因：启动恢复没有“本次停机”的持久边界。`latest_interrupted` 只按 `(kind, ref_id)` 选最新 interrupted 行，没有比对“上一次进程启动之后”或停机代际；`recover()` 每次启动都会无条件执行第二轮接管。
- 次因：`mark_resumed` 没有写入 `resumed_at`，blocked → retry 之后的旧 interrupted 行不能稳定被 `resumed_at >= finished_at` 栅栏挡住。
- 影响：无关的部署重启可能重新入队旧 prepare/advance/finalize，重新提交或轮询评测，造成平台调用、重复成本与阶段错乱；页面仍然显示“系统将自动恢复”，但该行可能被跳过，或者恢复到了错误阶段。

## 目标

- 为每次进程生命周期建立持久、可审计的停机代际；自动恢复只选取紧邻的上一次停机写入的 interrupted job。
- 保留崩溃残留恢复：本次启动把残留 `running` 标为 interrupted 后，仍按既有语义接管。
- 旧 interrupted 行不再自动接管，必须有明确可见的人工恢复路径，页面文案与真实行为一致。
- blocked → retry / continue 等恢复路径都写入统一栅栏，避免旧行穿透。
- 全链路幂等，SQLite 与 MySQL 行为一致，并有可断言的测试与日志。

## 设计依据

- [06 §3.9 job_runs](../../../plans/fullstack-design/06-database-design.md#39-job_runs--统一任务表)：现有 job 状态、lease 与恢复字段；本 issue 增加停机代际字段与选择条件。
- [06 §5.2 evolution_runs](../../../plans/fullstack-design/06-database-design.md#52-evolution_runs)：`control_state`、`resumed_at` 与控制状态的既有语义；本 issue 要求 retry 补齐 `resumed_at`。
- [07 §5.8.1 阻塞重试策略](../../../plans/fullstack-design/07-backend-implementation.md#581-阻塞重试策略)：blocked → retry 的既有路径；本 issue 不改变失败重试语义，只补齐恢复栅栏和 interrupted 的人工入口。
- [07 §5.6 单轮执行](../../../plans/fullstack-design/07-backend-implementation.md#56-单轮执行candidate--push--提交评测fullevolutionengineadvance_one_round)：阶段检查点与可恢复边界；恢复必须从持久事实推导下一步，不能盲目重跑旧 job。
- [04 §3 分层与目录](../../../plans/fullstack-design/04-backend-architecture.md#3-分层与目录)：生命周期与恢复编排留在 service，状态查询留在 db。
- [Agent Note：进程恢复](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/architecture/2026-10-28-evolution-recovery.md)：当前契约是“优雅停机写入的 interrupted 行走同一条恢复，按 `(kind, ref_id)` 取最新一行”；本 issue 要把“同一条恢复”收窄为“紧邻的上一次停机写入”。
- #474（bugfix-11）与 #578（bugfix-49）：lease/drain、启动恢复与 `job_recovered` 的既有实现；本 issue 修复其未覆盖的“旧中断仍可被选中”。
- [docs/deployment.md](https://github.com/Shadow-Azure/harness-evolution/blob/main/docs/deployment.md)：重启排水与“下次启动重新入队”的现状说明；行为变化后同步更新。

## 实现内容

### 1. 持久生命周期与停机代际

- 新增 `service_lifecycles` 表，一行对应一次进程生命周期：`id`、`started_at`、`stopped_at`、`recovery_completed_at`。迁移同时支持 SQLite 与 MySQL。
- 启动时先取“最近一条 `recovery_completed_at` 非空的 lifecycle”作为 previous，再插入本次的 lifecycle 行；第二轮恢复只接受 `interrupted_by` 等于 previous.id 的行。恢复完成后把本次 lifecycle 的 `recovery_completed_at` 置为非空。
- 如果启动在恢复中途崩溃，本次 lifecycle 的 `recovery_completed_at` 仍为空；下一次启动继续以同一条 previous 为边界重试，配合 control 栅栏与 replacement 去重保证幂等。
- 优雅停机时，在把在跑 job 写成 `interrupted` 之前先记录当前 lifecycle 的 `stopped_at`，并把当前 lifecycle id 作为 `interrupted_by` 传给 `JobRepository.interrupt`。只有停机路径写这个字段；lease 过期等运行时中断不写，因此不会被下一次启动误接管。
- `job_runs` 增加可空 `interrupted_by` 字段与 `(status, interrupted_by)` 索引。存量行保持 NULL，视为“未证明来自本次停机”，不自动恢复。
- `JobRepository.latest_interrupted` 增加按 `interrupted_by` 选择的条件；`JobRunner.recover()` 在第一遍处理完崩溃残留后，用 previous lifecycle id 查询并接管。第一遍由本次启动写入的 `restarted` 行仍按现有逻辑直接接管，不依赖该字段。
- 没有 previous lifecycle（首次安装、升级后第一次启动）时：不恢复任何存量 interrupted 行；这些 run 保持 interrupted，走人工恢复入口。日志记录跳过数量和原因，不伪造 `job_recovered`。

### 2. 控制栅栏补齐

- `EvolutionRepository.mark_resumed` 在 blocked → retry 恢复时写入 `resumed_at = now`（并保持现有 blocked/error 清理语义），使 `EvolutionControlRepository.requeue_interrupted` 的 `resumed_at >= job.finished_at` 栅栏在 retry 路径上真正生效。
- 检查 `continue`、手动重试与恢复路径是否都通过同一个 fence；任何“越过旧阶段”的状态推进都要留下 `resumed_at` 或等价的代际证据。

### 3. 旧中断的人工恢复

- 新增显式人工恢复入口（推荐 `POST /api/evolution/runs/{run_id}/recover`，或把 `/retry` 扩展到 interrupted）：只接受 `interrupted` 且没有活跃 job、没有暂停/完成的 run；从持久化检查点推导下一阶段，不盲目重跑“最新一条 interrupted job”。
- 人工恢复复用 `EvolutionControlRepository.requeue_interrupted` 的同一套 pause/blocked/active fence，写入 `resumed_at` 和 recovery 事件；同一 run 重复调用返回已有 job 或 409，不重复入队。
- 前端 `RunDetail.vue` 对 interrupted 不再无条件显示“系统将自动恢复”。改为“任务被中断；若启动后未自动恢复，可手动恢复”，并提供恢复按钮；服务端以 409 明确拒绝不可恢复状态。相关测试从“interrupted 不提供 retry”改为覆盖两种状态：自动恢复中的等待与可人工恢复的入口。
- 若人工恢复入口需要改契约，先在 `packages/contracts` 定义再生成类型；若复用现有 retry 响应，则明确复用 `202 {jobId, reused}` 语义。

### 4. 可观测性与文档

- 启动恢复日志增加 `skippedStaleCount`、`previousLifecycleId`、`interruptedBy` 等字段；不记录 Session 内容、prompt 或凭据。
- 恢复事件只对实际入队的行写 `job_recovered`；被边界跳过的行保持原 `run_interrupted`，不制造“已恢复”的假事件。
- 更新 `docs/deployment.md` / `docs/deployment.en.md`：明确自动恢复只覆盖上一次停机写入的 interrupted 行，旧中断需要人工恢复。
- 更新 Agent Note `2026-10-28-evolution-recovery` 及其英文侧，记录“本次停机边界”的现状语义和旧中断的处置。

## 实施步骤

1. 先写失败测试：旧 interrupted 行（`interrupted_by` 为更早代际）不被接管；紧邻上一次停机写入的行被接管一次；崩溃残留 `running` 被接管；没有 previous lifecycle 时不接管；连续两次启动不重复入队。
2. 增加生命周期表、`job_runs.interrupted_by` 与仓储方法，完成 SQLite/MySQL 迁移与存量语义。
3. 在启动/停机路径接入 lifecycle：记录 `stopped_at` 与 `interrupted_by`，`recover()` 按 previous id 选择并记录跳过日志。
4. 补 `mark_resumed` 的 `resumed_at`，为 retry 路径加栅栏测试。
5. 实现人工恢复入口与前端入口/文案，覆盖“可恢复”和“不可恢复”两种 API 结果。
6. 更新文档与 Agent Note，跑完独立验证和门禁。

## 依赖与交付边界

- 依赖：bugfix-11（#474）的 lease/drain 与启动恢复基础；bugfix-49（#578）的优雅停机 interrupted 接管与 `job_recovered` 事件；m5-11（#60）经 bugfix-49 提供的进程恢复语义。
- 交付边界：只收窄自动恢复的停机边界，并补齐旧中断的人工入口和 retry 栅栏；不改变 blocked 业务失败语义，不改评测协议、评测平台或 Deploy 触发，不改七步算法与归因执行器。
- 存量数据：升级后第一次启动没有 previous lifecycle 时，不自动接管任何存量 interrupted 行；这些 run 需要人工恢复。实现必须在发布说明中写明，并提供可操作的恢复入口。
- 迁移必须可回滚且不改写历史 job 行内容；`interrupted_by` 为 NULL 的存量行保持可读。

## 独立验证

```sh
pnpm test:api -- tests/bugfix-102-recovery-downtime-boundary tests/bugfix-49-shutdown-recovery tests/bugfix-11-durable-jobs tests/m5-11-evolution-recovery
pnpm test:db
pnpm test:db:mysql
pnpm test:web
pnpm typecheck:api
pnpm typecheck:web
pnpm test:gates
pnpm verify:flow
pnpm lint:docs
```

- 场景 A（旧中断）：创建 `interrupted_by` 为空或指向更早 lifecycle 的 interrupted job，run 仍 active；`recover()` 后该 job 保持 interrupted，`list_queued` 为空，没有 `job_recovered`，fake eval gateway 的 submit/poll 计数为 0。
- 场景 B（本次停机）：上一次停机写入 `interrupted_by = previous.id`；`recover()` 只入队一次 replacement，第二次 `recover()` 不重复入队。
- 场景 C（崩溃残留）：job 仍为 `running`，本次启动标 interrupted 后直接接管，run 从持久检查点继续。
- 场景 D（无 previous lifecycle）：存量 interrupted 行不被接管；人工恢复入口可以恢复。
- 场景 E（retry 栅栏）：blocked → retry 后 `resumed_at` 非空，旧 interrupted 行不会被 `requeue_interrupted` 选中。
- 场景 F（人工恢复）：stale interrupted run 通过新入口恢复到正确阶段，写入 `resumed_at` 和 recovery 事件；重复调用复用已有 job 或返回 409，不重复调用评测。
- 场景 G（前端）：interrupted 页面不再无条件承诺自动恢复；可恢复状态显示入口，不可恢复状态显示明确的 409 文案。

## 验收标准

- 自动恢复只接管紧邻的上一次停机写入的 interrupted job；更早的 interrupted 行、NULL `interrupted_by` 行和代际不匹配行都不会被自动入队。
- 崩溃遗留的 `running` 行仍在本次启动被标 interrupted 并按既有语义恢复；该行为有回归测试。
- blocked → retry / continue 后 `resumed_at` 被写入，旧 interrupted 行无法穿透 control 栅栏。
- 旧 interrupted run 有可见、可用、幂等的人工恢复入口；前端文案不再无条件承诺自动恢复。
- 恢复只对实际入队的行写 `job_recovered`；日志能区分“已恢复”和“因停机边界跳过”。
- SQLite 与 MySQL 迁移、API 测试、前端测试与 flow 门禁通过；没有生产 Session 内容、prompt 或凭据进入仓库。

## 门禁与 CI

- `pnpm test:api`、`pnpm test:db`、`pnpm test:db:mysql`、`pnpm test:web`、`pnpm typecheck:api`、`pnpm typecheck:web`、`pnpm test:gates`、`pnpm verify:flow`、`pnpm lint:docs`。
- 新增的停机代际与人工恢复测试必须进入 CI；恢复相关测试使用 fake eval gateway 断言不产生外部调用。
- 涉及契约时运行 `pnpm contract:generate` 与 `pnpm contract:check`；文档改动运行 `pnpm verify:docs`。
- 不把生产 Session 内容、prompt、凭据或真实评测输出写入测试、日志或 issue。

## 非目标

- 不改变评测平台协议、Deploy 的触发条件或 PR 合入门禁；不把平台调用归因于 CI。
- 不通过延长 drain 窗口、冻结发布窗口或人工点击 retry 来规避根因。
- 不自动重试真实 blocked/失败，不改变 evaluation 失败的重试语义。
- 不做多实例 leader election、外部工作流引擎或跨实例恢复协调。
- 不重写或清理历史 interrupted 行；旧行只通过人工恢复进入新的生命周期。
- 不改变 prepare/advance/apply/finalize 的阶段算法与幂等键。
