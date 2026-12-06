# Agent Note: 联合归因 0 成员 finding 按非该对象问题落库

Status: implemented

[English](2026-12-06-joint-zero-finding-attribution.en.md) | 中文

## Problem

2026-12-06 生产 run `01M94CA44YEDKZGXZ332H5XF8R` 在第 4 步阻塞：联合归因 case 的 Skill 结论为 `attributed`、带分类，但没有任何成员 finding。`persist_joint` 用 `replace(result, category=None)` 构造联合行，重新执行 `AttributionResult.__post_init__` 的 attributed-without-category 校验并抛出 ValueError。该异常在 `attribute_one` 的 case 级 try 之外，被批次 `errors` 当作 run 级 fatal；同批已经分类的超时 failure 也因为没有走到 job handler 的持久化步骤而丢失（[GitHub #846](https://github.com/Shadow-Azure/harness-evolution/issues/846)）。

0 finding 本身是 `#829` 允许的合法结论。真正的问题是把「没有成员 finding」误当成「报告不可构造」，以及失败标注的持久化时机晚于 `runner.run` 返回。

## Decision

- 0 finding 的联合行以 case 级 verdict 为准：`non_target` 与 `inconclusive` 原样保留；legacy `attributed` 但没有成员 finding 时归一为 `non_target`，清空 category，并追加 `ATTRIBUTION_WITHOUT_MEMBER` warning。三者都写 `outcome=unattributed`，不进入成员簇或对象簇，也不写 case failure。
- 联合报告与联合写入在成员行写入之前构造完成；构造/校验失败的 `ValueError` 转为该 case 的 `report_invalid` failure，不阻塞同批其他 case。数据库写入、`ConfigError`、`RunBlocked`、暂停取消仍是 run 级 fatal。
- 批次因 run 级错误上抛时，把已收集的 `failures` 附在异常上；`AttributionJobService.handle` 在异常路径先写候选 `attribution_failure` 再重新抛出，成功报告保持已关联状态。
- 不改变报告 JSON 契约、数据库 schema、失败原因枚举、聚类算法与前端展示。

## Alternatives considered

- 允许联合行保留 `attributed` + category：会违反 `AttributionResult` 的 attributed-without-category 关闭集合，并让「没有成员」的 case 看起来像已归因；拒绝。
- 把所有 0-finding 都归一为 `inconclusive`：会把 Skill 明确给出的 `non_target` 或外部归因 verdict 误标成证据不足；拒绝。
- 把 0 finding 写成一条伪造的成员 finding：会进入成员簇并污染缓存与聚类；拒绝。
- 只在 `handle` 里捕获所有异常并持久化，不区分 fatal：会把数据库写入失败也降级成 case failure；拒绝。
- 让 `run` 在抛出前直接写候选失败：runner 不持有 candidate repository，且会混淆 runner 与 job handler 的持久化职责；改为附在异常上由 handler 落库。

## Consequences

- 联合行现在能表达三种 0-finding 语义；legacy `attributed` 的外部归因会显示为「非该对象问题」并带 warning，而不是让批次阻塞。
- 联合报告构造失败只影响该 case；但成员行写入阶段之后的数据库错误仍是 run 级 fatal，已写入的成员行可能残留，本轮不做补偿事务。
- 批次异常路径只写已分类 failure，不清空旧标注；下一次成功重试仍按既有 `clear_attribution_failures` 清理。
- 统计上同一 0-finding `non_target` 联合 case 会同时计入「非该对象问题」与「未归因到成员」两个口径；本 issue 不改前端口径。
- 受影响文件：`apps/api/app/service/evolution/attribution.py`、`apps/api/app/service/evolution/attribution_jobs.py`、对应 API 测试、[18 §5.2](../../../../plans/fullstack-design/18-multi-member-evolution-target.md) 与 [07 §5.11](../../../../plans/fullstack-design/07-backend-implementation.md)。
