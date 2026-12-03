# Agent Note: 归因反馈的报告版本与运行复核

Status: implemented

[English](2026-12-02-attribution-feedback-review.en.md) | 中文

## Problem

同一 bad case 可以归因到多个对象。缓存键也允许新报告覆盖相同的平台报告 ID。使用可变 ID 保存个人评价，会把原始推理和人工修正配错。管理员还需要在本次聚类前调整输入，同时保留问题历史。

## Decision

一次新归因生成独立输出 ID。服务端从持久化输出、对象、执行清单和分析时间计算报告版本，在写报告与候选指针的事务内归档。缓存命中引用同一版本；旧报告首次评价时从可见记录归档。评价人取自认证身份，每人每版本保留一个当前评价及其变更历史。

管理员在启动向导启用人工复核后，准备任务在第 4 步释放 worker。移出、恢复和确认名单共用运行行锁和名单版本。确认时在同一事务冻结名单并排队后续任务。空名单由管理员确认结束。另一位管理员先确认时，已打开的面板仍可保存补充说明。

## Alternatives considered

直接修改候选命中结果会改变筛选历史。同一用户在不同入口分别写评价会把缓存命中重复计为训练样本。

## Consequences

快照保存进化对象 ID 和成员 ID，可区分共享同名成员的不同对象。按来源、被归因对象、Skill 与 prompt 哈希筛选 `attribution_feedback_snapshots`，以 `revision` 关联 `attribution_feedback_votes` 的方向、原因和期望结论。快照的 `record` 保存原始报告，`context.origin` 指向生成批次及其输入、prompt 归档。历史报告未记录的生成信息保留为空。查看运行和缓存命中状态在 `attribution_feedback_events` 中。SQLite 的场景查询和缓存重算回归见[数据库测试](../../../../apps/api/tests/attribution/test_feedback.py)。
