# 多成员对象级归因报告与存量修复实现计划（#783）

> `.agents/flow/issues/bugfix-object-level-attribution-reports.md` 与 issue #783 是实现契约。交互问题从 `plans/fullstack-design/18-multi-member-evolution-target.md` 取答案，不询问提出人。

**目标：** 多成员 run 的对象级 case 生成 `member_id=null`、`scope=object` 的归因报告并进入聚类；历史首成员兜底指针可通过审计 CLI 清理后重算；列表卡片展示全部成员。

**架构：** `AttributionInput` 增加 object scope（进化对象 id 为 target、全成员 manifest 为版本），`AttributionRunner` 让对象级候选走 `_build_input` 与执行器；报告 manifest/payload 写 `scope=object`，`probe_reports.member_id` 保持 null。`stages.py` 用 manifest scope 识别对象级报告，`RunCard` 从 `targets[]` 渲染全部成员。`AttributionRepairService` 清空候选指针后复用同一 runner 重算，CLI 写审计文件。

## 交互问题的设计答案

| 问题 | 答案来源 | 决定 |
|---|---|---|
| 对象级 case 归因到哪里？ | 18 §5.2 + issue 目标 | 进化对象；`probe_object=evolution_object_id`，版本为全成员清单哈希 |
| 报告如何表达对象级？ | issue 实现内容 + 契约 | `member_id=null` + manifest `scope=object` + payload `targetScope=object` |
| 执行器如何看到全部成员？ | 18 §5.2 | `AttributionInput.object_members` 与 executor target `members` 携带 type/name/version/revision/subDir；local agent prompt 拼接每个成员定义 |
| 对象级失败是否阻塞？ | issue 表述 | 否；记 `OBJECT_LEVEL_ATTRIBUTION_FAILED` 显式 skip，成员级继续 |
| 历史兜底如何识别？ | issue 存量修复 | 候选 `member_id=null`、报告 `member_id=targets[0].member_id`、case 对象非该成员 |
| 是否新建表/迁移？ | issue 允许复用 | 复用 `probe_reports.member_id=null` + manifest scope，无迁移 |
| 资源采购？ | issue 边界 | 不需要；测试用 fake provider 与 SQLite |

## Task 1: 对象级输入与执行器

- [x] `AttributionInput` 增加 `scope/object_members/object_label`，对象级 `definition_key` 使用对象与成员清单哈希。
- [x] `AttributionResult` 可携带成员身份；`build_attribution_report` 写 `targetScope`。
- [x] executor target 增加 `scope/members`；rule 与 stub 引擎保持可用。
- [x] 对象级候选不再在 `_build_input` 前跳过；失败写显式 skip。

## Task 2: 投影与契约

- [x] `AttributionRunSummary`/job observation 区分 `objectLevelAttributed` 与 `objectLevelSkipped`。
- [x] `StepAttributionSummary` 增加两项计数；对象级有报告行 `objectLevel=true` 且保留分类。
- [x] 聚类来源 case 识别 manifest scope，不把 probe_object 当成员。
- [x] `pnpm contract:generate` 更新 OpenAPI 与前端类型。

## Task 3: 存量修复

- [x] `AttributionRunCandidateRepository.clear_probe_links` 事务内清空指针。
- [x] `AttributionRepairService` 识别/清理/重算，幂等且保留合法成员报告。
- [x] `pnpm attribution:repair -- --run <id> [--dry-run]`，dry-run 与审计 JSON。
- [x] API 单测覆盖 dry-run、清理、幂等与合法报告保留。

## Task 4: 前端与原型

- [x] `RunCard` 渲染 `targets[]` 全部成员 chip。
- [x] 第 4 步对象级报告显示“对象级 · 分类”，无报告显示“对象级 · 未归因”；成员分布统计对象级报告。
- [x] 原型对象级 case 生成报告态，更新证据面板。
- [x] Web 组件测试覆盖多成员卡片与对象级报告。

## Task 5: 文档与验证

- [x] 新 Agent Note：`2026-12-04-object-level-attribution-reports`。
- [x] 更新设计文档 18 §5.2/§6.4。
- [x] 真实浏览器 E2E：对象级报告、聚类来源、列表双成员、修复后重跑。
- [x] 全量门禁、PR、检视、冒烟测试；CI 等待远端触发。
