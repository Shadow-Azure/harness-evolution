# Agent Note: 归因 Skill 超时提高到 1200 秒并区分对象级跳过原因

Status: implemented

[English](2026-12-04-attribution-timeout-1200.en.md) | 中文

## Problem

2026-12-04 10:29:58（+08），生产 workspace `01M7KJ05ENF9784GPBDV544VB0` 的 full run `01M8ZE64EW3R0KTTQ490VWREQ4` 有 4 条对象级潜在 bad case。第 4 步的 2 条对象级报告分别解析到成员并生成 `prompt` 报告；另 2 条对象级 Skill 调用在 `attribution_timeout_seconds` 的 600 秒硬顶处超时，job 记录 `OBJECT_LEVEL_ATTRIBUTION_FAILED`，detail 为 `TimeoutError: Claude Skill execution timed out`（[GitHub #802](https://github.com/Shadow-Azure/harness-evolution/issues/802)）。job 从 10:30:00 跑到 10:40:28，两条成功 case 的平均延迟约 432 秒，说明慢尾已经贴近上限。

页面把 `OBJECT_LEVEL_UNATTRIBUTED` 与 `OBJECT_LEVEL_ATTRIBUTION_FAILED` 合并显示为「对象级未归因 2 个」，文案却只解释「未定位到单一成员」，把执行超时误报成候选没有归属；操作者看不到 job 观测里已有的超时 detail。同一页面还有口径差异：统计卡「对象级已归因」取 `summary.objectLevelAttributed`（本 run 为 0，只统计仍为对象级的报告），运行面板「对象级」取 job 的 `objectLevelAttributed`（本 run 为 2，统计对象级输入中产出报告的条数，含最终解析到成员的报告）。两者都正确，但并排显示会让人误以为 2 条对象级成功没有发生。

#783 之后新 run 不再产生 `OBJECT_LEVEL_UNATTRIBUTED`，`_object_level_skip` 已无调用点；历史 job 仍可能携带该原因，页面和历史观测需要继续可读。

## Decision

把 `apps/api/app/config.py` 的 `attribution_timeout_seconds` 默认值从 600 提高到 1200 秒，保留 `HE_ATTRIBUTION_TIMEOUT_SECONDS` 覆盖与 1–3600 边界；只改归因 Skill 超时，不改 `ANALYZE_TIMEOUT_SECONDS`、同步预算或其他阶段超时。

前端只改 `StepAttribution.vue`：按原因拆分 `OBJECT_LEVEL_UNATTRIBUTED` 与 `OBJECT_LEVEL_ATTRIBUTION_FAILED`，历史文案保持原文，失败文案明确写「归因执行未完成（含超时）」；从 `latestJob.observation.evidenceSkips` 展示最多 5 条脱敏 detail；运行面板的「对象级」改为「对象级输入」并加说明，统计卡保持「对象级已归因」。删除无调用点的 `_object_level_skip`，保留 `OBJECT_LEVEL_UNATTRIBUTED` 常量并在代码中标注历史原因。不新增接口、契约或数据库变更。

## Alternatives considered

- **保持 600 秒，依赖重试**：归因 job 重试要求 run 仍处于 `control_state=running` 且 `progress_unit=3`（`attribution_jobs.py`），本 run 已离开归因阶段并阻塞在 push，无法原地重试；拒绝。
- **为单个 run 覆盖超时**：需要新的运行级配置与契约，当前只有一个明确需求值；拒绝。
- **删除历史 `OBJECT_LEVEL_UNATTRIBUTED`**：旧 job 观测与页面仍有该原因，删除会让历史数据失去标签；只删死 helper，保留常量；拒绝。
- **统一改后端对象级计数**：job 与 step 统计的定义不同且都已发布，改 job 语义会影响历史观测与契约；本次只做前端标签区分；拒绝。
- **超时仍自动重试或回填 skipped**：会重复已消耗的模型调用，且没有可审计的恢复路径；另开 issue；拒绝。

## Consequences

- 单 case 归因最长等待 1200 秒；4 条并发时单批最坏约 20 分钟加收尾开销。`binding_worker` 以 `timeout + 180` 计算 claim 租约，窗口从 780 秒变为 1380 秒，stale claim 可能持续更久。
- 超时仍按 `OBJECT_LEVEL_ATTRIBUTION_FAILED` 显式 skip，不阻塞同批其他 case，也不写 probe；本 run 已跳过的 2 条不会被回填，需要新 run 或后续修复入口。
- 1200 秒仍是上限，慢尾仍可能超时；放宽上限只增加成功窗口，不改变失败语义。
- 第 4 步能区分历史未归因与报告失败/超时；历史 job 没有 `evidenceSkips` 时只显示计数，不生成明细。
- 没有 API、契约、数据库或部署配置变化；`.env.example`、测试、流程文档与本 Note 随默认值更新。
