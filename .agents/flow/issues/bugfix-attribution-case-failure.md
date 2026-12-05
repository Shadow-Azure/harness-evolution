# 归因失败的 bad case 标注失败原因且不阻塞自进化运行

[English](bugfix-attribution-case-failure.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-117
milestone: bugfix
depends:
  - bugfix-111
  - bugfix-115
priority: P2
status: in-progress
scope:
  - apps/api/**
  - apps/web/**
  - packages/contracts/**
  - tests/**
  - plans/**
  - .agents/**
  - docs/**
adr: []
github:
  number: 828
  url: https://github.com/Shadow-Azure/harness-evolution/issues/828
```

## 背景

生产 run `01M9297ZSHMEHCKZR4WB0AEXG7`（进化对象含 `code-generator` 与 `codespec-subagent-driven-development` 两个成员）在第 4 步归因阻塞。7 个成员级归因任务中 6 个已写报告，`swe-ba7af8b8c52626e231f9` 对 `codespec-subagent-driven-development` 的那一次在 1200 秒上限处超时；`AttributionRunner.run` 把第一个非配置异常重新抛出，`prepare` 再包成 `RunBlocked("attribution failed", stage="attribution", error_stage="prepare", retryable=True)`，整个 run 停在 `blocked`。6 条已落库的报告因此无法推进到聚类，页面只显示通用的 `attribution failed`，失败的 bad case 没有自己的失败原因。

提出人要求：归因失败的 bad case 要标注失败原因，但不要因此阻塞整个自进化流程。

### 生产证据

- `attribution_batch` job `01M9298056Q3HMDW37Z6HCCPKD`：13:01:20 启动，13:21:42 失败，共 1222 秒；observation `total=7`、`created=6`、`failed=1`、`p95LatencyMs=441591.6`。6 条成功报告的最大延迟只有 441.6 秒，1222 秒只可能来自失败任务的 1200 秒 CLI 超时。
- 6 条成功报告在 13:05:07–13:14:01 已写入 `probe_reports`；run 的 `stats.attributed` 仍为 0，第 4 步 rows 只有 6 条，失败 case 没有行、没有原因。
- 事件序列 5/6 都是 `run_blocked`，`error.detail` 只有 `attribution failed`；`run.error.stage=prepare`、`blocked_stage=attribution`，`retryAttempts=0`、`nextRetryAt=null`。`blocked_sweeper` 只自动重试 `blocked_stage="push"`，归因阻塞必须人工点“重试”。
- 用户在页面上无法知道是哪一个 case、哪一个成员、因为超时还是 Provider/报告校验失败而失败；只能通过“potential 命中成员 − attribution rows”反推。

## 分析与定位

- `AttributionRunner.run` 的 `attribute_one` 只对 `object_level` 捕获异常并转成 `OBJECT_LEVEL_ATTRIBUTION_FAILED` skip；成员级异常直接 `raise`，进入 `errors`（`apps/api/app/service/evolution/attribution.py`）。
- 批次结束后，`errors` 非空且首个不是 `ConfigError`/`ValueError`/`RunBlocked` 时，`run` 调用 `_blocked` 抛 `RunBlocked("attribution failed")`；即使其他 6 个成员级任务成功，整个批次也被判失败。
- `prepare` 在 `attribution` 分支捕获 `RunBlocked` 后继续上抛，外层再包一次；`JobRunner` 把 job 标 `failed`、写 `run_blocked` 事件、把 run 置 `blocked`，不再执行 `write_stats`/`advance_unit`。所以 6 条报告是持久的，但 run 统计和步骤推进没有发生。
- `probe_reports` 没有“失败报告”行；`StepAttributionRow` 只从报告/候选指针生成，失败的 case 没有可展示的失败字段。job observation 只有 `failed` 计数，没有失败 case 明细。
- 归因阶段没有自动重试：`EvolutionBlockedSweeper` 的 `list_blocked_due` 只筛选 `blocked_stage="push"`；归因失败需要人工恢复。`#802`/`#804` 已经为对象级报告建立了“失败只 skip、不阻塞”的先例，但成员级失败没有同样的语义。

## 根因

归因失败的处理粒度是“整批 job”，不是“单个 case”：成员级失败被当成 run 级错误，缺少 durable 的 per-case failure 实体与“部分成功继续”的状态机。当前只有 `OBJECT_LEVEL_ATTRIBUTION_FAILED` 这一种非阻塞失败路径，且它只覆盖对象级报告；失败原因只存在于 job observation 的计数和脱敏异常里，无法在 run/step/bad case 上稳定展示。

## 目标

- 每个 included bad case 的归因失败都有一条**durable 的失败标注**：`bad_case_id`、成员（单成员或联合归因的成员集合）、`reason`（timeout/provider/report_invalid/evidence_unavailable/unknown）、`errorType`、脱敏 `detail`、尝试次数、job id、起止时间。
- 单个 case 的失败不再阻塞整批/整个 run：成功报告保留并继续写 stats、推进到聚类；失败 case 不写伪造报告、不进入聚类，但在第 4 步、bad case 详情和运行日志中明确标注失败原因。
- `attribution_batch` job 在部分失败时状态为 `completed`（observation 里 `failed>0`、带失败明细），`error=null`，不写 `run_blocked`；run 保持 `running`/继续推进，不被置 `blocked`。
- 区分 run 级 fatal 与 case 级 failure：引擎/Skill 快照/模型身份/数据库写入/暂停取消等 run 级错误仍然失败或阻塞；单 case 的超时、Provider 运行时错误、报告校验错误、该 case 证据读取错误记为 case failure。
- 失败 case 可在第 4 步仍处于归因阶段时通过现有 job retry 重试；重试只补失败 case，成功报告不重跑。已完成聚类的历史 run 不自动回填（另开修复入口）。
- 历史 blocked run 不被本 issue 自动解锁；本 issue 只改变新 run 的失败语义，并提供明确的兼容读路径。

## 设计依据

- [`plans/fullstack-design/18-multi-member-evolution-target.md` §5.2 绑定归因](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因)：对象级报告失败只写显式 skip、不阻塞成员级报告；本 issue 把同样的“可标注失败、不阻塞”扩展到成员级 case。
- [`plans/fullstack-design/18-multi-member-evolution-target.md` §6.4 run 详情](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/18-multi-member-evolution-target.md#64-run-详情)：第 4 步按「进化对象 · 归因成员」展示；失败 case 需要有独立行与失败原因。
- [`plans/fullstack-design/07-backend-implementation.md`](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/07-backend-implementation.md)：归因 runner、prepare、job 与事件的分层。
- [`plans/fullstack-design/06-database-design.md`](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/06-database-design.md)：`evolution_run_candidates`、`probe_reports` 与迁移惯例。
- [`plans/fullstack-design/08-frontend-implementation.md`](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/08-frontend-implementation.md)：第 4 步与运行日志的数据流。
- [Agent Note：归因 Skill 超时提高到 1200 秒并区分对象级跳过原因](../../notes/implemented/bug-fix/2026-12-04-attribution-timeout-1200.md)：超时、skip 语义与前端提示的既有边界。
- [Agent Note：多成员对象级归因报告与存量修复](../../notes/implemented/feature/2026-12-04-object-level-attribution-reports.md)：`OBJECT_LEVEL_ATTRIBUTION_FAILED` 的非阻塞先例。
- 生产分析 [#802](https://github.com/Shadow-Azure/harness-evolution/issues/802) 与本 run 的阻塞分析。

## 实现内容

### 1. 失败模型与持久化

- 新增 `AttributionCaseFailure`（dataclass）：`bad_case_id`、`member_id`/`member_ids`、`object_name`、`reason`、`error_type`、`detail`（脱敏、≤200 字符）、`attempt`、`duration_ms`、`started_at`、`finished_at`、`job_id`。
- 在 `evolution_run_candidates` 增加可空 JSON 列 `attribution_failure`（迁移双方言）：单成员失败写一条 `{memberId, objectName, reason, errorType, detail, ...}`；联合归因失败写 `{members: [...], reason, ...}`。不新增报告行，不伪造 `probe_reports`。
- `AttributionRunSummary` 增加 `failures: tuple[AttributionCaseFailure, ...]` 与 `failed` 计数；`AttributionJobObservation` 增加有界 `failed_cases[]`（≤20）与 `failure_reasons` 计数；`StepAttributionRow` 增加 `failure`，`StepAttributionSummary` 增加 `failed`/`failedCases`。
- 读路径：`stages.py` 从候选 JSON 生成失败行（`attributionId=null`、`conclusion="failed"`、`source="failed"`），保持成功行不变；bad case 详情读取最新 run 的失败标注；旧 run 无 JSON 时回退 0，不改变历史行。

### 2. Runner 与 prepare

- `attribute_one` 对成员级异常不再直接 `raise`：捕获 `TimeoutError`、Provider 运行时错误、报告校验 `ValueError`、该 case 证据读取错误，转成 `AttributionCaseFailure` 并返回失败 outcome；`object_level` 保持现有 `OBJECT_LEVEL_ATTRIBUTION_FAILED` skip。
- `ConfigError`（引擎/Skill 快照/模型身份不匹配）、run 级 `ValueError`（冻结 Skill 文件校验/输入构建失败）、数据库写入失败、`PauseAtCheckpoint`/取消仍按 fatal 处理：不写失败 JSON，继续走 blocked/pause 路径。
- `run` 在批次结束后不再因 case failures 抛 `RunBlocked`；把 failures 放进 summary 返回。`prepare` 写 stats（`attributed`、`failed`、`byCategory`）、把 failures 写入候选、记录 `warn` 事件（如 `attribution_partial`：`归因失败 N 个，保留其他报告并继续`）、`advance_unit` 到 4；不写 `run_blocked`、不置 `blocked`。
- `attribution_jobs` 在部分失败时把 job 标 `completed`，`error=null`，observation 带 failures；`run_for_prepare` 不再把该情况转成 `RunBlocked`。
- 全部 included case 都失败时不置 `blocked`：继续写失败标注与 stats；若没有可聚类来源，走显式的空来源状态/事件说明，由现有 cluster/iteration 空态处理。实现不得静默丢弃或伪装成成功。

### 3. 前端与 API

- 第 4 步为失败 case 显示独立行/徽章：`归因失败 · <原因>`，展开显示成员、错误类型、脱敏 detail、尝试次数与时间；统计卡新增 `归因失败 N 个`；banner 不再出现 `attribution failed` 的 blocked 提示。
- 失败原因映射固定文案：`timeout` → 归因执行超时（上限 1200 秒）；`provider_error` → Provider 调用失败；`report_invalid` → 归因报告校验失败；`evidence_unavailable` → 案例证据不可用；`unknown` → 归因执行失败。detail 只展示脱敏摘要，不展示原始异常堆栈、Prompt 或 Session 正文。
- bad case 详情页在归因区域显示最近一次失败原因；运行日志新增 `attribution_partial` warn 事件；运行列表卡片不再因单 case 失败进入 blocked。
- 失败 case 不进入第 5 步聚类来源；第 4 步的失败行可点击查看 case，但不伪造空的聚类/迭代数据。

### 4. 重试与兼容

- 第 4 步仍处于归因阶段时，现有 `attribution-jobs/{job}/retry` 可重试失败 case；成功报告通过 `linked_probe_reports` 跳过，只补失败 case；成功后清空候选 `attribution_failure`、刷新 stats/step。
- run 已离开第 4 步后，不自动把失败 case 插回聚类；历史 blocked run 的修复/回填另开 issue，本 issue 不做数据迁移。
- 旧 run 的 `run_blocked` 事件与 `attribution failed` 保留可读；新 run 不再产生该阻塞语义。

## 实施步骤

1. 先写失败路径测试：fake provider 对一个成员级 case 抛 `TimeoutError`，断言批次继续、成功报告保留、失败 JSON/step row/job observation 存在、run 不 blocked。
2. 加 `AttributionCaseFailure`、summary/job/step 契约与 `evolution_run_candidates.attribution_failure` 迁移；改仓储与 `stages.py` 投影。
3. 改 `AttributionRunner.run`/`attribute_one` 的异常分类与 failures 汇总；改 `prepare`/`attribution_jobs` 的 completed 语义、stats/事件/advance。
4. 改第 4 步、bad case 详情与运行日志前端；补组件测试与失败原因文案。
5. 补 retry 用例：只补失败 case、成功后清空失败标注；补 fatal 用例（ConfigError/DB 失败仍 blocked）。
6. 更新 18 §5.2/§6.4、Agent Note 与 i18n；跑门禁并提交 PR。

## 依赖与交付边界

- 依赖：`bugfix-111`（1200 秒与对象级失败提示已合入）、`bugfix-115`（成员级报告与 run-report 关联已合入）。
- 与 `bugfix-116` 的边界：本 issue 负责失败标注与非阻塞；联合归因的 findings 由 #116 定义。无论 #116 是否先落地，失败都以 case 为单位记录；联合失败在 `members[]` 里列出全部成员，不伪造 findings。
- 不新增自动重试；不自动回填历史 blocked run；不改 1200 秒默认值与 Provider 选择。
- 需要数据库迁移；不修改生产数据、不重跑生产 run、不把生产 Session 或截图写入仓库。

## 独立验证

```sh
pnpm test:api -- tests/attribution tests/attribution_jobs tests/m5-11-evolution-recovery
pnpm test:web -- src/pages/evolution/components/StepAttributionJobs.test.ts src/pages/evolution/components/StepContent.test.ts
pnpm typecheck:api
pnpm typecheck:web
pnpm lint:api
pnpm lint:web
pnpm test:gates
pnpm verify:flow
pnpm contract:check
```

- fake provider 对一个成员级 case 抛 `TimeoutError`：job `completed`、observation `failed=1`、run 继续到聚类、候选 JSON 与第 4 步行含 `timeout`/detail，6 条成功报告仍可读，事件为 warn、无 `run_blocked`。
- `ConfigError`/数据库写入失败仍走 blocked/pause；不产生失败 JSON。
- 多个失败 case 全部记录；全部失败时仍不 blocked，页面显示全部失败原因。
- 第 4 步 retry 只补失败 case；成功后失败标注清空，成功报告不重跑。
- 历史 blocked run 仍按旧语义展示；新旧读路径兼容。
- 全部命令通过；浏览器截图覆盖失败行展开与 run 继续推进（截图不入库）。

## 验收标准

- 单个成员级归因失败不再阻塞整批/整个 run；失败 bad case 有 durable 的失败原因，成功报告继续推进。
- 第 4 步、bad case 详情、运行日志和 job observation 都能看到失败 case、成员与原因；不再只显示 `attribution failed`。
- run 级配置/基础设施失败仍能明确 blocked；失败不被静默吞掉。
- retry 只补失败 case；历史 run 兼容；数据库迁移双方言通过。
- API/Web/契约测试与门禁通过；真实浏览器证据覆盖失败行。

## 门禁与 CI

- `pnpm test:api`、`pnpm test:web`、`pnpm typecheck:api`、`pnpm typecheck:web`、`pnpm lint:api`、`pnpm lint:web`、`pnpm test:gates`、`pnpm verify:flow`、`pnpm contract:check`。
- 覆盖率不低于 80%；新增 Agent Note 并保持中英成对；`pnpm record:i18n` 重录本 issue 与文档配对。

## 非目标

- 不改变 1200 秒超时默认值，不新增自动重试或无限重试。
- 不自动解锁/回填历史 blocked run，不把已完成聚类的 run 重新插入失败 case。
- 不实现联合归因的 findings 契约（由 #116 负责），不改聚类算法、评测资产契约与 patch 范围并集。
- 不把原始异常堆栈、Prompt、Session 正文或生产凭据写入 run/step/页面。
- 不把生产 Session、截图或凭据写入仓库；不重跑本次生产 run。

## 原型对照（2026-12-05）

第 4 步「对象归因」的原型更新：成员级归因失败的 bad case 保留独立失败行与固定原因，其他报告保留并继续聚类，运行不再因此 blocked。

- 基线：`main` @ a4d77fb0 上的原原型，失败 case 只显示为「跳过 / 无报告」，没有任何失败原因。
- 修改版：本 issue 的原型分支 `agent/prototype-828-failure-mark-ad2f1473a96c`（commit c3167dfa），同一 demo run `EV-20261109-01`、1440×900。

| 修改前 · 失败 case 只显示为跳过 / 无报告 | 修改后 · 失败行 + 原因 + 部分失败横幅 |
| --- | --- |
| ![修改前 · 第 4 步](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/c3167dfae28c2876416ed0c5dab28fe144f4d02c/plans/ui-prototype-v2/evidence/issue-828-failure-mark/before-step4-attribution.png) | ![修改后 · 第 4 步](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/c3167dfae28c2876416ed0c5dab28fe144f4d02c/plans/ui-prototype-v2/evidence/issue-828-failure-mark/after-step4-attribution.png) |

运行日志新增 `attribution_partial` warn 事件：

| 修改前 | 修改后 |
| --- | --- |
| ![修改前 · 运行日志](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/c3167dfae28c2876416ed0c5dab28fe144f4d02c/plans/ui-prototype-v2/evidence/issue-828-failure-mark/before-run-log.png) | ![修改后 · 运行日志](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/c3167dfae28c2876416ed0c5dab28fe144f4d02c/plans/ui-prototype-v2/evidence/issue-828-failure-mark/after-run-log.png) |

bad case 详情在归因区域显示最近一次失败原因：

| 修改前 | 修改后 |
| --- | --- |
| ![修改前 · bad case 详情](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/c3167dfae28c2876416ed0c5dab28fe144f4d02c/plans/ui-prototype-v2/evidence/issue-828-failure-mark/before-case-detail.png) | ![修改后 · bad case 详情](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/c3167dfae28c2876416ed0c5dab28fe144f4d02c/plans/ui-prototype-v2/evidence/issue-828-failure-mark/after-case-detail.png) |
