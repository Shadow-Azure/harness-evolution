# Agent Note: 成员级归因失败按 case 标注且不阻塞运行

Status: implemented

[English](2026-12-05-attribution-case-failure.en.md) | 中文

## Problem

2026-12-05 的生产 run `01M9297ZSHMEHCKZR4WB0AEXG7`（进化对象含 `code-generator` 与 `codespec-subagent-driven-development`）在第 4 步阻塞：7 个成员级归因任务中 6 个已写报告，`codespec-subagent-driven-development` 的 1 个在 1200 秒上限处超时。`AttributionRunner.run` 把第一个非配置异常重新抛出，`prepare` 包成 `RunBlocked("attribution failed")`，job 标 `failed`、run 置 `blocked`，6 条已落库报告因此无法进入聚类，页面只剩通用的 `attribution failed`（[GitHub #828](https://github.com/Shadow-Azure/harness-evolution/issues/828)）。

根因是失败粒度：成员级异常被当成整批 job 的失败，只有对象级报告有非阻塞 skip 的先例。用户需要的是「这个 case 为什么失败」的 durable 事实，而不是整批重跑；同时不能把失败伪装成成功报告，也不能让它静默消失。

## Decision

- 把失败建模为 case 事实：在 `evolution_run_candidates.attribution_failure` 存可空 camelCase JSON，单成员用 `memberId`、联合归因用 `memberIds` + `members[]`，不新增 `probe_reports` 行、不伪造报告；原因封闭为 `timeout` / `provider_error` / `report_invalid` / `evidence_unavailable` / `unknown`，detail 脱敏并限 200 字符。
- 区分 run 级 fatal 与 case 级 failure：`ConfigError`、`RunBlocked`、暂停取消、缓存/报告写入失败继续上抛；单 case 的超时、Provider 运行时错误、报告校验错误、该 case 输入准备阶段的其他读取错误与未知异常转为失败标注（显式证据不可用仍按既有 skip）。对象级失败保持 `OBJECT_LEVEL_ATTRIBUTION_FAILED` skip。
- 批次不再因 case failure 失败：job 在有失败时仍 `completed`、`error=null`，observation 带有界 `failedCases`（≤20）与 `failureReasons`；prepare 写 `stats.failed`、记录 `attribution_partial` warn 并继续推进，全部失败（本轮 `created+reused==0`）也不 blocked，以 `source=empty` 事件说明没有可聚类来源。
- 重试只补失败尾：`completed` 且 `failed>0` 的 job 在 run 仍 `running`、`progress_unit=4`、归因复审未打开/冻结/空名单时准入；新 job 带 `source=retry`，runner 用已关联报告键跳过成功 `(case, member)`，成功后清空失败标注。
- 读路径把失败当独立事实：第 4 步追加 `source=failed` 行与原因，stats 显示「归因失败 N」，bad case 详情读 `latestFailure`，运行日志读 `attribution_partial`，run 列表不因单 case 失败 blocked；历史 run 无标注时按无失败读取。

## Alternatives considered

- 伪造一条失败 `probe_reports`：会让失败进入缓存与聚类语义，还要编造报告字段；失败不是归因结论，拒绝。
- job 标 `failed` 后自动重试：重试粒度过大且会重复成功调用，1200 秒超时也会重演；本 issue 只提供显式、只补失败的 retry，拒绝。
- 成员级失败继续阻塞 run：正是 #828 的缺陷，已成功的报告被扣住；拒绝。
- 把所有 case 一起重跑：成功报告已落库，重跑增加成本且可能改变结论；拒绝。
- 复用对象级 `evidence_skips` 承载成员失败：skip 表示「明确不归因」，没有失败原因与统计，语义会混；拒绝。
- 新增一张失败表：候选与失败是一对一且无需独立查询，JSON 列足够；拒绝。

## Consequences

- 失败标注是 per-case 最新状态：同一 case 多成员失败用 `members[]` 列出，原因不一致时降级 `unknown`；失败数按 distinct case 计，不按成员计。
- job/step 的失败明细有界（20 条，超出只给 truncated 计数），完整记录只能查候选列；detail 仍可能不足以定位根因，需要 job 日志补充。
- 重试窗口绑定归因输入集：run 过了第 4 步、复审已打开/冻结或空名单终结后，失败 case 不会自动补回；全部失败后复审若确认空名单即以 `empty` 终结，历史 blocked run 也不解锁/回填，需要另开修复入口。
- 受影响文件：`apps/api/app/service/evolution/attribution_failure.py`、`attribution.py`、`attribution_jobs.py`、`prepare.py`、`stages.py`、`local_attribution.py`、`apps/api/app/service/bad_cases/attribution.py`、`apps/api/app/db/crud/attributions.py`、`apps/api/app/db/models/evolution.py`、迁移 `0045_attribution_case_failure.py` 与 `packages/contracts` 生成类型；设计锚点为 [18 §5.2/§6.4](../../../../plans/fullstack-design/18-multi-member-evolution-target.md)、[06 §5.9](../../../../plans/fullstack-design/06-database-design.md)、[07 §5.13.2](../../../../plans/fullstack-design/07-backend-implementation.md)、[08 §10](../../../../plans/fullstack-design/08-frontend-implementation.md)。
- 没有修改 1200 秒默认值、Provider 选择与聚类算法；对象级 skip 与成功报告的读路径保持兼容。
