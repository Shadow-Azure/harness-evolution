# 06 · 数据库表结构设计

> 本文回答：数据怎么存、表怎么建、索引怎么加、迁移怎么管理、哪些表由谁写入。
> 前置：[04 后端架构](04-backend-architecture.md)；配套：[05 接口设计](05-api-design.md) · [07 后端实现](07-backend-implementation.md)。
> 2026-10-22 数据模型修订：问题侧改为外部写入的 `bad_cases` + 归因结论 `probe_reports`；自进化聚类结果落 `probe_clusters`（按 run 归属）。
> 2026-11-11 V2 修订：`probe_reports` 继续承载对象·版本级归因明细，`bad_case_analysis` 原位改造成一 case 多归因的关联表；`probe_clusters` / `probe_cluster_probes` 保留原名并扩展语义；新增 `evolution_run_candidates`；详见 §4.2、§5.3–§5.4、§5.11 与 §9。

## 1. 存储策略与跨库约定

- **默认 MySQL 5.7+ 主库，库与表支持 `utf8mb4` 或 `utf8`（utf8mb3）**；SQLite 仅用于测试与本地开发便利。连接差异由 `Database` 接口的两个适配器吸收（[04 §4](04-backend-architecture.md)），Repository 与表结构不区分方言；对象名等精确匹配用 `CAST(... AS BINARY)`，不依赖库表排序规则。
- **三类表的写入方要分清**：

| 类别 | 表 | 写入方 | 我们的权限 |
|---|---|---|---|
| 轨迹侧 | `trajectory_payloads`（外部写）、`source_records`、`session_families`、`agents`、`user_turns`、`agent_events`、`sync_runs`、`sync_lock` | 本服务（source_records/归一化） | 读写（payload 表只读） |
| 问题侧 | `bad_cases`、`bad_case_analysis`、`probe_reports` | 上报接口写 `bad_cases`；归因由对象绑定批次或自进化 run 写 | 读写 |
| 自进化侧 | `evolution_targets`、`evolution_runs`、`evolution_run_events`、`evolution_run_candidates`、`probe_clusters`、`probe_cluster_probes`、`evolution_rounds`、`evolution_finals` | 本服务 | 读写 |
| 通用 | `users`、`job_runs` | 本服务 | 读写 |

**V2 增补（2026-11-11）**：

| 类别 | 表 | 说明 |
|---|---|---|
| 空间侧（新） | `workspaces`、`workspace_members`、`workspace_ingest_credentials` | 空间 / 成员 / 上报凭据；`used` 实时聚合不落列（§3.10–§3.12） |
| 归因（演进） | `bad_case_analysis`、`probe_reports` | `bad_case_analysis` 去掉一 case 唯一约束并扩为一 case 多归因；`probe_reports` 增加空间、结论、缓存与复用字段（§4.2） |
| 簇与成员（演进） | `probe_clusters`、`probe_cluster_probes` | 保留表名；成员继续指向 `probe_reports.probe_id`，V2 的归因结论由同名 probe 承载（§5.3–§5.4） |
| 自进化侧（新） | `evolution_run_candidates` | run 候选快照（触发点 / 策略命中 / 缓存标记）；全新粒度 `(run, bad_case)`，无既有表可继承（§5.9） |
| 加列 | `bad_cases.workspace_id`；`evolution_targets.workspace_id`（唯一键改含空间）；`evolution_runs.workspace_id / potential_policy / cache_enabled`；`evolution_run_events.workspace_id`；`agents.tree_index`；`agent_events.triggered_at / object_version`；M9：`agent_events.object_revision / definition_hash / file_read_hash / read_complete / relation_confidence`、`agent_events.document_id / document_revision / source_path / retrieval_kind / retrieval_scope`、`workspaces.knowledge_roots`；`probe_reports.workspace_id / conclusion / confidence / policy_version / attribution_engine / cache_key / created_run_id / last_reused_run_id / reused_count`；M12：`bad_cases.trigger_line` | 定义见 §3.3、§3.4、§3.8、§4.1–§4.2、§5.2；迁移见 §9 |

V2 的**写入方变化**：`bad_cases` 的主通道改为空间上报接口（凭据鉴权，§4.1），目录同步默认停用；`bad_case_analysis` / `probe_reports` / `evolution_run_candidates` / `probe_clusters` / `probe_cluster_probes` 由自进化 run 写；空间三表由空间管理端点写。`session_families` / `agents` / `agent_events` / `user_turns` / `trajectory_payloads` / `source_records` **不加空间列**——轨迹归一化是全局管线，一个空间的 Session 集合是「该空间 bad case 涉及的根会话」投影（§7.5）。

- **原始层与归一化层分离**：`trajectory_payloads` 存原始 JSONL（外部写入/pull），`source_records` 存处理索引（不存 payload），其余轨迹表是归一化视图；解析规则升级时按 `parser_version` 从 payload 重放。
- **明细层不落库**：`messages` / `content_blocks` 只在解析期存在，用于统计、usage 去重和状态判定；业务表不存消息与工具原文，需要原文时按 `(runtime_key, root_session_id, agent_id)` 从 `trajectory_payloads` 回读。`user_turns` 是唯一保留的轨迹明细表，只存用户输入锚点。
- **问题侧写入边界**：`bad_cases` 由空间上报接口（凭据 + 额度）与目录同步共同写入，本服务按主键 upsert 上游字段、不删除行；`bad_case_analysis` 维护 bad case 与归因报告的多对多关联，`probe_reports` 按缓存键 upsert 对象·版本级结论。三张表都在本服务写入边界内，表结构变更按本文评审。
- **跨写入方的派生值不落列**：轨迹侧表只存本服务归一化算得出的聚合；依赖问题侧（外部写入）的计数随上游随时变化，一律查询时聚合，不物化——会话问题数即属此类（见 §3.2、§7.3）。

### 1.1 逻辑类型 → 物理类型映射

下文表格的"类型"列是**逻辑类型**；落地迁移按本表映射。

| 逻辑类型 | 用途 | SQLite | MySQL 5.7+ |
|---|---|---|---|
| ID | 主键 / 外键 | `VARCHAR(36)` / `VARCHAR(64)` | 同左 |
| 短文本 | 名称、状态、枚举、哈希、版本 | `VARCHAR(n)` | `VARCHAR(n)` |
| 长文本 | 标题、描述、提问、原始 payload | `TEXT` / `LONGTEXT` | `TEXT`（64KB）/ `LONGTEXT`（4GB，payload 用） |
| JSON | 结构化字段（meta_data / facts / stats） | `JSON`（底层 TEXT） | `JSON` |
| 布尔 | `is_error` / `accepted` / `verdict` | `BOOLEAN`（INTEGER） | `TINYINT(1)` |
| 时间 | 时间戳 | `DATETIME`（Asia/Shanghai 本地时间） | `DATETIME(6)` |
| 计数 | 统计数字 | `INTEGER` | `INT` / `BIGINT` |
| 浮点 | 置信度 / 严重度 / 得分 | `REAL` | `DOUBLE` |
| 自增 | 关联表/事件代理主键 | `INTEGER PRIMARY KEY AUTOINCREMENT` | `BIGINT AUTO_INCREMENT` |

硬规则：

- **所有主键、外键、唯一键、索引列一律 `VARCHAR(n)`（n ≤ 255）或整数**，不用 `TEXT`——MySQL 不允许无前缀的 TEXT 主键/FK，InnoDB 索引键上限 3072 字节。
- **正文用 `TEXT`、payload 用 `LONGTEXT`**：业务表不存工具输出原文，`TEXT` 的 64KB 足够；payload 固定 `LONGTEXT`。
- JSON 列不设 server default，默认值在应用层给；表中写出的 `DEFAULT []` 是应用层默认值。
- 时间由应用写入 Asia/Shanghai（UTC+8）；不用 `NOW()`/`CURRENT_TIMESTAMP` 作为列默认值。
- 大小写不敏感搜索统一走 `session_families.search_text`（写入时 lower 拼接）。

### 1.2 切换与数据迁移

```text
本地 SQLite（测试）──► MySQL 5.7+（生产主库）──► HE_DB_DIALECT=mysql + URL
        ──► 启动自动 alembic upgrade head
        ──► POST /api/acquisition/sync 重跑归一化
        ──► pytest -m mysql 验证
```

- **轨迹数据不写迁移脚本**：换库后重跑归一化即可（`trajectory_payloads` 仍是事实源）；问题侧数据由外部系统重新灌入。
- **问题侧数据是外部写入**：换库时由上游系统重新灌入或做一次性导入，不在本服务职责内。
- Alembic 单版本树、双方言渲染；SQLite 的 `ALTER TABLE` 限制用 `render_as_batch=True`。

### 1.3 类型约定在后文的适用方式

§3–§5 的表格沿用逻辑类型；落地按 §1.1 映射。迁移脚本是最终事实源。

### 1.4 术语约定（避免与 Claude Code 的 turn 混淆）

- `session_family`：根会话家族；API 的 `sessionId` 指向它，`root_session_id` 也指向它。
- `agent`：Agent 会话树里的执行节点（主 agent、子 agent、workflow 合成节点、forked skill 执行体）；`agent.id` 主 agent = root session id，子 agent = 真实 `agentId`。**普通 skill 不是 agent**：只在 `agent_events(kind=skill)` 里出现，不建 `agents` 行。
- `user_turn`：一次用户提问到下一次用户提问；**不是** Claude Code agent loop 里“模型+工具”的 tool-use turn。是唯一保留的轨迹明细表，只存用户输入锚点。
- `message`：一次 assistant 模型响应（Claude 的 `message.id`）；解析期用于 usage 去重和统计，**不落表**。
- `content_block`：消息内的 `text` / `thinking` / `tool_use` / `tool_result` 块；解析期用于统计工具与错误，**不落表**。
- `evolution_round`：自进化的一次迭代轮，与轨迹的 `user_turn` 无关。

## 2. ER 图

```mermaid
erDiagram
    USER ||--o{ EVOLUTION_RUN : "created_by"
    USER ||--o{ JOB_RUN : "created_by"
    SYNC_RUN ||--o{ SOURCE_RECORD : "sync batch"
    SOURCE_RECORD ||--o| SESSION_FAMILY : "main trace"
    SOURCE_RECORD ||--o{ AGENT : "subagent trace"
    SESSION_FAMILY ||--o{ AGENT : "agents"
    AGENT ||--o{ AGENT : "parent / child"
    AGENT ||--o{ AGENT_EVENT : "trigger points"
    SESSION_FAMILY ||--o{ USER_TURN : "user_turns"

    SESSION_FAMILY ||--o{ BAD_CASE : "上报的问题"
    BAD_CASE ||--o{ BAD_CASE_ANALYSIS : "对象·版本归因"
    BAD_CASE_ANALYSIS }o--|| PROBE_REPORT : "指向归因明细"
    EVOLUTION_RUN ||--o{ EVOLUTION_RUN_CANDIDATE : "候选快照"
    BAD_CASE ||--o{ EVOLUTION_RUN_CANDIDATE : "潜在判定"
    PROBE_REPORT ||--o| EVOLUTION_RUN_CANDIDATE : "本次关联"

    EVOLUTION_TARGET ||--o{ EVOLUTION_RUN : "配置后可用"
    EVOLUTION_RUN ||--o{ EVOLUTION_RUN_EVENT : "执行过程/异常"
    EVOLUTION_RUN ||--o{ PROBE_CLUSTER : "本次 run 的聚类"
    PROBE_CLUSTER ||--o{ PROBE_CLUSTER_PROBE : "成员"
    PROBE_REPORT ||--o{ PROBE_CLUSTER_PROBE : "被聚类"
    EVOLUTION_RUN ||--o{ EVOLUTION_ROUND : "迭代轮"
    PROBE_CLUSTER ||--o{ EVOLUTION_ROUND : "每簇一轮"
    EVOLUTION_RUN ||--o| EVOLUTION_FINAL : "终评"

    USER ||--o{ WORKSPACE_MEMBER : "加入"
    WORKSPACE ||--o{ WORKSPACE_MEMBER : "成员关系"
    WORKSPACE ||--o{ WORKSPACE_CREDENTIAL : "上报凭据"
    WORKSPACE ||--o{ BAD_CASE : "归属"
    WORKSPACE ||--o{ PROBE_REPORT : "归因"
    WORKSPACE ||--o{ EVOLUTION_TARGET : "对象配置"
    WORKSPACE ||--o{ EVOLUTION_RUN : "运行"
```

## 3. 轨迹侧表（本服务读写）

### 3.0 `trajectory_payloads` —— 原始 JSONL（外部写入，本服务只读）

> 由第三方脚本/上游接口写入；本服务**不保存第二份 payload**，按 `(runtime_key, root_session_id, agent_id)` 读取。`runtime_key` 是 AI agent 类型（`claude-code`、`codex`、...），与接入通道 `source_type` 分开；`root_session_id` 是该 runtime 的根 session id；`agent_id` 主 agent 用根 session id，子 agent 用真实 `agentId`。

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `runtime_key` | `VARCHAR(32)` | PK 组成，DEFAULT `claude-code` | AI agent runtime；历史行回填 `claude-code` |
| `root_session_id` | `VARCHAR(36)` | PK 组成 | 主 agent 的 session id；同一会话的主/子 agent 相同 |
| `agent_id` | `VARCHAR(64)` | PK 组成 | 主 agent = root session id；子 agent = provider `agentId` |
| `agent_kind` | `VARCHAR(16)` | NOT NULL | `main` / `subagent` |
| `payload` | `LONGTEXT` | NOT NULL | 该 agent 的原始 JSONL 全文 |
| `agent_meta` | `JSON` | NULL | 该 runtime 的 agent 元数据；Claude 为 `*.meta.json` |
| `content_hash` | `CHAR(64)` | NOT NULL | payload 哈希 |
| `line_count` | `INTEGER` | NOT NULL | 行数 |
| `source_type` | `VARCHAR(16)` | NOT NULL | 接入通道：`script` / `http_api` |
| `updated_at` | `DATETIME` | NOT NULL | 脚本/接口最近写入时间 |

主键：`PRIMARY KEY(runtime_key, root_session_id, agent_id)`；索引：`INDEX(runtime_key, updated_at)`。

- 主 agent 行：`agent_id == root_session_id`。
- 子 agent 行：`agent_id` 是 JSONL 行和 meta 文件里的真实 `agentId`。
- 本服务只读；pull 路径由本服务写入（见 [07 §2](07-backend-implementation.md)）。
- `agent_meta` 的字段形状按 runtime 不同，公共证据字段由 parser 归一化，不要求所有 runtime 使用 Claude meta。

### 3.0.1 runtime 身份与 parser 版本

- `runtime_key` 是 runtime 身份与存储键；parser 选择由轨迹内容决定：`TraceParserFactory.for_trace(payloads)` 调用各子类的 `can_parse(payloads)`，唯一命中后实例化。`create(runtime_key, payloads)` 只用于显式/测试入口。
- `parser_version` 按 runtime 解释：`source_records.parser_version` 只与该 runtime 的当前 parser version 比较；升级 Claude 不影响 Codex，反之亦然。
- 未知轨迹或歧义选型产生稳定 `UNSUPPORTED_RUNTIME` / `AMBIGUOUS_RUNTIME`，不得 fallback 到 Claude。
- per-report envelope 的 `runtime` 与 parser 共用这一词汇表：`session_source` adapter 只解释 runtime 专属 `agentMeta`；`runtime` 是预声明/身份提示，最终 parser 仍由轨迹 `can_parse` 选型，不一致只记诊断，身份不出现第二个 home。
- `source_type` 只记录 `script` / `http_api` 等接入方式，不参与 parser 选择。

