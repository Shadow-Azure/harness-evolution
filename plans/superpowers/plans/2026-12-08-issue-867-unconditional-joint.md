# Issue #867 多成员归因一律无条件整对象联合实现计划

> **For agentic workers:** this plan follows the superpowers task-by-task style; the linked issue `.agents/flow/issues/bugfix-unconditional-joint-attribution.md`（GitHub #867，flow id `bugfix-129`）is the implementation contract. Every interactive question is answered from `plans/fullstack-design`, not by asking the user.

**目标：** 多成员（`len(targets) >= 2`）进化对象的归因不再由平台预决定成员归属：`_candidate_scope` 的三条短路规则（`_target_for` 预绑定、`bad_case_type == "discovery"` 限制、`_session_hit_targets` 命中门槛）全部删除，self 与 discovery 同规则走一次无条件联合执行（`scope="joint"`、`object_members=全部冻结成员`），BindingBatch 同样 joint；上报成员（`candidate.member_id`）与 Session 命中（`hit_members`）降级为随输入下发的提示（hint, not whitelist）；object scope 不再产生新报告；单成员 run/batch 保持 member 路径与缓存键逐字节兼容；第 3/4 步投影、统计与前端展示同步，self 纳入联合口径。

**架构：** 路由收敛在 `attribution.py` 的 `_candidate_scope`（L1020-1044）：`<= 1` 个冻结成员返回 `member`，其余一律 `joint`；`_candidate_targets`（L1047-1069）对多成员返回全部成员，`_member_target`（L978-994）只保留 `targets[0] if len(targets) == 1` 单成员回退；`_session_hit_targets`（L997-1017）降级为提示装配函数（batch 无 Session 快照时提示为空，不阻断 joint）。`_build_input`（L2394-2516）的 object/joint 共享分支保留 joint、object 死代码与 `object_cases` 通道移除，member 分支只剩单成员 run。提示经 `AttributionInput`（L203-250）新字段进 `AttributionExecutionManifest`（`attribution_contracts.py` L163-204，member scope 恒 omit 保证键稳定）与 `input_badcase.json` 的 `selected_target`（`local_attribution.py` L482-500，仅 joint scope 写入）；缓存键结构不变，joint 键哈希内容一次性变化（self 额外从 member 键变 joint 键），均不回填。BindingBatch 的整组补跑语义落在 `latest_candidate_reports`（`potential.py` L841-866）：多成员批次的 joint case 以进化对象身份（`member_id=null`）判完成，缺整组则整个 case 补跑一次。第 3/4 步投影与统计由 scope 驱动自动纳入 self（`stages.py` L907-963、L1443-1607），前端 `StepAttribution.vue`/`StepPotential.vue` 已有联合行渲染，只需语义文案与旧行兼容测试。

**Scope：** `apps/api/app/service/evolution/**`、`apps/api/app/third_party_api/**`、`apps/api/app/api/**`、`apps/api/app/db/**`、`apps/api/tests/**`、`apps/web/src/pages/evolution/**`、`packages/contracts/**`、`tests/e2e/**`、`plans/**`、`.agents/**`、`attribute-badcases/**`、`docs/**`（与 issue scope 一致）。不做：新数据库迁移、历史 run 重跑/回填、报告 schema v3 与联合缓存键结构变更、聚类算法与 patch 允许范围变更、自定义 Skill 强制升级、生产数据/截图/凭据入库。

## 全局约束

- 段落一行到底；每个非平凡变更在同一 PR 内新增或更新 Agent Note（中英成对），改文档侧后跑 `pnpm record:i18n`。
- 跨端字段变化先改契约：`packages/contracts` 是唯一来源；`openapi.json` 与生成类型禁止手改，改接口后 `pnpm contract:generate`。
- 提交与 PR 标题含 `(#867)`；代码改动挂在 flow issue `bugfix-129` 下（`status: ready → in-progress`）。
- 命令一律用仓库命令；worktree 未配全局 pnpm，调用方式为 `node C:\Users\zhang\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs <cmd>`。
- TDD：每个行为改动手先写失败测试（RED），实现转绿（GREEN），测试与实现不同任务混做。
- 单成员 run/batch 的 member 路径与缓存键字节兼容是硬约束：任何提示字段不得进入 member scope 的 manifest 快照与 input_badcase.json 字节。

## 决策与答案表

