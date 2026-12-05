# Issue #820 SKILL/AGENT 统一前缀指纹匹配实现计划

> 实现契约：`.agents/flow/issues/bugfix-unified-prefix-fingerprint-matching.md`（GitHub #820，flow id `bugfix-116`）；UI 契约：`plans/ui-prototype-v2/harness-evolution.html` 的 `v2TargetDetailCard`（行 8002–8107）与向导第 1 步 `wz-callout`（行 7172）；CSS 见行 1575–1584、1580–1583。交互问题从 `plans/fullstack-design` 取答案，不询问提出人。

**目标：** SKILL/agent 目标按可配置分隔符 `HE_TEMPLATE_SEPARATOR`（默认 `$ARGUMENTS`）切成有序块并冻结进 run 成员快照；轨迹侧为每次 skill 注入 / agent 定义计算并持久化两级多项式前缀指纹；匹配层在同一过滤单点改为按序块匹配（块 0 锚头、中间块顺序枚举最早命中、末块锚尾，全部块命中才关联）；总览把对齐成功的实例 digest 归入模板 digest 桶并返回 `occurrences`，未匹配实例指纹并入单一计数；向导第 1 步对含分隔符成员渲染 info callout；旧数据靠 parser bump + `replay_scope=all` 回填。

**架构：** 指纹原语放 `app/utils/definition.py`（trace 与 target 共用一个实现）；分块与按序匹配放 `app/service/evolution/template_blocks.py`；`ResolvedTargetVersion` 携带块结构，`TargetContentResolver` 在内容读取处切块；`MatchTarget` 携带块，`PotentialMatcher.associated_sessions_from` 是唯一过滤单点；`evolution_run_targets.blocks` 冻结块列表；`agent_events.body_fingerprints` 存 61-bit hex 前缀和；总览 `_analyse_target` 把版本发现挪到事件快照之后做对齐与计数。

**Scope（issue yaml）：** `.agents/**`、`apps/api/alembic/**`、`apps/api/app/config.py`、`apps/api/app/db/**`、`apps/api/app/service/acquisition/**`、`apps/api/app/service/evolution/**`、`apps/api/app/service/overview/**`、`apps/api/app/utils/definition.py`、`apps/api/tests/**`、`apps/web/src/**`、`packages/contracts/**`、`docs/architecture*`、`plans/**`、`tests/e2e/**`、`.env.example`。**不得越界：** `apps/api/app/api/**` 不在 scope —— 新端点必须挂到已有 `service/evolution/probe_query.py` 并由既有路由文件暴露；若必须改 `api/`，先在计划中登记并扩 scope（见「交互问题」第 10 条）。

## 算法参数（已逐位复核 issue 三场景）

- 模数 `M = 2^61 − 1 = 2305843009213693951`（61-bit）。
- 行指纹：对 `line + "\n"` 的 UTF-8 **字节**序列做多项式滚动哈希，`h ← (h·333331 + b) mod M`，初值 0。每个逻辑行都带行尾换行，**末行也带**。
- 前缀和：`prefix[0] = 0`，`prefix[i+1] = (prefix[i]·1000003 + line_fp[i]) mod M`；落库值为 `prefix[1..L]`，每项 16 位小写 hex（`format(v, "016x")`）。
- 区间指纹：`range(i, j) = (prefix[j] − prefix[i]·1000003^(j−i)) mod M`（0-based 半开）。
- 复核结果：场景三 15 个前缀值全部吻合；场景一以本仓 `.agents/skills/pr-review/SKILL.md` 去掉 frontmatter 后 58 行、分隔行 0-based 第 2 行，块 0 = `1e6956cae581bd4c`、块 1 = `17348cb6fe40a240`，轨迹前缀 `0027a3fbe6098c74 / 1e6956cae581bd4c / 15357e534a55c7d7`、`range_T(5,60) = 17348cb6fe40a240`。

## 交互问题的设计答案

