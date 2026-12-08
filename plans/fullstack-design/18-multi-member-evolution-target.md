# 18 同仓多成员进化对象

> 状态：已实现（m28-01）。本文是「一个进化对象（含多个成员）= 一条 `evolution_targets` 行」的前后端设计权威；原型见 [ui-prototype-v2/harness-evolution.html](../ui-prototype-v2/harness-evolution.html)，前后截图在本地 `plans/ui-prototype-v2/evidence/multi-object-target/`（不入库）。
>
> 关联：[06 数据库表结构设计](06-database-design.md)、[05 后端接口设计](05-api-design.md)、[07 后端实现设计](07-backend-implementation.md)、[08 前端实现设计](08-frontend-implementation.md)、[roadmap](../../.agents/flow/roadmap.md) 的 m28。

## 1. 背景与决策

### 1.1 诉求

同一个代码仓里常同时存在多个 skill 和 agent（例如 `skills/deep-research` 与 `skills/code-review`），它们共享仓库、基线与评测工程，bad case 也经常来自同一批 Session。用户希望把这一组对象作为一个**进化对象**配置和进化：

- 配置一次：仓库、基线、验证集/测试集测试工程 ID、主指标、归因 Skill 只填一次。
- 成员逐个列：每个成员有类型、名称、子目录，各自冻结定义、各自关联 bad case。
- 一次 run 一起进化：共享同一个基线 commit，patch 范围覆盖全部成员目录，评测一次提交全部成员资产。
- 总览按这个进化对象看整体潜在 bad case，成员作为明细。

### 1.2 现状与缺口

引入成员表前，`evolution_targets` 一行就是一个对象：唯一约束是 `(workspace_id, object_type, object_name)`，作用域 `sub_dir`、测试工程与绑定归因都挂在行上。同仓两个 skill 只能建两条配置，于是：

- 仓库、基线、测试工程、归因 Skill 要重复填 N 次；
- bad case 归属分散在 N 条配置，无法作为一个进化对象统一筛选与归因；
- 一次 run 只能针对一个对象，无法利用"这些 case 往往同时涉及多个对象"的事实；
- 评测与 patch 都只覆盖一个目录。

### 1.3 决策

一条 `evolution_targets` 行 = 一个进化对象；新增 `evolution_target_members` 承载成员。`evolution_targets.id` 直接作为进化对象 ID，表名不变，不新增 `evolution_objects` 或潜在关联表；共享字段留在进化对象行，成员字段迁到成员行：

| 字段 | 归属 | 理由 |
|---|---|---|
| `repo_url` | 共享 | 一个 run 只 clone 一次、只有一个 `base_commit` |
| `default_ref` | 共享 | 成员必须同 ref，否则基线 commit 不唯一 |
| `validation_project_id` / `test_project_id` / `primary_metric_key` | 共享 | 评测平台一次 launch 只认一个模板；多资产是同一模板下的资产覆盖，指标只有一个 |
| `attribution_package_id` 与绑定快照 | 共享 | 后台归因是"这个进化对象的绑定" |
| `object_type` / `object_name` / `sub_dir` | 成员 | bad case、Session 关联、归因报告都以对象名称为键；patch 与评测资产按目录 |
| 定义冻结（commit / digest / 原文） | 成员 | 每个成员一个 `SKILL.md` / `AGENT.md`，digest 逐成员参与缓存键 |

两条硬约束：

- **成员必须同仓**。跨仓成员需要多仓 run 模型，本设计不做。
- **同一进化对象内成员唯一**。同一成员可被多个进化对象选择；重复只在一个进化对象内部被拒绝（`422 REPO_INVALID`，`reason=member_duplicated`），不再有跨进化对象唯一性。

### 1.4 放弃的方案

- **每个成员一条配置 + 向导多选**：配置重复、bad case 归属分散、向导被迫引入"主对象"概念；用户已否决该交互。
- **只做批量填表、run 仍单对象**：解决不了"一起进化"，等于没解决核心诉求。
- **把成员做成 JSON 列**：无法对成员做唯一约束与按成员 join 查询，绑定与总览都要拆 JSON，不采用。

