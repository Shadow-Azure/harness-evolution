# Issue #814 成员级归因、聚类与 patch 实现计划

> 实现契约：`.agents/flow/issues/bugfix-edit-patch-member-scope.md`（GitHub #814，flow id `bugfix-115`）；UI 契约：`plans/ui-prototype-v2/harness-evolution.html` 的 member-scope 行为与 `plans/ui-prototype-v2/design-v2.md` §7.1.1。交互问题从 `plans/fullstack-design` 取答案，不询问提出人。

**目标：** 多成员进化对象的三段投影共享同一个成员身份：一个潜在 bad case 对每个相关成员各产出一份归因报告；聚类键包含成员，不同成员不合并，一个 case 可进入多个成员簇；每个轮次只修改簇成员目录，commit 与 UI 写该成员；对象级报告只在无成员可归属时兜底，历史 `member_id=null` 数据只读兼容。

**架构：** 归因 runner 把每个候选展开为 `(candidate, member)` 工作项，复用现有 `AttributionInput`/executor 单成员契约逐成员调用；`bad_case_analysis` 继续记录 case↔probe，新增 run 级 candidate↔probe 关联以支持同一 case 多份报告与聚类读取。聚类在 draft 上带 `member_id`，`probe_clusters` 增加可空 `member_id`（migration 0044），LLM 复核按成员分批/校验只合并同成员草稿。轮次从簇继承成员；`AgentEditPatchSource` 的 prompt、`allowed_paths` 与 commit 消息使用成员子目录。前端按原型第 4/5/6 步展示多报告、成员分组与成员 patch。

**Scope：** `apps/api/app/service/evolution/**`、`apps/api/app/db/**`、`apps/api/alembic/**`、`apps/api/tests/**`、`apps/web/src/pages/evolution/**`、`packages/contracts/**`、`tests/e2e/**`、`plans/**`、`.agents/**`。不改评测平台、run 成员选择、候选关联的对象级语义与历史数据。

## 交互问题的设计答案

| 问题 | 答案来源 | 决定 |
|---|---|---|
| 一个 case 的候选成员如何确定？ | issue #814 + 18 §5.2 | Session 命中成员 ∪ case 自身成员；发现型 case 不借用首成员；无候选才走对象级 |
| 归因报告 shape？ | 18 §5.2 + 现有 `probe_reports.member_id` | 每个成员一份独立报告，带 `member_id`/`probe_object`/分类/结论/置信度；对象级报告 `member_id=null` |
| 归因调用方式？ | 现有 executor 单结论契约 + 成本约束 | 逐成员构造 `AttributionInput` 调用同一 executor；候选成员少；按 `(case, member)` 缓存；必要时后续在同一调用内批量，不阻塞本实现 |
| 多报告如何挂到 run/case？ | 现有 `bad_case_analysis` + candidate pointer | `bad_case_analysis` 记录所有 case↔probe；新增 `evolution_run_candidate_probes` run 级关联（migration），candidate pointer 保留为主报告兼容 |
| 聚类键？ | issue #814 + 07 §5.5.2 | `(member_id, category/root cause)`；对象级为独立桶；同一 case 可进多个成员簇 |
| LLM 复核如何隔离成员？ | 07 §5.5.2 分组/审查层约束 | 按成员分批或在草稿/输出校验中禁止跨成员合并；违反则按成员+类别兜底并记 degraded |
| patch 作用域？ | 18 §5.4 + prototype | 轮次继承簇 `member_id`；`allowed_paths` 只含该成员 `sub_dir`；prompt/commit 写成员；对象级保留并集 |
| 跨成员修复怎么办？ | issue 非目标 | 默认拆成另一个成员簇/轮次；不在同一轮静默合并 |
| 历史兼容？ | 18 §7 + issue | `probe_clusters.member_id`、round 成员可空；旧行按对象级/旧 UI 回退；不重写历史 |
| 评测与分数？ | 18 §5.4 | 仍是整个 run 一个分数；不按成员单独出分 |
| 资源采购？ | 本计划评估 | 不需要；fake provider + 本地 sqlite + 本地浏览器即可 |
| 合并方式？ | 交付规则 | 人合并 PR；不启用 auto-merge |

## Task 1: 归因按成员 fan-out（RED → GREEN）