### 3.1 `source_records` —— 处理索引（不存 payload）

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | `BIGINT` | PK AUTOINCREMENT | 代理主键 |
| `runtime_key` | `VARCHAR(32)` | NOT NULL，DEFAULT `claude-code` | AI agent runtime |
| `root_session_id` | `VARCHAR(36)` | NOT NULL | 主 agent 的 session id |
| `agent_id` | `VARCHAR(64)` | NOT NULL | 主 agent = root session id；子 agent = 真实 `agentId` |
| `kind` | `VARCHAR(16)` | NOT NULL | `main` / `subagent` |
| `source_type` | `VARCHAR(16)` | NOT NULL | `script` / `http_api` |
| `line_count` | `INTEGER` | NOT NULL | 行数（Agent 执行流图比例尺） |
| `received_at` | `DATETIME` | NOT NULL | 首次发现该 payload 的时间 |
| `processed_at` | `DATETIME` | NULL | 最近一次归一化完成时间；NULL = 待处理 |
| `processed_hash` | `CHAR(64)` | NULL | 已归一化时的 payload 哈希 |
| `parser_version` | `INTEGER` | NULL | 该 runtime 已使用的解析器版本 |
| `last_sync_run_id` | `VARCHAR(36)` | NULL FK → `sync_runs.id` | 最近一次归一化批次 |

索引：`UNIQUE(runtime_key, root_session_id, agent_id)`、`INDEX(processed_at)`、`INDEX(runtime_key, parser_version)`。

**待处理判定**：`processed_hash IS NULL`，或 `processed_hash != trajectory_payloads.content_hash`，或 `parser_version < 当前 runtime 的解析器版本`。不同 runtime 的 parser version 不互相比较。

**幂等规则**：hash 未变且解析器版本未升级 → 跳过；hash 变化 → 事务内删除该记录派生的行并重放；payload 侧删除 → 保留业务数据并记日志（首版不级联删除）。

### 3.2 `session_families` —— 根会话（列表与会话概览的读模型）

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | `VARCHAR(36)` | PK | 根会话 id |
| `runtime_key` | `VARCHAR(32)` | NOT NULL，DEFAULT `claude-code` | 产生该 Session 的 AI agent runtime |
| `short_title` | `VARCHAR(255)` | NOT NULL | 列表卡标题 |
| `title` | `TEXT` | NOT NULL | 完整标题 |
| `search_text` | `VARCHAR(512)` | NOT NULL | `lower(title + repo)`，标题/仓库搜索用；根会话 ID 直接匹配 `id`，不进此列（[13](13-root-session-id.md)） |
| `repo_name` | `VARCHAR(255)` | NOT NULL | 仓库名 |
| `project_path` | `TEXT` | NOT NULL | runtime 提供的项目路径；Claude Code 为 `cwd` |
| `git_branch` | `VARCHAR(255)` | NULL | runtime 提供的分支；Claude Code 为 `gitBranch` |
| `cli_version` | `VARCHAR(32)` | NULL | runtime/CLI 版本；Claude Code 为 `version` |
| `entrypoint` | `VARCHAR(16)` | NULL | `cli` / `sdk` 等 |
| `model` | `VARCHAR(64)` | NULL | 主 agent 模型 |
| `models` | `JSON` | NOT NULL | 整棵 Agent 会话树去重后的模型列表（含子 agent） |
| `started_at` / `ended_at` | `DATETIME` | NOT NULL | 首末事件时间（Asia/Shanghai） |
| `duration_seconds` | `INTEGER` | NOT NULL | 真实跨度 |
| `status` | `VARCHAR(16)` | NOT NULL | `ok` / `partial` / `fail`（规则见 §7.2） |
| `execution_outcome` | `VARCHAR(16)` | NOT NULL DEFAULT `legacy_unknown` | M9：执行闭环 `completed` / `interrupted` / `failed` / `legacy_unknown`，不覆盖解析 `status` |
| `end_reason` | `VARCHAR(32)` | NULL | M9：`end_turn` / `tool_use_open` / `missing_report` / `external_failed` / `external_interrupted` |
| `skill_names` | `JSON` | NOT NULL | 递归聚合的 skill 名（来自 `agent_events(kind=skill)`，含 forked skill 的父 skill 事件） |
| `user_turns_count` / `messages_count` / `tools_count` / `errors_count` / `agents_count` | `INTEGER` | NOT NULL | 冗余聚合；整棵树口径。`messages_count / tools_count / errors_count / tokens_total` 按 agent 求和；`user_turns_count` 取轮次行数；`agents_count` 只数 `kind=subagent` 且 `task_kind != forked_skill` 的节点（含 workflow-subagent / teammate），不含 main、workflow 合成节点与 skill fork |
| `tokens_total` | `BIGINT` | NOT NULL | 整棵 Agent 会话树 token |
| `source_type` | `VARCHAR(16)` | NOT NULL | `script` / `http_api` |
| `main_record_id` | `BIGINT` | FK → `source_records.id` | 主 agent 的处理记录 |
| `imported_at` / `updated_at` | `DATETIME` | NOT NULL | — |

索引：`INDEX(started_at DESC)`、`INDEX(status)`、`INDEX(repo_name)`。

> 会话问题数（API 的 `stats.badCases`）**不落列**：它来自问题侧（外部写入），随上报、修改、删除实时变化，本服务既无写入路径也收不到失效通知，物化必然陈旧。实现上在列表/概览装配时，按当前页会话 id 做一次 `COUNT(*) … GROUP BY bad_case_session_id`（走 §4.1 的 `INDEX(bad_case_session_id)`），无记录按 0 计（见 [07 §3.1](07-backend-implementation.md)）。

### 3.3 `agents` —— Agent 会话树节点（main / subagent / workflow / forked skill）

> 一行 = 一个执行节点：有独立转录的节点（main / subagent / forked skill），或没有转录的 workflow 合成节点。**普通 skill 不建行**——`Skill` 调用只落 `agent_events(kind=skill)`；forked skill 因有独立转录而建行（`task_kind=forked_skill`）。

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | `VARCHAR(64)` | PK | 节点 id：主 agent = root session id；子 agent = 真实 `agentId`；workflow = 合成 `wf_...` |
| `runtime_key` | `VARCHAR(32)` | NOT NULL，DEFAULT `claude-code` | 继承根会话的 AI agent runtime |
| `root_session_id` | `VARCHAR(36)` | FK → `session_families.id` ON DELETE CASCADE | 根会话 |
| `parent_agent_id` | `VARCHAR(64)` | FK → `agents.id` NULL | 根为 NULL；workflow-subagent 指向 workflow |
| `kind` | `VARCHAR(16)` | NOT NULL | `main` / `subagent` / `workflow`；forked skill 落在 `subagent`，由 `task_kind` 区分 |
| `agent_type` | `VARCHAR(64)` | NULL | `general-purpose` / `Explore` / 自定义 teammate 名 / `workflow` / `workflow-subagent`；forked skill 为 NULL |
| `task_kind` | `VARCHAR(32)` | NULL | `in_process_teammate` / `forked_skill`；普通子 agent 为 NULL |
| `team_name` | `VARCHAR(128)` | NULL | agent team 的 teamName |
| `name` | `VARCHAR(255)` | NULL | `meta.name`（命名子 agent / teammate 的显示名）；forked skill 为 NULL |
| `skill_name` | `VARCHAR(255)` | NULL | forked skill 的 `skillName`（来自 `.forked-skill.json`）；其他节点为 NULL |
| `model` | `VARCHAR(64)` | NULL | 实际 assistant `message.model`；主/子 agent 可不同 |
| `requested_model` | `VARCHAR(64)` | NULL | meta.model 请求别名，如 `sonnet` |
| `execution_outcome` | `VARCHAR(16)` | NOT NULL DEFAULT `legacy_unknown` | M9：节点执行闭环 |
| `end_reason` | `VARCHAR(32)` | NULL | M9：节点结束原因 |
| `agent_definition_hash` | `CHAR(64)` | NULL | M9：agent 定义 body 的稳定 hash；内置 agent 为空 |
| `definition_source` | `VARCHAR(32)` | NULL | M9：`prompt_snapshot` / `api_request_shape` / `builtin` / `unknown` |
| `description` | `TEXT` | NULL | 触发它的 Agent 调用描述 |
| `tool_use_id` | `VARCHAR(128)` | NULL | 父会话里触发该节点的调用 id；workflow 填父 workflow 调用；teammate/forked skill 可为 NULL |
| `spawn_depth` | `INTEGER` | NOT NULL | meta.spawnDepth；根=0 |
| `transcript_record_id` | `BIGINT` | FK → `source_records.id` NULL | 子转录处理记录；workflow 无独立转录时为 NULL |
| `lines` | `INTEGER` | NOT NULL | 转录行数（Agent 执行流图条宽）；workflow 为 0 |
| `messages_count` | `INTEGER` | NOT NULL | 该节点自己的 assistant message 数；用于 `×N` 间隔计算与会话求和 |
| `tokens_total` | `BIGINT` | NOT NULL | 该节点自己的 token 合计；会话总量 = 各节点求和 |
| `tools_count` | `INTEGER` | NOT NULL | 该节点自己的 `tool_use` 块数；会话总量 = 各节点求和 |
| `errors_count` | `INTEGER` | NOT NULL | 该节点自己的 `is_error` 块数；会话总量 = 各节点求和 |
| `meta` | `JSON` | NULL | 原始 `*.meta.json`，保留 provider 自定义字段 |
| `sort_key` | `DOUBLE` | NOT NULL | 树内排序 |
| `tree_index` | `INTEGER` | NOT NULL DEFAULT 0 | Session 内 DFS 序（父先于子，兄弟按 `sort_key`），归一化写入；触发点比较的兜底坐标（§7.5） |

索引：`UNIQUE(root_session_id, id)`、`INDEX(parent_agent_id)`、`INDEX(task_kind)`、`INDEX(model)`。

**显示名口径**：主节点由 API 固定为“主会话”；其余节点按 `name` → `skill_name` → `agent_type` 取（见 [05 §3.2](05-api-design.md)），DB 不存派生 label。

**统计口径**：`messages_count / tokens_total / tools_count / errors_count` 都是本节点自己的量；`session_families` 的对应列是整棵树求和。workflow 合成节点四项均为 0。

### 3.4 `agent_events` —— Agent 会话树触发点

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | BIGINT | PK AUTOINCREMENT | — |
| `agent_id` | `VARCHAR(64)` | FK → `agents.id` ON DELETE CASCADE | — |
| `event_index` | `INTEGER` | NOT NULL | agent 内顺序 |
| `line_no` | `INTEGER` | NOT NULL | 转录行号 |
| `message_offset` | `INTEGER` | NOT NULL | 该触发点之前已经出现的 assistant message 数 |
| `kind` | `VARCHAR(16)` | NOT NULL | `skill` / `agent` / `workflow` / `knowledge` |
| `name` | `VARCHAR(255)` | NULL | 触发对象名：skill 名 / agent 类型 / workflow 名 / 知识文档名（title → 文件名 → `document_id`） |
| `object_version` | `VARCHAR(64)` | NULL | 触发时从事件元数据解析出的对象版本；源数据没有版本时为空。Session 关联按 §7.5 的类型+名称出现与块匹配，报告与缓存按选定的 `targetRevision`。 |
| `object_revision` | `VARCHAR(96)` | NULL | M9/V2：`tag:<tag>` / `digest:<sha256(body)>` / `provider:<value>` / `unknown`；skill/agent/知识库文件匹配的 digest 都是归一化 body hash，不含 source path；knowledge 事件用 `provider:` 承载 Provider 原始 revision，与文件读的 body hash 语义不同 |
| `definition_hash` | `CHAR(64)` | NULL | M9/V2：skill/agent/知识库文件 body hash；skill/agent/knowledge 文件匹配的统一键，source path 不参与 |
| `body_fingerprints` | `JSON` | NULL | V2：归一化 body 的逐行 61-bit 前缀指纹（16 位小写 hex 列表，即 `prefix[1..L]`）；skill 注入与 agent prompt snapshot 正文各写一项。只存匹配结构，不存正文或实参；旧行为 NULL，匹配层按旧身份交集/名称口径处理（§7.5） |
| `file_read_hash` | `CHAR(64)` | NULL | M9：文件读取内容 hash；仅完整读取时非空 |
| `document_id` | `VARCHAR(255)` | NULL | M9-05：知识文档稳定身份；文件读为 `doc:<sha256(根相对路径)[:32]>`，Provider 结果用其返回 id |
| `document_revision` | `VARCHAR(96)` | NULL | M9-05/V2：`digest:<sha256(normalized_body)>`（完整文件读）/ Provider revision / `unknown`（不完整读取或未提供）；`file_read_hash` 保留原始内容 hash |
| `source_path` | `VARCHAR(1024)` | NULL | M9-05：文档路径；只存路径，不存正文或 chunk |
| `retrieval_kind` | `VARCHAR(32)` | NULL | M9-05：`file_read` / `mcp_search` / `mcp_retrieve` |
| `retrieval_scope` | `VARCHAR(512)` | NULL | M9-05：命中的知识根（配置上限 512）或 Provider collection |
| `read_complete` | `BOOLEAN` | NULL | M9：文件读取是否完整；partial/truncated 为 false |
| `relation_confidence` | `VARCHAR(16)` | NULL | M9：`authoritative` / `derived` / `synthetic` / `unresolved` |
| `description` | `TEXT` | NULL | 子 agent / workflow 描述 |
| `tool_use_id` | `VARCHAR(128)` | NULL | 触发调用 id |
| `triggered_at` | `DATETIME` | NULL | 触发事件所在 assistant message 的时间戳（归一化从 JSONL 写入）；触发点比较主坐标，缺失时回退 `(tree_index, event_index)`（§7.5） |

索引：`UNIQUE(agent_id, event_index)`、`INDEX(agent_id, line_no)`、`INDEX(agent_id, message_offset)`、`INDEX(agent_id, triggered_at)`、`INDEX(agent_id, kind, name, object_version)`、`INDEX(agent_id, kind, document_id)`。

> `kind=skill` 只是触发事件，不是节点：普通 skill 只有这一条事件；forked skill 额外有 `agents` 行（`tool_use_id` 可空），装配时用 `skill_name` 关联回该事件。

> `kind=knowledge` 同样是证据行，不是可进化对象：只有配置知识根内的 `Read` 与白名单 MCP 知识工具返回的文档才写入；正文、chunk 与 MCP 原始响应不落库。`event_index` 在 finalize 按 `(line_no, event_index)` 稳定重排，跨结果到达顺序不影响坐标。

### 3.5 `user_turns` —— 用户输入锚点（主 agent）

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | `VARCHAR(36)` | PK | ULID |
| `root_session_id` | `VARCHAR(36)` | FK → `session_families.id` ON DELETE CASCADE | 所属根会话 |
| `seq` | `INTEGER` | NOT NULL | 用户轮次顺序，从 1 开始 |
| `prompt_text` | `TEXT` | NOT NULL | 该轮首个真实用户提问 |
| `started_at` | `DATETIME` | NOT NULL | 该轮开始时间 |
| `line_no` | `INTEGER` | NOT NULL | 该轮首条用户记录在主 agent 转录中的行号 |
| `message_offset` | `INTEGER` | NOT NULL | 该轮开始前已出现的 assistant message 数 |