### 1.5 外部契约核对

评测平台（`ai-eval-platform@main d5231fe`）已核实：`asset_override.asset_paths` 是 `list[str]`、无数量上限、单路径 ≤500 字符、整字段替换；一次 launch 共用一个 `commit`，`asset.resolved_commit` 单值；任一路径缺失整单 422。测试工程与主指标因此必须共享，与本文决策一致。

## 2. 领域模型

```text
workspace
  └── evolution_targets（1 行 = 1 个进化对象，id 即进化对象 ID）
        ├── repo_url / default_ref / validation_project_id / test_project_id
        │   / primary_metric_key / attribution_package_id / enabled
        └── evolution_target_members（N 行）
              └── object_type / object_name / sub_dir / definition{commit,digest,preview}

evolution_runs（1 行 = 1 次运行）
  ├── evolution_object_id → evolution_targets.id
  ├── 旧列：target_type / target_name / target_version / target_revision / repo_url / sub_dir
  │   （兼容窗口内写首个成员）
  └── evolution_run_targets（N 行 = 本次运行的成员快照）
        └── object_type / object_name / target_version / target_revision / sub_dir / base_commit / member_id

evolution_run_candidates（1 行 = 1 个 run 候选，`included` 区分潜在命中）
  ├── evolution_object_id → evolution_targets.id
  └── member_id = 命中的进化对象内成员（旧行为 null）

probe_reports（1 行 = 1 份归因报告）
  ├── evolution_object_id → evolution_targets.id
  └── member_id = 归因的进化对象内成员（旧行为 null）
```

对象身份的查找规则：

- 按进化对象启动：`evolutionObjectId`（`targetId` 为保留一版的别名）→ 进化对象 + 成员。
- 按对象反查（从 bad case 启动、V1 读端点）：`(workspace, object_type, object_name)` → 成员 → 进化对象。只接受唯一启用匹配；命中多条返回 409 `EVOLUTION_OBJECT_AMBIGUOUS` 并在 details 列出候选，不再默认取第一条。
- 同一成员可属于多个进化对象；候选与归因各以 `(evolution_object_id, member_id)` 标明归属，同一 case 在不同进化对象下独立成行。

## 3. 数据模型

### 3.1 新表

```sql
evolution_target_members
  id             VARCHAR(36) PK
  target_id      VARCHAR(36) NOT NULL FK evolution_targets(id) ON DELETE CASCADE  -- 进化对象 id
  seq            INT NOT NULL
  object_type    VARCHAR(16) NOT NULL      -- skill | agent
  object_name    VARCHAR(128) NOT NULL
  sub_dir        VARCHAR(512) NOT NULL
  definition     JSON NULL                 -- {commit, digest, key, path, preview}
  created_at     TIMESTAMP NOT NULL
  UNIQUE (target_id, object_type, object_name)
  UNIQUE (target_id, seq)
  INDEX  (object_type, object_name)

evolution_run_targets
  id               VARCHAR(36) PK
  run_id           VARCHAR(36) NOT NULL FK evolution_runs(id) ON DELETE CASCADE
  seq              INT NOT NULL
  evolution_object_id VARCHAR(36) NULL FK evolution_targets(id) ON DELETE SET NULL
  member_id        VARCHAR(36) NULL        -- 进化对象成员在快照时的 id，仅审计
  object_type      VARCHAR(16) NOT NULL
  object_name      VARCHAR(128) NOT NULL
  target_version   VARCHAR(96) NOT NULL
  target_revision  VARCHAR(96) NULL
  sub_dir          VARCHAR(512) NOT NULL
  base_commit      VARCHAR(40) NULL
  UNIQUE (run_id, seq)
  UNIQUE (run_id, object_type, object_name)
```

成员唯一性只在进化对象内：保留 `(target_id, object_type, object_name)` 与 `(target_id, seq)`。`evolution_targets` 与 `evolution_target_members` 上按 `(workspace_id, object_type, object_name)` 建立的跨进化对象唯一约束在 0042 删除；同一成员可属于多个进化对象，`target_id` 的值即 `evolution_targets.id`。

