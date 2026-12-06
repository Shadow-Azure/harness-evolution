# 部署重启把在飞归因 CLI 杀成 -15：4 个 case 被记为永久失败且不再重试

[English](bugfix-attribution-cli-sigterm-restart.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-122
milestone: bugfix
depends:
  - bugfix-11
  - bugfix-49
priority: P2
status: backlog
scope:
  - apps/api/app/third_party_api/ai_agent/**
  - apps/api/app/service/evolution/**
  - apps/api/tests/**
  - deploy/**
  - docs/**
  - tests/**
  - plans/**
  - .agents/**
adr: []
github:
  number: 849
  url: https://github.com/Shadow-Azure/harness-evolution/issues/849
```

## 背景

### 现象

2026-12-06 14:20:36（+08），生产 run `01M9505VJYFV991JVCQ5JDHQ6G`（workspace `01M7KJ05ENF9784GPBDV544VB0`，`mode=cluster_only`，target `agent:code-generator` + `skill:codespec-subagent-driven-development`，window 2026-11-30 至 2026-12-06）启动。仅聚类只省略后续的迭代与终评，归因和聚类仍会执行；该 run 在第 4 步得到 10 个潜在 bad case，最终 `attributed=6`、`failed=4`，第 5 步用 6 份报告聚成 3 簇（caseCount 3/2/1），run 标为 `completed`。

4 个失败 case 是 `swe-b18574840eb2e6326939`、`swe-ba7af8b8c52626e231f9`、`swe-d348ed547fc3c292d962`、`swe-e64ad5d6a4c4c86f6664`。它们的失败详情完全一致：`errorType=RuntimeError`、`detail=RuntimeError: claude attribution exited with status -15`、`reason=unknown`，都挂在同一个归因批次 job `01M9505VZE3YFMGE514YDBAN12` 上。4 个 case 的 `startedAt` 分别是 14:24:55.59、14:27:09.04、14:30:12.56、14:30:48.97，`finishedAt` 却集中在 14:32:29.94–14:32:30.27（相差 0.33 秒），duration 101–455 秒。这不是单例分析失败，而是 4 个在飞子进程被同一时刻终止。

### 部署侧时间线

- Deploy run `47618260384` 发布 `6d664006`（#847）的 release 日志：14:32:29.345 打印 `[release] 重启 harness-api`，14:32:55.821 进入健康检查，14:33:02 完成。
- 4 个 `-15` 的 `finishedAt` 与 `systemctl restart harness-api` 同一秒；14:32:31 run 事件写入 `attribution_created`（12 条）与 `attribution_partial`（失败 4 个，保留其他报告并继续）。
- 14:32:56 run 事件写入 `run_interrupted`（`job interrupted during shutdown`，prepare job `01M9505VJX47WDKKAQT2AMCXSH`），14:33:02 写入 `job_recovered`，14:34:11 写入 `clusters_created`（`draftCount=6`）。

结论：4 个失败的直接原因是发布重启在归因进行中把在飞 CLI SIGTERM 掉（exit -15）。attribution batch 把它们记成 case failure 后正常完成，所以随后被中断的 prepare job 能按 #578 恢复，但这 4 个 case 没有任何重试路径；聚类只使用了 6/10 份报告。

### 为什么完成批次里的 case failure 不会被重试

- `claude_skill.run` 只把 runner 自己识别的取消（`cli.cancelled`，来自 timeout 或 task cancel）映射成 `TimeoutError`/`ClaudeCliCancelled`；外部 supervisor 直接发给 CLI 的 SIGTERM 表现为负 returncode `-15`，落到 `RuntimeError("claude attribution exited with status -15")`。
- `AttributionRunner.attribute_one` 的兜底 `except Exception` 把它归为 `case_failure(reason="unknown")`（`apps/api/app/service/evolution/attribution.py` 的兜底分支）；批次继续并成功返回 summary，job 写 `completed`。
- 启动恢复只接管 `interrupted` 或崩溃遗留的 `running` job；`completed` 且带 case failure 的批次没有重试入口。已有语义里 case failure 用于真实的超时、Provider 和报告校验失败（#828/#111），不适用于“执行被停机打断”。

### unit 配置待确认

仓库 `deploy/harness-api.service` 已声明 `KillMode=mixed` + `TimeoutStopSec=45`（#474），`docs/deployment.md` 也按该配置描述重启排水。但 Deploy 只把 `deploy/` rsync 到 `/opt/harness/shared/config/`，`/etc/systemd/system/harness-api.service` 仍只由 `deploy/bootstrap-server.sh` 安装，发布流程不会 `install` 或 `daemon-reload`。如果生产机在上次 bootstrap 之后没有重新安装 unit，实际仍是 systemd 默认 `KillMode=control-group`，重启会在应用 drain 开始前把 CLI 一并 SIGTERM。

本次 4 个 CLI 在重启后 0.6 秒内同时死亡，而应用 drain 持续到约 25 秒后才中断 prepare，符合 `control-group` 的行为。实施时先用 `systemctl show -p KillMode --value harness-api` 确认生产实际值；本 issue 未取得 SSH，也未读取 `journalctl`。

同一模式在 #578 的事故里也出现过：归因 batch 在停机时记录了 6 个失败，只是当时 batch 最终是 `interrupted` 并被恢复，失败标注仍留在候选上。

## 目标

- 归因 CLI 被部署或 supervisor 以 SIGTERM/SIGINT 终止时，批次按“中断”处理：job 写 `interrupted`，不写候选的永久失败；重启后由 #578 的恢复路径重入队，已完成报告复用，只补未完成 case。
- 发布流程能确认安装的 unit 与仓库一致（`KillMode=mixed`）；不满足时给出明确、可执行的错误，而不是静默让子进程收到 SIGTERM。
- 补回归测试覆盖信号终止、正常非零退出和中断恢复；修复后同窗口新 run 的归因不再因停机丢 case，或给出真实的内容级失败原因。

## 设计依据

- [07 §5.5.1 AI Agent Provider 出站适配层](../../../plans/fullstack-design/07-backend-implementation.md#551-ai-agent-provider-出站适配层third_party_apiai_agent)：session/进程组、timeout 的 SIGINT→SIGKILL、143 的取消语义。
- [07 §5.13.2 case 级归因失败](../../../plans/fullstack-design/07-backend-implementation.md#5132-case-级归因失败serviceevolutionattribution_failurepy)：超时、Provider、报告校验和证据读取属于 case 级；取消与停机中断不属于 case failure。
- [07 §6.1 执行器与车道](../../../plans/fullstack-design/07-backend-implementation.md#61-执行器与车道)：drain、`interrupted` 写法和启动恢复。
- [06 §3.9 job_runs](../../../plans/fullstack-design/06-database-design.md#39-job_runs--统一任务表)：job 状态机与 lease 字段。
- [部署 §发布与回滚](https://github.com/Shadow-Azure/harness-evolution/blob/main/docs/deployment.md#发布与回滚)：`KillMode=mixed` + `TimeoutStopSec=45` 与 25 秒 drain。
- #474（bugfix-11）、#578（bugfix-49）：既有 drain/lease 与 interrupted 恢复；本 issue 补“完成批次中的信号失败”和 unit 漂移。
- #828（bugfix-117）、#111：case failure 的标注与不阻塞语义；本 issue 不改变真实失败的重试语义。

## 实现内容

1. `apps/api/app/third_party_api/ai_agent/claude_skill.py` 增加“被 supervisor 信号终止”的分类：`cli.returncode` 为 `SIGINT`/`SIGTERM` 的负值，或 CLI 自己转成的 `130`/`143` 时，抛 `ClaudeCliCancelled(cli)` 而不是 `RuntimeError`，保留 `exitCode`/`stderrTail` 诊断。普通非零退出（例如 1）仍按现有 `RuntimeError` 走 case failure；runner 自己的 timeout 仍走 `TimeoutError`（保留 #111 的 `reason=timeout` 语义）。
2. 复核 `AttributionRunner.attribute_one` 的异常边界：`asyncio.CancelledError` 不会被 `except Exception` 捕获，因此信号分类在 skill 层即可；如实现选择自定义异常，必须在 `attribute_one` 显式上抛，不能落入 `case_failure(reason="unknown")`。
3. 部署 unit 收敛（二选一，按安全面选择）：
   - 发布前读取 `systemctl show -p KillMode --value harness-api`，不是 `mixed` 时以明确错误中止，提示以 root 重跑 bootstrap 或安装 unit 后 `daemon-reload`；这是只读校验，不改 sudoers。
   - 或让发布幂等安装 `deploy/harness-api.service` 并 `daemon-reload`，需要扩展 deploy 用户 sudoers，安全面更大，只在维护者确认后采用。
4. 文档：`docs/deployment.md` / `docs/deployment.en.md` 明确 unit 变更需要 root 收敛，并把发布前校验写成现状。
5. 测试：
   - `claude_skill` 单测：fake runner 返回 -15、-2、130、143 → `ClaudeCliCancelled`；返回 1 → `RuntimeError`；返回 0 → 正常解析。
   - 批次/恢复回归：一个 case 抛 `ClaudeCliCancelled` 时，job 写 `interrupted` 且不写 `attribution_failure`；重启恢复后只重试没有报告的 case，已写报告复用。
   - 部署契约测试：`apps/api/tests/deploy/test_provisioning_contract.py` 或 `scripts/gates.spec.mjs` 覆盖发布前 KillMode 校验和错误文案。
6. 可观测性：`interrupted` 事件的 error detail 保留脱敏后的“supervisor signal”线索；页面无需新增字段。

## 实施步骤

1. 在生产机读取 `systemctl show -p KillMode harness-api` 和最近一次 `journalctl -u harness-api` 的停机记录，确认 unit 实际值。
2. 先加 `claude_skill` 单测复现 -15 → `RuntimeError`，再改为 cancellation；跑 `pnpm test:api`。
3. 加批次中断/恢复回归，确认重启后只补缺 case。
4. 加发布前 unit 校验与契约测试，更新中英部署文档。
5. 用同窗口新 run 重跑归因，或在新 run 的归因阶段做一次受控重启演练，附前后事件与报告数。

## 依赖与交付边界

- 依赖：bugfix-11（#474）的 drain/lease、bugfix-49（#578）的 interrupted 恢复、bugfix-117（#828）的 case failure 标注。
- 边界：只改信号终止的分类、部署 unit 收敛、测试与文档；不改归因 prompt、模型、超时预算、聚类算法和缓存语义。
- 不把真实 timeout、Provider 错误、报告校验失败改成可重试；不为 `completed` 批次增加通用手动重试入口（如需要另开 issue）。

## 独立验证

复现（只读，需 admin）：

```sh
TOKEN=$(curl -s -X POST http://8.149.232.63/api/auth/login \
  -H 'Content-Type: application/json' \
  -d "{\"username\":\"admin\",\"password\":\"$AI_EVAL_PASSWORD\"}" | jq -r .accessToken)
curl -s -H "Authorization: Bearer $TOKEN" \
  "http://8.149.232.63/api/evolution/runs/01M9505VJYFV991JVCQ5JDHQ6G/steps/attribution" | jq '.payload.summary.failedCases'
curl -s -H "Authorization: Bearer $TOKEN" \
  "http://8.149.232.63/api/evolution/runs/01M9505VJYFV991JVCQ5JDHQ6G/attribution-jobs" | jq '.items[0].observation.failedCases'
```

- 现状：4 条 failedCases 的 `detail` 都是 `RuntimeError: claude attribution exited with status -15`，`finishedAt` 集中在 14:32:29.94–14:32:30.27。
- 部署证据：`gh run view 47618260384 --repo Shadow-Azure/harness-evolution --log | grep '重启 harness-api'`，时间应为 14:32:29.345。

修复后：

```sh
systemctl show -p KillMode --value harness-api   # expect mixed
pnpm test:api -- tests/...                        # new signal/recovery tests
pnpm test:gates
pnpm verify:flow
pnpm typecheck:api
pnpm lint:api
```

- 期望：fake -15/-2/130/143 触发 `ClaudeCliCancelled`，批次 job 为 `interrupted`，没有新的 `attribution_failure`；模拟重启后只重试缺报告 case。
- 生产验收：同窗口新 run 的归因不再因停机丢 case；或在新 run 的归因阶段受控重启，确认 `run_interrupted` 后跟 `job_recovered`，最终失败数不再是停机导致。

## 验收标准

- [ ] 归因 CLI 被 SIGTERM/SIGINT 终止时 job 写 `interrupted`，不写 `attribution_failure`；重启后 `job_recovered` 并只补未完成 case。
- [ ] 同窗口新 run 的归因在受控重启后不丢 case，或剩余失败都带真实的内容级原因（不再出现 `-15`）。
- [ ] 生产 `systemctl show -p KillMode --value harness-api` 为 `mixed`；发布前校验能阻止 unit 漂移。
- [ ] 单测覆盖 -15、-2、130、143 与正常 1；批次恢复只补缺 case。
- [ ] 中英部署文档与实际安装路径一致。

## 门禁与 CI

- `pnpm test:api`、`pnpm test:gates`、`pnpm verify:flow`、`pnpm typecheck:api`、`pnpm lint:api`
- 若改部署契约，CI 的 `deploy-contract` 与 `verify:flow-online` 必须绿。
- CI 必须执行测试，覆盖率不得低于 80%。

## 非目标

- 不改变归因提示词、模型选择、`attribution_timeout_seconds` 或聚类算法。
- 不把真实的超时、Provider、报告校验失败改成自动重试。
- 不为 `completed` 历史批次做数据迁移；本 run 的 4 条失败标注保持原样，重试成功后由现有清理逻辑覆盖。
- 不重构 `JobRunner` 或引入新队列/worker。