| 问题 | 答案来源 | 决定 |
|---|---|---|
| 两侧正文如何归一化 | 07 §5.12「按与 parser 相同的 normalize_definition_body」 | 两侧都先 `normalize_definition_body`（target 侧先 `strip_definition_frontmatter`），再按 `\n` 切行，每行补 `\n` 后求行指纹；`definition_hash` 仍是对同一归一化正文的 sha256，身份/缓存键/报告不动 |
| 分割行如何切块 | issue 实现内容 | `normalize` 后逐行找 `separator in line` 的行；分割行本身不进任何块（归入未知跨）；相邻分割行产生的空块跳过并计入 `empty_blocks` 诊断；首行或末行是分割行记 `edge=True` |
| 无分隔符成员 | issue 场景二 | 单块 = 整个正文，块 0 同时锚头锚尾，语义等价于旧 sha256 精确匹配；走同一流程 |
| 目标侧无内容可读（`digest:`/`tag:`/`provider:` 前缀输入、knowledge） | 05 §4.20 | `blocks=None` → 匹配层走旧候选集合路径（含 sha256 等值），行为与升级前一致 |
| 轨迹事件无指纹（存量未回填） | issue 老数据兼容 | `body_fingerprints IS NULL` → 走旧候选集合路径；向导/启动路径 `observed_revisions=None` 时保持按名称关联；只漏配不错配 |
| 成员 `matchByName=true` | 07 §5.12 + bugfix-73 | 完全忽略版本/块过滤（名称匹配分支），与现状一致 |
| 指纹事件的对齐失败 | issue 退化语义 | 该事件不参与该成员关联；成员未开 `matchByName` 时 Session 不关联 |
| sha256 整体等值 | issue「可保留为短路」 | 事件 `definition_hash == target digest` 时直接视为命中（已证明正文相同，免块匹配） |
| 总览版本桶 | 05 §4.18 + issue | 先加载事件（含指纹），对每个带 ref 的版本解析模板块，事件对齐到任一模板 → 记为该模板 digest 桶；未对齐保留实例 digest；`occurrences` = 落入该版本桶的事件数；成员至少一个模板含分隔符即 flagged，`separator` 回传；未匹配数 = flagged 时 `ref is None and not template` 的 digest 版本数 |
| 向导提示在哪一步 | 原型行 7172（第 1 步，`.wz-note` 之后） | 新增只读端点 `POST /api/evolution/preview/target-hint`（同一条件归一化），向导第 1 步在目标+版本就绪后拉取并渲染 callout；不自动改任何成员开关 |
| 回填管理入口 | bugfix-84 + issue | `POST /api/acquisition/replay` 扩展 `workspaceId`：解除该空间全部根的 waiver 并把 sync job 限定为这些根；`rootIds` 路径同样把 job 限定为请求的根；二者互斥 |
| 资源采购 | 本计划评估 | 不需要；fake provider + 本地 sqlite + 本地浏览器即可 |
| 合并方式 | 交付规则 | 人合并 PR；不启用 auto-merge |

## Task 1: 指纹原语与模板分块（RED → GREEN）

- [ ] `app/utils/definition.py`：新增 `FINGERPRINT_MODULUS`、`LINE_BASE=333331`、`PREFIX_BASE=1000003`、`line_fingerprint(line)`、`body_fingerprints(text) -> tuple[str,...] | None`（`normalize_definition_body` 为 None 时返回 None）、`fingerprint_range(prefix, start, end)`、`parse_fingerprints(value) -> tuple[int,...] | None`（接受 JSON 列表[str]，非法返回 None）、`TemplateBlock` 冻结数据类（`line_count:int`、`fingerprint:int`，`to_json()` → `{"lineCount","fingerprint":"016x"}`，`from_json()` 容错）。所有导出带 docstring，非 void 写 `Returns:`。
- [ ] `app/service/evolution/template_blocks.py`：`TemplateStructure(blocks, separator_lines, edge, empty_blocks)` + `has_separator`；`split_template(body, separator)`；`blocks_from_json(value)`；`match_blocks(prefix, blocks)`：块 0 `range(0,c0)==fp0` 且 `L≥c0`；中间块在 `[cursor, L−剩余]` 枚举取最早命中；末块唯一候选 `i=L−cn`；全部命中才 `True`；空 `blocks` 返回 `False`。
- [ ] `tests/bugfix-unified-fingerprint/test_fingerprints.py`：三场景数值断言（场景一直接读 `.agents/skills/pr-review/SKILL.md`）、篡改任一非跨行拒配、无分隔符单行改一字拒配、贴边（首/末行分割）与相邻分割行（空块）诊断、中间块错位拒配、`match_blocks` 单块等价于整体相等。

## Task 2: 轨迹侧指纹、持久化、parser bump 与回填入口