### 3.2 旧表调整

- `evolution_targets`：删除 `object_type / object_name / sub_dir` 的 NOT NULL，保留一版写首个成员，供 V1 读端点与旧 run 兜底；下一版再删。对象级 `(workspace_id, object_type, object_name)` 唯一约束删除，同一对象身份可被多个进化对象选择。
- `evolution_runs`：`target_config_id` 改名为 `evolution_object_id`；旧列语义改为"首个成员"。
- `evolution_run_targets`：`target_config_id` 改名为 `evolution_object_id`；`member_id` 记录快照时命中的成员。
- `evolution_run_candidates`：已有 `object_type / object_name / object_revision` 记录命中成员，另增 `evolution_object_id`、`member_id` 与索引 `(evolution_object_id, bad_case_id)`；候选行以 `(evolution_object_id, bad_case_id)` 记录该 case 在进化对象下的归属，`included` 区分是否潜在命中。
- `probe_reports`：新增 `evolution_object_id`、`member_id` 与索引 `(evolution_object_id, member_id)`；归因报告以 `(evolution_object_id, member_id, bad_case_id)` 表达归属。

### 3.3 迁移与回填（alembic 0035 / 0042）

1. 建两张表与索引。
2. 回填成员：每条旧配置插入一条成员，取旧 `object_type / object_name / sub_dir`，定义快照从 `attribution_snapshot.definition` 迁移。
3. 回填 run 成员：每条旧 run 插入一行 `evolution_run_targets`。
4. 旧列改可空。双方言（SQLite / MySQL），回填用批量插入，单事务。

0042 在同一模型上改名与加列：`evolution_runs` / `evolution_run_targets` 的 `target_config_id` 改为 `evolution_object_id`；`evolution_run_candidates` 与 `probe_reports` 增加 `evolution_object_id`、`member_id`；删除两条跨进化对象唯一约束。候选从所属 run 回填，probe 从 `created_run_id` 与 run 成员快照回填；无 run 的历史 probe 两列为 null，旧 `cache_key` 不迁移。downgrade 只恢复列名，不恢复唯一约束。

## 4. API 契约

### 4.1 目标配置

`GET /api/evolution/targets`：

```json
{
  "items": [{
    "id": "g-skills",
    "repoUrl": "https://github.com/acme/agent-skills.git",
    "defaultRef": "v2.4.0",
    "validationProjectId": "val-skills-2026q4",
    "testProjectId": "test-skills-2026q4",
    "primaryMetricKey": "resolved_rate",
    "attributionPackageId": "default-attribute-badcases",
    "attributionSkillName": "attribute-badcases",
    "enabled": true,
    "members": [
      {"objectType": "skill", "objectName": "deep-research", "subDir": "skills/deep-research", "definition": {"commit": "a3f9c21", "digest": "…"}},
      {"objectType": "skill", "objectName": "code-review", "subDir": "skills/code-review", "definition": {"commit": "a3f9c21", "digest": "…"}}
    ]
  }]
}
```

`POST /api/evolution/targets` / `PUT /api/evolution/targets/{id}` 请求体：

```json
{
  "repoUrl": "https://github.com/acme/agent-skills.git",
  "defaultRef": "v2.4.0",
  "validationProjectId": "val-skills-2026q4",
  "testProjectId": "test-skills-2026q4",
  "primaryMetricKey": "resolved_rate",
  "attributionPackageId": "default-attribute-badcases",
  "enabled": true,
  "members": [
    {"objectType": "skill", "objectName": "deep-research", "subDir": "skills/deep-research"},
    {"objectType": "skill", "objectName": "code-review", "subDir": "skills/code-review"}
  ]
}
```

错误码：`422 REPO_INVALID`（一次 `ls-remote` 校验仓库与 ref；同一进化对象内重复成员以 `reason=member_duplicated` 返回）、`422 TARGET_CONTENT_UNRESOLVED`（成员定义读不到）。成员已被其他进化对象使用不再报错；`MEMBER_ALREADY_CONFIGURED` 保留一版枚举但不再产生。

`GET /api/evolution/targets/{id}/versions` 不变：按配置仓库返回 tags。