索引：`UNIQUE(root_session_id, seq)`、`INDEX(root_session_id, line_no)`。

- 只从主 agent 的 `type=user` 字符串切分；排除 `isMeta=true`、`<local-command-caveat>`、`<command-name>`、`<task-notification>`、`<system-reminder>`。
- `last-prompt` / `queue-operation` 不作为轮次来源；`attachment.queued_command` 的 `origin.kind=human` 可作为候选。
- 只存“用户输入”本身，不存轮级统计；会话与节点的消息/工具/错误/token 统计见 §3.2、§3.3。
- `line_no` / `message_offset` 与 `agent_events` 同语义，供未来把用户输入渲染到 Agent 执行流图；完整时间线由外部平台承担。

### 3.6 `sync_runs` —— 归一化批次

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | `VARCHAR(36)` PK | ULID |
| `source_type` | `VARCHAR(16)` | `script` / `http_api` |
| `started_at` / `finished_at` | DATETIME | — |
| `status` | `VARCHAR(16)` | `running` / `completed` / `failed` / `interrupted` |
| `records_total` / `records_done` | INTEGER | 进度 |
| `imported` / `skipped` | INTEGER | 统计 |
| `errors` | JSON | `[{sessionId, message}]` |

### 3.7 `sync_state`（已取消）

不再维护水位线：待处理状态由 `source_records.processed_hash / parser_version` 表达，扫描 `trajectory_payloads` 与 `source_records` 的差异即可。

### 3.7.1 `sync_lock` —— 单飞锁（禁止并发同步）

| 列 | 类型 | 说明 |
|---|---|---|
| `name` | `VARCHAR(32)` PK | 固定 `sync` |
| `job_id` | `VARCHAR(36)` | 当前持有锁的 `job_runs.id` |
| `owner` | `VARCHAR(64)` | 实例 id（多实例排查用） |
| `acquired_at` | `DATETIME` | 获取时间 |
| `expires_at` | `DATETIME` | TTL（30 分钟）；崩溃后可回收 |

- 获取：`INSERT INTO sync_lock(name, job_id, owner, acquired_at, expires_at) VALUES ('sync', …)`；主键冲突 = 已有任务。
- 释放：任务完成/失败时 `DELETE WHERE name='sync' AND job_id=:job_id`。
- scheduler 与 `POST /acquisition/sync` 共用此锁；拿不到锁时返回正在执行的 `jobId`，不重复入队。
- V1 单实例再加进程内 `asyncio.Lock`；多实例依赖此表（或 MySQL `GET_LOCK`）。

### 3.8 `users` —— 全局用户目录

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | `VARCHAR(36)` PK | ULID |
| `username` | `VARCHAR(64)` UNIQUE | 小写登录名；登录查行的唯一入口 |
| `password_hash` | `VARCHAR(255)` | argon2id PHC 串（`$argon2id$v=19$m=…,t=…,p=…$<salt>$<hash>`）；盐与参数自描述，故不另设盐列 |
| `must_change_password` | BOOLEAN NOT NULL DEFAULT true | 密码由他人设定且本人尚未更换；建号置 true，本人改密成功置 false |
| `display_name` | `VARCHAR(128)` | — |
| `role` | `VARCHAR(16)` | `admin` / `member` |
| `auth_provider` | `VARCHAR(32)` NOT NULL DEFAULT `password` | `password` / `cookie` / `oidc`；V2 只启用 `password`，字段预留给鉴权接入 |
| `external_subject` | `VARCHAR(255)` NULL | 外部身份稳定 subject；与 `auth_provider` 组成唯一映射 |
| `is_active` | BOOLEAN | 停用即拒绝登录 |
| `created_at` / `updated_at` / `password_changed_at` / `last_login_at` | DATETIME | `password_changed_at` 随每次改密更新 |

硬规则：

- **明文密码不落任何列**：只存 argon2id 单向哈希。校验时用该行 PHC 串里的盐与参数对提交的密码重算，再恒定时间比较摘要——不存在"密码转哈希后查表"的路径（见 [07 §8.1](07-backend-implementation.md)）。
- **`password_hash` 不出服务边界**：任何 DTO、API 响应、SSE payload 都不含该列；对外用户对象只有 `{id, username, displayName, role, mustChangePassword}`。
- **密码与哈希不进日志与宽文本列**：不得写入 `job_runs.payload`、`evolution_run_events.payload/error_detail` 或任何 `TEXT` 列，脱敏清单见 [09 R15](09-review-guide.md)。
- **`must_change_password` 由服务端强制**：该标记为 true 的 principal 只放行改密、登出、`GET /auth/me` 与 `GET /auth/session`，其余请求 `403 PASSWORD_CHANGE_REQUIRED`（见 [07 §8.2](07-backend-implementation.md) · [05 §8](05-api-design.md)），不依赖前端守卫。
- **角色分层（V2）**：`users.role` 只表达全局角色 `admin` / `member`，全局管理员唯一（`POST /users` 禁建 `admin`）；**空间角色在 `workspace_members`**（§3.11），不进 token、每请求按主键现查——成员变更要立即生效，最长 30 分钟的越权窗口不可接受。
- **外部身份映射**：`UNIQUE(auth_provider, external_subject)`；外部账号必须先映射到已有用户，不在回调中自动建号。接入 Cookie/OIDC 时只写这两个字段与 provider/session bridge，不新增用户主表。

### 3.9 `job_runs` —— 统一任务表

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | `VARCHAR(36)` PK | ULID |
| `kind` | `VARCHAR(32)` | `sync` / `pull` / `evolution_prepare` / `evolution_advance` / `evolution_apply` / `evolution_finalize` / `evolution_retry` |
| `ref_id` | `VARCHAR(64)` NULL | 关联的 `sync_runs.id` / `evolution_runs.id` |
| `status` | `VARCHAR(16)` | `queued` / `running` / `completed` / `failed` / `interrupted` |
| `progress` | `DOUBLE` | 0..1 |
| `executor` | `VARCHAR(16)` | `local` / `ci`（V1 恒 local） |
| `external_job_id` | `VARCHAR(128)` NULL | 未来 CI 平台任务 id |
| `attempt` | `INTEGER` | 重试次数 |
| `payload` / `result` | JSON | 入参 / 结果摘要 |
| `error` | `TEXT` | 失败原因 |
| `created_by` | `VARCHAR(36)` NULL | FK → `users.id` |
| `created_at` / `started_at` / `finished_at` / `updated_at` | DATETIME | — |
| `lease_owner` | `VARCHAR(64)` NULL | 持有执行权的实例/worker 标识；历史行为 NULL 视为已过期 |
| `lease_expires_at` | DATETIME NULL | 租约到期时间；到期 running 可被重新领取 |
| `heartbeat_at` | DATETIME NULL | 最近一次续租时间 |

索引：`INDEX(status)`、`INDEX(kind, created_at DESC)`、`INDEX(ref_id)`、`INDEX(status, lease_expires_at)`。

### 3.10 `workspaces` —— 工作空间（V2）

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | `VARCHAR(36)` | PK | ULID；fixtures 用短 id（`ws-harness` 等）演示 |
| `name` | `VARCHAR(128)` | NOT NULL UNIQUE | 空间名，重名 → `409 WORKSPACE_EXISTS` |
| `mark` | `VARCHAR(255)` | NOT NULL DEFAULT '' | 说明/备注，前端空间卡片副标题 |
| `quota` | `INTEGER` | NOT NULL | bad case 累计数量上限；创建时设置，之后可调 |
| `status` | `VARCHAR(16)` | NOT NULL DEFAULT 'active' | 预留；V2 只有 `active`（无归档/删除） |
| `knowledge_roots` | `JSON` | NULL | 空间级知识库根字符串数组：绝对路径且不能是 `/`、≤20 条、每条 ≤512 字符；NULL 与 `[]` 等价（应用层给默认值，不设 server default） |
| `created_by` | `VARCHAR(36)` | NULL FK → `users.id` ON DELETE SET NULL | 创建人 |
| `created_at` / `updated_at` | `DATETIME` | NOT NULL | 应用写入 Asia/Shanghai |

约束与索引：`UNIQUE(name)`（重名拦截走 DB 而非先查后写，避免并发漏判）、`INDEX(created_at DESC)`。

**`knowledge_roots` 语义**：只有路径命中这些根的普通 `Read` 才归一化为 `kind=knowledge`（§3.4）；配置由空间管理员经 `PUT /api/workspaces/{wid}` 写入，读取方在归一化时按 `bad_cases.workspace_id` 取上报该根会话的所有空间 roots 并集（§7.5），查询层的空间过滤留给 M10。并集只做去重归一化、不套每空间 20 条上限。`GET /api/workspaces` 只对空间管理员与全局管理员回读真实路径，member/viewer 得到 `[]`（05 §3.7）。

**`used` 不落列**：额度使用量 = `COUNT(bad_cases WHERE workspace_id = :wid)`，查询时聚合。理由同 §3.2 的会话问题数——bad case 由上报路径随时插入，物化计数没有失效通知，必然陈旧；额度检查是低频写路径（每次上报一次 COUNT，走 `INDEX(workspace_id, created_at)` 最左前缀），代价可接受。

### 3.11 `workspace_members` —— 空间成员与角色（V2）

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `workspace_id` | `VARCHAR(36)` | PK 组成, FK → `workspaces.id` ON DELETE CASCADE | — |
| `user_id` | `VARCHAR(36)` | PK 组成, FK → `users.id` ON DELETE CASCADE | — |
| `role` | `VARCHAR(16)` | NOT NULL | `space_admin` / `member` / `viewer` |
| `joined_at` | `DATETIME` | NOT NULL | 加入时间（管理页展示） |
| `updated_at` | `DATETIME` | NOT NULL | 角色变更时间（无变更历史表，靠它兜底） |

约束：联合主键 `(workspace_id, user_id)`；索引 `INDEX(user_id)`（`auth/session` 反查我的空间）。

- 全局管理员**不必**出现在成员表即可管理全部空间（权限直通，§7.5）；「把自己加为空间管理员」写入真实行（审计可见）。
- 一个空间允许多个 `space_admin`；创建空间时至少一个；成员关系删除是物理删除（V2 不需要软删/离职保留）。

### 3.12 `workspace_ingest_credentials` —— 上报凭据（V2）

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | `VARCHAR(36)` | PK | ULID，展示为前 8 位 |
| `workspace_id` | `VARCHAR(36)` | NOT NULL FK → `workspaces.id` ON DELETE CASCADE | — |
| `credential_hash` | `CHAR(64)` | NOT NULL UNIQUE | 凭据 SHA-256 十六进制（凭据是 32 字节随机串，无字典攻击面，无需慢哈希） |
| `credential_prefix` | `VARCHAR(12)` | NOT NULL | 脱敏展示前缀（`whk_9f2e…`） |
| `created_by` | `VARCHAR(36)` | NULL FK → `users.id` ON DELETE SET NULL | 轮换操作人 |
| `created_at` | `DATETIME` | NOT NULL | — |
| `last_used_at` | `DATETIME` | NULL | 最近一次成功上报时间（排障；60 秒节流更新） |
| `revoked_at` | `DATETIME` | NULL | 非空即失效 |

约束与索引：`UNIQUE(credential_hash)`（上报时按哈希直查）、`INDEX(workspace_id, revoked_at)`（管理页列有效凭据）。

- 明文凭据只在创建响应里返回一次，不落库、不进日志、不进 `job_runs.payload`。
- 轮换窗口：新建一条 → 调用方切换 → 撤销旧的；接口允许并存，切换不需要 downtime。
- 凭据只允许 `POST /bad-cases`（不映射为用户主体），泄漏的爆炸半径限于「往该空间写 bad case」。

## 4. 问题侧表（外部写入 + 目录同步，本服务按主键维护 `bad_cases`）

### 4.1 `bad_cases` —— 上报的问题（症状）

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `bad_case_id` | `VARCHAR(64)` | PK | 外部生成的稳定 id；上报接口可携带做 upsert 幂等键 |
| `workspace_id` | `VARCHAR(36)` | NOT NULL FK → `workspaces.id` | V2：归属空间；上报路由与总览/归因范围都按它过滤 |
| `origin` | `VARCHAR(16)` | NOT NULL DEFAULT `catalog` | 写者归属：`report`（凭据上报）或 `catalog`（目录同步）；首次写入决定，后续只允许同一写者更新 |
| `bad_case_session_id` | `VARCHAR(36)` | NOT NULL | 所属根会话（Claude Code `sessionId`） |
| `bad_case_type` | `VARCHAR(16)` | NOT NULL | `self` / `discovery` |
| `object_name` | `VARCHAR(128)` | NOT NULL | 上报/发现问题的 skill 或 agent 名 |
| `object_type` | `VARCHAR(16)` | NOT NULL | `skill` / `agent` / `knowledge`；knowledge 的 `default_ref` 是文档 revision，`repo_url/sub_dir` 不参与内容匹配 |
| `object_version` | `VARCHAR(64)` | NULL | 上报者版本 |
| `bad_case_agent_id` | `VARCHAR(64)` | NULL | 上报/发现问题的 agent：主 agent 为 NULL，子 agent 为真实 `agentId`；它是锚点计算的起点，不一定是卡片宿主（`discovery + agent` 锚到父节点，见 §7.4） |
| `trigger_line` | `INTEGER` | NULL | 上报写入的日志行，坐标与执行流 `SessionEvent.line` 一致（1-based），总览「触发点」列的来源；历史行保持 NULL 并显示「—」，不从 `created_at`、事件下标或 `meta_data.line` 推断 |
| `title` | `VARCHAR(255)` | NOT NULL | 短标题（外部上报必填；问题列表卡、执行流图问题卡与详情页标题行的主文本） |
| `bad_case_description` | `TEXT` | NOT NULL | 描述正文（问题详情页正文块的完整描述，按 Markdown 渲染；允许加粗状态、失败分组小标题、行内代码用例名与围栏代码块）；对外 DTO 字段名是 `reason` |
| `meta_data` | `JSON` | NULL | 上报打点数据，结构不统一 |
| `source` | `VARCHAR(64)` | NULL | 来源系统/任务标识 |
| `session_source` | `JSON` | NULL | 上报绑定的下载契约 `{runtime?, sessionUrlTemplate}`；root-sync 首次 claim 时据此固化来源 |
| `created_at` / `updated_at` | `DATETIME` | NOT NULL | — |

索引：`INDEX(workspace_id, bad_case_session_id)`、`INDEX(bad_case_session_id)`、`INDEX(bad_case_agent_id)`、`INDEX(object_type, object_name, object_version)`、`INDEX(workspace_id, created_at)`、`INDEX(workspace_id, object_name)`、`INDEX(workspace_id, bad_case_type)`。

