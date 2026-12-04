# Agent Note: 多成员对象级归因报告与存量修复

Status: implemented

[English](2026-12-04-object-level-attribution-reports.en.md) | 中文

## Problem

PR #777 把多成员 run 的对象级潜在 case 从“首成员兜底”改成显式跳过，消除了错误成员归因，但没有产出任何结论：第 4 步全部是 `OBJECT_LEVEL_UNATTRIBUTED`，第 5 步没有可聚类来源。旧 run 里已持久化的首成员兜底报告也没有修复路径，页面继续显示错误归属。运行列表卡片只读取 `run.target`，多成员 run 仍只展示一个成员。

## Decision

- 归因执行器新增 object scope。`AttributionInput` 以进化对象 id 为 `probe_object`、以全部成员清单的规范哈希为版本，携带每个成员的 `type:name@version`、`subDir`、冻结 revision 与定义摘要；报告 manifest 与 payload 写 `scope=object`，`probe_reports.member_id` 保持 null，`evolution_object_id` 记录对象归属。
- 对象级结论写入同一张 `probe_reports`，`StepAttributionRow.objectLevel=true` 且保留分类、结论、置信度与描述；聚类消费同一报告。执行器若返回可匹配成员的报告，则按成员落库并把报告标为成员级。
- 对象级报告失败只记录 `OBJECT_LEVEL_ATTRIBUTION_FAILED` 的显式 skip，不阻塞同批成员级报告；证据不可用的既有 skip 语义不变。
- 新增 `pnpm attribution:repair -- --run <id> [--dry-run]`：只处理多成员 run，识别候选 `member_id=null`、报告 `member_id` 等于首成员且 case 对象不是该成员的历史兜底指针，事务内清空候选 `probe_id` 后重跑归因；报告正文不直接修改。CLI 把 run、清理条数、报告 id、执行者写入 `data_dir/attribution_repair/` 审计文件。
- `RunCard` 用 `run.targets[]` 渲染全部成员 chip；缓存键为对象 scope 追加 `evolution_object_id + "object"`，历史成员级键保持不变。

## Alternatives considered

- **继续显式跳过**：无法满足“对象级 case 有报告并进入聚类”，也保留了对象级结论的空白；否决。
- **把对象级 case 归到首成员**：重新引入本 issue 要消除的错误归属；否决。
- **为每个成员 fan-out 一条报告**：现有候选只有一个 probe 指针，需要额外建模；本 issue 只要求一条对象级结论，不采用。
- **直接改写历史报告正文**：不可审计且会丢失原始证据；改为清空候选指针后重算，旧报告仍可读。

## Consequences

多成员 run 的对象级 case 现在会生成 `member_id=null`、`scope=object` 的报告，并按分类参与聚类；第 4 步显示「对象级 · 分类」，第 5/6 步不把 case 自身对象当成员。修复 CLI 默认 dry-run，单 run 验收，不批量改写历史数据。代价是对象级输入需要读取全部成员定义，执行成本随成员数增长；对象级结论的成员定位依赖执行器输出可核验的成员身份。评测平台提交失败仍是独立错误链，本变更不处理。

实现与测试：`apps/api/tests/attribution/test_object_level_attribution.py`、`apps/api/tests/attribution/test_attribution_repair.py`、`apps/web/src/pages/evolution/components/StepContent.test.ts`、`apps/web/src/pages/evolution/components/RunCard.test.ts`、`tests/e2e/issue-783-object-level-attribution.test.mjs`；设计依据 `plans/fullstack-design/18-multi-member-evolution-target.md` §5.2/§6.4。