### 4.2 向导目录与预览

`GET /api/evolution/catalogs` 的 `skill` / `agent` 合并为按配置返回：

```json
{"targets": [{"id": "g-skills", "name": "agent-skills", "repoUrl": "…", "defaultRef": "v2.4.0",
  "versions": ["v2.4.0", "v2.3.1"],
  "members": [{"objectType": "skill", "objectName": "deep-research", "subDir": "skills/deep-research"}]}]}
```

三个 preview 请求体用 `evolutionObjectId`，`targetId` 为保留一版的别名；保留 `targetType / targetName / targetVersion` 作为兼容输入（映射到"含该对象的进化对象"），旧对象路径只接受唯一匹配，多条返回 409 `EVOLUTION_OBJECT_AMBIGUOUS`。

### 4.3 启动

`POST /api/evolution/launch`：

```json
{"evolutionObjectId": "g-skills", "targetVersion": "v2.4.0", "from": "2026-10-12", "to": "2026-11-09",
 "policy": {"preset": "default"}, "cacheEnabled": true, "eval": {"mode": "ai-eval-platform"}}
```

后端逐成员解析 digest，冻结成员快照；`eval_config` 增加 `subDirs` 列表与共享的 `subDir`（首个成员，兼容）。`evolutionObjectId` 是首选输入，`targetId` 保留一版别名；两者同时给出且不一致时请求校验失败。

### 4.4 run 投影

`GET /api/evolution/runs/{id}` 新增 `targets[]`，旧 `target` 保留首个成员：

```json
{"target": {"type": "skill", "name": "deep-research", "version": "v2.4.0", "targetRevision": "digest:…"},
 "targets": [
   {"objectType": "skill", "objectName": "deep-research", "targetVersion": "v2.4.0", "targetRevision": "digest:…", "subDir": "skills/deep-research"},
   {"objectType": "skill", "objectName": "code-review", "targetVersion": "v2.4.0", "targetRevision": "digest:…", "subDir": "skills/code-review"}
 ]}
```

run card 增加 `evolutionObjectId` 与 `evolutionObjectName`；七步 `StepRangeCondition` 增 `evolutionObjectId` 与 `targets[].memberId`；第 2/3/5 步的行读 `candidate.member_id` / `candidate.object_name` 标注命中成员。

## 5. 后端流程

### 5.1 保存配置

1. `_normalize_write`：逐成员校验名称、子目录；同一进化对象内成员去重；允许成员被其他进化对象复用。
2. `_validate_remote`：一次 `git ls-remote` 校验仓库与 ref。
3. `TargetDefinitions.freeze`：逐成员读 `{sub_dir}/SKILL.md` 或 `AGENT.md`，写成员定义快照。
4. 同事务写 `evolution_targets` 1 行 + `evolution_target_members` N 行；置 `attribution_due=now` 触发绑定。

### 5.2 绑定归因

`BindingWorker` 按进化对象领 claim：快照存 `members[]`（各自 version / revision / definitionKey / memberId）→ `MatchCondition` 带 `evolution_object_id` 与成员列表 → `list_object_events` 用 IN 查询，任一成员出现即关联 → `potential_cases` 用 `case.object_name ∈ 成员` → 完成判定按 `latest_candidate_reports` 查最新报告——单成员条件按各自成员身份、多成员条件按进化对象联合行（见下），缺的进同一批归因。候选写入 `(evolution_object_id, member_id)`；归因 manifest、缓存键与 `probe_reports` 写入同一对归属列。每个 case 在各自进化对象下独立成行、独立缓存，互不覆盖；单个成员级归因失败只写该候选的 durable 失败标注，不阻塞同批其他报告；重试沿用同一 `attribution_generation`，已完成 case 不重复。case 自身对象不是成员时不再进入 object scope 兜底：object scope 不再产生新报告（`_build_input` 拒绝 object 分支，object 死代码与对象桶新写入退场），历史 object 报告保持可读、对象桶继续服务旧数据，`OBJECT_LEVEL_UNATTRIBUTED`/`OBJECT_LEVEL_ATTRIBUTION_FAILED` 常量为历史 job observation 的读端保留；多成员候选（含 BindingBatch）一律按下两段的整对象联合归因执行，self 与 discovery 同规则，上报成员与 Session 命中只是提示。单成员 run 仍走唯一成员的兼容路径。

