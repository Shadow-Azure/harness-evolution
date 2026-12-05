# 多成员归因改为整对象联合分析后按对象拆分结论

[English](bugfix-joint-member-attribution.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-118
milestone: bugfix
depends:
  - bugfix-115
priority: P2
status: in-progress
scope:
  - apps/api/app/service/evolution/**
  - attribute-badcases/**
  - apps/api/app/api/**
  - apps/api/app/db/**
  - apps/api/tests/**
  - apps/web/src/pages/evolution/**
  - packages/contracts/**
  - tests/e2e/**
  - plans/**
  - .agents/**
adr:
  - ../../notes/implemented/feature/2026-12-05-joint-member-attribution.md
github:
  number: 829
  url: https://github.com/Shadow-Azure/harness-evolution/issues/829
```

## 背景

生产 run `01M9297ZSHMEHCKZR4WB0AEXG7` 的进化对象包含 `code-generator`（agent）与 `codespec-subagent-driven-development`（skill）两个成员。4 个 discovery bad case 在 #814 之后按 Session 命中成员展开成 7 个成员级归因任务：每个（case，成员）单独构造 `AttributionInput`、单独跑一次归因 Skill、单独写一份 `probe_reports`。第 4 步因此出现同一 case 的多行报告，每行只看到一个成员，却没有“这两个成员在这个 case 中各自做了什么、谁是主因、谁是被牵连”的联合结论。

提出人明确要求：多成员对象归因时，应先把进化对象内的所有成员一起归因，产出联合结论；如果结论涉及多个对象，再按对象拆分归因，分别说明每个对象的问题。当前 #814 的 per-member fan-out 与这个目标不一致。

提出人进一步明确：归因 Skill 的实际分析可能出现三种合法结果——归因不出成员、只归因到一个成员、归因到多个成员；平台不能用 Session 命中或预选逻辑预先决定结果，必须让 skill 基于证据输出，并分别持久化、展示和进入后续流程。

提出人进一步指出：自定义 Skill 的 prompt 本身可以写成多成员分析；真正的限制是平台共享的 `INSTRUCTIONS` 和默认 `attribute-badcases/SKILL.md` 都强制 `selected_target` 单一成员，输入也只带一个成员。因此方案不能只升级默认 Skill；共享输入/指令/writer 必须一起改：默认 prompt 更新，自定义 prompt 可以由作者自行实现 0/1/N，不需要 v3 上传或 schema 迁移。

提出人选择 A：平台共享指令采用 **additive/neutral** 方式——保留 `selected_target` 与 legacy writer，旧 v2 prompt 继续可用；新增 all-member/findings 能力供新 prompt 使用，不强制迁移、不新增 v3 上传/schema 选择。

### 生产证据

- run `01M9297ZSHMEHCKZR4WB0AEXG7`：`potential=4`，成员级任务 `total=7`（`2+1+2+2`），6 条报告在 13:05–13:14 落库，1 条在 13:21:42 超时；`attribution_batch` job 的 `p95LatencyMs=441591.6`，总耗时 1222 秒，说明失败任务消耗了 1200 秒上限。
- 同一 case `swe-ba7af8b8c52626e231f9` 在本次 run 有两份本应互相印证的结论：`code-generator` 的 `non_target` 已落库；`codespec-subagent-driven-development` 的归因超时，没有落库。两条独立任务无法在失败时给出 case 级判断，操作者只能看到“缺了一条报告”。
- 同一 case 在 #814 之前/之后的其他 run 中也有过两份独立报告（例如 `01M8ZE64EW3R0KTTQ490VWREQ4` 中 `codespec` 报告成功、`code-generator` 报告独立生成），每份报告都只拿到一个成员的冻结定义；没有一次调用同时看到两个成员。

## 分析与定位

- `_candidate_targets`（`apps/api/app/service/evolution/attribution.py`）对 discovery case 按 `run.stats["sessionRows"].members` 展开，命中几个成员就产生几个 `target`；`AttributionRunner.run` 再为每个 `(candidate, owner)` 构造一个 `AttributionInput`，`_build_input` 只把该 `owner` 作为 `selected_target` 写入提示词和 manifest。
- 每个 `(case, member)` 独立执行 `provider.run_skill`，独立写 `probe_reports`（`member_id` 不同），独立计入 `evolution_run_candidate_probes`；`#814` 的“成员级报告”语义把“一份报告只能有一个成员”当成了不变量。
- 这个不变量无法表达“一个 case 由多个对象共同导致”：成员 A 的报告看不到成员 B 的定义和调用证据，反之亦然；两个报告都合理时，平台也没有 case 级结论把它们绑定成一个因果解释。
- 现有 object scope 已经有“携带全部成员定义”的输入形态（`AttributionExecutionManifest.members[]`、`AttributionMemberRef`、object-level report），但它只在候选没有单一归属成员时兜底；多成员 discovery case 反而没有走这个形态。
- 当前 `_candidate_targets` 用 Session 命中决定成员集合，`probe_reports`/`findings` 又默认每个 case 至少有一个成员报告；这把“候选/上下文”与“最终归因结果”混在一起。联合方案必须把输入成员集合固定为全部冻结成员，输出允许 0/1/N 个成员结果。
- 平台当前把 `INSTRUCTIONS` 追加到每个 Skill 的 `SKILL.md`，把平台 writer 注入所有 Skill，`SUPPORTED_OUTPUT_SCHEMA` 只接受 `probe-report/v2`；默认 `SKILL.md` 又明确“一次只处理一个 selected_target”。即使自定义 Skill 的 prompt 写了多成员，共享指令和输入仍会把它拉回单成员。解决方向是 **additive/neutral**：不删除 `selected_target`/legacy 路径，只增加 all-member/findings 能力；旧 prompt 不被新指令强制改变。
- 第 4 步的投影按 `probe_reports` 行展开，天然出现同一 case 多行；没有 case 级“联合报告”可以展示“涉及对象、主因/次因、每个对象的问题”。

## 根因

归因模型把“归因对象”与“一份报告的唯一成员”绑定，缺少 case 级的联合归因实体与多对象结论契约。成员级 fan-out 是当前实现的合理结果，但它无法满足“先一起归因、再按对象拆分”的产品诉求；这不是某个成员报告的文案或排序问题，而是输入范围、报告契约、持久化和 UI 投影四层都按“单成员报告”建模。

## 目标

- 多成员 run 的 discovery case 默认做**一次联合归因**：输入携带该进化对象全部冻结成员的 `type:name@version`、`subDir`、定义摘要与成员清单，以及该 case 的 Session 证据；一次 Skill 调用产出 case 级结论。
- 多成员 run 的联合输入始终携带全部冻结成员；Session 命中只作为案例上下文和提示，不是输出成员的白名单。skill 可以归因到命中列表之外的成员（只要在冻结成员集合内），也可以判定无法归因到任何成员。
- 联合结论支持 **0..N 个对象 findings**，由 skill 的实际分析决定：0 个成员时写一份 case 级 `unattributed` 结果（`member_id=null`，带无法归因的原因与证据），不伪造成员报告、不进簇；1 个成员时写一份成员级报告；多个成员时每个对象一份报告并保留 case 级联合结论。self case 仍只归上报成员，不进入 0/1/N 联合拆分。
- 现有对象级路径仍然保留给“预选阶段就没有任何成员候选”的 case；联合分析后 skill 判定无法归因到任何成员是另一种合法结果，写 case 级 `unattributed` 结果、不进簇，两者不能混为一谈。
- 若涉及多个对象，平台把 findings **拆分持久化**为每个对象一份可聚类的归因记录（独立 `member_id`、`probe_object`、结论/分类），同时保留一份 case 级联合报告（含 `findings[]` 与整体结论），让第 4 步能说清“每个对象的问题”，第 5/6 步仍按成员聚类和 patch。
- 联合结果进入现有缓存/重试语义：同一 case、同一成员集合、同一冻结版本只执行一次；缓存命中复用整组 findings；重试只补缺失 case，不重新跑已完成 case。
- 平台共享契约采用 **additive/neutral**：输入带全部成员，保留 `selected_target`/legacy writer；`INSTRUCTIONS` 只增加“可用 members/findings 归因多个成员”的能力，不强制单成员也不强制多成员；默认 `attribute-badcases/SKILL.md` 更新到使用新能力；自定义 Skill 可以由作者在自身 prompt 中使用 members/findings，旧 v2 prompt/单报告继续可用并归一化，不强制迁移、不要求 v3 上传或管理页 schema 选择。
- 历史 per-member 报告继续可读；新报告带明确的 `scope=joint`/schema 版本；不静默回退到按成员独立 fan-out。

## 设计依据

- [`plans/fullstack-design/18-multi-member-evolution-target.md` §5.2 绑定归因](../../../plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因)：多成员 run 的候选归属、对象级兜底与成员报告语义。
- [`plans/fullstack-design/18-multi-member-evolution-target.md` §6.4 run 详情](../../../plans/fullstack-design/18-multi-member-evolution-target.md#64-run-详情)：第 4 步按「进化对象 · 归因成员」展示，第 5/6 步沿用报告的成员/对象级归属。
- [`plans/fullstack-design/07-backend-implementation.md`](../../../plans/fullstack-design/07-backend-implementation.md)：归因 runner、执行器与报告持久化的分层。
- [`plans/fullstack-design/06-database-design.md`](../../../plans/fullstack-design/06-database-design.md)：`probe_reports`、`evolution_run_candidate_probes` 与迁移惯例。
- [`plans/fullstack-design/08-frontend-implementation.md`](../../../plans/fullstack-design/08-frontend-implementation.md)：第 4 步投影与组件数据流。
- [Agent Note：多成员对象级归因报告与存量修复](../../notes/implemented/feature/2026-12-04-object-level-attribution-reports.md)：object scope、`members[]` 与报告失败 skip 的既有实现。
- [Agent Note：多成员归因、聚类与 patch 按成员隔离](../../notes/implemented/feature/2026-12-05-member-scope-attribution-clustering-patch.md)：`#814` 的 per-member 语义与聚类/patch 约束。
- 生产分析 [#802](https://github.com/Shadow-Azure/harness-evolution/issues/802) 与本 run 的归因阻塞分析。

## 实现内容

### 1. 输入与报告契约

- `AttributionInput` 增加联合范围（建议 `scope="joint"`），`targets` 携带全部成员；`selected_target` 对 self case 仍是上报成员，对 discovery case 是进化对象级目标，`members[]` 带全部成员身份、版本、子目录与冻结定义摘要。联合输入始终是全部成员集合，Session 命中不作为成员白名单。
- 新增 `AttributionFinding`：`member_id`、`object_type`、`object_name`、`object_version`、`role`（`primary`/`contributing`/`non_target`）、`conclusion`、`category`、`problem`、`analysis`、`evidence[]`、`confidence`、`suggestion_clues[]`、`warnings[]`。
- `AttributionReportV2` 增加 `target_scope="joint"`、`findings[]`（0..N）与 `case_summary`/`outcome`；`probe-report` schema 升版（建议 `probe-report/v3`），旧 v2 继续可读。校验每个 finding 的成员身份必须命中 run 的冻结成员集合；允许 0 个成员 finding，此时必须写 `outcome="unattributed"` 及原因（外部原因/证据不足/无法定位成员），并持久化为一份 `member_id=null` 的 case 级 `unattributed` 结果；预选对象级路径另写 `scope="object"`；允许一个或多个 `primary`/co-primary，不强制单一主因。
- 更新 `attribute-badcases` Skill 与平台 writer：提示词要求同时读取全部成员定义与案例证据，输出 case 级结论和逐对象 findings；`make_probe_report.py` 的写入契约接受 findings 列表并生成联合回执，报告正文必须逐对象写清问题、证据与角色。Skill 的三种合法输出都必须通过 writer 校验：0 个成员（写 case 级原因）、1 个成员、多个成员。

### 2. Runner 与持久化

- `_candidate_targets` 对多成员 discovery case 返回一个联合 work item，而不是 N 个成员 work item；`AttributionRunner.run` 每个 case 只构造/执行一次输入，成功后遍历 findings 写每个对象的报告行。
- `probe_reports` 增加 case 级联合行（`member_id=null`、`report_payload.target_scope="joint"`、`report_payload.findings[]`），每个涉及对象的行（独立 `member_id`、`probe_object`、结论/分类）通过 `parent_probe_id` 或 `report_payload.joint_probe_id` 关联；`evolution_run_candidate_probes` 记录全部行，candidate 的 `probe_id` 指向联合行或 primary 行（明确一种并保持读路径一致）。
- 持久化按 skill 结果分流：0 个成员写一份 case 级 `unattributed` 结果（`member_id=null`、`outcome="unattributed"`、`scope="case"`），不写成员行，**不进成员/对象聚类**；预选阶段无候选的对象级路径仍写 `scope="object"` 并进入对象桶；1 个成员写一份成员行；多个成员写 N 份成员行 + 一份联合行。三种结果都必须落库并可在第 4 步读回。
- 联合缓存键覆盖 `case + 全部成员身份/版本 + Skill + policy + context`；联合行使用该键，子行不再争用 `uq_probe_reports_cache_key`（可置 null 或派生唯一键）；`linked_probe_reports`/`missing` 改为按联合键判断整组是否完成，重试只补缺失 case。
- `AttributionRunSummary` 增加 `cases`、`reports`（findings 数）、`member_reports`、`multi_object_cases`、`unattributed_cases`、findings 级计数；job observation 增加对应字段；`stages.py` 的 step 4 行返回联合行 + findings，保持旧行兼容。

### 3. 前端与聚类

- 第 4 步按 case 分组：一行显示“进化对象 · 联合归因”，展开后逐对象显示「主因/次因/非目标、结论、分类、问题、分析、证据」；单对象 case 仍显示成员行；对象级 case 保持「对象级」。
- 第 4 步区分三种结果：`未归因到成员`（显示 case 级原因/证据，不伪造空的成员行）、`单成员`（成员行）、`多成员`（联合行 + 逐对象行）；统计卡新增 `未归因到成员 N 个`、`多对象 case N 个`。
- 统计卡保留 `memberReports` 口径，新增 `联合归因 N 个 / 多对象 case N 个`；不改变第 4 步既有成员标签的语义。
- 聚类只消费有成员归属的 findings（`member_id` + category）；`unattributed` 结果不进成员/对象簇，预选阶段无候选的对象级 `scope="object"` 报告仍进入对象桶；patch 允许路径仍取该成员的 `subDir`，不因联合报告放宽到全部成员。
- 失败路径与 #117 对齐：联合执行失败时按 case 记录失败（而非逐成员伪造报告），失败原因标注在 case 上，不写 findings。

### 4. 兼容与迁移

- 旧 per-member 报告保留；新联合报告通过 schema 版本/`target_scope` 区分；第 4 步和聚类读路径同时支持旧行与新联合行。
- 新增 `parent_probe_id`（或等价关联）需要 Alembic 双方言迁移；不删除旧列、不回填历史报告。
- 不做自动重跑或存量修复；历史 run 继续按旧语义展示。

### 5. 默认与自定义 Skill 的 additive/neutral 共享契约

- 平台 `INSTRUCTIONS` 采用 additive/neutral：保留 `selected_target`、单成员/legacy writer 路径；新增“输入含全部成员，证据支持时可输出 0/1/N findings”的说明。旧 v2 prompt 继续按其原逻辑工作，新 prompt 可用 members/findings。
- 默认 `attribute-badcases/SKILL.md` 更新到使用新能力；自定义 `SKILL.md` 不重写，作者可自行更新 prompt 使用 members/findings，不强制。
- `AttributionInput`/`input_badcase.json` 对两种 Skill 都带全部成员与成员清单；`selected_target` 保留兼容语义，不再作为唯一可归因成员。旧 prompt 仍可只读 `selected_target` 并输出单报告。
- 平台 writer 对两种 Skill 都接受 legacy `--conclusion` 与 v3 findings；legacy 路径合成单成员/对象 finding，v3 直接消费 findings。runner 统一归一化，不把自定义 Skill 强制成单结果。
- `SUPPORTED_OUTPUT_SCHEMA` 接受 v2/v3 作为报告/缓存元数据，不作为自定义 Skill 的使用门槛，也不决定指令分支；管理页不增加 schema 选择，保持现有上传/绑定路径。
- `output_schema_version` 只描述报告 schema/cache 身份；平台只有一套 additive/neutral `INSTRUCTIONS`，writer 根据报告形态接受 legacy/v3，不按 revision 分支。
- `AttributionExecutionManifest`/cache key 加入报告 schema/contract 版本；v2/v3 缓存不混用，旧 run 的 frozen Skill 不受默认 prompt/writer 发布影响。
- 旧自定义 Skill 的 v2 单报告继续可读并归一化；新自定义 Skill 只要 prompt 使用 members/findings，就能支持三种结果，不需要平台侧的 schema 迁移。

## 需要修改哪些内容（默认 Skill 与自定义 Skill）

### 默认归因 Skill（`attribute-badcases`）

| 位置 | 现状 | 需要修改 |
| --- | --- | --- |
| `attribute-badcases/SKILL.md` | 明确“一次调用只处理输入中的一条 Badcase”“先确认 `selected_target`”，步骤 4 写单份 `probe_report.json` | 增加“多成员联合分析”章节：读取全部成员定义/清单与案例证据，discovery case 基于证据判定 0/1/N 个对象；0 个成员写 case 级原因/证据；步骤 4 生成 findings；self case 仍按 `selected_target` 归上报成员 |
| 平台 writer（`apps/api/app/third_party_api/attribution/backend.py` / `writer_entrypoint.py`）；`attribute-badcases/make_probe_report.py` 只是运行时被替换的副本 | 只接受 `--conclusion` 等单报告参数 | 保留 legacy 参数，新增 findings 写入（建议 `--findings-json` 或重复 `--finding`）；0/1/N 均可写；生成联合回执；默认 Skill 使用新路径 |
| Skill 版本 | `probe-report/v2`（报告 schema） | 发布 v3 报告 schema；`SKILL.md`、writer 用法与 manifest 同步；这里 v3 指报告 schema，Skill prompt revision 单独记录 |

### 自定义归因 Skill（prompt 驱动，additive/neutral 共享契约）

- 不重写自定义 `SKILL.md`；作者可以按 additive/neutral 共享契约写 prompt（全部成员、0/1/N），平台不要求 v3 上传/schema 选择；旧 prompt 继续按原逻辑工作。
- `SUPPORTED_OUTPUT_SCHEMA` 接受 v2/v3 作为报告/缓存元数据，但不作为自定义 Skill 的使用门槛，也不决定指令分支；旧 v2 报告归一化。
- `local_attribution.freeze` 对默认和自定义 Skill 使用同一套 additive/neutral `INSTRUCTIONS`（保留 `selected_target`/legacy 路径）；writer 对两种 Skill 都支持 legacy `--conclusion` 与 v3 findings。
- 管理页 `AttributionSkillsTab.vue` 不加 schema 选择；上传/绑定路径不变。

### 平台公共链路（两种 Skill 共用）

- 输入与契约：`AttributionInput` 增加 `members[]`/成员清单；新增 `AttributionFinding`；`AttributionReportV2`/新 v3 报告支持 0..N 与 `case_summary`/`outcome`；`AttributionExecutionManifest.output_schema_version` 支持 v2/v3。
- Runner：`_candidate_targets` 返回联合 work item；`AttributionRunner.run` 每个 case 只执行一次，v2 报告归一化，v3 直接消费 findings；summary/job/step 增加三种结果计数。
- 持久化：联合行、findings 行、`parent_probe_id`、0 成员 `unattributed` 行、预选对象级 `scope="object"` 行、`evolution_run_candidate_probes`；需要 Alembic 双方言迁移。
- 前端与聚类：第 4 步区分未归因/单成员/多成员；成员级 findings 进入成员簇，`unattributed` 不进簇，预选对象级 `scope="object"` 进入对象桶；patch 仍按成员 `subDir`。
- 测试：默认 Skill v3 的 0/1/N、自定义多成员 prompt 的 0/1/N、自定义 legacy 单报告归一化、v2/v3 缓存隔离、旧 run 不重跑。

### 发布顺序

1. 平台先发布 additive/neutral 共享指令、报告 schema v3、v2 归一化与 writer 双契约（默认与自定义 Skill 都可用）。
2. 默认 `attribute-badcases` 发布使用新能力的 prompt。
3. 自定义 Skill 作者可按需在 prompt 中使用 members/findings；旧 v2 prompt/单报告继续可用，不强制迁移。
4. 旧 run 不重跑；新 run 按启动时 frozen 的 schema/writer 执行。

## 实施步骤

1. 先写联合输入/报告契约与 fake provider 的失败测试：一个多成员 discovery case 只执行一次，分别覆盖 0 个、1 个、2 个 findings；0 个写 case 级 `unattributed` 结果（不进簇），1 个写单成员行，2 个写两行 + 联合行。
2. 实现 `AttributionFinding`、`target_scope=joint`、additive/neutral `INSTRUCTIONS`/writer 与缓存键；改 `_candidate_targets`/`AttributionRunner`，保持 self case、单成员 run、预选对象级路径与旧 v2 报告兼容不变。
3. 加迁移与仓储：联合行、findings 行、`parent_probe_id`、run-report 关联与 step/job 投影。
4. 改第 4 步前端与组件测试；补单对象、单成员、旧报告兼容、缓存命中与重试用例。
5. 用 fake provider 跑多成员 E2E：断言一次执行、逐对象问题、聚类成员隔离；再跑真实浏览器截图对照。
6. 更新 18 §5.2/§6.4、Agent Note 与 i18n；跑门禁并提交 PR。

## 依赖与交付边界

- 依赖：`bugfix-115`（#814 per-member 归因与聚类/patch 已合入，本 issue 在其上改为联合输入 + 拆分持久化）。
- 与 `bugfix-117` 的边界：本 issue 定义联合结果与 findings；失败标注与非阻塞由 #117 负责。若 #117 先落地，本 issue 的联合执行失败仍必须走同一 case 级失败记录，不写 findings、不阻塞 run。
- 自定义 Skill 的 `INSTRUCTIONS`/writer 走同一套共享契约；本 issue 不重写自定义 `SKILL.md`，也不要求 v3 上传/schema 选择；旧 v2 报告由 runner 归一化，不强制迁移。
- 不新增跨仓成员；不改进化对象配置、评测资产与 patch 范围并集；不改归因 Skill 的模型/Provider 选择。
- 需要数据库迁移；不修改生产数据、不重跑生产 run、不把生产 Session 或截图写入仓库。

## 独立验证

```sh
pnpm test:api -- tests/attribution tests/attribution_jobs
pnpm test:web -- src/pages/evolution/components/StepAttributionJobs.test.ts src/pages/evolution/components/StepContent.test.ts
pnpm typecheck:api
pnpm typecheck:web
pnpm lint:api
pnpm lint:web
pnpm test:gates
pnpm verify:flow
pnpm contract:check
```

- 多成员 discovery case：fake provider 只被调用一次，返回两个 findings；`probe_reports` 有两条成员行 + 一条联合行，step 4 展开后两个对象各有结论/问题/证据。
- 三种结果：0 findings（即使有候选成员）→ case 级 `unattributed` 结果、无成员行、第 4 步显示未归因且**不进簇**；1 finding → 单成员行；2 findings → 两成员行 + 联合行。
- 预选阶段无候选的 `scope="object"` 报告仍进入对象桶；self case 仍只归上报成员，不进入 0/1/N 联合拆分。
- skill 返回冻结成员集合内、但不在 Session 命中列表的成员 → 接受并落库；返回集合外成员 → 按 #117 记 case failure（报告校验失败），不伪造报告。
- 自定义多成员 prompt：fake provider 用自定义 Skill 的 0/1/N 输出 → 与默认 Skill 一样落库、展示、聚类；作者不需要改上传元数据。
- 自定义 legacy 单报告 prompt：仍只产出单成员/对象结果，runner 归一化，不因缺少 findings 失败。
- 默认与自定义 Skill 的 v2/v3 manifest/cache key 不同；旧 run 的 frozen Skill 不受 additive/neutral `INSTRUCTIONS`/writer 发布影响。
- 单对象 case：仍只有一条成员行；self case 仍归上报成员；对象级 fallback 不变。
- 缓存命中：同 case/同成员集合第二次执行不调用 provider；重试只补缺失 case。
- 旧 v2 per-member 报告仍能在第 4 步和聚类中读取。
- 全部命令通过；浏览器截图覆盖联合行展开、单对象行与未归因行（截图不入库）。

## 验收标准

- 多成员 run 的 discovery case 不再按成员独立 fan-out；一次联合执行产出 case 级结论和逐对象 findings。
- 三种结果（无成员/单成员/多成员）都由 skill 实际分析决定，并能分别持久化、展示；无成员结果写 case 级 `unattributed` 且不进簇，单成员/多成员结果按成员聚类；预选对象级路径仍进对象桶。
- 默认与自定义 Skill 都能通过 additive/neutral `INSTRUCTIONS`/writer 支持三种结果；自定义 Skill 的 prompt 可以自行实现 0/1/N，不需要 v3 上传或 schema 选择；旧 v2 单报告继续归一化，不强制迁移；v2/v3 缓存不混用。
- self case 仍只归上报成员；0/1/N 联合拆分只适用于 discovery case。
- 涉及多个对象时，每个对象都有一份可聚类的归因记录，并在第 4 步说清该对象的问题；单成员/对象级路径保持现有语义。
- 联合报告可缓存、可重试；历史报告兼容；聚类与 patch 仍按成员隔离。
- API/Web/契约测试与门禁通过；真实浏览器证据覆盖联合行、单成员行与未归因行。

## 门禁与 CI

- `pnpm test:api`、`pnpm test:web`、`pnpm typecheck:api`、`pnpm typecheck:web`、`pnpm lint:api`、`pnpm lint:web`、`pnpm test:gates`、`pnpm verify:flow`、`pnpm contract:check`。
- 覆盖率不低于 80%；新增 Agent Note 并保持中英成对；`pnpm record:i18n` 重录本 issue 与文档配对。

## 非目标

- 不改变 self case 的上报成员归属语义，不把 self case 强制拆成多对象。
- 不把 `unattributed` 结果放进成员/对象聚类；预选对象级路径保持现有对象桶语义。
- 不要求每个 case 必须归因到成员；`未归因到成员` 是合法结果，不是失败，也不由预选命中决定。
- 不重写/强制升级现有自定义 Skill 包，不改管理页/上传流程的核心交互；v2 兼容是硬约束。
- 不把 v3 上传/管理页 schema 选择作为自定义 Skill 使用新契约的门槛；自定义 Skill 通过 prompt 使用共享契约。
- 不把 v2/v3 报告混进同一缓存键，不静默把 v2 报告当 v3 findings 解析。
- 不实现失败归因的标注/非阻塞（由 #117 负责），不实现历史 run 回填或自动重跑。
- 不改聚类算法本身、评测平台资产契约、patch 允许范围并集规则。
- 不把生产 Session、截图或凭据写入仓库；不重跑本次生产 run。