> 自动入库由 `bad_case_catalog_sync` 定时任务完成：按 `bad_case_id` 游标分页拉取上游，缺失时插入 `origin="catalog"`；命中 `catalog` 行时更新上游字段，命中 `report` 行时跳过并计入 `skipped`；不触碰 `bad_case_analysis` 与 `probe_reports`。前端“已同步”取 `COUNT(bad_cases)`，“未同步”取上游剩余量。
>
> **V2 写入边界**：目录同步默认停用（`HE_BAD_CASE_CATALOG_SYNC_ENABLED=false`），主通道是空间上报接口（§4.1 的 `workspace_id` 由 URL + 凭据决定，body 不含空间字段）；启用 legacy 目录同步时只写 `HE_DEFAULT_WORKSPACE_ID`，不能绕过空间凭据给其它空间写数据。同 `bad_case_id` 只更新目录自有行、不重复计数；已上报行由 `origin="report"` 保护。
>
> **`quota` 的语义**：`quota` 只约束凭据上报路径——额度在插入前按 `COUNT(bad_cases WHERE workspace_id)` 判定，超限 `409 QUOTA_EXCEEDED`。legacy 目录同步不查 `quota`、也不参与空间行锁，只写默认空间，因此它可以把默认空间推过 `quota`：此时默认空间的 `workspaceUsed`（以及新建上报的判定）会如实反映超限状态，新 ID 上报继续 `409` 直至既有行被清理。这是有意的边界——`quota` 是“凭据上报的准入上限”，不是“空间容量的硬上限”；默认空间上并发的上报仍可能读到目录任务提交前的计数。

> 列名统一带 `bad_case_` 前缀：描述正文列是 `bad_case_description`（原 `reason` 列改名），语义仍是描述正文；改名理由是同表其余列都带前缀，且 `probe_reports` 的正文列同样带前缀（`probe_description` / `probe_analysis`）。对外 DTO 字段名不变——API 的 `BadCase.reason` / `SessionBadCase.reason` 由本列映射（见 [05 §3.4](05-api-design.md)）。存量行一次性回填：`bad_case_description` 取原 `reason` 全文、`title` 取原 `reason` 前 255 字符；上游重灌（§1.2）仍是权威路径。读时仍缺 `title` 的行降级为派生标题（描述首句）：`BadCase` DTO 带 `degraded` 标记与 `EXTERNAL_FIELD_MISSING` 诊断，`SessionBadCase`（执行流图问题卡）只派生标题、不重复承载降级标记。

> `bad_case_description` 是自由文本，允许 Markdown：上报/分析侧可用加粗状态、失败分组小标题、行内代码用例名和围栏代码块，便于长失败清单扫读。HE 不校验、不改写、不对历史纯文本做迁移；展示层按 Markdown 渲染并禁用原始 HTML、加固外链；Markdown 图片降级为 alt 文本、不发起外部加载（见 [05 §3.4](05-api-design.md)、[08 §7](08-frontend-implementation.md)）。单换行保留，无 Markdown 语法的纯文本仍是普通段落。

> `object_*` 只表示**谁上报/发现了问题**，不是根因；根因通过 `bad_case_analysis` 关联到 `probe_reports`，按对象·版本形成一条或多条结论。
> `bad_case_session_id` 是根会话 id；`bad_case_agent_id` 是上报/发现问题的 agent：主 agent 为 NULL，子 agent 为真实 `agentId`。它记录的是“谁上报/发现”，不是“根因在谁”，也**不等于卡片宿主**：`self + agent` 挂 A 本身；`discovery + agent` 挂 A 的父节点 P 中调用 A 的 Agent 触发点；`skill` 型挂 A 中该 skill 的最后一次触发（`self` 卡片在药丸下方，`discovery` 在上方）。
> 该列必须指向包含 `object_*` 触发记录的 agent——skill 型锚点只在该 agent 的 `agent_events` 里查找；找不到对象时进入后处理锚点（`eventIndex=INT_MAX`、`anchorKind=post_process`、`triggeredAt=created_at`），只有上报 Agent 本身无法解析才 `eventIndex=-1`/`unknown`。API 将两列组装为 `badCaseAgent {sessionId, agentId}`，它是上报人，不一定是卡片宿主。

### 4.1.1 `bad_case_catalog_sync` —— 目录同步游标（单行）

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | `VARCHAR(16)` | PK | 固定 `bad_cases`，保证单行 |
| `last_bad_case_id` | `BIGINT` | NOT NULL | 已提交的最大 bad_case_id 游标 |
| `synced_count` | `INTEGER` | NOT NULL | 最近一次提交时的 `COUNT(bad_cases)` |
| `pending_count` | `INTEGER` | NOT NULL | 上游剩余数量 |
| `status` | `VARCHAR(16)` | NOT NULL | `idle` / `running` / `failed` |
| `attempts` / `last_error` | `INTEGER` / `TEXT` | NOT NULL / NULL | 连续失败次数与稳定错误码 |
| `last_run_at` / `last_success_at` / `updated_at` | `DATETIME` | NULL / NULL / NOT NULL | 运行、成功与更新时间 |

游标与页数据同事务推进；`unavailable` 不落库，由查询服务是否配置实时派生。

### 4.2 `bad_case_analysis` / `probe_reports` —— 多归因与缓存（V2）

> V2 不新增“归因表”，而是把 V1 已有的 `bad_case_analysis` 从 `UNIQUE(bad_case_id)` 的 1:1 状态表扩展为一 case 多归因的关联表；每条关联指向 `probe_reports.probe_id`。`probe_reports` 继续保存归因明细、分类、对象版本与缓存元数据。API 的 `attributionId` 直接映射 `probe_id`，避免再造一套与 probe 报告平行的 ID。

#### 4.2.1 `bad_case_analysis` —— bad case ↔ 归因关联

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | BIGINT | PK AUTOINCREMENT | 保留 V1 代理主键 |
| `bad_case_id` | `VARCHAR(64)` | NOT NULL FK → `bad_cases.bad_case_id` ON DELETE CASCADE | 一个 case 可有多行 |
| `analysis_status` | `VARCHAR(32)` | NULL | 仅 V1 行保留 `analyzed_issue` / `analyzed_nonissue`；V2 新行留空，结论以 `probe_reports.conclusion` 为唯一真相 |
| `probe_id` | `VARCHAR(64)` | NULL FK → `probe_reports.probe_id` | 归因明细；对外别名 `attributionId`。V2 新行必填；V1 `unanalyzed` 与历史 `analyzed_nonissue` 兼容行可能为空（见下方兼容例外） |
| `analysis_result` | JSON | NULL | 仅兼容 V1 非问题原因/推导；V2 新行留空，明细以 `probe_reports` 为准 |
| `updated_at` | `DATETIME` | NOT NULL | 关联更新时间 |

约束：`UNIQUE(bad_case_id, probe_id)`（同一 case 不重复关联同一归因）；删除 V1 的 `UNIQUE(bad_case_id)`。索引：`INDEX(bad_case_id, updated_at)`、`INDEX(probe_id)`、`INDEX(analysis_status)`。

> `analysis_status` / `analysis_result` 仅服务 V1 兼容读取，V2 新行不写这两列，避免与 `probe_reports.conclusion` 形成双真相。一个 case 有多行时，API 的 `attributionCount = COUNT(DISTINCT probe_type, probe_object, object_version)`；无关联行才表示“尚未归因”。`attributionCount` 是对象身份数而不是行数，不能当作多归因列表的分页 total。
>
> **兼容例外（M10-01）**：V1 的 `unanalyzed` / `analyzed_nonissue` 行可能没有 `probe_id`，历史 probe 也可能算不出 `cache_key`；因此 `bad_case_analysis.probe_id` 与 `probe_reports.cache_key` 在存储层保持可空，V2 repository 写入时强制非空，孤立 probe 不伪造缓存键。M11 兼容退役时再收紧为 NOT NULL。

#### 4.2.2 `probe_reports` —— 对象·版本级归因明细与缓存

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `probe_id` | `VARCHAR(64)` | PK | 稳定 ID；API 映射为 `attributionId` |
| `workspace_id` | `VARCHAR(36)` | NOT NULL FK → `workspaces.id` ON DELETE CASCADE | 空间过滤 |
| `session_id` | `VARCHAR(36)` | NOT NULL | 归因所属根会话，与 bad case 的 session 一致 |
| `probe_type` | `VARCHAR(16)` | NOT NULL | 归因目标类型 `skill` / `agent` |
| `probe_object` | `VARCHAR(128)` | NOT NULL | 归因目标名 |
| `object_version` | `VARCHAR(96)` | NULL | 归因只作用于「对象 · 版本」；历史行可能没有版本，保持 NULL 而不伪造。96 容纳 `digest:<sha256>`（71 字符）与 `tag:` / `provider:` revision |
| `attribute_type` | `VARCHAR(16)` | NULL | `model` / `prompt` / `error`；`non_target` 时为空 |
| `conclusion` | `VARCHAR(16)` | NOT NULL DEFAULT 'attributed' | `attributed` / `non_target` |
| `confidence` | `DOUBLE` | NOT NULL DEFAULT 0.8 | 单条归因置信度 |
| `probe_description` | `TEXT` | NOT NULL | 问题现象/结论说明 |
| `probe_analysis` | `TEXT` | NOT NULL | Markdown 推导过程；前端禁用裸 HTML |
| `policy_version` | `VARCHAR(16)` | NOT NULL DEFAULT 'v1' | 潜在策略语义版本 |
| `attribution_engine` | `VARCHAR(64)` | NOT NULL DEFAULT 'legacy-probe-import' | 归因引擎标识；历史行标 `legacy-probe-import` |
| `cache_key` | `CHAR(64)` | NULL UNIQUE | legacy rule 与兼容路径的缓存键：`sha256(workspace_id + bad_case_id + probe_type + probe_object + object_version + policy_version + attribution_engine)`；case 维度由关联行保证。Agent 绑定包模式按 `bad_case_analysis` 取最新完成报告，不把该列当作预览真相；孤立历史 probe 保持 NULL（见下方兼容例外） |
| `report_schema_version` | `VARCHAR(32)` | NULL | V2 报告 schema 版本；历史行 NULL |
| `report_payload` | `JSON` | NULL | V2 报告正文（结论、分类、证据、缺口）；历史行 NULL，读取时回退 `probe_description/probe_analysis` |
| `execution_manifest` | `JSON` | NULL | 执行清单：Provider、模型身份、Skill 文件、平台脚本与输入哈希 |
| `execution_manifest_hash` | `CHAR(64)` | NULL | 规范化清单哈希；重试与报告校验使用，索引 `INDEX(execution_manifest_hash)` |
| `attribution_skill_name` | `VARCHAR(128)` | NULL | 产出该报告的 Skill 名；绑定批次与单次重算都写入，用于 `bySkill` 分组 |
| `analyzed_at` | `DATETIME` | NULL | 报告产出时间；相同对象·版本与 Badcase 下按它取最新完成报告 |
| `binding_generation` | `VARCHAR(36)` | NULL | 对象绑定批次 ID；后台恢复时据此跳过已完成的 case；Run 内报告为 NULL |
| `created_run_id` | `VARCHAR(36)` | NULL FK → `evolution_runs.id` ON DELETE SET NULL | 最近一次生成或重算该结论的 run（首次生成不单独保留） |
| `last_reused_run_id` | `VARCHAR(36)` | NULL FK | 最近一次复用的 run |
| `reused_count` | `INTEGER` | NOT NULL DEFAULT 0 | 复用次数 |
| `created_at` / `updated_at` | `DATETIME` | NOT NULL | `updated_at` 同时是最近归因/复用时间 |

索引：`INDEX(session_id)`、`INDEX(probe_type, probe_object, object_version)`、`INDEX(attribute_type)`、`INDEX(workspace_id, object_version)`、`INDEX(workspace_id, updated_at)`、`INDEX(conclusion)`。

- **复用统计**：缓存命中时更新 `reused_count / last_reused_run_id / updated_at`。`analyzed_at` 是产出时间，决定相同对象版本与 Badcase 下的最新报告。
- **一 case 多归因**：一个 case 可以在 `bad_case_analysis` 中关联多条 `probe_reports`，分别属于不同对象/版本；`non_target` 也保留明细与关联，但不进簇。
- **写入方**：目标绑定批次与显式重算写入 `probe_reports` 和 `bad_case_analysis`。运行内的分析还更新候选指针。
- **历史迁移**：现有 1:1 `bad_case_analysis` 行原样保留；`probe_reports.workspace_id` 取关联 case 的空间，孤立 probe 回退默认空间；再回填 `conclusion`、`cache_key` 与 legacy 引擎标记。`analyzed_nonissue` 只回填为 `non_target` 的兼容行，不迁移成新的问题结论。

### 4.3 `bad_case_analysis` / `probe_reports` 读写口径

- `/api/bad-cases/{id}/attributions` 查询 `bad_case_analysis JOIN probe_reports`，按 `probe_reports.updated_at DESC, probe_id` 分页。
- `/api/attributions/{attributionId}` 收到的是 `probe_id`，必须校验对应 `bad_case_analysis` 仍关联当前 case；不存在或跨 case → `404 ATTRIBUTION_NOT_FOUND`。
- `/api/probes/{probeId}` 保留为兼容读端点，返回同一 `probe_reports` 行；新 UI 统一使用 `AttributionItem/AttributionDetail`，不再把 probe 作为独立产品概念暴露。

## 5. 自进化侧表（本服务读写）

### 5.1 `evolution_targets` —— 可自进化的对象配置

> 只有在这张表里配置且 `enabled=true` 的 skill/agent/knowledge 才能进入自进化流程；向导的"对象/版本"下拉与配置页读这张表（knowledge 目前仅 API 配置，无 UI 选择器）。

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | `VARCHAR(36)` | PK | ULID |
| `workspace_id` | `VARCHAR(36)` | NOT NULL FK → `workspaces.id` | V2：配置按空间隔离；创建 run 时快照到 `evolution_runs.workspace_id` |
| `object_type` | `VARCHAR(16)` | NOT NULL | `skill` / `agent` |
| `object_name` | `VARCHAR(128)` | NOT NULL | 对象名（如 `deep-research`） |
| `repo_url` | `VARCHAR(1024)` | NOT NULL | 远端 git 仓库地址（https/ssh；不含凭据）；创建 run 时快照到 `evolution_runs.repo_url` |
| `sub_dir` | `VARCHAR(512)` | NOT NULL | 对象目录相对仓库根（如 `skills/deep-research`）；创建 run 时快照到 `evolution_runs.sub_dir` |
| `default_ref` | `VARCHAR(128)` | NOT NULL | 默认基线分支或 tag（如 `main` / `v2.0.0`） |
| `validation_project_id` | `VARCHAR(128)` | NOT NULL DEFAULT `''` | 验证集在外部测试平台的测试工程 ID；历史行为空串 |
| `test_project_id` | `VARCHAR(128)` | NOT NULL DEFAULT `''` | 测试集在外部测试平台的测试工程 ID；历史行为空串 |
| `primary_metric_key` | `VARCHAR(128)` | NOT NULL DEFAULT `''` | 平台 results 中用于逐轮比较与终评的主指标 key；历史行为空串，保存时由 API 要求非空 |
| `enabled` | BOOLEAN | NOT NULL DEFAULT true | 关闭后不进入向导候选，也不领取绑定批次 |
| `attribution_package_id` | `VARCHAR(64)` | NULL | 绑定的空间 Skill 包 ID；NULL 表示空间默认包或历史内联提示词。跨空间/不存在的包在保存时返回 409 |
| `attribution_generation` | `VARCHAR(36)` | NULL | 绑定批次 ID；新建、换包或影响分析的字段变化时更新，后台按它领取批次 |
| `attribution_snapshot` | `JSON` | NULL | 保存时固定的对象定义原文与 commit；`definition` 为空且无包时保留历史内联提示词 |
| `created_by` | `VARCHAR(36)` | NULL | FK → `users.id` |
| `created_at` / `updated_at` | `DATETIME` | NOT NULL | — |