多成员 run 与 BindingBatch 的每个纳入 case 一律整对象联合归因，self 与 discovery 同规则：不按声明对象或上报成员预绑定，也不要求 Session 成员命中；`candidate.member_id`（上报成员）与 Session 命中清单只作为 `reportedBy`/`hitMembers` 提示随输入下发，不构成输出白名单，每个 case 恰好执行一次 Skill 调用。`evolution_run_candidates.probe_id` 只保留首个报告指针，run 级 `evolution_run_candidate_probes` 记录全部报告（run+case+member 唯一）。聚类读取 run-report 关联，而不是单个 candidate 指针；单成员 run 仍走唯一成员兼容路径。

多成员 run 中每个纳入 case 都做一次整对象联合归因：`AttributionInput.scope="joint"`，目标为进化对象 id，`members[]` 携带全部冻结成员的 `type:name@version`、`subDir`、revision 与定义摘要，缓存键覆盖 case + 全部成员身份/版本 + Skill + policy + context；object scope 不再产生新报告，历史 object 报告保持可读。报告契约升级为 `probe-report/v3`：`target_scope="joint"`，`findings[]` 由 Skill 基于证据输出 0..N 个成员结论，每个 finding 带 `member_id`/对象身份、`role`（primary/contributing/non_target）、结论、分类、问题、分析与证据；0 个 finding 写 `outcome="unattributed"` 的 case 级结果。0 个 finding 的联合行按 case 级 verdict 落 `conclusion`：`non_target` 保持 `non_target`，`inconclusive` 保持 `inconclusive`，legacy `attributed` 但没有成员 finding 归一为 `non_target` 并记 `ATTRIBUTION_WITHOUT_MEMBER` warning；三种都写 `outcome="unattributed"`、不进入成员/对象簇，也不产生 case failure。平台把 findings 拆成每个成员一份 `probe_reports` 行（独立 `member_id`、`probe_object`、派生 `cache_key`，`report_payload.joint_probe_id` 关联），另写一份 `member_id=null` 的联合行（`attribute_type=null`，不进入聚类）；`evolution_run_candidates.probe_id` 指向首个报告，run 级 `evolution_run_candidate_probes` 记录全部行。无成员结果的联合行不进入成员/对象簇；单成员 run 保持唯一成员兼容路径与旧 v2 报告读取。

成员级归因失败以 case 为单位持久化：`evolution_run_candidates.attribution_failure` 保存脱敏后的原因（`timeout` / `provider_error` / `report_invalid` / `evidence_unavailable` / `unknown`）、错误类型、detail、成员或成员集合与尝试信息（形状见 [06 §5.9](06-database-design.md)）。失败 case 不写 `probe_reports`、不进入聚类；第 4 步把它投影为独立失败行，成功成员报告与历史 run 的对象级未归因行保持原样。联合报告的构造/校验错误按 `report_invalid` case failure 处理，不阻塞同批；批次即使因 run 级错误中止，已分类的 case failure 也先写入候选再上抛。部分失败不写 `run_blocked`：run 继续写 stats（`stats.failed` 为失败 case 数）、推进到第 4 步，`attribution_partial` warn 事件说明保留其他报告并继续；全部失败时同样不 blocked，本轮没有新增或复用报告时事件以 `source=empty` 标出没有可聚类来源。失败 case 可在 run 仍停在归因阶段时经归因 job retry 只补缺失报告：job 须为 `completed` 且 `failed>0`，run `progress_unit=4`，归因复审未打开/冻结/空名单；run 已离开第 4 步或复审已打开/冻结/空名单后不回填（实现见 [07 §5.13.2](07-backend-implementation.md)）。历史 run 的对象级报告失败仍以 `OBJECT_LEVEL_ATTRIBUTION_FAILED` 显式 skip 记录在第 4 步横幅，不升级为 case failure；新 run 不再产生对象级 skip（object scope 不写新报告）。