| 问题 | 答案来源 | 决定 |
|---|---|---|
| 多成员场景 self 与 discovery 是否同规则？ | [18 §5.2](../../../plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因) + issue「实现内容 1」 | 一律无条件 joint：删除 `_target_for` 预绑定（attribution.py L1034）、`bad_case_type == "discovery"` 条件（L1040）与 `_session_hit_targets` 门槛（L1041），docstring 同步「多成员一律联合、self 与 discovery 同规则」 |
| 上报成员与 Session 命中是什么角色？ | issue「背景/目标」+ [18 §5.2](../../../plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因) | 都是提示（hint, not whitelist）：候选阶段 `potential.py` L1207/L1288 继续按声明对象写 `candidate.member_id`，但只随 joint 输入下发为 `reported_by`；`hit_members` 由 `_session_hit_targets` 装配（batch 为空）；两者不构成输出白名单，Skill 可归到冻结集合内任意成员或 0 |
| 提示字段落在哪、缓存键怎么处理？ | [07 §5.13](../../../plans/fullstack-design/07-backend-implementation.md#513-归因生成与缓存serviceevolutionattributionpy) + `attribution_contracts.py` `snapshot()`（L188-204） | `AttributionInput` 新增 `reported_by: str | None = None`、`hit_members: tuple[str, ...] = ()`；`AttributionExecutionManifest` 新增同义可空字段且 member scope（含空值）恒 omit，member 键逐字节不变；joint manifest 带提示 → joint 键一次性变化（self 另有 member→joint 的 scope 变化），属预期，不回填（issue「依赖与交付边界」） |
| input_badcase.json 怎么带提示？ | `local_attribution.py` L482-517 + issue「实现内容 2」 | `selected_target` 仅在 `item.scope == "joint"` 时增加 `reportedBy` 与 `hitMembers` 键（member scope 字节不变）；注意 runner 在 `prepare_input`（attribution.py L1963）之后才查缓存（L2005），archive 内容经 `local_input_hash` 进 manifest（L325），故 joint 键变化与本条一致、member 键不变 |
| object scope 的命运？ | issue「目标/实现内容 1」+ [18 §5.2](../../../plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因) | 不再产生 `scope="object"` 新报告：`object_cases` 通道（attribution.py L1422）与 object 分支死代码移除；读路径保留——`_report_scope`（stages.py L1309-1320）与 `_is_object_level_report`（L1323-1327）继续服务历史行，对象桶只读 |
| 单成员 run/batch 怎么办？ | issue「目标/非目标」+ attribution.py L978-994、L2420-2436 | member 路径与缓存键字节兼容：`_member_target` 只保留 `targets[0] if len(targets) == 1`，不再被多成员路径消费；单成员 batch 仍 member（`_batch_targets` L909-944 兜底单成员） |
| 无 Session 命中的多成员 case？ | issue「背景」（候选只出自有成员事件的 Session，`potential.py` `associated_sessions_from` L956-1046 只收有成员事件的 Session） | 仍 joint，`hit_members` 提示为空；`run.stats.sessionRows` 缺失、成员名漂移、stats 结构异常都不阻断、不落 object 报告 |
| BindingBatch 不读 `linked_probe_ids` 的缺口？ | [07 §5.13.1](../../../plans/fullstack-design/07-backend-implementation.md#5131-对象绑定skill-包与后台批次) + binding_worker.py L282-328 + attribution.py L1356-1363 | runner 对 batch 的 `linked_reports`/`linked` 恒为空（dedup 关闭），完成判定在 worker：`latest_candidate_reports` 按 `target_for_case`（potential.py L833-838）逐成员查，joint 行落在进化对象身份（`member_id=null`）下查不到——补齐：多成员批次对 joint case 改按对象身份查 `member_id=null` 报告；缺整组则 worker 继续把该 case 列为 pending，runner 对 batch 整 case 补跑一次（联合一次执行写全 1+N 行，upsert 幂等） |
| 联合输出契约？ | [18 §5.2](../../../plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因) + Agent Note `2026-12-05-joint-member-attribution` | 沿用 #829/#121：`probe-report/v3`、`target_scope="joint"`、0..N findings + case 级结论；0 写 `outcome="unattributed"`（`member_id=null`，不进簇）、1 写成员行、N 写 N 份成员行 + 联合行（`report_payload.joint_probe_id` 关联，无迁移）；`_finding_target`（L1124-1138）与 `joint_member_cache_key`（L1119-1121）不动 |
| 第 3 步展示口径？ | [18 §6.4](../../../plans/fullstack-design/18-multi-member-evolution-target.md#64-run-详情) + stages.py L1223-1249 | 多成员 run 的所有行显示联合口径：`object_level`（L1242-1244）退役为仅历史 run 展示——仅当该 case 关联的报告里有 object scope 报告（`_is_object_level_report`，facts 已在 `_facts` L690-697 统一加载）才为 true，否则多成员行一律 false；`member_id` 保留并改标注为「上报成员（提示）」；`hit_members` 照旧 |
| 第 4 步投影、聚类与统计？ | [18 §5.4/§6.4](../../../plans/fullstack-design/18-multi-member-evolution-target.md#64-run-详情) + stages.py L907-963、L1443-1607 | self case 按 joint 行展开（联合行 + 逐对象 findings 行，或未归因行），与 discovery 无差别（投影按 `_report_scope == "joint"` 驱动，路由改后自动生效，测试锁定）；`joint_cases`/`unattributed_cases`/`multi_object_cases`（L929-931）与 `AttributionRunSummary`（attribution.py L813-815）及 job observation（attribution_jobs.py L304-306、L434-436、L642-644）把 self 纳入；聚类只消费有成员归属的 findings 行，unattributed 不进簇，patch 允许范围仍按 findings 成员 `subDir` |
| 数据库是否迁移？ | [06 §4.2/§5.8](../../../plans/fullstack-design/06-database-design.md#42-bad_case_analysis--probe_reports--多归因与缓存v2) + issue「依赖与交付边界」 | 无新迁移：#829 的联合行/findings/`joint_probe_id` 机制已存在；self 缓存键从 member 键变 joint 键属预期，不做兼容回填 |
| INSTRUCTIONS 与默认 SKILL.md？ | issue「实现内容 2」+ `local_attribution.py` L84-109 + `attribute-badcases/SKILL.md` L384 | INSTRUCTIONS 删 "A self case keeps the reporting member"（L93-94），改为「self 与 discovery 一样基于全部成员定义与案例证据联合分析，0/1/N 均合法；上报成员与 Session 命中只是提示」；SKILL.md 步骤 4.7（L382-404）self 改联合分析并保留「上报成员提示可优先验证」；additive/neutral 保持：legacy `--conclusion` 单报告路径与 v2 归一化不动，`make_probe_report.py` 无 schema 变化（v3 `--findings-json`/`--case-summary` 已支持） |
| 文档修订范围？ | issue「设计依据/实施步骤 4」 | 合并后修订 [18 §5.2](../../../plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因)（L238「self case 只归上报成员」、L240 末句「self case 仍只归上报成员」）与 §6.4 的第 3 步对象级表述；新增 Agent Note（中英三件套）并 `pnpm record:i18n` |
| 资源与合并方式？ | 交付规则 + issue「实施步骤 5」 | fake provider + 本地 SQLite + 本地浏览器；E2E 断言一次执行、逐对象问题、self 与 discovery 同构；浏览器截图对照不入库；人合并 PR，不启用 auto-merge |

### Task 1: 失败测试先行（RED）

**目标：** 用测试锁定目标行为，全部先红：self joint 0/1/N、discovery 声明对象为成员名仍 joint、无命中仍 joint、BindingBatch 双成员 joint、单成员字节兼容。

**Files:** Modify `apps/api/tests/attribution/test_object_level_attribution.py`、`apps/api/tests/attribution/test_joint_attribution.py`、`apps/api/tests/attribution/test_binding_retries.py`（或新增 `apps/api/tests/attribution/test_unconditional_joint.py` 复用两文件既有 harness）。

- [x] 在 `test_joint_attribution.py` 扩展：`MEMBER_CASE_ID`（self，fixture `_runner_cases` L292-298 带 `member_id=MEMBER_ONE_ID`）在双成员 run 下 `scope == "joint"`、`object_members == {MEMBER_ONE_ID, MEMBER_TWO_ID}`、恰好一次执行；参数化 0/1/N findings 分别落库为 1 份未归因联合行、1 份成员行、2 份成员行 + 1 份联合行（对齐 discovery 用例 L214-270 的断言形状）。其余新行为测试落新增的 `test_unconditional_joint.py`（复用 test_object_level harness）。
- [x] 新增：self case 的 `AttributionInput.reported_by == MEMBER_ONE_ID`、`hit_members` 来自 `run.stats.sessionRows`；无 `sessionRows`/成员名漂移时仍 joint 且提示为空、不落 object 报告。
- [x] 新增：discovery case 声明对象为成员名（`object_name=MEMBER_ONE_NAME`）仍 joint，不被 `_target_for` 预绑定；`required_keys` 语义经 `linked_probe_reports` 断言完成键 `(case, None)`（joint 成员行的 junction 键 `(case, member_id)` 属拆分行的链接记录，非完成键）。
- [x] 新增：BindingBatch 双成员（`BindingBatch(targets=(..., ...))`）走 joint 且一次执行；单成员 batch 保持 member；batch retry 对已完成的 joint case（对象身份 `member_id=null` 报告存在）不再重复执行、缺整组时整 case 补跑（`latest_candidate_reports` 直接断言 + runner 幂等 upsert）。
- [x] 新增：单成员 run 的 self 缓存键与改造前逐字节一致（manifest snapshot 不含新提示字段 + 缓存往返复用断言）；单成员 `latestReportsOnly` prefetch 路径行为不变（含历史报告种子直连 prefetch 分支的测试）。
- [x] 验证命令（此时 RED）：`test:api -- tests/attribution`（RED 证据：27 个新行为测试失败，未受影响用例保持绿）

### Task 2: 路由与 `_build_input`（GREEN，attribution.py）

**目标：** 多成员一律 joint 的路由落地，object 新报告通道退场，输入带提示位（字段定义在 Task 3 契约，本任务先接 `reported_by`/`hit_members` 数据来源）。

**Files:** Modify `apps/api/app/service/evolution/attribution.py`。

- [x] 重写 `_candidate_scope`（L1020-1044）：`len(_batch_targets(run)) <= 1` → `member`，其余 → `joint`；删除 `_target_for` 短路、discovery 条件与 `_session_hit_targets` 门槛；docstring 改「多成员一律联合、self 与 discovery 同规则；上报成员与 Session 命中只是提示」。
- [x] `_candidate_targets`（L1047-1069）实况为零调用方死代码，直接删除（偏离计划"重写"，以仓库实况为准）；`_member_target` 删除 `_target_for` 调用与 `candidate` 形参、只保留单成员回退；`_resolve_target`/`_target_for` 已删除（`_finding_target` 保留，供 findings 解析）。
- [x] `_session_hit_targets` 降级为提示装配：不再参与路由，返回值供 `hit_members` 输入装配；batch 恒空保留。
- [x] `required_keys` 与 work item 循环按 joint 键 `(bad_case_id, None)` 判断整组完成（scope 非 member 即走该键）；`object_cases` 通道与 `object_level_cases` 的 object 分支删除、只保留 joint；`OBJECT_LEVEL_ATTRIBUTION_FAILED` skip 路径（`case_failure` 的 object 分支）随 object 死代码移除（常量保留供历史读端）。
- [x] `_build_input`：object 显式拒绝（LookupError）；member 分支保持 `object_members=()` 且两提示字段置空；joint 分支新增 `reported_by=candidate.member_id`、`hit_members=_session_hit_targets(...)` 名称元组。
- [x] 核对 `latestReportsOnly` prefetch 的 `not non_member` 门：多成员 run 恒走逐 case joint 缓存查找，prefetch 仅服务单成员，测试锁定单成员路径不变。
- [x] 验证命令：`test:api -- tests/attribution tests/attribution_jobs`（逐文件 GREEN；4 个 Windows 平台预存失败文件经 git stash 基线复核确认与本次改动无关）

### Task 3: 提示字段契约、INSTRUCTIONS 与默认 SKILL.md（GREEN）

**目标：** 提示字段进入输入契约与 Skill 指令；契约先行，OpenAPI 重生成。

**Files:** Modify `apps/api/app/service/evolution/attribution_contracts.py`、`apps/api/app/service/evolution/local_attribution.py`、`apps/api/app/service/evolution/stages.py`（仅 StepPotentialRow docstring）、`attribute-badcases/SKILL.md`、`packages/contracts/openapi.json`（生成）；Run `pnpm contract:generate`。

- [x] `AttributionExecutionManifest` 新增 `reported_by: str | None = None`、`hit_members: list[str] | None = None`；`snapshot()` 把两字段加入空值 omit 集合，且 `scope == "member"` 时无条件 omit（单成员键逐字节不变的机制保障）；`default_execution_manifest` 接收并透传；`AttributionInput.execution_manifest` 传 `reported_by`/`hit_members`。
- [x] `local_attribution._case_input`（计划所写 `_prepare`，实况为 `_case_input` L461-517）：`selected_target` 仅在 `item.scope == "joint"` 时加 `reportedBy`/`hitMembers` 键；member scope 的 archive 字节不变（`local_input_hash` 稳定）。
- [x] `INSTRUCTIONS`：删除 "A self case keeps the reporting member"，改为 self 与 discovery 同为联合分析、0/1/N 均合法、上报成员与 Session 命中只是提示；"Preserve the original reporter in from_bad_cases" 保留。
- [x] `attribute-badcases/SKILL.md` 步骤 4.7：「self case 仍只归因上报成员」改为 self 同 discovery 走联合分析；步骤 1 与步骤 1.5 的 self 措辞同步为提示语义；legacy `--conclusion` 路径说明不动。
- [x] `stages.py` `StepPotentialRow` docstring：`member_id` 语义改为「上报成员提示，不构成候选归属或输出白名单」；`objectLevel` 标注退役为仅历史 run 展示。
- [x] 契约落盘：`pnpm contract:generate` 重生成（openapi.json 增 `reportedBy`/`hitMembers` 可选字段与 StepPotentialRow description，`src/generated/api.d.ts` 同步），`pnpm contract:check` 过。
- [x] 验证命令：`contract:generate` → `contract:check`（generated contracts are current）→ `test:api -- tests/attribution`（绿）→ `typecheck:api`（仅余 12 个 Windows 主机 mypy 平台误报，文件未改动）→ `lint:api`（ruff check + format 全绿）

### Task 4: BindingBatch `linked_probe_ids` 缺口与整组补跑语义（GREEN）

**目标：** 多成员 binding batch 的 joint case 完成判定与补跑语义闭环；单成员 batch 复用规则不变。

**Files:** Modify `apps/api/app/service/evolution/potential.py`、`apps/api/app/service/evolution/binding_worker.py`、`apps/api/tests/attribution/test_binding_retries.py`。

- [x] `latest_candidate_reports`：当 `condition.objects` 成员数 ≥ 2 时改按进化对象身份查询——`reports.latest_reports(..., evolution_object_id=condition.evolution_object_id, member_id=None)`，目标名为对象 id 口径、object_version 为成员清单 hash（为此给 `MatchTarget` 增加 `sub_dir` 字段并把 `_object_scope_version` 的实现移入 potential.py `object_scope_version`，attribution.py 引用同一实现避免 hash 漂移）；缺报告即整 case 重进 pending；单成员条件保持逐成员查询（`target_for_case` 路径不变）。（偏差备注（2026-12-09 pr-review-fix 补记）：实况未「移入同一实现」——成员清单哈希现为 potential.py `object_scope_version` 与 attribution.py `_object_scope_version` 两份逐字相同实现，potential 无法反向 import attribution，不为去重扩 import 面，等价性由 `test_unconditional_joint.py` 跨端锁定。）
- [x] `binding_worker.analyze` 复用上述判定：pending 即缺对象身份报告的 case；runner 侧对 batch 保持「无 run 级 dedup、整 case 补跑一次」（batch 空分支保留并补注释说明分工：worker 判完成、runner 写幂等）。
- [x] 复用规则写进 docstring：batch 报告带 `binding_generation`，重试沿用原批次；joint case 的 1+N 行由一次执行写、joint 行最后写故对象身份行即完成标记；部分行缺失（崩溃残留）时整 case 重跑并按 generation+cache key upsert 收敛（Agent Note 双语归 T7）。
- [x] 测试：双成员 batch joint 完成 → `latest_candidate_reports` 返回该 case（worker 不再排 pending）；删掉联合行 → 该 case 重进 pending，重跑后成员行 probe_id 不变（upsert 幂等）、联合行恢复；单成员 batch 走 member 判定不回归。
- [x] 验证命令：`test:api -- tests/attribution tests/attribution_jobs`（attribution_jobs 三文件全绿：scheduler/partial_retry/evidence_skip）

### Task 5: 第 3/4 步投影、聚类与统计（GREEN）

**目标：** step3/step4 投影与统计口径把 self 纳入联合，object 通道退场后读路径兼容历史行。

**Files:** Modify `apps/api/app/service/evolution/stages.py`；Modify `apps/api/tests/attribution/test_object_level_attribution.py`（projection 断言）。

- [x] `_v2_potential_rows`（L1223-1249）：多成员 run 的行不再以 `member_id is None` 推 `object_level`（L1242-1244）——改为仅当该 case 关联报告含 object scope 报告（`_is_object_level_report` L1323-1327，`facts.attributions` 已由 `_facts` L690-697 加载）时为 true；`member_id` 保留为上报成员提示；`hit_members` 照旧；单成员 run 的 `_single_member_fallback`（L1282-1295）路径不变。（实现：新增 `_object_scope_cases(facts)` 汇总报告驱动的 case 集合，`object_level=candidate.bad_case_id in object_cases`；`test_historical_object_report_keeps_the_object_level_projection` 用「带 member 提示的 case 挂历史 object 报告」双向锁定。）
- [x] `_v2_attribution_rows`（L1443-1607）：确认 self case 经 `_report_scope == "joint"`（L1496-1499）走联合展开——1 finding 时折叠成员行（L1504-1538）、否则联合行带 `findings`/`outcome`/`case_summary`（L1539-1566）；无报告且无失败的多成员行不再投影为 object 行（L1464-1495 的 `object_level = member_id is None` 分支按新路由改写：多成员无报告行显示联合待归因口径而非对象级）；历史 member/object 行展示不变（L1570-1603 与 `_is_object_level_report`）。（实现：无报告分支恒 `object_level=False`，保留 member 提示与单成员回退；docstring 同步。）
- [x] 统计卡（L907-963）：`joint_cases`/`multi_object_cases`/`unattributed_cases`（L929-931）确认按行驱动自动纳入 self，补断言；`AttributionRunSummary`（attribution.py L813-815、L2230-2231、L2375-2377）与 job observation（attribution_jobs.py L304-306、L434-436、L642-644）同口径测试。（偏差备注：runner 侧 `AttributionRunSummary` 与 observation 三处字段在 T2 路由改造后已按 scope 驱动自动纳入 self，生产代码零改动，只补测试锁定；统计卡断言落 `test_step4_summary_counts_self_cases_in_the_joint_caliber`（含 0-finding 未归因变体），observation 断言落新增 `tests/attribution_jobs/test_joint_observation.py`（`_view` 读回、`run_for_prepare` 恢复、`handle` 落盘三路）。）
- [x] 聚类投影（`_cluster_case_row` L1683-1758）：确认只消费有成员归属的 findings 行、unattributed 不进簇（`test_joint_attribution.py::test_unattributed_case_does_not_enter_member_clusters` 扩展 self 数据）；对象桶仅读历史 object 报告。（偏差备注：`_cluster_case_row` 的 record=None 兜底原以 `member_id is None and len(targets) > 1` 推 object_level，为与 step-4 投影同口径一并翻转为 `False`（仅历史 object 报告可置 True），超出计划字面但属「多成员无报告行显示联合待归因口径」同一口径陈述，测试已在 `test_projection_shows_joint_rows_and_no_new_object_reports` 翻转锁定。）
- [x] 验证命令：`node C:\Users\zhang\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs test:api -- tests/attribution tests/attribution_jobs` → `typecheck:api` → `lint:api`（RED→GREEN 证据：翻转前 `test_projection_shows_joint_rows_and_no_new_object_reports`/`test_historical_object_report_keeps_the_object_level_projection` 两测红，实现后连同 `attribution_jobs` 全绿——24 失败为 5 个 Windows 预存环境文件，与基线一致；`typecheck:api` 仅余 12 个 POSIX attr-defined 预存误报；`lint:api` 全绿；`contract:check` 过、无需重生成，T5 未改任何 DTO 形状与 description。）

### Task 6: 前端组件与测试（GREEN）

**目标：** 第 3/4 步组件呈现 self 联合形态与提示语义，旧 member/object 行兼容展示。

**Files:** Modify `apps/web/src/pages/evolution/components/StepAttribution.vue`、`apps/web/src/pages/evolution/components/StepPotential.vue`（如需文案）；Modify `apps/web/src/pages/evolution/components/StepAttributionJobs.test.ts`、`apps/web/src/pages/evolution/components/StepContent.test.ts`。（注：任务描述中的 `StepAttributionJobs.vue`/`StepContent.vue` 不是仓库文件名——步骤切换器是 `RunStepContent.vue`，第 3/4 步组件是 `StepPotential.vue`/`StepAttribution.vue`，测试文件 `StepAttributionJobs.test.ts`/`StepContent.test.ts` 存在且为 issue 独立验证命令所指。）

- [x] `StepAttribution.vue`：确认联合行渲染（`joint-chip`、`joint-findings`、统计）对 self 来源行同样成立——组件按行数据驱动，无需分支（实况组件本就不读 bad_case_type，无差异逻辑可移除）；补测试：self case 的联合行 + 逐对象展开（`caseObjectName` 为成员名标识 self 来源）、未归因行（`joint-unattributed`）与旧 member/object 行并存（StepContent.test.ts 两条用例，先红后绿中两条直接随数据驱动通过）。（偏差备注：计划所写 `joint-chip` L890-912/`joint-findings` L1069-1103 行号与实况基本一致；统计卡「联合归因/多对象 case/未归因到成员」本就按 summary 数据驱动，无 self 专属文案或过滤，无需同步改动。）
- [x] `StepPotential.vue`：新增「上报成员（提示）」列展示 `member_id`（经 run targets 解析为成员名、快照缺成员时回退原始 id、空显示「—」）；多成员 run 非 objectLevel 行显示「联合待归因」副标、不再出现「潜在关联 · 对象级」chip（该 chip 本就由后端报告驱动的 `objectLevel` 控制，T5 后新行恒 false）；历史 object 行（`objectLevel=true`）仍显示旧 chip；底注改写为联合口径并保留「case 自身对象不是成员时不会被强行归到某个成员」语义。（偏差备注：计划所指「L112-142 的 member 展示」在实况文件中不存在——旧表没有 member_id 列，故为新增列而非改文案；`data-object-level` 与 hit_members 展示照旧。）
- [x] `StepContent.test.ts`：扩展「renders one joint attribution row with per-object findings」用例为 self 来源（改名为 for a self case，`caseObjectName: "deep-research"` + case 头断言 + 统计卡断言）；新增 self 未归因联合行 + 无 `findings`/`outcome` 旧 member 行 + 历史 object 行并存不空白用例；新增多成员「联合待归因」/历史对象级 chip 用例与上报成员回退用例。
- [x] `StepAttributionJobs.test.ts`：job observation 断言 `jointCases`/`unattributedCases` 含 self（T5 后端字段）——统计数据 + 运行面板指标双断言。（偏差备注：observation 的 `jointCases`/`unattributedCases` 此前前端未消费，为使断言可观测，在运行面板 metrics 补「联合归因 N / 未归因 M」两个展示（复用既有 token 样式，无颜色改动），属超出计划字面的最小实现。）
- [x] 验证命令：`test:web -- <files>` 的过滤参数经根脚本嵌套 `pnpm --filter` 未透传、退化为全量套件（基线复核：改前同命令全量运行同样全绿、114 文件/990 用例通过，退出码 1 为套件后 coverage/stderr 的环境噪声，与测试结果无关）；定向验证改用 `pnpm --filter @harness/web exec vitest run src/pages/evolution/components/StepAttributionJobs.test.ts src/pages/evolution/components/StepContent.test.ts` → RED（5 失败）→ GREEN（61 通过）→ `typecheck:web` 过 → `lint:web` 过。

### Task 7: E2E、文档与流程闭环

**目标：** 多成员 E2E 覆盖 self 联合行；设计文档修订 self 表述；Agent Note 双语三件套与 record:i18n；flow/superpowers 计划勾选。

**Files:** Modify `tests/e2e/issue-829-joint-attribution.test.mjs`、`tests/e2e/support/issue_829_joint_seed.py`、`plans/fullstack-design/18-multi-member-evolution-target.md`；Add `.agents/notes/implemented/feature/2026-12-08-unconditional-joint-attribution.md` + `.en.md` + `.i18n.yaml`；Modify 本计划勾选、`.agents/flow/issues/bugfix-unconditional-joint-attribution*` 状态。

- [x] E2E：seed 增加一条 self case（fake provider 断言该 case 恰好一次执行、输入含全部成员与上报成员提示）；页面断言第 4 步 self 显示「联合归因 · N 个对象」/逐对象结论/未归因行，与 discovery 同构（现有断言 L202-207 风格）。（偏差备注（2026-12-09 pr-review-fix 补记）：「829 E2E 增 self case」实际由 fa00375f 与 fe97f5d2 兑现——fa00375f 把 828 种子两条 case 均改为 self，断言联合行/逐对象展开/联合失败行成员集合，fe97f5d2 再把 772/783/833 的 E2E 对齐无条件联合语义；self 联合行的浏览器证据落在 828 E2E 而非计划所写的 829 文件，`tests/e2e/issue-829-joint-attribution.test.mjs` 未动，以 CI E2E 为准。）
- [x] 修订 [18 §5.2](../../../plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因)：L238 与 L240 的「self 只归/仍只归上报成员」改为多成员无条件联合 + 提示语义，同步删除「无命中的 case 保留对象级兜底」；修订 §6.4 第 3 步「潜在关联标为对象级」的表述（新 run 不再标，历史 run 保留）。（偏差备注：18 无英文成对文件，plans/ 在配对语料之外，按 docs/AGENTS.md 只改中文侧、无需 record:i18n。）
- [x] Agent Note 记录：无条件 joint 决策、提示字段与缓存键一次性变化、object 通道退场与读路径保留、BindingBatch 整组补跑语义、单成员字节兼容保障（`snapshot()` omit 机制）；中英成对后 `pnpm record:i18n -- .agents/notes/implemented/feature/2026-12-08-unconditional-joint-attribution`。（偏差备注：yaml 经 `node scripts/verify-translation-pairing.mjs --write` 重录，与 `pnpm record:i18n` 等价；Note 另记录 MatchTarget.sub_dir 与 object_scope_version 的 hash 同源联动、测试口径（Windows 主机 5 文件 24 用例与 mypy 12 误报为预存环境噪声、以 CI 为准）。）
- [x] flow issue 三件套状态 `ready → in-progress`；`pnpm verify:flow` 过。（偏差备注（2026-12-09 pr-review-fix 补记）：状态已翻转——issue yaml `status: in-progress` 实查，不再留待 PR 闭环；`verify:flow` 门禁已过。）
- [x] 本计划任务勾选随实现推进更新（`- [ ]` → `- [x]`）。
- [x] 验证命令（2026-12-09 补记）：`verify:flow`、`verify-flow --diff origin/main`、`lint:docs`、全仓配对检查与 `test:api -- tests/attribution tests/attribution_jobs` 均绿（Windows 噪声口径见上）；E2E 以 pattern 实跑——772/783/833（fe97f5d2，42.8s/46.1s/44.3s）与 828/854×2（fa00375f，4/4 pass），CI 4 个 e2e 分片全绿。

## 验证与交付

- [x] 本地全量门禁（2026-12-09 补记，worktree 未配全局 pnpm，调用方式 `node C:\Users\zhang\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs <cmd>`）：清单内各项已随任务分别跑过——test:api 定向（187 passed + 24 已知 Windows 噪声）、test:web evolution 页 310 用例与全量 994 用例、typecheck/lint 双端、contract generate/check、verify:flow、配对重录（verify-translation-pairing --write，与 record:i18n 等价）；test:gates 由 CI「门禁自测试」lane 覆盖；test:e2e 以 pattern 实跑（见上条）并以 CI 4 分片为准。

```sh
node C:\Users\zhang\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs test:api -- tests/attribution tests/attribution_jobs
node C:\Users\zhang\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs test:web -- src/pages/evolution/components/StepAttributionJobs.test.ts src/pages/evolution/components/StepContent.test.ts
node C:\Users\zhang\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs typecheck:api
node C:\Users\zhang\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs typecheck:web
node C:\Users\zhang\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs lint:api
node C:\Users\zhang\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs lint:web
node C:\Users\zhang\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs contract:generate
node C:\Users\zhang\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs contract:check
node C:\Users\zhang\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs test:gates
node C:\Users\zhang\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs test:e2e -- --pattern "joint"
node C:\Users\zhang\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs verify:flow
node C:\Users\zhang\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs record:i18n -- .agents/notes/implemented/feature/2026-12-08-unconditional-joint-attribution
```

- [x] 独立验证清单（2026-12-09 补记）：全部由 T1-T6 测试（`test_unconditional_joint.py` 13 例 + 翻转断言）、E2E（828/772/783/833/854 对齐）与真实浏览器冒烟（10 场景 PASS）覆盖，对照见上与 PR 描述冒烟矩阵。
- [x] 浏览器截图对照原型（2026-12-09 冒烟完成）：15 张应用截图 + 4 张原型对照 + 2885×1920 并排合成图（`30-side-by-side.png`），以 Release 资产承载（`smoke-issue-867-evidence`）并写进 PR 描述冒烟小节，未入库。
- [x] PR 标题含 `(#867)`（pr-review-fix D1 改写为 `feat(evolution): 多成员归因一律无条件整对象联合 (#867)`），描述引用 #867、bugfix-129 与 18 §5.2/§6.4 修订；CI 全绿（run `48202495731` 起连续三轮 20-21 项 check 全 SUCCESS，覆盖率不低于 80% 由 api-coverage lane 把关）。
- [x] `pr-review` 产出 `plans/2026-12-09-pr869-review.md`（10 条发现、0 个代码 bug）；D1-D4 经 `pr-review-fix` 处置（提交 756531e5：PR 元信息改写、计划补勾、历史 job 指标隐藏 + Note 边界）。
- [x] `computer-use-smoke-reporting` 生成冒烟报告（2026-12-09：10 场景全 PASS、0 缺陷；报告与截图在仓外 `.wt-829-smoke/` 并以 Release `smoke-issue-867-evidence` 承载，矩阵与对照结论写入 PR 描述，不入库）。
- [ ] 人合并 PR；合并后按 flow 规则闭环 bugfix-129 / #867。

## 核对（2026-12-08 差异核对）

- 契约十节逐条对过实现与测试，全部兑现：路由（`_candidate_scope` 只看成员数、self 与 discovery 同规则）、提示（`AttributionExecutionManifest.snapshot()` 对 member scope 无条件 omit 两提示字段、`input_badcase.json` 仅 joint scope 写 `reportedBy`/`hitMembers`）、单成员缓存键字节不变（`test_unconditional_joint.py` 三条锁定）、batch 分工（worker 经 `latest_candidate_reports` 按进化对象身份判完成、runner 对 batch 无 run 级 dedup 整 case 补跑）、投影（第 3 步 `object_level` 报告驱动、第 4 步 joint 行展开）、统计（`joint_cases`/`unattributed_cases` 含 self，`AttributionRunSummary` 与 job observation `jointCases`/`unattributedCases` 同步）、聚类（unattributed 不进簇、对象桶只读历史）、patch（仍按 findings 成员 `subDir`）；Agent Note（中英）的机制名与行为描述与实况一致，无行号级漂移。
- 文档修订（T7 遗留矛盾修复）：18 §5.2 L236 旧 object-scope 口径整段改写为「object 兜底退场 + 历史读路径保留」，完成判定改按 `latest_candidate_reports`（单成员按成员身份、多成员按进化对象联合行）；L242 末句与「对象级未归因行」、§5.4 聚类桶/patch 并集两处、§6.4 「对象级报告标」与「对象级报告失败仍显示为显式 skip」两处补「历史 run」限定；07 §5.13.2 与 08 §10.1 的 `OBJECT_LEVEL_ATTRIBUTION_FAILED` 表述同步加历史限定；`attribution.py` 中「New runs emit OBJECT_LEVEL_ATTRIBUTION_FAILED」陈旧注释更正为两条常量均为历史读端保留（object scope 已不产生新报告）。plans/ 无英文配对（docs/AGENTS.md 口径），无需 record:i18n。
- UI 视觉语言核对：`StepPotential.vue`/`StepAttribution.vue` 的 chip（member=cyan、kind/report-badge=purple、type/source 徽章）与原型 token、999px 圆角、`af-case` 组间实线 + `af-report` 组内虚线、`wz-stats` 统计卡层级一致，全部 `var(--token)` + `color-mix`，无硬编码颜色（`verify:web-style` 过）；联合展示/上报成员列为 #867 新语义，原型无对应区域，语义差异按任务口径不修原型。

## 风险与边界

- joint 键一次性变化：manifest 与 archive 的提示字段使 joint 键哈希内容改变，#829 时代的 discovery 联合报告不再被复用（一次缓存 miss）；self 额外从 member 键变 joint 键。两者都在 issue 预期内，不做回填；Agent Note 必须记录，避免后人当成回归。
- 单成员字节兼容依赖两处纪律：`snapshot()` 对 member scope 无条件 omit 新字段、`_prepare` 只在 joint scope 写提示键；两处都要有字节级断言（Task 1 最后一条）兜底。
- `_target_for` 删除后，`test_object_level_attribution.py` 中「member-bound candidate」相关断言（L413-480、L647-699）会语义翻转：member_id 提示不再决定归属；更新断言而不是删除场景。
- `latestReportsOnly` prefetch 门（`not non_member`）使多成员 run 恒走逐 case joint 缓存查找，单成员 prefetch 性能不变；如多成员 run 出现可感知回放变慢，属预期（一次联合执行 + 逐 case 缓存读），不在本 issue 优化。
- BindingBatch 完成判定改动只影响多成员批次；单成员批次的 `latest_candidate_reports` 逐成员路径必须保持（测试锁定），否则绑定包重试会重复执行。
- 第 3 步 `object_level` 改为报告驱动后，历史 run 若尚未执行到第 4 步（无报告）会临时显示非对象级口径；可接受，字段语义已在契约 docstring 标注退役。
- 前端旧 payload 兼容：历史 run 行仍带 `objectLevel=true` 与 member 行，组件不得空白；`StepContent.test.ts` 回退用例兜底。
- 合并由人执行；不启用 auto-merge；不把生产 Session、截图或凭据写入仓库。

## 验证基线

```sh
node C:\Users\zhang\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs test:api -- tests/attribution tests/attribution_jobs
node C:\Users\zhang\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs test:web -- src/pages/evolution
node C:\Users\zhang\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs contract:check
node C:\Users\zhang\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs test:e2e -- --pattern "joint|multi-member"
node C:\Users\zhang\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs verify:flow
node C:\Users\zhang\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\pnpm\bin\pnpm.mjs lint:docs
```