约束：`UNIQUE(workspace_id, object_type, object_name)`（V2 由全局唯一改含空间）；索引：`INDEX(enabled)`、`INDEX(workspace_id)`、`INDEX(workspace_id, attribution_package_id)`。成员表 `evolution_target_members` 保存每个成员（`id/target_id/seq/object_type/object_name/sub_dir/match_by_name/definition/created_at`），约束 `UNIQUE(target_id, object_type, object_name)`、`UNIQUE(target_id, seq)`、`UNIQUE(workspace_id, object_type, object_name)`；`match_by_name BOOLEAN NOT NULL DEFAULT false` 只对 skill/agent 成员生效，knowledge 固定 false，仅改变该成员的 Session 关联与总览版本行聚合，报告与缓存仍以 `targetRevision` 为范围。没有成员行的历史目标在读取时合成一个 `match_by_name=false` 的成员。

### 5.1.1 `attribution_skill_packages` / `attribution_skill_package_bindings` —— 空间 Skill 包

| 表 | 列 | 说明 |
|---|---|---|
| `attribution_skill_packages` | `id` PK | ULID；平台内置包使用固定 ID，不落库 |
| | `workspace_id` | 空间隔离；`UNIQUE(workspace_id, skill_name)` |
| | `skill_name` / `uploader_id` / `uploader_name` | Skill 名、上传者 ID 与显示名 |
| | `archive_name` / `file_count` / `size_bytes` / `content_hash` | 原包名、文件数、ZIP 字节数与内容哈希 |
| | `storage_path` / `skill_md_path` / `prompt_text` | 解包目录、`SKILL.md` 相对路径与提示词原文 |
| | `created_at` | 上传时间；索引 `INDEX(workspace_id, created_at)` |
| `attribution_skill_package_bindings` | `workspace_id` PK | 空间默认包绑定，一行一个空间 |
| | `package_id` FK → `attribution_skill_packages.id` ON DELETE CASCADE | 被绑定的包；删除包前必须先解绑 |
| | `updated_by` / `updated_at` | 操作者与更新时间；索引 `INDEX(package_id)` |

- 包文件只保存元数据与解包内容，不把 ZIP 二进制写入数据库；下载时由服务端按文件清单重新打包。
- 对象绑定存 `evolution_targets.attribution_package_id`，不复用空间默认绑定行；删除被对象绑定的包返回 409。
- 内置包 `default-attribute-badcases` 随 API 发布，不在表中建行；列表接口把它与空间上传包合并返回。

### 5.2 `evolution_runs`

暂停控制由增量迁移 `0026` 添加：`control_state VARCHAR(16) NOT NULL DEFAULT running`、`pause_requested_at/paused_at/resumed_at DATETIME NULL`、`paused_by VARCHAR(36) NULL`；当前暂停请求与确认时间独立，操作者及历次转换保留在持久化运行事件中。`evolution_rounds.eval_paused_seconds` 为非空浮点秒数，默认 0，用于排除本地暂停等待。执行状态、unit、轮次产物、外部评测 ID 和原始输入快照继续作为恢复事实，不改变运行身份。并发暂停、确认与继续通过行锁事务和 job 认领互斥；暂停工作区不进入普通终态清理。


| 列 | 类型 | 说明 |
|---|---|---|
| `id` | `VARCHAR(36)` PK | `evo-…` |
| `workspace_id` | `VARCHAR(36)` NOT NULL FK → `workspaces.id` | V2：运行归属空间；列表、权限、SSE 取票都按它判定 |
| `title` | `VARCHAR(255)` | — |
| `mode` | `VARCHAR(16)` | `full`（完整自进化）/ `cluster_only`（仅聚类预览） |
| `potential_policy` | JSON NULL | V2：潜在策略快照（`{preset, includeSelfReport, includeAfterObject, sameObjectOnly}`），见 §7.5 |
| `cache_enabled` | BOOLEAN NOT NULL DEFAULT false | V2：是否复用缓存归因 |
| `attribution_engine` | `VARCHAR(64)` NOT NULL | 创建 run 时的归因引擎标识；参与缓存键，后续全局配置变更不影响历史 run |
| `engine_key` | `VARCHAR(64)` | 执行引擎选择键，默认 = `mode`；决定该 run 由哪个 `EvolutionEngine` 子类执行（[07 §5.4](07-backend-implementation.md)）；创建时固化 |
| `eval_config` | JSON | 评测接入配置快照：provider 选择、`validationProjectId`/`testProjectId`/`primaryMetricKey`/`subDir`，以及创建时传入的 `baseUrl`/`apiKeyRef`；密钥值不落库，只存 env 引用名（[07 §5.7](07-backend-implementation.md)） |
| `evolution_object_id` | `VARCHAR(36)` | FK → `evolution_targets.id` |
| `target_type` | `VARCHAR(16)` | `skill` / `agent` / `knowledge`（来自 run 创建时选择的目标，字段名沿用 V1；knowledge 目前仅 API 启动） |
| `target_name` | `VARCHAR(128)` | 目标名（字段名沿用 V1，不再表示 probe 来源） |
| `target_version` | `VARCHAR(96)` | 本次使用的 tag/版本；决定 checkout 的基线；96 容纳 skill/agent tag 与 knowledge 的 71 字符 digest revision |
| `target_revision` | `VARCHAR(96)` | NULL | V2：解析后的文件匹配身份；skill/agent 为 tag 内容解析出的 `digest:<sha256(body)>`，knowledge 为文档归一化 body hash；历史 run 为空，首次重试解析成功后回写 |
| `repo_url` | `VARCHAR(1024)` | 被进化对象（skill/agent）所在的远端仓库；创建 run 时从 target 配置快照，不是自进化服务代码仓 |
| `push_repo_url` | `VARCHAR(1024)` | prepare 时由 provider 派生的 push 目标（fork 或 `repo_url`）；eval 复用；不含凭据 |
| `sub_dir` | `VARCHAR(512)` NOT NULL | 对象目录相对仓库根（如 `skills/deep-research`）；从 target 配置快照，避免配置变更后历史 run 无法定位 |
| `validation_project_id` | `VARCHAR(128)` NOT NULL DEFAULT `''` | 创建 run 时从 target 快照的验证集测试工程 ID；历史 run 为空串 |
| `test_project_id` | `VARCHAR(128)` NOT NULL DEFAULT `''` | 创建 run 时从 target 快照的测试集测试工程 ID；历史 run 为空串 |
| `repo_path` | `VARCHAR(1024)` | 本地单 ref 缓存路径 `data/repos/{target_id}/{sha256(ref)[:16]}`；只读缓存，不直接在这里改代码 |
| `base_ref` | `VARCHAR(128)` | checkout 的 tag/branch，与 `target_version` 对应 |
| `base_commit` | `CHAR(40)` | 解析后的基线 commit（不可变，复现依据） |
| `branch_name` | `VARCHAR(128)` | run 分支 `evo/{YYYYMMDD}-{run_id}`；只含已接纳 commit |
| `workspace_path` | `VARCHAR(1024)` | 本次 run 的独立工作区 `data/workspaces/{run_id}`；patch/commit 都在这里 |
| `remote_name` | `VARCHAR(64)` | push 目标 remote，默认 `origin` |
| `push_status` | `VARCHAR(16)` | 最近一次 push 的聚合状态：`pending` / `pushing` / `succeeded` / `failed` / `skipped` |
| `pushed_at` | `DATETIME` | 最近一次 push 成功时间 |
| `push_error` | `TEXT` | 最近一次 push 失败原因（脱敏 stderr 摘要） |
| `window_from` / `window_to` | DATE | bad case 上报时间窗，按 `bad_cases.created_at` 过滤 |
| `models` | JSON | V1 模型筛选快照；V2 向导不再收集，写 `[]` 并保留字段兼容历史 run |
| `status` | `VARCHAR(16)` | `preparing` / `running` / `blocked` / `completed` / `failed` / `interrupted` |
| `blocked_stage` | `VARCHAR(16)` NULL | `patch` / `push` / `eval` / **`attribution`**（V2）；仅 `status=blocked` 时非空 |
| `retry_attempts` | `INTEGER` | 自动退避重试已执行次数（0..3） |
| `next_retry_at` | `DATETIME` NULL | 下一次自动退避时间；NULL = 不再自动重试 |
| `eval_status` | `VARCHAR(16)` | 最近一轮评测聚合：`pending` / `evaluating` / `completed` / `failed` / `timeout` |
| `error_stage` | `VARCHAR(32)` NULL | 失败阶段：`prepare` / `clone` / `cluster` / `patch` / `eval` / `commit` / `push` / `deciding` |
| `error_message` | `TEXT` NULL | 失败摘要（脱敏，供列表/详情头部展示） |
| `error_at` | `DATETIME` NULL | 失败发生时间 |
| `progress_unit` | `INTEGER` | 状态机游标（[07 §5](07-backend-implementation.md)） |
| `stats` | JSON | 上报/关联/版本未解析 Session、bad case、潜在、归因三态、复用、簇数等运行事实 |
| `created_by` | `VARCHAR(36)` NULL | FK → `users.id` |
| `created_at` / `finished_at` | DATETIME | — |

索引：`INDEX(created_at DESC)`、`INDEX(status)`、`INDEX(push_status)`、`INDEX(status, next_retry_at)`、`INDEX(target_type, target_name, target_version)`、`INDEX(evolution_object_id)`、`INDEX(workspace_id, created_at DESC)`。

> `repo_url` 指向**被进化对象（skill/agent）所在的 git 仓库**，不是自进化服务代码仓。一次 run 的仓库生命周期：clone 到 `repo_path` 缓存 → 复制到独立 `workspace_path` → checkout `target_version`（解析 `base_commit`）→ 建 `branch_name` → 每轮从 run 分支拉 `candidate_ref`、应用 `patch`、commit、push → 外部评测 → 接纳后 fast-forward run 分支、拒绝删除 candidate ref。仓库记录代码/分支/commit，`evolution_rounds` / `evolution_run_events` 记录过程与评测/接纳结果；后端只做 git 操作，不执行仓库里的脚本，评测由外部 gateway 完成。
> `repo_url`、`sub_dir`、`push_repo_url` 都是创建 run 时或 prepare 时的快照；`push_repo_url` 由 provider 从 `repo_url` 自动派生，eval 复用，保证 push 与 eval 同一个可 fetch 的仓。target 不新增 push/eval 字段；凭据只来自部署级 env，不落库。`validation_project_id` / `test_project_id` 采用同一快照语义。
> 多成员 run 在 `evolution_run_targets` 按 `seq` 保存每个成员（`object_type/object_name/target_version/target_revision/sub_dir/match_by_name/base_commit/blocks/has_separator`）；`match_by_name` 冻结创建时的成员开关，`blocks`（可空 JSON，`{lineCount,fingerprint}[]`）与 `has_separator` 冻结创建时按 `HE_TEMPLATE_SEPARATOR` 从归一化正文切出的有序块列表。历史 run 快照没有块结构（`blocks=NULL`、`has_separator=false`），视为未 flagged；配置与模板变更都不回写历史快照。

### 5.3 `probe_clusters` —— 本次 run 的聚类结果

> 表名与列名沿用 V1；V2 只把 `probe_cluster_type` 的取值来源改为归因 `attribute_type`，API 对外统一映射为 `clusterId/category/description`。聚类默认按归因结论分组（[07 §5.5](07-backend-implementation.md)），簇描述是 review 对成员归因结论的根因归纳，不再取成员 bad case 标题。

| 列 | 类型 | 说明 |
|---|---|---|
| `probe_cluster_id` | `VARCHAR(64)` PK | 本服务生成；API 映射为 `clusterId` |
| `run_id` | `VARCHAR(36)` FK → `evolution_runs.id` | **按 run 归属** |
| `seq` | `INTEGER` | 创建顺序（1..M）；不随 severity 重排 |
| `probe_cluster_description` | `TEXT` | 簇描述（review 对成员归因结论的根因归纳；降级时为 `{type} 类问题 · {N} 条归因（聚类降级）`）；API 映射为 `description`，并由它生成簇标题 |
| `probe_cluster_type` | `VARCHAR(16)` | `model` / `prompt` / `error` / `flow` / `context`（由归因 `attribute_type` 驱动）；API 映射为 `category` |
| `confidence` | `DOUBLE` NULL | 簇级置信度 0–1；聚类步写入 |
| `impact` | `DOUBLE` NULL | 影响面 0–10；按 `category` 映射并固化（`error=9` / `prompt=7` / `model=5`） |
| `severity` | `DOUBLE` NULL | 排序分 0–10；`confidence × impact × 报告频次权重` |
| `rank` | `INTEGER` NULL | 严重度排名（1 = 最高）；迭代顺序按它 |
| `created_at` | DATETIME | — |

索引：`UNIQUE(run_id, seq)`、`INDEX(run_id)`、`INDEX(run_id, rank)`。

> `confidence` 是**簇级**占位值（按 `probe_cluster_type`：error 0.82 / prompt 0.74 / model 0.66），与归因行上的 `confidence`（单条结论置信度）是两个概念，不互相推导。
> `impact` 是固定映射，不是真实影响面；写入后固化，后续调整映射常量只影响新 run。
> `severity = round(min(10, confidence × impact × reportWeight), 1)`，`reportWeight = 1 + 0.1 × min(reportCount - 1, 5)`；`reportCount` 是簇内成员反查到的 distinct `bad_case_id` 数，封顶 10。
> `seq` 只表示创建顺序，`rank` 才是严重度排名；两者分开避免 `UNIQUE(run_id, seq)` 在重排时冲突。

### 5.4 `probe_cluster_probes` —— 簇 ↔ 归因明细

> 表名与列名沿用到 V2；`probe_id` 指向 §4.2 的 `probe_reports` 归因明细。一个簇内的成员即该 run 中判定为 `attributed` 的候选对应的归因报告。

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | BIGINT PK AUTOINCREMENT | — |
| `probe_cluster_id` | `VARCHAR(64)` FK → `probe_clusters.probe_cluster_id` | — |
| `probe_id` | `VARCHAR(64)` FK → `probe_reports.probe_id` | 归因明细（每行对应一个 bad case × 对象·版本） |

约束：`UNIQUE(probe_cluster_id, probe_id)`；索引：`INDEX(probe_id)`。

- 候选上的 `probe_id` 与成员表一致；「某候选属于哪个簇」由 `candidate.probe_id → probe_cluster_probes.probe_cluster_id` 推导，候选表不再冗余簇列。
- 簇内 distinct `bad_case_id`（`reportCount`）由 `probe_cluster_probes JOIN bad_case_analysis` 统计。
- **读取投影（`steps/clusters` / `steps/iteration`）**：`cases[]` 沿 `probe_cluster_probes.probe_id → probe_reports.probe_id` 一对一投影，每个成员行输出一份归因报告（`attributionId` / `reportRevision` / `sessionId` / `reportCategory` / `reportConclusion` / `reportDescription` / `reportConfidence` / `reportAt`）；`caseCount = len(cases[])` 是来源归因报告数，`reportCount` 是 distinct `bad_case_id` 数（只进 severity 公式），两个口径不互相替代。一个 bad case 关联多份 attributed 报告时输出多行，不按 case 去重。
- **回退与历史回放**：`probe_cluster_probes.probe_id` 在 `probe_reports` 缺行时回退到候选行，输出 bad-case 行且报告字段为 `null`，不丢行；候选也缺时跳过该 `probe_id`。V2 历史 run 不重新 prepare，读取侧按同一 join 回放。legacy（V1 schema）run 仍按 `bad_case_id` 去重投影为 bad-case 行。写侧不变：成员关系仍是 `UNIQUE(probe_cluster_id, probe_id)`。