### 5.3 启动与准备

`launch` 按 `evolutionObjectId`（`targetId` 为兼容别名）取进化对象 → 逐成员 `resolve` → `create_run` 同事务写 run + `run_targets` → prepare 逐成员 `freeze_revision`，`git cat-file -t {base}:{sub_dir}` 校验每个成员目录，任一缺失 `stage="subdirectory"`。

### 5.4 Patch 与评测

- 聚类键包含归因成员：`(member_id, type/root cause)`；同一 case 的多份成员报告进入各自成员的簇，历史 run 的对象级报告进入独立桶；`probe_clusters.member_id` 记录簇成员。
- `_allowed_paths` 按簇成员取该成员子目录（历史对象级簇为成员并集）；`_edit_prompt` 写“本簇归因成员，只修改该成员”；提交主题与“## 问题”写成员；跨成员修改拆成另一个成员簇/轮次，不静默合并。
- `EvalRequest.targets[]` → 平台 `asset_paths` 列全部成员 built path、`asset_types` 多 key；baseline 与 candidate 用同一冻结成员集合。
- `best_version` 取配置基线（成员共用），指标是整个 run 的一个分数。

## 6. 前端设计

### 6.1 配置弹窗

共享块（仓库、基线、归因 Skill、验证集/测试集 ID、主指标）+ 成员行（类型、名称、子目录）+ 「再加一个成员」。保存一次提交一条配置；错误定位到 `members[i].field`。启用/停用不在表单里切换（与本仓库 #628 的结论一致）：停用配置在总览的「已停用对象」分组里置灰展示，点「启用」恢复。

### 6.2 配置列表与总览

- 配置列表：一行一条进化对象，成员 chips 作明细；删除确认用进化对象名。
- 进化对象总览：按进化对象聚合潜在 bad case 与关联 Session，成员作为 chip 与明细；同一 case 在多个进化对象下分别计数，workspace 汇总不默认去重。case 表列名为「进化对象 · 成员」，单元格显示 `进化对象名 · 成员名@版本`；旧行找不到对象名时回退为 case 自身对象名。

### 6.3 启动向导

单选进化对象（保留现有下拉交互）+ 只读成员面板 + 版本 + 共享测试工程摘要；请求体带 `evolutionObjectId`（`targetId` 为兼容别名）。

### 6.4 run 详情

标题「配置名 N 个对象」；第 1 步展示成员与子目录、共享测试工程、改动范围；工作区折叠显示改动范围；第 2/3 步显示命中成员，第 3 步的行另列「上报成员（提示）」、case 对象与 Session 命中成员分列；潜在关联的对象级标注是报告驱动的：仅当 case 关联报告含 object scope 报告（历史 run）才标「对象级」，新 run 的多成员行一律显示联合口径（「联合待归因」副标）。第 4 步按 case 分组：每个 case 都有一行统一组头（来源 bad case、case 对象与右侧固定的报告数/失败/无报告 badge），单报告、多报告、失败与无报告共用同一结构；组内每份报告一行紧凑元信息（归因成员、归因报告 ID、分类、结果来源、置信度、本次聚类、反馈）+ 一行全宽描述，描述默认 2 行并在溢出时原位展开；组间实线，组内报告之间虚线。成员级报告以「归因成员」标注，联合归因显示「归因结论 · 联合归因 N 个对象」，展开后逐对象显示主因/次因/非目标、结论、分类、问题、分析与证据；单成员结果仍显示成员行，历史 run 的对象级报告标「对象级」，无成员结果标「未归因到成员」并显示 case 级原因，不伪造空的成员行。成员级归因失败的 case 追加独立的「归因失败 · <原因>」行与徽章，行内展开成员、错误类型、脱敏 detail、尝试次数与起止时间，同一 case 的成功成员报告保留。统计卡保留成员报告口径并增加「联合归因 / 多对象 case / 未归因到成员」与「归因失败 N」；部分失败用 warn 横幅说明保留其他报告，不出现 blocked 横幅，运行列表卡片也不因单 case 失败进入 blocked。第 4 步仍处归因阶段且最近 job 为 `completed`、`failed>0` 时，部分失败横幅/失败行提供 job retry 入口，只补失败 case；run 已离开第 4 步或复审已打开/冻结/空名单后不回填（交互见 [08 §10.2](08-frontend-implementation.md)）。历史 run 的对象级报告失败仍显示为显式 skip，不进入失败行，新 run 不再产生对象级 skip。运行列表卡片读取 `targets[]` 渲染全部成员 chip，旧数据回退 `target`。第 5/6 步的来源 case 沿用报告的成员/对象级归属，不把 case 自身对象当成成员。