- [ ] `parsers/base.py`：`TraceEvidence.body_fingerprints`、`ParsedEvent.body_fingerprints`、`ParsedTranscript.agent_body_fingerprints`、`ParseContext.agent_body_fingerprints`、`set_agent_definition(..., body_fingerprints=)`、`_resolve_event_revisions` 把 skill 证据指纹绑到对应 skill 事件。
- [ ] `parsers/claude_code.py`：`_skill_injection` 返回四元组（追加 `body_fingerprints(body)`）；`_record_agent_definition` 计算 `body_fingerprints(body)` 传入 `set_agent_definition`；`parser_version = 9`；`replay_scope = "all"`。
- [ ] `agent_tree.py::_apply_agent_revisions`：把子 transcript 的 `agent_body_fingerprints` 挂到父节点 `kind=agent` 事件（`event.body_fingerprints or transcript.agent_body_fingerprints`）。
- [ ] `db/models/domain.py`：`agent_events` 增 `body_fingerprints JSON nullable`。`db/models/evolution.py`：`evolution_run_targets` 增 `blocks JSON nullable`，`EvolutionRunTargetRecord.blocks: tuple[TemplateBlock,...] | None`，`record_from_evolution_run_target` 解析。Alembic `0045_body_fingerprints.py`（复用 0044 的 `_has_table/_columns` 与 batch 模式）。
- [ ] `db/crud/acquisition_replay.py` 事件插入写 `body_fingerprints`（list[str] 或 None）；`db/crud/evolution.py::_run_target_rows` 写 `blocks`；`db/crud/potential.py`：`ObjectEventRecord.body_fingerprints`，`list_object_events` select 并解析；`db/crud/overview_targets.py`：新增 `ObjectVersionEventRecord(object_version, object_revision, definition_hash, body_fingerprints)` 与 `list_object_version_events(session_ids, object_type, object_name)`（逐事件，不 distinct）。
- [ ] 回填入口：`ReplayTriggerRequest` 增 `workspace_id`（alias `workspaceId`），`root_ids` 改为可选，校验器要求二者恰一；`ReplayWaiverService.unwaive_workspace(workspace_id) -> list[str]` 返回解除的根；`SyncCoordinator.trigger(source, created_by, root_ids=None)` 把 `rootIds` 写进 job payload，`_handle_sync` 透传 `root_ids`；端点按 `workspaceId`/`rootIds` 限定。**注意：`api/acquisition.py` 与 `service/acquisition/**` 不在 issue scope —— 实现时若 `verify:flow --diff` 报红，按「交互问题」第 10 条扩 scope 三件套（zh/en yaml 同步）。**
- [ ] 测试 `tests/bugfix-unified-fingerprint/`：`test_trace_fingerprints.py`（合成 JSONL：isMeta skill 注入含 `$ARGUMENTS` 实参替换 → 事件指纹非空且 `definition_hash` 与 v8 相同；prompt_snapshot agent 定义 → 父 `kind=agent` 事件指纹；`parser_version==9`、`replay_scope=="all"`）、`test_replay_backfill.py`（v8 残留根重放后指纹非空、`definition_hash` 不变；`source_locator IS NULL` 根记 `MISSING_PAYLOAD_SOURCE`；`POST /api/acquisition/replay` 的 `workspaceId` 只解除该空间根、`rootIds` 只重放请求的根、二者同给/同缺 422）。

## Task 3: 配置、目标侧分块、匹配层与向导提示