### 5.5 `evolution_rounds` —— 每簇的迭代轮

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | `VARCHAR(36)` PK | — |
| `run_id` | `VARCHAR(36)` FK | — |
| `probe_cluster_id` | `VARCHAR(64)` FK → `probe_clusters.probe_cluster_id` | 该轮针对的簇 |
| `seq` | `INTEGER` | 第几轮 |
| `status` | `VARCHAR(16)` | `pending` 排队未开始 / `patching` 生成并应用 patch、commit candidate / `pushing` 推送 candidate ref / `evaluating` 等待评测 / `deciding` 根据评测结果接纳或拒绝 / `accepted` 已接纳 / `rejected` 已拒绝 / `skipped` 本地模式保留候选但跳过远端推送与评测 / `failed` 不可恢复失败 |
| `started_at` / `finished_at` | DATETIME NULL | 进入 `patching` 时写开始时间；终态时写结束时间 |
| `duration_ms` | `INTEGER` NULL | 耗时（毫秒） |
| `error_message` | `TEXT` NULL | 本轮失败原因（脱敏）；`status=failed` 时非空 |
| `patch` | JSON | `{file, lines[]}`（占位内容，真实落盘） |
| `candidate_ref` | `VARCHAR(255)` | 本轮 candidate 的远端分支名，如 `evo-candidate/{date}-{run_id}-r1`（`refs/heads` 下真实分支）；迁移前的旧 run 持久化 `evo/.../candidate/r1` 形态，按旧 tag 语义解析与清理 |
| `candidate_commit` | `CHAR(40)` NULL | candidate commit SHA（评测对象） |
| `candidate_message` | `TEXT` NULL | candidate commit message |
| `push_status` | `VARCHAR(16)` | `pending` / `pushing` / `succeeded` / `skipped` / `failed` |
| `push_attempts` | `INTEGER` | 本轮 push 已尝试次数（含立即重试与退避） |
| `pushed_at` / `push_error` | DATETIME NULL / TEXT NULL | 最近成功时间 / 脱敏失败原因 |
| `eval_external_id` | `VARCHAR(128)` NULL | 评测平台返回的 evalId |
| `eval_status` | `VARCHAR(16)` | `pending` / `evaluating` / `completed` / `failed` / `timeout` |
| `eval_attempts` | `INTEGER` | 提交评测次数 |
| `eval_next_poll_at` | DATETIME NULL | 下一次轮询评测状态的时间 |
| `eval_started_at` / `eval_finished_at` | DATETIME NULL | 评测提交 / 结束时间；执行预算从平台 `started_at` 起算 |
| `eval_current` / `eval_candidate` | DOUBLE | 评测分（V1 占位） |
| `eval_result` | JSON NULL | 评测平台返回的规范化结果 + 原始 payload |
| `eval_error` | `TEXT` NULL | 评测失败/超时摘要（脱敏） |
| `accepted` | BOOLEAN | 与 `status` 同步：`accepted=true` / `rejected=false`；未到 `deciding` 时为 false |
| `commit_hash` / `commit_message` | `VARCHAR(40)` / `TEXT` | 接纳后的最终 commit（amend 后）；拒绝时清空 |

索引：`UNIQUE(run_id, seq)`、`INDEX(probe_cluster_id)`、`INDEX(run_id, status)`、`INDEX(eval_status, eval_next_poll_at)`。

> `evolution_rounds.probe_cluster_id` 继续指向 `probe_clusters.probe_cluster_id`，不引入额外映射表。

> `patching` 覆盖 patch 生成 → 落盘 → candidate commit；`started_at` 在进入 `patching` 时写。patch 失败包括：生成失败（无输出 / 格式非法 / LLM 超时）、应用失败（上下文不匹配、文件冲突、`sub_dir` 不存在）、candidate commit 失败（hook / 脏工作区 / 权限）。可重试 → run `blocked`、`blocked_stage=patch`，本轮停在 `patching`；不可恢复 → 本轮 `failed`、run `failed`，`error_stage` 按子步骤记 `patch` 或 `commit`。
> `deciding`：拿到评测结果后执行接纳/拒绝、fast-forward / 删 ref。`accepted` / `rejected` 是终态，`accepted` 布尔列与 `status` 同步。

### 5.5.1 `evolution_evaluations` —— 运行级评测

不属于任何迭代轮的评测：验证集基线、测试集基线与测试集终评。字段与 `evolution_rounds` 的评测列同构，`UNIQUE(run_id, kind)` 保证每种评测一行，`INDEX(eval_status, eval_next_poll_at)` 支持 poller 扫描；失败重试通过 `reset_run_eval_for_retry` 清空外部 ID 与结果后重新提交。

| 列 | 类型 | 说明 |
|---|---|---|
| `id` | `VARCHAR(36)` PK | ULID |
| `run_id` | `VARCHAR(36)` FK → `evolution_runs.id` ON DELETE CASCADE | 归属 run |
| `kind` | `VARCHAR(32)` | `validation_baseline` / `test_baseline` / `test_final` |
| `eval_external_id` / `eval_status` / `eval_attempts` / `eval_next_poll_at` | — | 平台任务 ID、状态、尝试次数与下次轮询时间 |
| `eval_started_at` / `eval_finished_at` / `eval_paused_seconds` | — | 提交与结束时刻；排队/执行预算与暂停扣除 |
| `eval_score` / `eval_result` / `eval_error` | — | 主指标分数、原始指标项与脱敏错误 |
| `created_at` | `DATETIME` NOT NULL | — |

### 5.6 `evolution_finals` —— 终评结果

| 列 | 类型 | 说明 |
|---|---|---|
| `run_id` | `VARCHAR(36)` PK, FK → `evolution_runs.id` | 一个 run 一行 |
| `best_version` | `VARCHAR(64)` | 终评选出的最佳版本（tag/分支） |
| `verdict` | `BOOLEAN` | 自进化是否有效；`true` = 有效 |
| `best_score` | `DOUBLE` | 最佳 candidate 的终评分（V1 占位） |
| `init_score` | `DOUBLE` | 初始基线分（V1 占位） |
| `metrics` | `JSON` | 终评指标数组（分数、对比项等，结构见 [05 §3.6](05-api-design.md) 的 final payload） |

终评完成时写入；V1 的分数与指标为占位值，真实评测接入后只替换数据来源，表结构不变。

### 5.7 `evolution_run_events` —— 执行过程与异常（追加）

> 自进化的**过程数据源**：每次状态变化、candidate、评测、推送、异常都落一行；Web UI 通过 API 读它，不依赖 SSE 历史。

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | BIGINT PK AUTOINCREMENT | — | 代理主键 |
| `run_id` | `VARCHAR(36)` | FK → `evolution_runs.id` | — |
| `seq` | `INTEGER` | NOT NULL | run 内单调递增，从 1 开始 |
| `event_type` | `VARCHAR(48)` | NOT NULL | 见下表 |
| `level` | `VARCHAR(8)` | NOT NULL | `info` / `warn` / `error` |
| `stage` | `VARCHAR(32)` | NOT NULL | `prepare` / `cluster` / `step` / `candidate` / `push` / `eval` / `apply` / `final` |
| `step_index` | `INTEGER` NULL | — | 对应七步的 step（0–6） |
| `cluster_id` | `VARCHAR(64)` NULL | — | 关联 `probe_clusters.probe_cluster_id`；API 映射为 `clusterId` |
| `evolution_round_id` | `VARCHAR(36)` NULL | — | 关联 `evolution_rounds` |
| `job_id` | `VARCHAR(36)` NULL | — | 关联 `job_runs` |
| `message` | `VARCHAR(512)` | NOT NULL | 人可读摘要 |
| `payload` | JSON NULL | — | 执行信息（commit、eval、push、文件、耗时等） |
| `error_type` | `VARCHAR(128)` NULL | — | 异常类名/错误码 |
| `error_message` | `TEXT` NULL | — | 脱敏错误消息 |
| `error_detail` | `TEXT` NULL | — | 脱敏后的堆栈/命令输出，截断 8KB |
| `created_at` | `DATETIME` | NOT NULL | 事件时间 |

约束：`UNIQUE(run_id, seq)`；索引：`INDEX(run_id, created_at)`、`INDEX(event_type)`、`INDEX(level)`、`INDEX(cluster_id)`。

**event_type 取值**：

| 类别 | 事件 |
|---|---|
| 生命周期 | `run_created`、`prepare_started`、`workspace_prepared`、`clusters_created`、`step_advanced`、`run_blocked`、`run_resumed`、`final_completed`、`run_failed`、`run_interrupted` |
| 迭代 | `patch_generated`、`candidate_committed`、`candidate_pushed`、`eval_submitted`、`eval_polled`、`eval_completed`、`eval_failed`、`eval_timeout`、`cluster_accepted`、`cluster_rejected` |
| 推送 | `push_started`、`push_retry_scheduled`、`push_succeeded`、`push_failed` |

- `patch_generated` 在 `save_round_patch` 成功之后、candidate commit 之前记录，携带轮次、序号、文件列表与 `note`/`intent` 是否存在；patch 正文仍只在轮次行里，不进入事件 payload。

- `payload` 示例：candidate `{commit, patchHash, files[], durationMs}`；eval `{current, candidate, delta, verdict}`；push `{remote, branch, commit}`；error `{stage, command, exitCode}`。
- **异常必须落库**：任何未捕获异常在 job 边界记录 `run_failed`，并更新 `evolution_runs.status=failed` / `error_*`；进程重启导致的残留任务记录 `run_interrupted`。
- 保留策略：随 run 保留；`app/cli.py clean-runs --keep N` 级联删除事件。

### 5.8 归因的写入与缓存语义（表定义见 §4.2）

> 归因明细继续写 `probe_reports`，case 关联继续写 `bad_case_analysis`，不新增平行归因表。本节只记录「run 怎么写它们」的行为约定。

- `attribution_skill_name` 记录报告来源。绑定批次额外记录 `binding_generation`，供任务恢复时跳过已完成的 case。
- 命中且 `cache_enabled`：复用同一 `probe_id`；更新 `probe_reports` 的 `reused_count / last_reused_run_id / updated_at`，候选行 `is_cached=true`，不再调用引擎。
- 关闭缓存时，真实执行器按本次快照重新分析。新 Run 有独立的写入身份，历史运行仍指向自己的报告。
- 并发同键 upsert 用方言语句原子完成（MySQL `ON DUPLICATE KEY UPDATE` / SQLite `ON CONFLICT DO UPDATE`），封装在 repository 内，不先查后写。
- 结论只作用于该对象·版本：不修改 bad case 本身，不影响它与其它对象的潜在关系。
- 历史 `non_target` 与历史 `analyzed_nonissue` 是不同谓词：迁移时 `analyzed_nonissue → conclusion='non_target'` 属于**语义重解释**（V1 的「非问题」= 不是问题；V2 的「非该对象问题」= 对当前对象不成立），因此迁移只清 `nonissue` 与空串标记，其余历史 `attribute_type` 原样保留（不把合法分类改写成 NULL），并在 `attribution_engine='legacy-probe-import'` 上可区分来源。

### 5.9 `evolution_run_candidates` —— run 候选快照（V2）

> 一次 run 中每个 bad case 的「是否关联、命中什么策略、两个触发点在哪、归因走了缓存没有」；全量落库（含被策略排除的行），保证运行详情可解释。repository 只保证逐条写入与 `count(run_id)` 审计，「一次 run 的候选一行不少」由调用方（prepare）在收尾时对比期望数量来保证。

| 列 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | `VARCHAR(36)` | PK | — |
| `run_id` | `VARCHAR(36)` | NOT NULL FK → `evolution_runs.id` ON DELETE CASCADE | — |
| `workspace_id` | `VARCHAR(36)` | NOT NULL FK → `workspaces.id` ON DELETE CASCADE | 冗余，空间审计；空间删除随 run 级联 |
| `session_id` | `VARCHAR(36)` | NOT NULL | 关联 Session（= bad case 的根会话） |
| `bad_case_id` | `VARCHAR(64)` | NOT NULL FK → `bad_cases.bad_case_id` ON DELETE CASCADE | 候选随 case 删除；审计解释力以「run 存在期间」为限 |
| `object_trigger_agent_id` | `VARCHAR(64)` | NULL | 对象进入点宿主 |
| `object_trigger_event_index` | `INTEGER` | NULL | — |
| `object_trigger_at` | `DATETIME` | NULL | — |
| `case_trigger_agent_id` | `VARCHAR(64)` | NULL | bad case 触发点宿主 |
| `case_trigger_event_index` | `INTEGER` | NULL | post_process 锚点为 `INT_MAX`（2147483647） |
| `case_anchor_kind` | `VARCHAR(16)` | NULL | V2：`event` / `node` / `post_process` / `unknown`；审计后处理归因 |
| `case_trigger_at` | `DATETIME` | NULL | — |
| `order_state` | `VARCHAR(16)` | NOT NULL | `comparable` / `unknown`；只描述触发点先后是否可比 |
| `included` | BOOLEAN | NOT NULL | 是否命中策略 |
| `included_reason` | `VARCHAR(16)` | NOT NULL | `self_report` / `after_object` / `both` / `policy_excluded` / `order_unknown` |
| `attribution_failure` | JSON | NULL | 单个 included case 的 durable 归因失败标注；成功 case 与历史行为 NULL。camelCase：单成员用 `memberId`，联合归因用 `memberIds` + `members[]`；不新增报告行（迁移 0045，形状见下） |
| `probe_id` | `VARCHAR(64)` | NULL FK → `probe_reports.probe_id` | 本次 run 关联的归因明细；API 映射为 `attributionId` |
| `is_cached` | BOOLEAN | NOT NULL DEFAULT false | 本次是否走缓存 |
| `created_at` | `DATETIME` | NOT NULL | — |

约束：`UNIQUE(run_id, bad_case_id)`（一个 run 内一条 bad case 一行，重跑 prepare 时 upsert 幂等）；索引 `INDEX(run_id, included)`、`INDEX(bad_case_id)`、`INDEX(probe_id)`、`INDEX(session_id)`。

- **Session 关联结果不单独建表**：关联 Session = 候选的 `DISTINCT session_id`；跳过的 Session 没有候选行，只进 `run.stats` 与步骤 payload。向导第 2 步与运行详情第 2 步都按同一推导查询。
- **候选不存簇列**：簇成员是归因明细，「候选属于哪个簇」由 `candidate.probe_id → probe_cluster_probes.probe_cluster_id` 推导，避免两处冗余与不一致。
- 候选行随 run 清理（`clean-runs` 级联）。
- **失败标注形状**：`attribution_failure` 是 camelCase JSON。单成员失败写 `badCaseId`、`memberId`、`objectName`、`reason`、`errorType`、`detail`、`attempt`、`jobId`、`startedAt`、`finishedAt`、`durationMs`，`memberIds` 同时带该成员，`members` 为空；同一 case 的联合归因失败置 `memberId=null`，用 `memberIds[]` 与 `members[{memberId, objectName}]` 列出全部失败成员，保留最近一次尝试的 `detail`/时间，不伪造联合报告或 findings。`reason` 是封闭集合 `timeout` / `provider_error` / `report_invalid` / `evidence_unavailable` / `unknown`；多条失败原因不一致时存 `unknown`。`detail` 只存脱敏摘要（≤200 字符），不含堆栈、Prompt 或 Session 正文。
- **失败标注语义**：标注只表示该 case 的归因尝试失败，不是报告：失败 case 没有 `probe_reports` 行，成功报告与历史行不变。读取侧在候选无报告且该列非空时生成第 4 步失败行；`stats.failed` 按 `included` 且该列非空的 distinct `bad_case_id` 计数。重试成功写报告后清空该列；历史行与旧 blocked run 没有该列值时按无失败读取。
- **迁移与兼容**：`0045` 在 `evolution_run_candidates` 增加可空 `attribution_failure` JSON（SQLite batch / MySQL 直接加列，均按存在性守卫），不回填历史行；downgrade 只删列，成功与历史候选不受影响。