### 6.5 原型截图

截图只在本地保留，不随仓库分发（`.gitignore` 已忽略全部图片格式）。四个目标态页面：

- **配置弹窗**：共享块（仓库 / 基线 / 验证集与测试集工程 ID / 主指标 / 归因 Skill）+ 可增删的成员行。
- **向导第 1 步**：单选一条配置，成员只读列出，版本与测试工程共用。
- **run 详情**：配置名 + 成员 chip + 共享测试工程 + 改动范围。
- **工作区**：改动范围列出每个成员目录的 glob。

复现：本地打开原型（`?u=admin&page=overview&tab=targets`、`?demo=wizard1`、`?demo=run`），或运行 `plans/ui-prototype-v2/evidence/multi-object-target/capture.mjs before|after` 重新生成前后截图（before 态取 `git show HEAD` 的原始原型）。

## 7. 兼容与迁移

- 旧列保留一版、写首个成员；V1 读端点与历史 run 语义不变。
- 旧 run 无成员行时读路径回退旧列。
- 旧 probe 的 `evolution_object_id` / `member_id` 为 null，按对象名对所有匹配的进化对象可见；新报告两列非空。旧 `cache_key` 不迁移、保持可读；新 key 带进化对象与成员。
- 同一成员可属于多个进化对象；同一进化对象内重复仍返回 422。旧对象入口只接受单匹配，多条返回 409 `EVOLUTION_OBJECT_AMBIGUOUS`。
- `targetId` 是 `evolutionObjectId` 的保留一版别名；`MEMBER_ALREADY_CONFIGURED` 客户端从 409 变为保存成功。
- 0042 的 downgrade 只恢复列名，不恢复跨进化对象唯一约束。

## 8. 测试与门禁

- API：成员 CRUD、对象内重复 422、跨进化对象复用、级联删除、0035/0042 回填、旧 run 兜底、legacy probe 读取、归属列与缓存键、歧义解析、并集匹配、多目录 patch、多资产评测。
- 契约：OpenAPI 重生成与 `contract:check`；新错误码 `EVOLUTION_OBJECT_AMBIGUOUS`。
- 前端：配置弹窗、列表、向导、run 详情、总览组件测试；「进化对象 · 成员」展示与歧义选择；E2E 加"一条配置两成员一次 run"。
- 门禁：`pnpm lint:api`、`typecheck:api`、`test:api`、`test`、`typecheck:web`、`contract:check`、`test:e2e`、`verify:flow`、`verify:docs`。

## 9. 风险与非目标

风险：身份迁移（成员表承担身份、旧列过渡）、同一 case 在多进化对象下的候选/归因行随对象数增长、共享测试工程的硬约束、新旧归因缓存键并存、patch 范围放宽后的归属审计、绑定批次失败粒度。

非目标：不改评测平台资产契约；不支持跨仓成员；不新增 `evolution_objects` 或潜在关联表；不做进化对象合并/成员移动；不改归因 Skill 执行器与提示词协议；不改 V1 六步游标映射；不在本设计内做"每成员独立评测工程"。

## 10. 原型与证据

- 原型：`plans/ui-prototype-v2/harness-evolution.html`（`?u=admin&page=overview&tab=targets`、`?demo=wizard1`、`?demo=run`）。
- 取证脚本：`plans/ui-prototype-v2/evidence/multi-object-target/capture.mjs`；内联脚本 `embed.py`。
- 截图只在本地保留（不进仓库）；评审以本地原型与重新生成的截图为准。
