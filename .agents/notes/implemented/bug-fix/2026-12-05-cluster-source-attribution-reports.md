# Agent Note: 聚类来源行按归因报告投影

Status: implemented

[English](2026-12-05-cluster-source-attribution-reports.en.md) | 中文

## Problem

`StepClusterCase` / `_cluster_cases()` 把簇成员投影成 bad case，但写侧早已按归因报告聚类：`probe_cluster_probes.probe_id` 指向 `probe_reports.probe_id`。结果报告 ID、问题描述、分类、置信度、Session 与报告时间在读模型层被丢掉。生产 run `01M9004SE7E4ZNS1SA1RV5K6M2` 的 `steps/attribution` 有 4 条带 `attributionId` 的报告，`steps/clusters` 却只返回 4 条 bad-case 行；第 5/6 步仍写「来源 bad case」，历史 V2 run 也受同一投影影响。#786 只交付了原型与设计说明，生产实现由本变更补齐。

## Decision

- `StepClusterCase` 增加可选 `attributionId` / `reportRevision` / `sessionId` / `reportCategory` / `reportConclusion` / `reportDescription` / `reportConfidence` / `reportAt`。`reportAt` 取 `probe_reports.analyzed_at or created_at`，不用可被缓存复用刷新的 `updated_at`。
- `_cluster_cases()` 的 V2 路径改为按簇链接的 `probe_id` 迭代：一条报告一行，成员、对象级、分类与描述都来自该报告；仅当报告缺失且候选存在时回退为原来的 bad-case 行；legacy V1 路径保持按 bad case 去重不变；历史 V2 run 读取时直接回放，不重新 prepare。
- 前端第 5/6 步共用 `StepCaseTable`：报告行显示归因报告 / 归因问题描述 / 进化对象 · 成员 / 分类 / 来源 bad case / 报告时间；报告 ID 深链带 `at` 与 `revision`，来源 bad case 走问题描述（`tab=desc`），Session 直接用行内 `sessionId`，不再从第 4 步反查。只要该表没有报告行（legacy V1），就保留旧 7 列 bad-case 表；报告缺失的回退行在报告列显示「—」。
- 计数口径：`caseCount` / `cases.length` 是报告行数，用于卡片头「报告 ×N」与统计条「来源归因报告」；severity 的 `reportCount` 仍是 distinct `bad_case_id`，两者不互相替代。`StepFinalChange.reportCount` 随之成为真实报告数。
- 同步更新 05 §3.6、06 §5.4/§5.10、08 §10.3/§11、02 F12、07 的读数口径；不新增表、不改聚类算法、落库结构、severity 或历史快照。

## Alternatives considered

- **新建「问题报告」实体或表**：簇成员已经由 `probe_cluster_probes` 指向 `probe_reports`，再建实体只会复制关系。拒绝。
- **新建 `evolution_cluster_cases` 表**：`probe_cluster_probes` 就是簇 ↔ 报告关系，且 `UNIQUE(probe_cluster_id, probe_id)` 已保证幂等。拒绝。
- **保留 bad-case 行，让前端再用 `probe_id` 反查报告**：会把同一投影复制到两个客户端，且一个 case 多报告时无法表达行粒度；Session 还要再读第 4 步。拒绝。
- **历史 run 重新 prepare 以写入报告行**：读侧 join 已足够，重跑会改变快照与已确认的聚类结果。拒绝。
- **把 `caseCount` 改名为 `reportCount`**：会扩大契约变更面，且严重度已有同名概念；保留字段名并在文档锁定新语义。拒绝。
- **为报告行另开预览端点**：`steps/clusters` / `steps/iteration` 已是唯一事实源，复制入口会让两个页面漂移。拒绝。

## Consequences

- 一个簇的行数可能大于 distinct bad case 数；severity 仍按 distinct `bad_case_id`，统计条与严重度卡片会出现合理的口径差。
- 报告缺失的 V2 行仍保留来源链接，但报告列为空；legacy V1 run 继续显示旧表，不会把 V1 probe 伪装成 V2 report。
- `StepClusterCase` 与 OpenAPI 生成类型需要重新生成；payload 变大，但无数据库迁移、无新表。
- 簇行读取的是 live 报告：报告被重算后 revision 可能与第 4 步快照不同；深链仍优先打开快照，只有 live 已变且无快照时才回退失败。这是读取侧复用的代价，若要严格冻结需另做快照覆盖。
- 报告分类为 `error|prompt|model|flow|context` 之外的历史脏值按 `null` 处理，避免整个步骤被一条脏报告打 500。