### 5.10 簇成员：复用 `probe_cluster_probes`，不另建表

V2 没有独立的「簇 ↔ 候选」表：候选携带 `probe_id`，而 `probe_cluster_probes` 已经按 `(probe_cluster_id, probe_id)` 记录成员关系。聚类输入 = `included` 且关联 `probe_reports.conclusion='attributed'` 的候选，按 `attribute_type` 分组后写成员行；`severity = round(min(10, confidence × impact × reportWeight), 1)`，`reportWeight` 按成员 join `bad_case_analysis` 统计的 distinct `bad_case_id` 计。

读取侧沿同一条 `probe_id` 链路：`probe_cluster_probes.probe_id → probe_reports.probe_id` 一行成员投影一份归因报告，`caseCount` 是报告行数，`reportCount` 才是 severity 使用的 distinct bad case 数；报告缺行时回退到候选的 bad-case 行并保留来源链接，legacy 行仍按 bad case 去重。写侧不新增表、不改列。

- V2 的「簇 ↔ 归因」继续落 V1 的形状，`probe_id` 同时是可复用的归因报告 ID；不新增 `evolution_cluster_cases` 或成员改名表。
- 若未来需要「候选级」成员（如一个 bad case 在一簇内按候选而非归因区分），再评估加列，不预建表。

### 5.11 表演进原则：改旧表、加列还是新起一张（V2 决策记录）

V2 原位演进五张既有表、新增四张表，判断标准是**粒度（grain）与语义是否变化**：

| 表 | 处理 | 理由 |
|---|---|---|
| `evolution_runs` | **加列**（`workspace_id` / `potential_policy` / `cache_enabled`） | 同一实体、同一语义：V1/V2 的 run 都是「一次自进化运行」，只是输入与步骤不同 |
| `probe_clusters` | **保留表名，原位加语义** | 同一实体（run 内簇）；`probe_cluster_type` 继续表示归因分类，仅数据来源改为 `probe_reports.attribute_type` |
| `probe_cluster_probes` | **保留表名** | 同一关系（簇 ↔ 归因报告）；V2 的 `probe_id` 是对象·版本级归因 ID，关联行不再要求与 V1 一 case 一 probe 完全同构 |
| `probe_reports` | **保留表名，原位加列** | 同一实体（一次归因明细）；新增空间、结论、缓存与复用字段，`probe_id` 继续作为稳定归因 ID |
| `bad_case_analysis` | **保留表名，移除 bad_case 唯一约束** | 从 1:1 状态扩展为一 case 多归因关联；`(bad_case_id, probe_id)` 唯一，未分析仍由无行表达 |
| `evolution_run_candidates` | **新增** | 全新粒度 `(run, bad_case)`：V1 没有「候选快照」这张表可继承；它承载被排除行、触发点坐标、命中原因与缓存标记，是运行详情可解释性的唯一来源 |
| `evolution_cluster_cases` | **不建** | 成员关系已由 `probe_cluster_probes` 承担（见 §5.10） |

两条被明确拒绝的省事做法：

1. **多态外键**：把 `probe_cluster_probes` 改成 `(member_id, member_type)`，让不同代际的成员塞进同一张表。代价是失去引用完整性、每个查询都要带 `member_type` 分支；当前直接沿用 `probe_id` 已能表达多归因，不需要多态。
2. **候选并入簇成员表**：候选是 run 级事实（含 `included=false` 的排除行，用于解释「为什么没进潜在」），簇成员是它的子集（仅 `attributed` 且已入簇）。合并会让被排除行污染簇查询，或让候选被簇结构绑死。

**命名约束**：V2 不重命名任何既有表或簇外键。API 可以在 DTO 中使用 `clusterId/category/description`，但存储层继续使用 `probe_cluster_id/probe_cluster_type/probe_cluster_description`，避免迁移扩散。

## 6. 索引与容量估算

| 表 | 量级（单部署） | 说明 |
|---|---|---|
| `trajectory_payloads` | 10³–10⁴ | 每个 agent 一行；payload 占主要体积（外部写） |
| `source_records` | 10³–10⁴ | 每个 agent 一行；处理索引，不存 payload |
| `session_families` | 10³ | — |
| `agents` | 10⁴ | 单会话最多几十个子 agent |
| `agent_events` | 10⁴ | — |
| `user_turns` | 10⁴ | 主 agent 每轮一行；只存用户输入锚点 |
| `bad_cases` | 10³–10⁴ | 上报接口与目录同步写入 |
| `probe_reports` | 10³–10⁵ | 每个 `(bad case × 对象版本 × 策略版本 × 引擎)` 一条缓存明细；复用不新增行 |
| `bad_case_analysis` | 10³–10⁵ | 每条 case↔归因关联一行；一个 case 可多条 |
| `evolution_run_candidates` | 每 run 10¹–10³ | 随 run 清理（`clean-runs` 级联） |
| `evolution_targets` | 10¹–10² | 每个可进化 skill/agent 一行（按空间） |
| `evolution_runs` | 10² | — |
| `evolution_run_events` | 每 run 数十–数百条 | 执行过程与异常；随 run 清理 |
| `probe_clusters` | 每次 run 数条–数十条 | 按 run 归属，可随 run 清理 |
| `probe_cluster_probes` | 每次 run 数十–数百行 | 随簇级联删除 |
| `job_runs` | 10³ | 任务审计 |
| `sync_lock` | 1 | 单飞锁，固定一行 |
| `workspaces` | 10¹–10² | 单部署内部 |
| `workspace_members` | 10²–10³ | 每空间 1–20 人 |
| `workspace_ingest_credentials` | 10² | 每空间 1–3 条（轮换期并存） |

`trajectory_payloads.payload` 使该表成为最大表，按"外部写、本服务只读"设计；查询只走归一化表与问题侧表。消息/内容块不落库，需要原文时按 `(runtime_key, root_session_id, agent_id)` 从 payload 回读。

## 7. 数据口径

### 7.1 用户轮次/消息与 Agent 会话树派生（Claude Code JSONL）

| 事实 | 规则 |
|---|---|
| 没有 user turn 字段 | 用户轮次边界 = 主 agent `type=user` 字符串，且 `isMeta!=true`、不含 `tool_result`、不以 `<local-command-caveat>` / `<command-name>` / `<task-notification>` / `<system-reminder>` 开头 |
| 工具结果内联在 user 记录 | 按 `tool_use_id` 回填到对应工具块，不切用户轮次 |
| 元记录 | `last-prompt` / `queue-operation` 不参与轮次切分与统计；`attachment.queued_command` 的 `origin.kind=human` 可作候选 |
| assistant 记录带 `message.id` 与 usage | 消息 = 唯一 `message.id`；同一 id 的多行 usage 只取一次，不按 content block 行重复求和；仅解析期使用，不落表 |
| 子 agent 共享 root session | 子 agent JSONL 的 `sessionId` 与主 session 相同；`agentId` 才是子 agent 身份；`trajectory_payloads` 用 `(runtime_key, root_session_id, agent_id)` 区分 |
| 父 agent 关系 | 子 agent 的 `*.meta.json.toolUseId` 指向父 Agent 调用，优先作为 authoritative；envelope 缺 `toolUseId` 时，用父 `toolUseResult.agentId` ↔ 子 JSONL 顶层 `agentId` 生成 derived 链接；teammate/forked skill 可为 NULL，无法唯一解析时保留 synthetic |
| 普通 skill 与 forked skill | 普通 `Skill` 调用只产生 `agent_events(kind=skill)`，不建 `agents` 行；forked skill 有独立 JSONL，建 `agents` 行（`task_kind=forked_skill`、`skill_name` 非空、`name` 为空），并用 `skill_name` 关联父 skill 事件 |
| 会话跨多天 | 存储绝对时刻，不假设连续时长 |
| 会话统计口径 | 整棵树：每个 agent 解析时累计 `messages_count / tokens_total / tools_count / errors_count`，组装时求和写 `session_families`；`user_turns_count` 取该会话的 `user_turns` 行数；`agents_count` 数 `kind=subagent` 且非 forked skill 的节点（不含 main/workflow） |

### 7.2 状态规则

- `fail`：最后一条 assistant 记录缺失或存在未恢复的致命错误。
- `partial`：存在 `is_error=true` 的工具块。
- `ok`：无错误块且正常结束。

### 7.3 密度口径

`failPer100Messages = errors_count / messages_count * 100`，`badCasesPer100Messages = badCases / messages_count * 100`，1 位小数；两条线共用 3/百消息满格。其中 `messages_count` 是整棵树口径的同步聚合列（各 agent 求和），`badCases` 是查询时按会话聚合的 `bad_cases` 数（不落 `session_families` 列，见 §3.2）。

### 7.4 问题侧口径

- `bad_case.bad_case_agent_id` 先按 `agents.id` 解析为上报人 A；为空时 A = main。找不到时 UI 降级挂到根节点并告警（不阻塞展示）。
- `POST_PROCESS_EVENT_INDEX = 2147483647`（INT_MAX）；`post_process` 锚点同时取 `bad_case.created_at` 作为 `triggeredAt`。锚点按 `bad_case_type + object_type` 计算：

| `type` | `object_type` | 锚定 agent | `eventIndex` | `anchorKind` |
|---|---|---|---|---|
| `self` | `agent` | A | `-1`（挂 A 节点） | `node` |
| `self` | `skill` | A | A 中该 skill 的**最后一次**触发 | `event` |
| `discovery` | `skill` | A | A 中该 skill 的**最后一次**触发 | `event` |
| `discovery` | `agent` | **A 的父节点 P** | P 中调用 A 的 `agent` 事件 | `event` |

- skill 触发按 `object_name` 在该 agent 的 `agent_events` 里取最后一条 `kind=skill` 事件；找不到 → `eventIndex=INT_MAX`、`anchorKind=post_process`，不再写 `-1`。
- agent 调用用 `A.tool_use_id` 在 P 的 `agent_events` 里匹配 `kind=agent` 事件，不按 `object_name`（同类型 subagent 会撞）；A 为 main 或匹配不到 → `eventIndex=INT_MAX`、`anchorKind=post_process`。
- 上报 Agent 本身无法解析或无法挂载 → `eventIndex=-1`、`anchorKind=unknown`；这是 `-1` 的唯一保留语义。
- 上报契约：`bad_case_agent_id` 指向的 agent 必须包含 `object_*` 的触发记录；找不到时按后处理锚点处理，而不是 `-1`。
- 后处理锚点的比较：`post_process` 在潜在匹配中直接视为「对象之后」，不依赖 `created_at` 与目标进入点的时间先后；`created_at` 只作触发点显示/审计，树/API 坐标仍用 `(tree_index=INT_MAX, event_index=INT_MAX)` 兜底。
- 归因状态不再由 `bad_case_analysis` 保存：一个 bad case 没有任何归因行 = 未归因；有行则按 `conclusion` 区分「可归因」与「非该对象问题」。`category` 只对 `attributed` 非空。
- `attribute_type`（API 映射为 `category`）决定展示子状态（模型/prompt/错误）；归因身份来自 `probe_reports` 的 `probe_type/probe_object/object_version`，不是 bad case 上报者的 `object_*` 字段。

### 7.5 V2 口径（空间 / 触发点 / 潜在 / 归因三态）