- [x] 新增 `evolution_run_candidate_probes`（run_id, bad_case_id, probe_id, member_id, unique pair；migration 0044），attribution store 写入/复用/读取。
- [x] 候选成员解析：`PotentialCase` 的 Session 命中成员 + case 自身成员；保持无首成员兜底。
- [x] `AttributionRunner.run` 对每个 `(candidate, member)` 逐成员构造 input/调用/落库；候选 pointer 指向首个成员报告；已存在全部成员报告时跳过。
- [x] `AttributionRunSummary` 增加成员报告数、多成员 case 数；API step-4 投影按 case + reports 返回（或保持行并带 member）。
- [x] 单成员/对象级/历史路径兼容；测试多报告、缓存、重试、对象级兜底。

## Task 2: 聚类成员键

- [x] `ProbeForCluster`/`ClusterDraft` 增加 `member_id`；`list_clusterable_probes` 从新关联读取全部报告及 member。
- [x] `probe_clusters` 增加可空 `member_id`，cluster creation 写入；API/契约 step-5 返回成员。
- [x] 分组/LLM 复核按成员隔离；同一 case 可进多个成员簇；对象级 null 桶。
- [x] 历史 cluster `member_id=null` 读取兼容；测试跨成员不合并、同 case 多簇。

## Task 3: 成员 patch 与 commit

- [x] 轮次/`CandidateTrace` 携带成员；`AgentEditPatchSource` 用成员 `sub_dir` 作 `allowed_paths`，prompt 声明成员。
- [x] patch 文件校验在成员目录内；对象级保留并集；跨成员编辑拒绝/提示。
- [x] `_message_sections` 使用成员写“## 问题”“## 改动”；round payload/contracts 带 member。
- [x] 测试 allowed paths、commit、对象级/历史兼容。

## Task 4: 前端按原型

- [x] 契约：step-4 case reports、step-5 cluster member、step-6 patch member/scope。
- [x] `StepAttribution.vue` 一 case 多报告（rowspan/分组）；`StepClusters.vue` 按成员分组、单成员 chip、0 跨成员簇；`StepIterations.vue` 成员/改动范围/commit。
- [x] 组件测试 + E2E 双成员 fixture；历史 payload 回退。

## Task 5: 文档与验证

- [x] 更新 18 §5.2/§5.4、07 §5.5.2/§5.5.4、`plans/ui-prototype-v2/design-v2.md` §7.1.1（如与实现不一致）。
- [x] Agent Note 记录成员级归因→成员簇→成员 patch 的决策与对象级兜底。
- [x] `pnpm contract:generate`、API/Web/E2E、lint/typecheck/test:gates/verify:flow/verify:docs。
- [ ] 本地跑真实应用冒烟，截图与原型对照写入 PR 描述（不入库）。

## Task 6: PR、检视、烟测、合并

- [ ] PR 标题含 `(#814)`，描述引用 #814 与原型差异；等 CI 全绿。
- [ ] `pr-review` 产出 `plans/2026-12-05-pr<PR>-review.md`；`pr-review-fix` 处理需修复意见。
- [ ] `computer-use-smoke-reporting` 生成 `reports/` HTML（不入库），与原型截图对照，内容和截图放 PR 描述。
- [ ] 人合并 PR；合并后按 flow 规则闭环 #814（必要时 close PR）。

## 本轮已落地的限制

- review 冻结输入仍是 case 级：二次成员报告随 case 一起纳入/移出，不能单独排除；逐报告 review 留后续。
- 历史混合簇 `member_id=null` 仍走对象级并集，不自动拆分；新簇走成员作用域。
- 评测仍是 run 级一个分数，不按成员单独出分。

## 风险与边界

- 归因 fan-out 使每 case 调用数 = 候选成员数；用缓存与候选收敛控制成本，不保证跨成员一次批量。
- 新增 run 级关联表需要 migration；老 run 回退 candidate pointer，聚类仍只看到主报告，符合历史只读口径。
- 聚类 LLM 分组必须硬校验同成员；否则跨成员合并会复发。
- 成员 patch 会拒绝合法的跨成员缓解；按 issue 非目标拆成另一成员簇/轮次。
- 前端历史 payload 缺 `reports[]`/`member` 时必须回退旧行，不空白。
- 评测仍 run 级一个分数，无法判断单成员收益；本 issue 不解决。
- 合并由人执行；不启用 auto-merge。

## 验证基线

```sh
pnpm test:api -- tests/attribution tests/evolution
pnpm test:web -- src/pages/evolution
pnpm contract:check
pnpm test:e2e -- --pattern "multi-member|member-scope"
pnpm verify:flow
pnpm verify:docs
```
