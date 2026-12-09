# Agent Note: 多成员归因一律无条件整对象联合

Status: implemented

[English](2026-12-08-unconditional-joint-attribution.en.md) | 中文

## Problem

[多成员归因改为整对象联合分析后按对象拆分](2026-12-05-joint-member-attribution.md)落地后仍保留三条"平台预先决定归属"的规则：`_candidate_scope` 把声明对象命中冻结成员的 case 短路到 member——self case 的上报对象必然是成员之一，于是全部 self case 在归因前被绑定到上报成员，输入 `object_members=()`，Skill 物理上看不到其他成员的定义与证据，跨成员根因（如 agent 上报的 self case 真实根因在其调用的 skill 成员）结构性不可见；discovery case 声明对象恰好是成员名时同样被预绑定；joint 只对多成员 run 中带 Session 成员命中的 discovery case 开放，BindingBatch 与无命中的 case 落 object 级兜底。无命中分支在正常数据里不可达：候选只会从至少出场过一个冻结成员的关联 Session 产生（`potential.py` 的 `associated_sessions_from` 只收有成员事件的 Session，`run.stats.sessionRows[].members` 必然非空），无命中只剩历史快照缺失、成员名漂移、BindingBatch、stats 结构异常四类数据形态场景——为它保留 object 兜底，等于把携带最强线索（上报成员）的 case 放进最粗粒度的对象桶。

## Decision

- 路由无条件化：`_candidate_scope` 只看冻结成员数——`<= 1` 返回 `member`，其余一律 `joint`；self 与 discovery 同规则，BindingBatch 多成员同样 joint，每个 case 恰好执行一次 Skill 调用、输入携带全部冻结成员。本决策显式修订拆分 Note 中 "self case 仍只归上报成员" 的约定。
- 上报成员与 Session 命中降级为提示：候选阶段继续按声明对象写 `candidate.member_id`，但仅作为 `reported_by` 随 joint 输入下发（from_bad_cases 保留 reporter）；`hit_members` 由 `run.stats.sessionRows` 装配（BindingBatch 无 Session 快照，提示恒空）；两者都不构成输出白名单，Skill 可归因到冻结集合内任意成员，0/1/N 个 finding 均为合法结果。
- 单成员字节兼容的机制保障：`AttributionExecutionManifest.snapshot()` 把 `reported_by`/`hit_members` 计入空值 omit，且 `scope == "member"` 时无条件 omit——提示字段永不进入单成员 manifest 与缓存键，字节逐位不变；`input_badcase.json` 的 `selected_target` 仅在 `scope == "joint"` 时写 `reportedBy`/`hitMembers` 键，member 归档的 `local_input_hash` 不动。
- object 通道退场、读路径保留：object scope 不再产生新报告（`_build_input` 显式拒绝 object 分支，`object_cases` 通道与 object 死代码移除）；历史 object 报告保持可读、对象桶继续服务旧数据，`OBJECT_LEVEL_ATTRIBUTION_FAILED` 常量为历史读端保留，第 3 步 `object_level` 退役为报告驱动——仅当 case 关联报告含 object scope 报告才为 true。
- BindingBatch 完成判定与补跑分工：worker 经 `latest_candidate_reports` 判完成——多成员条件按进化对象身份查询（对象名=对象 id、`member_id=null`、object version=成员清单 hash），联合行由 runner 最后写、即完成标记，缺失则整 case 重进 pending；runner 对 batch 保持无 run 级 dedup、整 case 补跑一次，1+N 行由一次执行写、按 generation+cache key upsert 幂等收敛（崩溃残留的部分行被整体重跑覆盖）。
- 成员清单 hash 同源：`MatchTarget` 增加 `sub_dir`，使 worker 侧 `object_scope_version`（potential.py）与 runner 侧 `_object_scope_version`（attribution.py）对同一成员清单（type/name/version/revision/subDir）算出同一个 object version——batch 快照此前不带 `sub_dir`，两边 hash 必然漂移，worker 永远查不到已完成的 joint 行、整 case 永远 pending。
- 缓存键一次性变化清单（预期，不回填）：discovery 的 joint 键因 manifest/archive 带提示字段而变化；self case 额外从 member 键变为 joint 键。#829 时代的 discovery 联合报告与全部历史 self 报告不再被新 run 复用（各一次缓存 miss），属预期行为，后续排查不要当成回归。
- 平台共享 `INSTRUCTIONS` 与默认 `attribute-badcases/SKILL.md` 同步改为 self 与 discovery 同为联合分析、0/1/N 均合法、上报成员与 Session 命中只是可优先验证的提示；legacy `--conclusion` 单报告路径与 v2 归一化不动。

## Alternatives considered

- **保留 self 预绑定（维持拆分 Note 的非目标）**：跨成员根因在 member-scope 输入下结构性不可见，这条信息通道不该按 bad case 类型关闭；否决。
- **保留命中门槛与 object 兜底（条件 joint）**：无命中分支在健康数据里不可达，只为四类数据形态场景保留兜底，会把携带上报成员线索的 case 放进最粗对象桶；否决。
- **提示字段也进 member scope 的 manifest（省掉 scope 分支的 omit 逻辑）**：会逐字节改变单成员缓存键，违反单成员兼容硬约束；改为 member scope 无条件 omit；否决。
- **把历史 joint/self 报告重映射到新键**：历史报告原位可读，为省各一次缓存 miss 重写报告身份，复杂度大于收益；否决。
- **runner 从 junction 表判 batch 完成**：batch 的 `linked` 恒为空（run 级 dedup 关闭），worker 已拥有 claim 生命周期；"worker 判完成、runner 写幂等"避免两处记账漂移；否决。

## Consequences

新多成员 run 的每个 case 只有一次联合执行：第 3/4 步 self 行显示联合形态（联合行展开逐对象问题或未归因行），统计卡 `joint_cases`/`unattributed_cases` 口径含 self；聚类只消费有成员归属的 findings 行，unattributed 不进簇，patch 允许范围仍按 findings 成员的 `subDir`。历史 member/object 报告在第 3/4 步与对象桶保持原样可读；尚未跑到第 4 步的历史 run 在第 3 步临时显示非对象级口径，字段契约已标注退役。历史 attribution job（联合口径键引入前的 result）的 observation 没有 `jointCases`/`unattributedCases`，API 把缺键还原为 0、与真实零值同形，运行面板按「键缺失或报告单位与联合口径五键（reports/memberReports/jointCases/multiObjectCases/unattributedCases）全零」隐藏「联合归因/未归因」两个运行指标，统计卡仍按行计数回退。

测试口径：本仓库 Windows 主机上 `tests/attribution` 5 个文件的 24 个用例与 `typecheck:api` 的 12 个 attr-defined 误报为预存环境噪声（T1-T6 各任务经 git stash 基线复核确认与本次改动无关），本地跑不绿时以 CI 为准。

实现：`apps/api/app/service/evolution/{attribution,attribution_contracts,local_attribution,potential,binding_worker,stages}.py`、`attribute-badcases/SKILL.md`、`packages/contracts`（`reportedBy`/`hitMembers` 契约与 OpenAPI 重生成）、`apps/web/src/pages/evolution/components/{StepPotential,StepAttribution}.vue`；测试见 `apps/api/tests/attribution/`（`test_unconditional_joint.py`、`test_joint_attribution.py`、`test_object_level_attribution.py`、`test_binding_retries.py`）与 `apps/api/tests/attribution_jobs/test_joint_observation.py`。