| 口径 | 定义 |
|---|---|
| 空间 bad case 集合 | `bad_cases WHERE workspace_id = :wid`；额度 `used` = 该集合 `COUNT(*)`（不带时间窗，§3.10） |
| 空间 Session 集合 | 上述集合的 `DISTINCT bad_case_session_id` 与 `session_families` 的 JOIN；未命中的计入「待轨迹同步」，不进列表 |
| 总览 `sessions` | 窗口内 `COUNT(DISTINCT bad_case_session_id)` 的上报根口径，**包含 pending 根**（没有归一化轨迹的根也计入）；它不是本表的空间 Session 集合（JOIN 口径），也不等于 Session 页 `total` 或 `pendingSessions`，三者不能相加 |
| 总览统计范围 | summary/trend/sources/list 的共享谓词只收 `bad_case_type IN ('self','discovery')`；legacy 目录同步写入的越界类型不计入任何总览聚合，但仍计入空间级 `used` |
| `attributionCount` | 经 `bad_case_analysis JOIN probe_reports` 去重的 `(probe_type, probe_object, object_version)` 三元组数；唯一定义见 §4.2.1，api 设计与实现都引用它 |
| 共享 root 的 `total` | 按空间投影计数：同一 root 被两个空间上报时，每个空间的 `total` 各算一次；V1 的可见空间并集用 `IN` 半连接按根去重，只算一次 |
| 共享 root 的 `pendingSessions` | 同样按空间各算一次：每个空间都需要自己的轨迹补齐；V1 在可见空间并集内按 root `COUNT(DISTINCT)`，同一根只算一次 |
| 时间桶 | 按 `bad_cases.created_at`（上报时间）分桶，`day` / `week`（ISO 周一）/ `month`，边界 Asia/Shanghai；空桶由服务端补零 |
| 对象出现与进入点 | Session 内该对象最早的 `agent_events`：`object_type=skill → kind=skill`，`object_type=agent → kind=agent`，`object_type=knowledge → kind=knowledge`，且 `name == target_name`；不要求事件版本/revision 命中目标（skill/agent 有块结构时仍须通过下行的块匹配）。缺少调用事件时，Agent 节点的类型（缺失时用名称）或 Skill 名也可作为出现证据。事件观测到的 `object_version/object_revision/definition_hash/document_revision` 原样保留为证据；绑定的 `targetRevision` 只用于读取原文、写报告和确定缓存范围。名称匹配开关开启时，agent 的关联与总览版本行以名称出现为准，事件版本仍保留为证据，报告与缓存范围不变。 |
| 对象关联身份与块匹配 | skill/agent 事件的内容身份仍是 `definition_hash = sha256(normalize_definition_body(body))`；轨迹侧另存 `body_fingerprints`（逐行 61-bit 前缀指纹）。目标侧按 `HE_TEMPLATE_SEPARATOR`（默认 `$ARGUMENTS`）把归一化 body 切成有序块：含分隔符的整行不属于任何块，相邻分隔行产生的空块跳过并计入诊断，首/末行为分隔行记贴边；无分隔符正文是单块。块 `{lineCount,fingerprint}` 与 `has_separator` 在建 run 时冻结进 `evolution_run_targets`；run 运行用冻结快照，向导预览与总览用 resolver 当次解析的块。匹配为按序块匹配：块 0 锚定轨迹起点、中间块在剩余范围取最早命中、末块锚定轨迹末行，全部块命中才关联，块间未知跨不限长；单块无分隔符要求整段相等（sha256 等值短路）。knowledge、`digest:`/`tag:`/`provider:` 前缀输入与旧 run 快照没有块，继续走旧候选集合路径。 |
| 指纹缺失的存量行 | 升级前写入的 `agent_events.body_fingerprints` 为 NULL，且无法从旧 `definition_hash` 反推；parser 升到 9 且 claude-code `replay_scope=all` 后，下一次重放把全部存量根补齐。回填前这些行只有整段 sha256 等值可命中；对齐所需块指纹缺失且正文不能与模板全等时，成员未开 `matchByName` 即不参与关联（只漏配、不错配），回填后恢复精确能力。`source_locator` 缺失或不可达的根无法回填，永久依赖显式 `matchByName` 名称兜底。已带指纹但块对齐失败的事件同样不参与关联，成员 `matchByName=true` 时才按名称接受。 |
| 版本桶与未匹配 | 总览先加载逐事件的身份与指纹，再对每个带 ref 的版本解析模板块：对齐成功的事件记为该模板的 `digest:` 桶，未对齐者保留实例 digest。版本行 `occurrences` 是落入该版本桶的事件数，`template` 标记模板桶；flagged 成员（至少一个模板块含分隔符）额外返回 `target.separator` 与 `stats.unmatchedVersions`（未对齐的非模板实例 digest 版本数，含带 ref 的实例行）。版本筛选仍返回全量版本，未匹配实例不单独成行，由前端并入单一计数。 |
| Session 关联口径 | 上报根按窗口 `bad_cases` 去重：`reported = associated + versionUnresolved + skipped + pending`。`pending` 是没有 `session_families` 行的根；`versionUnresolved` 是历史兼容字段，新计算恒为 0；`skipped` 是已有轨迹但没有出现所选类型和名称的根；只有 `associated` 进列表。`objectTriggerAt` 取 `对象出现与进入点` 的时间，缺失时回退 Session `startedAt` |
| bad case 触发点 | §7.4 锚点事件。`anchorKind=post_process` 时 `eventIndex=INT_MAX`、`triggeredAt=created_at`；`anchorKind=unknown`（上报 agent 本身无法解析）时触发点缺失，不猜测、不降级到主 agent。其他锚点保持事件坐标 |
| 触发点比较 | 非 `post_process`：双方 `triggered_at` 非空 → 按时间严格大于，否则按 `(agents.tree_index, agent_events.event_index)` 字典序；`post_process` 直接判为「对象之后」，不比较 `created_at`（仅审计/显示），坐标兜底 INT_MAX；`unknown` 或坐标不全 → `order_state=unknown`（不满足「之后」） |
| 潜在 bad case（默认策略） | 关联 Session 内 `(object_name == target.name AND bad_case_type='self') OR (case_trigger > object_enter)`；`post_process` 锚点直接按「对象之后」命中 `after_object`，候选行同时记录 `case_anchor_kind=post_process` 供审计。custom 取启用规则并集，`sameObjectOnly` 再按 `object_name == target.name` 过滤。`self` 与 `sameObjectOnly` 只比较名称，不比较 `bad_cases.object_type` 或 `object_version`，因此同名 skill/agent 与跨版本 self 会被纳入；合法组合见 [07 §5.12](07-backend-implementation.md) |
| 潜在集合计数 | `summary.badCases` 是关联 Session 内的候选 case 数（含被排除行），`potential` 是纳入数；`byReason` 为 `self_report|after_object|both|policy_excluded|order_unknown` 五键零填充，排除行只进计数不进分页行 |
| 预览时间窗 | 按 `bad_cases.created_at` 的 Asia/Shanghai 日边界；无 `from/to` 默认最近 90 天，`from > to` 或跨度超过 366 天 → `WINDOW_INVALID` |
| 预览缓存口径 | 绑定包模式只读 `bad_case_analysis JOIN probe_reports`：按空间、对象身份、解析版本与候选 Badcase 取 `analyzed_at` 最新的完成报告，再按 `attribution_skill_name` 汇总 `bySkill`；`reused` 是候选中有报告的数，`missing=potential-reused`，`cacheEnabled=false` 时 `reused=0`、`fresh=potential`。legacy rule 模式才读 `probe_reports.cache_key`，键按 `targetRevision`、`policy_version=v1`、`rule-v1` 计算；两种模式都不写预览。`nonTargetKnown` 是该对象历史 `non_target` 去重 case 数（按 `targetVersion`/`targetRevision` 两个值查，参考值可与 `reused` 重叠） |
| 归因三态 | 潜在集合中按 `bad_case_analysis JOIN probe_reports`（对象·版本）判断：`conclusion=attributed` → 是该对象；`non_target` → 非该对象；无关联行 → 未归因 |
| target 对象类型 | `evolution_targets.object_type` 取 `skill|agent|knowledge`；`bad_cases.object_type` 仍只有 `skill|agent`，`probe_reports.probe_type` 允许 knowledge 值。knowledge target 的 `defaultRef` 接受 revision 形式，创建/更新跳过 git `ls-remote`，`versions` 返回空列表 + `defaultRef`；knowledge 的文件匹配用文档归一化 body hash，target resolver 与 API 启动在 V2 内，向导 catalog 与 target 表单暂不展示 knowledge（无选择器），知识库 UI 选择器另开切片 |
| 知识事件证据口径 | 归一化一个根会话时，取该根在 `bad_cases` 里所有上报空间的 `workspaces.knowledge_roots` 并集作为证据范围（只去重归一化，不套每空间 20 条上限）；没有 bad case 的本地根为空集合，不产生知识事件。`bad_cases` 表缺失时按空 roots 降级，不让整根重放失败。 |
| 知识事件的跨空间可见性 | `agent_events` 没有空间列，同一根会话被 A/B 两空间上报时，B 的成员能看到 A 配置根下的 `sourcePath` 与 `retrievalScope`（泄露的是路径与文档存在性，不是正文）。这是 M9 只建证据、查询层裁剪留 M10 的结构性后果 |

## 8. 与功能点的映射

| 功能点 | 用到的主要表 | 读写 |
|---|---|---|
| F3 Session 列表 | `session_families` + `bad_cases`（计数、空间投影） | 读 |
| F4 会话概览 | `session_families` + `bad_cases`（计数） | 读 |
| F5 Agent 执行流图 | `agents`、`agent_events`、`bad_cases`、`bad_case_analysis`、`probe_reports`（问题卡状态） | 读 |
| F6 会话内问题列表 | `bad_cases`、`bad_case_analysis`、`probe_reports` | 只读 |
| F7 时间线（已裁撤） | `user_turns`（用户输入锚点，预留执行流展示） | 不读接口 |
| F8 错误详情与归因 | `bad_cases`、`bad_case_analysis`、`probe_reports`、`evolution_run_candidates`（触发点对照） | 只读 |
| F9 轨迹接入与归一化 | `trajectory_payloads`（只读）、`source_records`、`sync_runs`、`sync_lock` + `session_families`、`agents`（含 `tree_index`）、`user_turns`、`agent_events`（含 `triggered_at/object_version`） | 读写（payload 只读） |
| F10–F13 自进化 | `evolution_targets`、`bad_cases`、`bad_case_analysis`、`probe_reports`、`evolution_run_candidates`、`probe_clusters`、`probe_cluster_probes`、`evolution_*` | 写/读 |
| F19 进化对象配置 | `evolution_targets`（按空间） | 写/读 |
| F20 执行日志与异常 | `evolution_run_events`、`evolution_runs.error_*`、`evolution_rounds.error_*` | 写/读 |
| F14 进度推送 | `job_runs`、`evolution_rounds.eval_next_poll_at` | 写/读 |
| F15 对象/模型清单 | `evolution_targets`（对象/版本，按空间）、`agents.model`（模型去重） | 读 |
| F18 登录与鉴权 | `users`、`workspace_members` | 读/写 |
| F21 鉴权接入预留 | `users`、`workspace_members` | 读/写 |
| F22 工作空间管理 | `workspaces`、`workspace_members`、`workspace_ingest_credentials` | 写/读 |
| F23 bad case 上报 | `bad_cases`、`workspaces.quota`（COUNT）、`workspace_ingest_credentials` | 写/读 |
| F24/F25 总览 | `bad_cases`、`session_families`、`bad_case_analysis`、`probe_reports`、`evolution_targets` | 只读 |
| F26 归因进自进化 | `bad_cases`、`bad_case_analysis`、`probe_reports`、`evolution_run_candidates`、`probe_clusters`、`probe_cluster_probes`、`agents`/`agent_events`（触发点） | 写/读 |
| F27 多归因错误详情 | `bad_case_analysis`、`probe_reports`、`evolution_run_candidates` | 只读 |

## 9. V2 迁移与回填

单版本迁移（语义上一组；引擎里 `0014_v2_workspaces`、`0020_v2_attribution_schema` 与 `0021_attribution_run_snapshot` 三个文件），顺序固定为 `0014` → … → `0019` → `0020` → `0021`；所有既有表保留原名：

```text
1) 建新表：workspaces / workspace_members / workspace_ingest_credentials（0014）；
          evolution_run_candidates（0020，与归因表演进同一版本）
2) 就地演进既有表（不改表名，SQLite 用 batch 模式）：
   bad_case_analysis
         删除 UNIQUE(bad_case_id)；新增 UNIQUE(bad_case_id, probe_id)；
         analysis_status 改为可空（V2 新行不再写 legacy 状态）
   probe_reports
         加：workspace_id、conclusion、confidence、policy_version、
             attribution_engine、cache_key、created_run_id、
             last_reused_run_id、reused_count
         attribute_type 改为可空；保留现有 probe_id 与描述列名
   probe_clusters / probe_cluster_probes
         不加改名；仅按新归因明细补齐外键数据与索引
3) 可空加列（新列）：
   bad_cases.workspace_id、evolution_targets.workspace_id、evolution_runs.workspace_id
   + potential_policy / cache_enabled / attribution_engine、evolution_run_events.workspace_id
   agents.tree_index、agent_events.triggered_at / object_version
   users.auth_provider（默认 password）、users.external_subject
   runtime_key（trajectory_payloads / source_records / session_families / agents，
   默认 claude-code）；source_records 唯一键扩为
   (runtime_key, root_session_id, agent_id)
   M9 evidence：session_families.execution_outcome/end_reason；
   agents.execution_outcome/end_reason/agent_definition_hash/definition_source；
   agent_events.object_revision/definition_hash/file_read_hash/read_complete/
   relation_confidence
4) 默认空间行（幂等）：id = HE_DEFAULT_WORKSPACE_ID（默认 ws-default），
   quota = COUNT(bad_cases) + 50
5) 回填：bad_cases / evolution_targets / evolution_runs / evolution_run_events
   的 workspace_id = 默认空间；probe_reports.workspace_id 优先取关联
   bad_cases.workspace_id，否则默认空间；
   所有 runtime_key = claude-code；M9 evidence 默认 legacy_unknown / NULL
6) 收紧 NOT NULL + 建 FK/索引；evolution_targets 唯一键
   (object_type, object_name) → (workspace_id, object_type, object_name)；
   users 增加 UNIQUE(auth_provider, external_subject)，external_subject 为空的行不参与外部映射
7) 现有用户全部加入默认空间（viewer；全局管理员不写也可见，写入仅为成员列表完整性）
```

- `0021` 落地归因引擎需要的 run 快照列与 revision 宽度：补 `evolution_runs.potential_policy / cache_enabled / attribution_engine`（旧 run 取 `NULL / false / legacy-probe-import`），并把 `probe_reports.object_version` 从 64 扩到 96，使 `digest:<sha256>` 的 71 字符 identity 可直接落库；两步都按存在性守卫，可重复执行。
- `0023a–0031` 是对象绑定归因的主线增量：`0023a` 建 Skill revision/绑定/run 快照，`0024a` 建影子评测与质量决策，`0025a` 补任务取消/重试租约，`0026a` 对齐 `bad_cases.trigger_line` 的兼容 revision，`0027` 建空间 Skill 包与默认绑定，`0028/0028a` 对齐 target revision 并补 V2 报告/执行清单字段，`0029` 补对象绑定、可恢复分析意图与报告溯源，`0030` 保存绑定批次的终态错误，`0031` 把旧分支 stamp 收敛到生产 schema。每个 revision 都按存在性判定，允许旧库从任一已发布 stamp 重入。
- `0045` 为 `evolution_run_candidates` 增加可空 `attribution_failure` JSON，记录成员级归因的 per-case 失败标注（§5.9）；双方言按存在性守卫加列，不回填历史行，downgrade 只删列。
- `0046`（`0046_body_fingerprints.py`，revises `0045`）为 `agent_events` 增加可空 JSON `body_fingerprints`（逐行 61-bit 前缀指纹的 16 位 hex 列表），为 `evolution_run_targets` 增加可空 JSON `blocks`（`{lineCount,fingerprint}[]`）与非空 `has_separator`（默认 false）；双方言按存在性守卫加列，不回填历史行，downgrade 只删列。parser 版本同批升到 9，claude-code 声明 `replay_scope=all`，升级时全部存量根不写 `version_waived`、由重放补齐指纹（按 workspace 分批；`POST /api/acquisition/replay` 的 `workspaceId`/`rootIds` 只处理指定根）。

- **幂等**：可重复执行（`WHERE NOT EXISTS` + 回填只看 NULL），SQLite 测试库与 MySQL 生产库都能二次跑。
- **回滚**：删除新增列和外键，恢复 `bad_case_analysis` 的 `UNIQUE(bad_case_id)`。降级**有损**：一 case 多归因时只保留 `updated_at` 最新的一行，其余关联直接删除且不生成导出文件；`attribute_type` 的 NULL 会折成 `nonissue`。实际生产回滚以「回退应用版本 + 保留新结构」为主。
- **存量归因映射**（仅开发库与 fixtures；生产无数据）：`probe_id` 保持原值；`workspace_id` 取关联 `bad_cases.workspace_id`，孤立 probe 用默认空间；`conclusion` 按关联行的最新 `analysis_status` 映射（`analyzed_issue → attributed`、`analyzed_nonissue → non_target`、其它 → `attributed`）；`attribute_type` 为 `nonissue` 或空的历史行置 NULL；`object_version` 为空的历史行保持 NULL（不伪造版本）；`confidence=0.8`；`probe_description/probe_analysis` 原样保留；`created_run_id=NULL`、`attribution_engine='legacy-probe-import'`；能关联到 case 的历史 probe 按七元组重新计算 `cache_key`，孤立 probe 留 NULL，并建立 `bad_case_analysis (bad_case_id, probe_id)` 关联。
- **迁移顺序与守卫**：`0020` 排在 `0019` 之后；`bad_case_analysis` / `probe_reports` 缺失时跳过对应演进，`bad_cases` 缺失时候选表仍建但不加 FK；每个列、索引、外键与回填都按存在性判定，MySQL 半途 DDL 失败后可直接重试。
- **发布协调**：`0020` 删除 `bad_case_analysis` 的 case 唯一键，必须与外部 `bad_case_analysis` 写入方切到 `(bad_case_id, probe_id)` 键**同批发布**；若外部仍按 case 唯一键 upsert，会退化为每次插入新行，旧读接口只能取最新行。
- **触发点补齐**：`triggered_at / tree_index / object_version` 依赖 `parser_version` 递增后的重放（`pnpm data:replay:sessions`）才对齐存量；未重放的对象事件即使版本为空也按类型和名称计入，不能静默当作版本精确命中。
