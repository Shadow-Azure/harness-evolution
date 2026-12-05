# Agent Note: 成员级归因报告、成员簇与成员 patch

Status: implemented

[English](2026-12-05-member-scope-attribution-clustering-patch.en.md) | 中文

## Problem

多成员进化对象的生产 run `01M9004SE7E4ZNS1SA1RV5K6M2` 暴露出三段身份不一致：第 4 步每个 bad case 只有一份归因报告、只落到一个成员或对象级；第 5 步的簇可以同时含 `code-generator` 与 `codespec-subagent-driven-development` 的来源报告；第 6 步 patch 取全部成员目录的并集，commit 以首成员命名。提出人预期的是：一个 bad case 可以同时归因到多个成员、每个成员各有一份报告；不同成员的问题不聚成一类；patch 只修改该簇的成员。

旧模型不是数据损坏：`probe_reports.member_id` 与 manifest 已能表达成员，但归因 runner 只构造一个 input、候选只有一个 `probe_id` 指针，聚类键不含成员，patch 也不知道簇成员。

## Decision

- 归因按候选成员 fan-out：self case 只归上报成员；发现型 case 按该 Session 命中的成员逐成员生成独立报告（`member_id`/`probe_object`/分类/结论/置信度/缓存键）。对象级报告只在候选集合为空时兜底；单成员 run 保持唯一成员兼容路径。
- 新增 run 级 `evolution_run_candidate_probes` 关联记录全部报告；`evolution_run_candidates.probe_id` 只写首个报告，不再被后续成员覆盖。第 4 步从关联读取全部报告并按 case 分组。
- 聚类键加入成员：draft/簇带 `member_id`；LLM 审查校验禁止跨成员合并，超限分批也按 `(type, member)`；降级桶同样按成员。`probe_clusters.member_id` 持久化（migration 0044）。
- patch 继承簇成员：`CandidateTrace.member` 由簇成员解析，`allowed_paths` 只含该成员 `sub_dir`，prompt 与 commit 写该成员；对象级保留并集兜底；跨成员修改拆成不同成员簇/轮次。
- 前端按原型：第 4 步 case rowspan 多报告、第 5 步成员分组单成员簇、第 6 步成员作用域与改动范围。
- 历史 `member_id=null` 不重写；历史混合簇仍按对象级并集渲染。

## Alternatives considered

- **保持对象级 patch，只改 UI 标签**：不能解决 patch 同时改两个成员、commit 归属错误与评测无法按成员解释的问题；否决。
- **只做成员簇与成员 patch，不做归因 fan-out**：簇仍只能看到每个 case 的第一份报告，无法表达“一个 case 属于多个成员”；否决。
- **改 executor 一次返回多成员结论**：需要改 executor 请求/响应契约、Skill 提示词与报告 schema；本轮用逐成员单结论调用，保持契约稳定，成本是 N 次调用；留作后续优化。
- **迁移 `evolution_attribution_inputs` 主键到每报告**：能让 review 逐报告冻结，但涉及 review UI 与历史兼容；本轮 review 输入保持 case 级，二次成员报告通过 run 关联进入聚类，step 4 仍展示全部报告；逐报告 review 留作后续。
- **给簇/轮次增加独立 `member_id` 列**：簇已有 migration 0044；round 通过簇继承，不重复存储。

## Consequences

新 run 的发现型 case 会按 Session 命中成员产出多份报告，step 4 行数增加；同一 case 可进入多个成员簇，step 5/6 的簇数与轮次数可能增加。归因调用数随候选成员数增长，单成员/历史缓存键与路径保持不变。

本轮如实保留两个限制：review 冻结输入仍是 case 级（二次报告不能单独排除，只能随 case 一起纳入/移出）；历史混合簇没有成员，仍走对象级并集 patch，不会自动拆分。评测仍是整个 run 一个分数，不按成员单独出分。

实现：`apps/api/app/service/evolution/{attribution,cluster,cluster_llm,prepare,patch_source,git_candidate,stages}.py`、`apps/api/alembic/versions/0044_run_candidate_probes_member.py`、`apps/web/src/pages/evolution/components/{StepAttribution,StepClusters,StepIterations}.vue`；测试见 `apps/api/tests/attribution/test_object_level_attribution.py`、`tests/evolution/test_cluster_attribution_drafts.py`、`apps/api/tests/test_agent_edit_source.py`。