- [ ] `config.py`：`template_separator: str = Field(default="$ARGUMENTS", min_length=1, max_length=64)`；`.env.example` 登记 `HE_TEMPLATE_SEPARATOR=$ARGUMENTS`；`main.py` 构造 `TargetContentResolver(..., separator=settings.template_separator)`。
- [ ] `target_content.py`：`ResolvedTargetVersion` 增 `blocks: tuple[TemplateBlock,...] | None = None`、`has_separator=False`、`separator_edge=False`、`empty_blocks=0`；skill/agent 内容读取后 `split_template` 填充；`resolve_target_members` 用 `replace` 保留新字段。
- [ ] `potential.py`：`MatchTarget` 增 `blocks`、`has_separator`；`target_match_condition` 透传；`associated_sessions_from` 的过滤改为 `_event_matches(event, target, observed_revisions)`：`match_by_name` → True；`blocks and event.body_fingerprints` → sha256 短路或 `match_blocks`；否则旧候选集合路径。`binding_worker.py` 成员快照写 `blocks` 并透传 `MatchTarget`（存量快照缺 `blocks` 时重新 resolve 一次）。
- [ ] `launch.py::_run_values` 每成员写 `"blocks": [b.to_json() ...] | None`；`prepare.py::_condition` 从 `run.targets[*].blocks` 解析 `blocks_from_json` 透传。
- [ ] `probe_query.py`：新增 `TargetHintRequest(PreviewCondition)` 与 `TargetHintResult{separator, members[{objectType,objectName,hasSeparator,edgeSeparator,emptyBlocks,matchByName,resolved}], suggestNameMatch}`；`PotentialPreviewService.target_hint()` 复用 `_condition` 的配置/版本解析；三段预览响应（`SessionPreviewResult`/`PotentialPreviewResult`/`AttributionPreviewResult`）增 `hint: TargetHintResult | None = None`。路由：在既有 `api/evolution_*.py` 挂 `POST /api/evolution/preview/target-hint`（若路由文件不在 scope，按第 10 条扩）。
- [ ] 测试：`tests/bugfix-unified-fingerprint/test_matcher_blocks.py`（m10-02 harness：flagged 成员 `blocks` + 实例 digest 事件带指纹 → 关联；篡改 → 不关联；`matchByName` → 名称关联；NULL 指纹 → 旧路径；knowledge/`digest:` 输入 → 旧路径）、`test_target_content_blocks.py`（`FakeDefinitionSource` 带分隔符 → `blocks`/`has_separator`；`digest:` 输入 → `blocks=None`；贴边 → `separator_edge`）、`test_launch_snapshot_blocks.py`（run 成员快照冻结 blocks；prepare 条件带 blocks）、`test_target_hint_api.py`（含分隔符成员 → hint；无分隔符 → `hasSeparator=false`；不自动改 `matchByName`）。

## Task 4: 总览归桶与 occurrences

- [ ] `service/overview/targets.py`：`TargetVersionLabel` 增 `occurrences:int=0`、`template:bool=False`；`TargetAnalysis` 增 `separator: str|None=None`、`templates: frozenset[str]`、`unmatched_versions:int`（属性：flagged 时数 `ref is None and not template and digest` 的版本）。`_analyse_target` 非 name-matched 分支：先 `list_object_version_events`，对 labels0 中带 ref 的版本取模板块（优先 run 快照 `TargetRunVersionRecord.blocks`，否则 `_resolve_version` 内容解析，受 deadline 约束），逐事件对齐（`definition_hash` 等值或 `match_blocks`）→ 记为 `(None, "digest:<template>")`，再用对齐后的 observed 建 labels；按 label.aliases 统计 `occurrences`；`_resolve_label` 为合并标签补 `blocks`（digest 以标签为准，不信任重读）；`_match_condition`/`_evaluate_resolved` 透传 `blocks`；`_merge_analyses` 合并 `separator`/`templates`。
- [ ] `target_schemas.py`：`TargetVersionOption` 增 `occurrences:int=0`、`template:bool=False`；`TargetDetailVersion` 增 `occurrences:int=1`、`template:bool=False`；`TargetDetailTarget` 增 `separator: str|None=None`；`TargetDetailStats` 增 `unmatched_versions:int=0`；`detail()` 的「覆盖版本」仍返回已选版本数（前端按原型决定展示）。
- [ ] 测试：扩展 m11-03/m11-04 的总览 fixture（`tests/m11-03*`/`m11-04*` 目录或新建 `tests/bugfix-unified-fingerprint/test_overview_buckets.py` 用 m11 harness）：flagged 成员 3 条对齐实例 + 1 条未对齐 + 1 条精确 → `versions=[模板, 实例]`、`occurrences` 4/1、`stats.unmatchedVersions=1`、`byVersion[模板].template=true`、模板版本 potential 含对齐会话的 case、`versionOptions` 全量。

## Task 5: 前端

