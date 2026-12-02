# Agent Note: 取证不可用按 case 跳过而不是整批失败

Status: implemented

[English](2026-12-02-attribution-evidence-skip.en.md) | 中文

## Problem

归因的原文按定位符从上游重拉后，一条历史 bad case 的轨迹可能已经被上游清理。此时没有冻结输入归档的 case 会在 `_session_evidence` 里失败：Session 树缺失抛 `ValueError`，该 root 下全部 agent 重拉失败抛 `AppError`。`AttributionRunner` 把这类异常计入 `failed`，等兄弟 case 跑完后仍抛出第一条错误，run 停在归因阶段并按失败重试；同批本来有轨迹的 case 已经写出的归因结果不再推进流程，重试也反复卡在同一条。取证不可用是数据生命周期问题，不是归因执行错误，不能让它代表整批失败。

## Decision

在 `service/evolution/attribution.py` 新增 `AttributionEvidenceUnavailable`，`reason` 取闭集：`SESSION_TREE_UNAVAILABLE`、`PAYLOAD_LOCATOR_UNRESOLVED`、`UPSTREAM_NOT_AVAILABLE`、`UPSTREAM_INVALID_RESPONSE`、`SESSION_QUERY_UNAVAILABLE`、`SESSION_SOURCE_REQUEST_FAILED`、`SESSION_SOURCE_TIMEOUT`；`detail` 经 `sanitize_message` 脱敏并限 200 字符。逐 case 任务只在证据准备阶段捕获该异常：记为一次证据跳过，不写 probe、不写缓存、不写 `evolution_run_candidates.probe_id`，同批其他 case 照常归因并持久化，进度把跳过计入 `completed` 后到达 1。`AttributionRunSummary` / `AttributionRunProgress` 增加 `evidence_skipped`、`evidence_skip_reasons`（原因桶）、`evidence_skips`（`badCaseId`/`reason`/`detail`）与 `evidence_skips_truncated`：清单固定保留前 20 条，其余只计数。`local_attribution._session_evidence` 把 Session 树缺失与 `UpstreamPayloadStore.get_root` 的六类定位符/上游不可用 `AppError` 转成该异常；归档损坏、报告校验、写库与其它错误保持原样抛出。归因 job 把跳过数量、原因桶、清单与截断数写进 `job_runs.result`，`_view` 与 `run_for_prepare` 读回；prepare 在存在跳过时记一条 warn 级 `attribution_skipped` run 事件，载荷只有数量、原因桶与截断标记。Web 归因步骤只在存在跳过时显示“跳过 N · 取证不可用”、原因摘要和说明横幅，不伪造报告 ID、分类或置信度。绑定批次沿用同一 runner，因此同样跳过并正常 `complete`；没有 probe 使后续绑定代次或显式重算仍会重新匹配该 case。

## Alternatives considered

把取证不可用伪装成 `inconclusive` 归因结论被否：那会写一条没有证据支撑的 probe，进入缓存和候选指针，把“没取到证据”永久固化成结论，违背 `probe_reports` 是结论唯一来源的边界。在 runner 外层的批量异常处理里区分取证错误被否：外层此时只知道“有失败”，拿不到逐个 case 的归属；逐 case 任务本来就是唯一能安全降级的位置。把 Session 树缺失也映射成某个上游 `AppError` 码被否：树缺失是本地归一化状态，不是上游错误，单独原因码让运维能区分“重拉上游”与“先跑归一化”。让 job 失败但保留已写结果被否：run 仍停在归因阶段并反复重试，同批有轨迹的 case 无法推进，正是本 issue 要消除的阻塞。为跳过新增 `probe_reports` 行或结论枚举被否：跳过是“未分析”，不是“已分析成某结论”，新增行会让所有按 probe 计数的读侧把跳过算进归因覆盖。

## Consequences

取证不可用不再阻塞同批其它 case，run 能推进到聚类阶段，绑定批次也能正常收尾；被跳过的 case 仍未被归因，后续重试或重算在轨迹恢复后会重新尝试。可观测面新增 job 结果字段、`attribution_skipped` 事件与 web 提示；原因码闭集且 detail 有界、已脱敏，不含轨迹原文或上游凭据。代价是归因覆盖率与“已处理”计数需要区分 skipped 与 evidenceSkipped：前者是已链接候选的复用跳过，后者是取证跳过；两者都不写新 probe。清单上限 20 条保证 job 结果与事件载荷有界，超出部分只保留原因桶计数。非取证错误（报告字段非法、Skill 快照不可用、写库失败等）语义不变，仍先持久化兄弟 case 再抛出并阻塞。
