# Agent Note: 多成员归因改为整对象联合分析后按对象拆分

Status: implemented

[English](2026-12-05-joint-member-attribution.en.md) | 中文

## Problem

#814 之后，多成员进化对象的发现型 bad case 按 Session 命中成员 fan-out：每个 `(case, member)` 各自构造 `AttributionInput`、各自调用一次归因 Skill、各自写一份 `probe_reports`。第 4 步因此出现同一 case 多行，每行只看到一个成员的冻结定义与调用证据，平台没有 case 级结论说明“两个成员各自做了什么、谁是主因、谁是被牵连”。生产 run `01M9297ZSHMEHCKZR4WB0AEXG7` 中同一 case 的一份报告成功、一份超时，操作者只能看到报告缺失，无法得到联合判断。

真正的限制不在自定义 Skill 的 prompt：平台共享 `INSTRUCTIONS`、默认 `attribute-badcases/SKILL.md` 与输入都强制 `selected_target` 单一成员。仅升级默认 prompt 不能解决，输入、共享指令与 writer 必须一起改。

## Decision

- 多成员 run 中带 Session 成员命中的 discovery case 做一次联合归因（无命中的 case 保留对象级兜底）：输入携带全部冻结成员（`type:name@version`、`subDir`、定义摘要、成员清单）与 case 证据；`scope="joint"`，`member_id=null`，缓存键覆盖 case + 全部成员身份/版本 + Skill + policy + context。
- Skill 输出 0..N 个 `AttributionFinding`，由证据决定：0 个写 case 级 `unattributed`（`member_id=null`、`outcome="unattributed"`），不进簇；1 个写成员行；N 个写 N 份成员行 + 1 份联合行。self case 仍只归上报成员。
- 联合行的 `report_payload` 保存 `target_scope="joint"`、`findings[]`、`case_summary`/`outcome`；成员行通过 `report_payload.joint_probe_id` 关联联合行（不新增列，因此无迁移）。candidate 的 `probe_id` 指向联合行；成员行有自己的派生缓存键，不争用 `uq_probe_reports_cache_key`。
- 联合行 `attribute_type=null`，聚类只消费有成员归属的成员行；`unattributed` 无成员行，因此天然不进簇。预选阶段无候选的 `scope="object"` 路径保持不变，仍进对象桶。
- 契约 additive/neutral：保留 `selected_target` 与 legacy `--conclusion` writer；新增 `probe-report/v3` findings 与 writer `--findings-json`；旧 v2 prompt/报告继续归一化，v2/v3 缓存键不混用；管理页不增加 schema 选择。
- 默认 `attribute-badcases/SKILL.md` 增加联合分析章节；`local_attribution` 对 joint 输入读取全部成员定义，并把 findings 归一化为 `AttributionResult`。

## Alternatives considered

- **继续 per-member fan-out，只在 UI 增加 case 级汇总**：每个成员仍看不到其他成员的定义与证据，无法回答“谁是主因、谁被牵连”；否决。
- **新增 `probe_reports.parent_probe_id` 列 + migration**：关联更直接，但可选方案 `report_payload.joint_probe_id` 已能满足读取与聚类隔离，避免一次双方言迁移与历史回填；本轮选后者。
- **把联合结论只写进一份报告、由前端展开 findings**：实现最小，但聚类/patch 依赖带 `member_id` 的报告行；没有成员行则多对象 findings 无法进入成员簇。否决。
- **要求自定义 Skill 上传 v3/schema 选择**：违反 additive/neutral 与 v2 兼容硬约束；否决。
- **强制每个 case 必须归因到成员**：`unattributed` 是合法结果，强制会伪造成员报告；否决。

## Consequences

新 run 的多成员 discovery case 只调用一次归因 Skill，报告行数从“候选成员数”变为“1 份联合行 + findings 数”；第 4 步按 case 分组显示联合行并展开逐对象问题，统计卡新增联合/多对象/未归因计数。聚类与 patch 仍按成员隔离；`unattributed` 不进簇。

单成员 run、self case、V1 六步读端点与预选对象级路径保持原语义；旧 v2 报告继续可读。遗留：历史 per-member 报告不重跑、不合并；联合执行失败按 case 记为失败（失败标注与非阻塞由 #117 负责）。

实现：`apps/api/app/service/evolution/{attribution,attribution_contracts,local_attribution,stages}.py`、`attribute-badcases/{SKILL.md,make_probe_report.py}`、`apps/web/src/pages/evolution/components/StepAttribution.vue`；测试见 `apps/api/tests/attribution/test_joint_attribution.py`。