- [ ] `pnpm contract:generate` 重生成 `packages/contracts/openapi.json` 与 `src/generated/api.d.ts`（禁止手改）。
- [ ] `api/evolution.ts`（或既有 preview api 模块）增 `previewTargetHint(wid, body)`；`LaunchWizard.vue` 第 1 步：`watch([targetId, targetVersion])` 防抖 400ms 拉取 hint（失败静默清空），在版本说明 `.f-note` 之后渲染原型 callout（`data-testid="wizard-separator-callout"`，`wz-callout/wz-callout-icon/wz-callout-main`，文案逐字：标题 `检测到分隔符 {sep}`，正文 `关联将启用前缀指纹（未知跨不限长，按块指纹匹配）。分隔符贴边（首/末行）时建议开启成员的名称匹配。`）；三段预览若有 `hint` 也回填。
- [ ] `TargetDetailCard.vue`：工具栏进化对象旁 `分隔符 {sep}` 徽标（`td-sep-badge`）；分布区只渲染 `template || !separator` 的行，行标签 `<span class="mono">{ref}</span><span v-if="occ>1" class="td-occ">×{occ}</span><span v-if="template" class="td-sep-badge" title="…">模板</span>`；末尾 `未匹配 N 个版本` 行（`td-unmatched`，右列 `实例指纹 · 未对齐`）；「覆盖版本」格 flagged 时显示模板版本数并附 `未匹配 N` 小字（`td-cell-sub`）；脚注 `已匹配 N 个版本 · 未匹配 N 个实例指纹（未通过指纹对齐，不计入版本分布） · {scopeText}`；筛选下拉保持全量。CSS 复刻原型 1575–1584 行（颜色改用设计 token，`verify:web-style` 必须绿）。
- [ ] 组件测试：`TargetDetailCard.test.ts` 增 occ/模板徽标/未匹配行/覆盖版本小字/无 separator 时旧行为；`LaunchWizard.test.ts` 增 callout 渲染与无提示时不渲染。

## Task 6: 契约、文档、Agent Note 与流程

- [ ] `docs/architecture.md` 证据行补「skill/agent 按分隔符分块的前缀指纹对齐」语义，`.en.md` 对应，`pnpm record:i18n -- docs/architecture.md docs/architecture.en.md`。
- [ ] 05 §4.18 补 `occurrences/template/separator/unmatchedVersions` 与归桶口径；§4.20 补 `target-hint` 端点与 `hint` 字段；06 新列 `agent_events.body_fingerprints`、`evolution_run_targets.blocks` 与 parser bump；07 §5.12 过滤单点改按序块匹配与退化语义；08 §6 补 occ/模板/未匹配渲染与向导 callout。各节中英成对按 `docs/i18n/README.md` 处理（`plans/fullstack-design` 若有配对要求则 `record:i18n`）。
- [ ] Agent Note `.agents/notes/implemented/architecture/2026-12-05-unified-prefix-fingerprint-matching.md`（+ `.en.md` + `.i18n.yaml`）：Problem/Decision/Alternatives（10 行滑窗、集合式存在性、#776 两段式、body hash 等值）/Consequences；回填 issue `adr`；issue `status: ready → in-progress`（zh/en yaml 逐字节一致）。
- [ ] 全部门禁：`pnpm lint:api`、`pnpm typecheck:api`、`pnpm test:api -- tests/bugfix-unified-fingerprint tests/m10-02-potential-matcher tests/m13-01-body-hash-attribution tests/bugfix-skill-name-match tests/m9-02-trace-metadata-completion-parser`、`pnpm test:db`、`pnpm lint:web`、`pnpm typecheck:web`、`pnpm test:web -- target`、`pnpm contract:check`、`pnpm test:gates`、`pnpm verify:web-style`、`pnpm verify:flow`、`pnpm verify:flow -- --diff origin/main`、`pnpm lint:docs`、`pnpm verify:docs`。

## Task 7: PR、检视、烟测、合并

- [ ] PR 标题含 `(#820)`，描述引用 #820 与原型差异；等 CI 全绿。
- [ ] `pr-review` 产出 `plans/2026-12-05-pr<PR>-review.md`；`pr-review-fix` 处理需修复意见。
- [ ] `computer-use-smoke-reporting` 生成 `reports/` HTML（不入库），截图与原型对照，内容和截图放 PR 描述。
- [ ] 人合并 PR；合并后按 flow 规则闭环 #820（必要时 close PR）。

## 风险与边界

- 启动路径从「按名称关联」收紧为「带指纹事件须对齐」：旧版本技能的会话不再与 `main` 启动关联，这是本 issue 的目标语义；`matchByName` 仍是显式出口。
- 回填窗口内 NULL 指纹事件走旧路径，统计随回填推进漂移属预期。
- 总览模板块解析受 deadline 约束；解析失败的版本无块 → 旧路径，不阻塞页面。
- `api/` 路由文件与 `service/acquisition` 若因新端点/回填入口需要改动，必须先扩 issue scope 三件套，否则 `verify:flow --diff` 红。
- 合并由人执行；不启用 auto-merge。

## 验证基线

```sh
pnpm test:api -- tests/bugfix-unified-fingerprint tests/m10-02-potential-matcher tests/m13-01-body-hash-attribution tests/bugfix-skill-name-match
pnpm test:web -- src/pages/overview src/pages/evolution/components/LaunchWizard
pnpm contract:check
pnpm verify:flow
pnpm verify:docs
```
