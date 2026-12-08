# 07 · 后端接口的实现设计

> 本文回答：每个功能域的路由、服务、外部数据接入、任务具体怎么写，状态机怎么推，同步怎么保证幂等。
> **V2（2026-11-11）**：空间/成员/凭据与上报见 §5.15；鉴权接入接缝见 §8.2.1；自进化七步、潜在匹配、归因与缓存见 §5.11–§5.14；触发点坐标的归一化写入见 §2.3。新 run 一律七步；历史 V1 run 由服务端只读适配，不把双代 schema 扩散到前端。
> 前置：[04 后端架构](04-backend-architecture.md) · [05 接口设计](05-api-design.md) · [06 数据库设计](06-database-design.md)。
> 阅读方式：按 §2–§7 的域顺序即可；每个域都给出"职责划分 → 关键流程 → 伪代码/结构 → 测试点"。

## 1. 应用组装（`app/main.py`）

```python
def create_app(settings: Settings) -> FastAPI:
    app = FastAPI(title="harness-evolution-api", version=settings.version)
    app.add_middleware(RequestContextMiddleware)      # request_id + principal 占位
    register_exception_handlers(app)                  # AppError → 统一错误响应
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins)
    app.add_middleware(AuthMiddleware)                # JWT 校验 + 强制改密闸 + admin 路径规则（§8.2）
    app.add_middleware(RateLimitMiddleware)           # 仅登录端点按 IP 限速（§8.1）
    include_routers(app)                              # 唯一的路由注册点
    app.router.lifespan_context = lifespan(settings)  # 迁移、残留任务清理、DB 健康检查
    return app
```

`lifespan` 里做五件事（顺序固定）：

1. `database.start()`：按 `HE_DB_DIALECT` 建 engine（SQLite 加 PRAGMA / MySQL 建连接池），做一次连通性检查；失败不阻塞进程启动，由 `/api/health` 暴露 `db.ok=false`。
2. `alembic upgrade head`（幂等，空库建全表）。
3. 把 `job_runs.status = running` 的残留任务标记为 `interrupted`——避免重启后前端永远转圈。
4. 校验数据接入配置（`trajectory_payloads` 表名、上游地址；缺失只告警不阻塞）。
5. `users` 为空且配置了 `HE_ADMIN_USERNAME`/`HE_ADMIN_PASSWORD` → 播种初始管理员（幂等）。

## 2. 原始轨迹接入与归一化（`service/acquisition`）

**边界（2026-10-23）**：

- 第三方脚本只负责把有问题的 session 轨迹写进 MySQL 的 `trajectory_payloads`（每个 agent 一行，JSONL 原文）。
- 本服务**不再扫描 `he_src_*` 源表、不存第二份 payload**；`source_records` 只是处理索引，通过 `(runtime_key, root_session_id, agent_id)` 关联 payload。
- 上游接口 pull 仍保留：拉到 payload 后先 upsert 到 `trajectory_payloads`，再走同一条归一化管线。

### 2.1 职责划分

| 文件 | 职责 |
|---|---|
| `payloads.py` | 读 `trajectory_payloads`；pull 时 upsert payload + `agent_meta`；按 `(runtime_key, root_session_id, agent_id)` 取原文 |
| `parsers/base.py` | 会话级 `BaseTraceParser`：`can_parse`、会话成员、JSONL 帧/坏行/隐私/计数/finalize 模板 |
| `parsers/factory.py` | `TraceParserFactory`：注册 + `for_trace` 轨迹选型 + 显式 `create`；未知/歧义选型错误 |
| `parsers/claude_code.py` | `ClaudeCodeTraceParser`：Claude 的 record/meta/event/evidence 解释 |
| `agent_tree.py` | 应用 parser 返回的父子链接，组装 agent 树、`agent_events` 与会话统计 |
| `service.py` | 找出待处理 payload → 按 root 取齐 → 会话级 parser 归一化 → 幂等写业务表 → 更新 `source_records.processed_*` 与 `job_runs.progress` |
| `scheduler.py` | 每 `HE_SYNC_INTERVAL_SECONDS` 检查 pending；抢 `sync_lock` 后提交 `sync` 任务；与手动触发共用锁 |
| 路由在 `api/acquisition.py`（薄层，不在本目录） | `POST /api/acquisition/sync`、`POST /api/acquisition/pull`、`GET /api/acquisition/status` |

### 2.2 待处理判定（无水位线）

```sql
SELECT tp.*
FROM trajectory_payloads tp
LEFT JOIN source_records sr
  ON sr.runtime_key = tp.runtime_key
 AND sr.root_session_id = tp.root_session_id
 AND sr.agent_id = tp.agent_id
WHERE sr.id IS NULL
   OR sr.processed_hash IS NULL
   OR sr.processed_hash <> tp.content_hash
   OR sr.parser_version < :current_parser_version_for_runtime
ORDER BY tp.updated_at
```

判定：

| 条件 | 动作 |
|---|---|
| `source_records` 无该 `(runtime_key, root_session_id, agent_id)` | 插入处理索引，归一化并写业务表 |
| `processed_hash = content_hash` 且该 runtime 的 `parser_version` 相同 | 跳过（累加 `skipped`） |
| hash 不同 | 删除该 agent 派生的行（`agent_events→agents`；主 agent 另删 `user_turns`），重新归一化并重算会话统计 |
| 该 runtime 的解析器版本升级 | 即使 hash 相同也重放 |
| payload 侧删除 | 首版保留业务数据并记日志（不级联删除） |

- 不再维护 `sync_state.watermark`；`source_records` 的 `processed_hash/parser_version` 就是游标，`parser_version` 按 runtime 解释。
- `semantics`：一个 agent 一行；`root_session_id` 相同即同一棵 Agent 会话树；子 agent 的 `sessionId` 也是 root，`agent_id` 才是区分键。

### 2.2.1 定时触发与单飞锁

```python
async def scheduler_loop():
    while not stopped:
        if settings.sync_interval_seconds <= 0:          # 0 = 关闭定时
            await sleep(60)
            continue
        await sleep(settings.sync_interval_seconds)      # 默认 60s
        if await source_records.pending_count() == 0:
            continue
        await trigger_sync(source="scheduler")


async def trigger_sync(source: str) -> TriggerResult:
    async with local_sync_lock:                          # 单实例进程内兜底
        existing = await sync_lock.get("sync")
        if existing and existing.expires_at > now():
            return TriggerResult(job_id=existing.job_id, reused=True)
        try:
            async with db.transaction():
                job = await jobs.insert_queued("sync", {"source": source})
                await sync_lock.acquire("sync", job.id, ttl=30 * 60)
        except SyncLockConflict:
            existing = await sync_lock.get("sync")
            return TriggerResult(job_id=existing.job_id if existing else None, reused=True)
        await jobs.start(job.id)
        return TriggerResult(job_id=job.id, reused=False)
```

- `POST /acquisition/sync` 调同一个 `trigger_sync("manual")`；已有任务时返回 `202 {jobId, reused:true}`，不重复入队。
- 入队与抢锁在同一事务：先写 `job_runs` 再 `INSERT sync_lock`；主键冲突或任一步失败都整体回滚——既不留下没有 job 的锁，也不留下没有锁的孤儿 job。
- `jobs.insert_queued` + `jobs.start` 是 §6.1 `JobRunner` 的低层 API：sync 要在同一事务里落 job 与锁、提交后才让 worker 认领，因此不走 `submit` 的立即 `create_task`；其余域一律用 `submit`。
- `JobRunner` 串行执行；任务完成/失败在 `finally` 里释放 `sync_lock`。
- 锁 TTL 30 分钟；进程崩溃后下一次 tick 回收。
- 多实例：`sync_lock` 表承担跨进程互斥；当前单实例再加 `asyncio.Lock`。

### 2.3 归一化（行数组 → 中间结构）

`source_records.runtime_key` 是 runtime 身份与存储键；parser 由 `can_parse(payloads)` 按轨迹选型，`TraceParserFactory.for_trace(payloads)` 创建会话级实例。`ClaudeCodeTraceParser` 是当前唯一生产实现。`ParsedTranscript` 的公共字段必须 runtime 无关，provider 私有字段只放 `agent_meta`。

```python
@dataclass
class ParsedTranscript:
    agent_id: str                    # main = root_session_id；子 agent = 真实 agentId
    root_session_id: str
    agent_type: str | None
    task_kind: str | None            # in_process_teammate / forked_skill
    team_name: str | None
    name: str | None
    skill_name: str | None           # 仅 forked skill（.forked-skill.json）
    model: str | None                # 实际 message.model
    requested_model: str | None      # meta.model
    parent_tool_use_id: str | None   # meta.toolUseId
    spawn_depth: int
    lines: int
    messages_count: int              # 该 agent 的唯一 assistant message.id 数
    tokens_total: int                # usage 按 message.id 去重后求和
    tools_count: int                 # tool_use 块数
    errors_count: int                # is_error 块数
    user_turns: list[ParsedUserTurn]     # 仅主会话有用户输入锚点
    blocks_outside_user_turns: list[ParsedBlock]
    events: list[ParsedEvent]        # skill / agent / workflow 触发点
    agent_meta: dict                 # 原始 meta.json
```

解析规则（[06 §7.1](06-database-design.md)）：

0. **agent id**：主文件取 `sessionId`；子 agent 文件取行内 `agentId`（缺失时用文件名 `agent-<agentId>.jsonl`）。
1. **逐行 JSON**：坏行记录到 `errors`，跳过该行继续。
2. **用户轮次切分**：`type == "user"` 且 `isMeta != true`，content 不是 `tool_result`，且不以 `<local-command-caveat>` / `<command-name>` / `<task-notification>` / `<system-reminder>` 开头 → 新用户轮次；同时记录该行 `line_no` 与该轮开始前的 assistant message 数 `message_offset`。`last-prompt` / `queue-operation` **不作为轮次来源**；`attachment.queued_command` 的 `origin.kind=human` 可作为候选，`peer` 不算。
3. **消息与内容块归属**：assistant 按 `message.id` 聚成 message；`thinking/text/tool_use` 成 content_block；`tool_result` 按 `tool_use_id` 回填。同一个 `message.id` 的 `usage` 只取一次，不能按 content block 行重复求和。这些结构只在解析期使用，不落表。
4. **子 agent / workflow**：`Agent` 调用记录 `toolUseId`；子 agent 的 `meta.toolUseId` 指向父调用，`parent_agent_id` 指向父 agent。`task_kind=in_process_teammate` 的 teammate 没有 toolUseId，挂到 main 并记录 `team_name`；`task_kind=forked_skill` 用 meta/`.forked-skill.json` 的 `skillName` 关联父 Skill 触发点，`tool_use_id` 可为 NULL；该值写 `agents.skill_name`，`name` 仍只放 `meta.name`。`Workflow` 调用创建 `kind=workflow` 的合成节点（`agent_id=wf_...`、`lines=0`、`messages_count=0`），其 `workflow-subagent` 子节点 `parent_agent_id` 指向 workflow 节点。
5. **Agent 会话树事件**：`Skill` 工具调用、`Agent` 调用、`Workflow` 调用 → `agent_events`；**普通 skill 只落事件、不建节点**；记录 `line_no` 和 `message_offset` = 该行之前已经出现的 assistant message 数。
6. **token**：按 `message.id` 去重后的 `usage` 聚合到 `agents.tokens_total`，组装时求和到 `session_families.tokens_total`。
7. **时间**：真实 JSONL 的 `timestamp` 是 UTC `Z`；入库前转换为 Asia/Shanghai（`+08:00`）。
8. **行数**：payload 行数即 `agents.lines`。
9. **节点统计**：唯一 `message.id` 计数 → `agents.messages_count`；`tool_use` 块数 → `tools_count`；`is_error` 块数 → `errors_count`；usage 去重求和 → `tokens_total`；workflow 节点全为 0。
10. **模型**：从 assistant 消息的 `model` 字段取该 agent 的实际模型，写 `agents.model`；`meta.model` 写 `requested_model`；主 agent 同时写 `session_families.model`；整棵树去重写 `session_families.models`。
11. **会话元数据**：主 payload 的 `cwd` / `gitBranch` / `version` / `entrypoint` 写 `session_families.project_path/git_branch/cli_version/entrypoint`。
12. **V2 触发点坐标与对象版本**：每条 `agent_events` 额外写 `triggered_at`——取该触发事件 `tool_use` 所在 assistant 消息的 `timestamp`（转换到 Asia/Shanghai；取不到留 NULL，不猜测）；同时给每个 `agents` 节点写 `tree_index`——Session 内 DFS 先序遍历（父先于子，兄弟按 `sort_key`）赋的全局递增整数。skill/agent/知识库的**文件匹配键**是 `definition_hash = sha256(normalize_definition_body(body))`：skill 取 `SKILL.md`，agent 取 `AGENT.md`/`agent.md`，知识库取文件读内容；`source_path` 只作诊断证据，不参与匹配。skill 的 `object_revision` 使用该 body hash；agent 的 `object_revision` 保留 `agentType + isBuiltIn + body hash` 作为诊断身份；知识库文件读的 `document_revision`/`object_revision` 使用归一化 body hash，Provider 原始 revision 仍为 `provider:`。有显式 `version` / `skillVersion` / `agentVersion` 元数据时才写 `tag:<value>`。上述列是自进化“对象身份进入点 vs bad case 触发点”的坐标（[06 §7.5](06-database-design.md)）：身份必须精确匹配；时间戳缺失时用 `(tree_index, event_index)` 字典序，双缺失记 `unknown`。`parser_version` 从 5 递增到 6，由下一次归一化或 `pnpm data:replay:sessions` 重放补齐存量。

**Agent 定义证据的实际形状（2026-11-21 实测）**：Claude Code 生产轨迹可能把 subagent 的 prompt snapshot 嵌套为 `type=attachment` + `attachment.type=prompt_snapshot` + `attachment.systemPrompt[0]`，而不是顶层 `type=prompt_snapshot`。解析器必须把这两种 `prompt_snapshot` 形状视为等价，并优先于 `api-request-shape`；`api-request-shape.shape.system` 是运行时 system 快照，实测 hash 与目标 `AGENT.md` 不一致，不能作为定义正文，也不覆盖 prompt snapshot。`definition_source` 仍记为 `prompt_snapshot`，不新增枚举值；`parser_version` 升级触发已存 payload 重放。仅有 body hash 还不够：实测子 agent 的 `agentMeta` 只有 `name`、没有 `agentType`，而 `_agent_revision` 依赖 `agentType`，会返回 None；`agent_tree._apply_agent_revisions` 必须在 revision 缺失时仍把 child `definition_hash` 挂到父 `kind=agent` 事件，matcher 才能按 `definition_hash` 命中。

13. **知识库文档触发（M9-05，parser 6）**：只有两类证据生成 `kind=knowledge`——配置知识根内的普通 `Read`，以及白名单 MCP 知识工具（`mcp__knowledge__search` / `mcp__knowledge__retrieve` / `mcp__knowledge-base__search` / `mcp__knowledge_base__search` / `mcp__kb__search` / `mcp__kb__retrieve`）返回的文档。`Read` 的路径优先级是 **result `filePath` 优先、`tool_input.file_path` 回退**（结果里的真实路径更可信），之后做规范化再与 roots 做最长前缀、段边界匹配（`/kb` 不匹配 `/kb2`），命中才写事件；`Edit`/`Bash` 永不生成。相对路径不匹配、也不解析 cwd，因此工具侧必须以绝对路径上报。文件读的 `definition_hash`/`document_revision`/`object_revision` 使用 `sha256(normalize_definition_body(content))`；`file_read_hash` 保留原始内容 hash；不完整读取或内容缺失为 `unknown`。

    每条文档写 `document_id`（`doc:` + sha256(规范化根相对路径)[:32]）、`document_revision`（Provider 原始 revision 或 `digest:<sha256>` / `unknown`）、`source_path`（规范化后截断到 1024）、`retrieval_kind`、`retrieval_scope`（配置上限 512）与调用坐标（`line_no/message_offset/triggered_at` 取 `tool_use` 所在 assistant 记录）。`object_revision` 走共享封闭词汇：文件读为 `digest:<sha256>` 或 `unknown`，MCP 为 `provider:<原始 revision>` 或 `unknown`，所以它与 `document_revision` 语义不同。完整文件读的 revision 为 `digest:<sha256>`，不完整或内容缺失为 `unknown`。`event_index` 在 finalize 按 `(line_no, event_index)` 稳定重排，所以结果到达顺序不影响事件顺序。文档正文、chunk 与 MCP 原始响应不进入中间结构，也不落库。

知识根来自空间配置 `workspaces.knowledge_roots`（[06 §3.10](06-database-design.md)）：必须是绝对路径且不能是 `/`；重放一个根会话时，按 `bad_cases WHERE bad_case_session_id = :root` 的所有 `workspace_id` 取 roots **并集**，用 `merge_knowledge_roots` 去重归一化（不套每空间 20 条写侧上限）后传入 parser；没有 bad case 的本地根 roots 为空，不产生知识事件（查询层空间过滤留待 M10）。`bad_cases` 表缺失时先探测并降级为空 roots，不再让整根记 `ROOT_REPLAY_FAILED`。

空间管理员修改 `knowledge_roots` 且集合实际变化时，服务把该空间上报根（`bad_cases.bad_case_session_id`）对应的 `source_records.parser_version` 置 NULL，下一次 sync/replay 会重新归一化这些根；roots 未变化（含仅顺序变化）不触发。

```python
def assign_tree_index(nodes: list[ParsedTranscript]) -> dict[str, int]:
    """DFS preorder over the built agent tree; siblings keep sort_key order."""
    children: dict[str | None, list[ParsedTranscript]] = {}
    for node in nodes:
        children.setdefault(node.parent_tool_use_id, []).append(node)
    for group in children.values():
        group.sort(key=lambda n: n.sort_key)
    index, result = 0, {}
    stack = list(reversed(children.get(None, [])))
    while stack:
        node = stack.pop()
        result[node.agent_id] = index
        index += 1
        stack.extend(reversed(children.get(node.agent_id, [])))
    return result
```


agent 写入时一并落 `model` / `requested_model` / `name` / `skill_name` / `task_kind` / `team_name` / `spawn_depth` / `lines` / `messages_count` / `tokens_total` / `tools_count` / `errors_count` / `agent_meta`；`session_families` 聚合在 Agent 会话树组装完成后计算（主 agent 模型 + 所有 agent 的 distinct 模型 + 四项统计求和）。

### 2.4 Agent 会话树组装

```text
主 agent payload ──┬──► agents[main]（含节点统计）
                   └──► user_turns（输入锚点） + agent_events ──► 写入事务
子 agent payload ──► 按 parent_tool_use_id 找父 agent
                     └──► 建 agent（含节点统计） ──► 把父 agent 里的 Agent 调用块指向该 agent
```

- `Workflow` 调用建 `kind=workflow` 的合成节点（`agent_id=wf_...`、`lines=0`、`messages_count=0`）；workflow 内部的子 agent 是 `kind=subagent`、`agent_type=workflow-subagent`，`parent_agent_id` 指向 workflow 节点。
- 普通子 agent 的父调用优先来自 `meta.toolUseId`；envelope 缺 `toolUseId` 时用父 `toolUseResult.agentId` ↔ 子 JSONL `agentId` 生成 derived 链接，仍无/歧义才走 synthetic；teammate（`task_kind=in_process_teammate`）没有 toolUseId，挂到 main 并保留 `team_name`；forked skill（`task_kind=forked_skill`）用 `skillName` 找父 Skill 事件。
- 普通 skill 不建节点：`Skill` 调用只写 `agent_events`；仅 forked skill（有独立转录）建 `agents` 行，`task_kind=forked_skill`、`skill_name` 非空、`name` 为空。
- 子 agent 的 `sessionId` 与主 agent 相同，不能靠 sessionId 找父；必须用 meta / `agentId`。

**两个防线**：

1. 子 payload 缺 `parent_tool_use_id` → 降级挂到根，并在 `sync_runs.errors` 记警告。
2. 父 agent `agent_events` 缺对应 `tool_use_id` 的 `agent` 事件 → 补一条，保证连线锚点存在。

### 2.5 处理事务、pull 与进度

```python
async def run_sync(job_id: str) -> SyncResult:
    pending = await payloads.list_pending(parser_versions_by_runtime())  # §2.2 查询
    roots = group_by_root(pending)                        # (runtime_key, root_session_id)
    for i, (runtime_key, root_session_id) in enumerate(roots):
        session_payloads = await payloads.get_root(runtime_key, root_session_id)
        parser = TraceParserFactory.for_trace(session_payloads)  # can_parse 唯一选型
        result = parser.normalize_session()                # transcripts + links，纯 CPU
        async with db.transaction():
            for p, transcript in zip(session_payloads, result.transcripts):
                sr = await source_records.ensure(p)        # 无则插入处理索引
                upsert_derived(sr, transcript)             # 业务表
                await source_records.mark_processed(
                    sr.id, p.content_hash, parser.parser_version, job_id)
            # 父子链接随 assembled tree 写入业务表，不单独落表。
        await jobs.update_progress(job_id, (i + 1) / max(len(roots), 1))

async def pull(job_id: str, session_ids: list[str] | None = None,
               window: tuple[date, date] | None = None) -> SyncResult:
    # sessionIds 与 window 二选一（05 §4.8）；上游未配置时路由层已返回 409 UPSTREAM_NOT_AVAILABLE
    bundles = await http_source.fetch_many(session_ids=session_ids, window=window)
    await payloads.upsert_many(bundles)                     # 写入 trajectory_payloads
    return await run_sync(job_id)                           # 走同一管线
```

- 真实实现入口是 `replay.py`：取齐 root payloads 后 `for_trace` + `normalize_session`，把 `{root: links}` 传给 `assemble_agent_trees` 后整体持久化；上面的 `run_sync` 是服务层伪代码，`upsert_links` 一类辅助名不是现有函数。
- **payload 只存一份**：`trajectory_payloads`；`source_records` 不再有 `payload/content_hash/source_ref`。
- 单条失败不中断整批（记 `errors`），全部完成 `status=completed`（有错误也 completed）。
- 进度每 5 条或 500ms 发一次。
- 归一化与 `source_records` 更新同事务；业务表只写 `session_families / agents / user_turns / agent_events`，消息与内容块不落库；payload 是外部只读表，不在事务里改（pull 的 upsert 除外）。
- 大 payload 不经过 SSE/日志。

### 2.6 多 runtime parser 工厂

`runtime_key` 是 AI agent 类型（`claude-code`、`codex`、...），与 `source_type`（`http_api` / `script` 接入通道）分开；它继续作为 runtime 身份与存储键。parser **选型**由轨迹内容决定：`BaseTraceParser.can_parse(payloads)` 由子类实现，`TraceParserFactory.for_trace(payloads)` 在已注册子类中唯一命中后实例化；`create(runtime_key, payloads)` 只保留为显式/测试入口。parser 以**会话**为生命周期：构造时接收同一个 root 的主/子 Agent payload，成员变量持有会话引用；`normalize_session()` 一次产出全部 transcript 与父子链接，`agent_tree` 只应用链接。

```text
app/service/acquisition/parsers/
  __init__.py       # 自动发现并 import 子模块，触发注册
  base.py           # BaseTraceParser + ParseContext + TracePayload + AgentLink
  factory.py        # TraceParserFactory
  claude_code.py    # ClaudeCodeTraceParser
  <runtime>.py      # 新 runtime 只加这一文件
```

```python
class BaseTraceParser(ABC):
    runtime_key: ClassVar[str]
    parser_version: ClassVar[int]

    def __init__(self, payloads: Sequence[TracePayload]) -> None:
        self.payloads = tuple(payloads)
        self.main = next(p for p in self.payloads if p.agent_kind == "main")
        self.subagents = tuple(p for p in self.payloads if p.agent_kind == "subagent")

    @classmethod
    @abstractmethod
    def can_parse(cls, payloads: Sequence[TracePayload]) -> bool: ...

    def normalize_session(self) -> SessionParseResult:
        transcripts = tuple(self.normalize(payload) for payload in self.payloads)
        return SessionParseResult(transcripts, self.link_transcripts(transcripts))

    def normalize(self, payload: TracePayload) -> ParsedTranscript:
        ...  # 单 transcript 模板：帧、坏行、计数、finalize

    def link_transcripts(self, transcripts: Sequence[ParsedTranscript]) -> tuple[AgentLink, ...]:
        return ()

    def extract_evidence(self, payload: TracePayload) -> tuple[TraceEvidence, ...]:
        return ()

    @abstractmethod
    def consume_record(self, record, ctx, line_no): ...

    @abstractmethod
    def parse_agent_meta(self, meta) -> AgentMetaFacts: ...
```

```python
class TraceParserFactory:
    _parsers: ClassVar[dict[str, type[BaseTraceParser]]] = {}

    @classmethod
    def register(cls, parser_cls):
        key = parser_cls.runtime_key
        if key in cls._parsers:
            raise RuntimeError(f"duplicate trace runtime: {key}")
        cls._parsers[key] = parser_cls
        return parser_cls

    @classmethod
    def for_trace(cls, payloads):
        matches = [p for p in cls._parsers.values() if p.can_parse(payloads)]
        if not matches:
            raise UnsupportedTraceRuntime(...)
        if len(matches) > 1:
            raise AmbiguousTraceRuntime([p.runtime_key for p in matches])
        return matches[0](payloads)

    @classmethod
    def create(cls, runtime_key, payloads):
        try:
            return cls._parsers[runtime_key](payloads)
        except KeyError as exc:
            raise UnsupportedTraceRuntime(runtime_key) from exc
```

```python
@TraceParserFactory.register
class ClaudeCodeTraceParser(BaseTraceParser):
    runtime_key = "claude-code"
    parser_version = 9
    replay_scope = "all"

    @classmethod
    def can_parse(cls, payloads):
        ...  # 首条 JSONL 形状：sessionId/uuid/type/message/toolUseResult/isSidechain/agentId

    def consume_record(self, record, ctx, line_no):
        ...  # 现有 Claude normalize 主体

    def parse_agent_meta(self, meta):
        ...  # Claude meta.json

    def link_transcripts(self, transcripts):
        ...  # 优先 envelope toolUseId；缺失用 toolUseResult.agentId ↔ 子 agentId
```

- `can_parse` 只做快速形态探测，不做完整解析；零命中 `UnsupportedTraceRuntime`，多命中 `AmbiguousTraceRuntime`，不按注册顺序静默选择。
- 会话 parser 每个 root 一个实例，只持有已加载 payloads 的引用，不复制原始 JSONL；`normalize_session` 结束后即可释放，不跨 root 复用、不引入跨请求缓存。
- `normalize(payload)` 保留为单 payload 兼容入口（内部仍走同一模板），`extract_evidence` 等既有调用不变；新调用方应使用 `for_trace` + `normalize_session`。
- 子类用 `@TraceParserFactory.register` 自注册；`parsers/__init__.py` 自动 import 子模块，新增文件不需要改工厂。
- `parser_version` 来自 parser 类；`source_records.parser_version` 只与同一 `runtime_key` 比较。升级一个 runtime 不重放另一个。
- `replay_scope` 由 parser 类声明：`recent`（默认）按有界 frontier 豁免，`all` 不写 `version_waived`（升级时全部存量根重放），`none` 不重放。claude-code 在 v9 声明 `all`，用于一次性回填全部存量根的 `agent_events.body_fingerprints`。
- `normalize_transcript(...)` 保留为兼容 facade；新调用方应显式走会话级入口。
- 新增 runtime 的完整步骤：新增 `parsers/<runtime>.py`，继承 `BaseTraceParser`，声明 `runtime_key/parser_version`，实现 `can_parse` / `consume_record` / `parse_agent_meta` / `link_transcripts`，加 `@TraceParserFactory.register`，补 fixture 与 factory/replay 测试。公共 session 编排、replay、agent_tree 不出现 runtime 分支。

### 2.6.1 会话来源适配器工厂（M9-07）

上报可携带 per-session 下载契约后，轨迹来源不再只有全局查询服务。`third_party_api/session_source/` 用与 parser 相同的扩展模式：

```text
third_party_api/session_source/
  __init__.py       # 自动发现并 import 子模块，触发注册
  base.py           # BaseSessionSourceAdapter + SessionInfo + envelope 模型
  factory.py        # SessionSourceFactory
  client.py         # 共享 HTTP 取数、严格校验、进程级串行锁
  claude_code.py    # ClaudeCodeSessionSourceAdapter
  <runtime>.py      # 新 agent 只加这一文件
```

- `HttpSessionSourceClient.fetch` 负责模板代入、超时/重试、401→`SESSION_SOURCE_UNAUTHORIZED`、坏 JSON/坏 envelope→`SESSION_SOURCE_INVALID_RESPONSE`、版本/回显/parent 校验；所有请求共享一把进程级串行锁。
- 取到 envelope 后按其中的 `runtime` 调 `SessionSourceFactory.create()`；未知 runtime 抛 `UnsupportedTraceRuntime`，root 记 `UNSUPPORTED_RUNTIME`，不回退 Claude。
- 子类只实现 `parse_agent_meta`：用 closed schema 解释 `agentMeta`，再由基类 `project` 生成 runtime 无关的 `SessionInfo`（runtime_key、agentKind、parentAgentId、childSessionIds、agent_meta、规范化 trajectory）。
- 新 runtime 只新增 `session_source/<runtime>.py` 与 `parsers/<runtime>.py` 并注册；公共 root-sync/authorization/normalize 不改。

### 2.6.2 知识库文档适配器（M9-05）

`service/acquisition/knowledge.py` 是 MCP 知识工具的显式适配层：

```text
knowledge.py
  KnowledgeDocument        # document_id / revision / source_path / title / collection / retrieval_kind
  McpKnowledgeAdapter      # tool_names + retrieval_kind + default_scope + parse(text)
  MCP_KNOWLEDGE_TOOL_NAMES # 6 个显式白名单工具名，不做模糊匹配
```

- 白名单按**精确工具名**匹配，`knowledge` 子串或前缀相似的调用一律不算知识触发。
- `parse()` 接受单 JSON、`{documents|results|items}` 信封与 NDJSON；字段别名覆盖 `id/documentId/document_id`、`path/sourcePath/source_path`、`revision/version/digest/contentHash`、`title/name`、`collection/collectionId`；只读身份字段，正文与 chunk 永不读取。
- 结果最多保留 100 条，按 `(document_id, source_path, revision)` 去重并稳定排序；空结果、坏 JSON、非对象记录返回空 tuple，不抛异常、不生成 issue 噪声。
- `_file_evidence` 额外带 `tool_use_id`，`ParseContext` 用 `tool_call_positions` 复用调用坐标；`knowledge_tool_ids` 记录调用时命中的白名单工具，结果到达时再按 adapter 解析。
- `service/acquisition/replay.py` 每个 root 只查一次 roots 并传给全部 payload；`db/crud/acquisition_replay.py` 的 `replace_normalized_root` 写 5 个新列。任何 provider 正文都不写 `agent_events`。
- 一次检索调用可以产出多条文档事件，所以 `agent_tree` 的父工具 bookkeeping 跳过 `kind=knowledge`：否则共享 `tool_use_id` 会被误判为 `DUPLICATE_TOOL_USE_ID`。代价是知识调用的重复 tool id 不再纳入该诊断。
- 知识根读取统一走 `utils/knowledge_paths.decode_knowledge_roots`（兼容 JSON list / JSON 字符串），并集查询按 workspace id 在 Python 去重，不用 `SELECT DISTINCT`，避免 MySQL 对 JSON 列参与 `DISTINCT` 的方言差异。
- 本地诊断（`normalize_local_transcripts`）直接读本地文件、不解析空间配置，默认 `knowledge_roots=()`，所以同一份 payload 在本地 tree 视图里没有知识事件；需要对齐时显式传入 roots。

### 2.7 测试点

- 同一 payload 连续处理两次 → 第二次 `imported=0, skipped=N`，业务表行数不变。
- 同一 runtime 的 parser_version 升级 → 只重放该 runtime；另一个 runtime 不受影响。
- 新增 fake runtime 子类并注册 → factory/replay 能选中，公共 normalizer 无改动。
- 未知 runtime → `UNSUPPORTED_RUNTIME`，不进入 Claude parser。
- 知识根内 `Read` → 一条 `kind=knowledge`（坐标取调用行）；知识根外 `Read`、`Edit`、`Bash` → 0 条；partial read 的 `document_revision=unknown`。
- MCP 白名单工具多文档 → 每文档一条事件并稳定排序；非白名单工具、坏 JSON、错误结果 → 0 条且不抛异常。
- `workspaces.knowledge_roots` 经 `PUT /api/workspaces/{wid}` 配置 → 非法路径或 `/` 返回 `KNOWLEDGE_ROOTS_INVALID`；replay 取上报空间 roots 并集且不受 20 条写侧上限限制；无 bad case 的本地根不产生知识事件；`bad_cases` 缺失时 replay 仍成功。
- 空间管理员修改 roots → 上报根的 `source_records.parser_version` 置 NULL，下一次 replay 补齐知识事件；roots 未变不触发。
- `GET /api/workspaces` 对 member/viewer 返回 `knowledgeRoots: []`，空间管理员/全局管理员返回真实值。
- 304 字符合法根 → `retrievalScope` 原样回读（列与 DTO 均为 512）。
- 统计四列（`messages_count / tokens_total / tools_count / errors_count`）与 payload 实际内容一致；会话值为各 agent 求和。
- `trajectory_payloads` 新增一行 → 只处理该 `(runtime_key, root_session_id, agent_id)`，其他 agent/session 不受影响。
- payload 内容变化 → 该 agent 派生的行被重写，`processed_hash` 更新。
- `parser_version` 升级 → 全部重放，业务表结果一致。
- 子 payload 缺 `parent_tool_use_id` → agent 仍入库，警告可见。
- 145h 跨 6 天 → `duration_seconds` 真实跨度。
- 主/子 agent 使用不同模型 → `agents.model` 分别落库，`session_families.models` 去重包含两者。
- 坏行 → 其余行入库，`errors` 有记录。
- pull 返回的 payload 先落 `trajectory_payloads` 再归一化，不重复存。

### 2.8 跨库与外部表注意

- `trajectory_payloads` 由外部脚本/pull 写入；本服务除 pull 外**只读**，不在 DDL 里建外键指向它（跨服务边界）。
- 所有写操作走 `Database.transaction()`；幂等更新用事务内先删后写。
- 时间戳应用生成 Asia/Shanghai（UTC+8）；不在 DDL 用 `NOW()` 默认值；API 序列化带 `+08:00`。
- `source_records.id` 用 BIGINT 自增（外部 payload 表按 `(runtime_key, root_session_id, agent_id)` 关联，不需要应用生成 id）。

## 3. 会话查询（`service/sessions`）

### 3.1 列表

```python
async def list_sessions(filters: SessionFilters) -> list[SessionListItem]:
    rows = await repo.list_sessions(filters)          # SQL 里做 q/status/sort
    counts = await crud.bad_cases.count_by_sessions([r.id for r in rows])   # 当前页一条 GROUP BY
    return [to_list_item(r, bad_cases_count=counts.get(r.id, 0)) for r in rows]
```

- V2 空间 Session 接口的 `q` 是 root session ID 精确匹配，先校验该 Session 至少属于当前空间的一个 bad case；空 `q` 返回最新 10。V1 兼容端点仍可按标题、仓库或 ID 子串查询一个版本。
- `sort`：`latest → started_at DESC`、`userTurns → user_turns_count DESC`、`messages → messages_count DESC`、`agents → agents_count DESC`。
- `bad_cases_count`：**不落 `session_families` 列**。列表装配时按当前页 session id 和 `workspace_id` 做一次 `SELECT bad_case_session_id, COUNT(*) … GROUP BY`，走 `INDEX(workspace_id, bad_case_session_id)`，无记录按 0 计；会话概览复用同一口径。上报后直接查询可见，不做物化计数。

### 3.2 会话概览与 Agent 会话树

- 会话概览直接复用列表项（同构模型）。
- Agent 会话树组装：`repo.get_agents(sid)` + `repo.get_agent_events(agent_ids)` + `bad_cases.list_by_session(sid)`，组装成 `SessionTree`；问题与 agent 的关联按 `bad_case_agent_id` 匹配 `agents.id`，为空时挂 main，找不到时降级为 `main` 并在日志告警。

### 3.3 时间线（已裁撤）

时间线页面不做，完整时间线由外部平台承担，`sessions` 模块**不提供轨迹读接口**。消息与内容块只在解析期存在、不落库；会话统计在解析期按 agent 累计，组装时对整棵树求和写入 `session_families`（`user_turns_count / messages_count / tools_count / errors_count / tokens_total`），列表与会话概览只读这些列。

```python
async def aggregate_session_stats(root_session_id: str) -> SessionStats:
    agents = await repo.get_agents(root_session_id)
    return SessionStats(
        user_turns_count=await repo.count_user_turns(root_session_id),
        messages_count=sum(a.messages_count for a in agents),
        tools_count=sum(a.tools_count for a in agents),
        errors_count=sum(a.errors_count for a in agents),
        tokens_total=sum(a.tokens_total for a in agents),
        agents_count=sum(1 for a in agents if a.kind == "subagent" and a.task_kind != "forked_skill"),
    )
```

- 增量重放：单个 agent 重新归一化后，更新它自己的四列统计，再重算该会话汇总；不需要读取其他 agent 的 payload。
- `user_turns` 只保留用户输入锚点（`prompt_text` + `line_no`/`message_offset`），供未来在 Agent 执行流图展示用户输入；不含轮级统计。
- 证据原文按 `(runtime_key, root_session_id, agent_id)` 从 `trajectory_payloads` 回读；不恢复消息/内容块明细表。

## 4. 问题与归因（`service/bad_cases`，归因读自 `bad_case_analysis` + `probe_reports`）

### 4.1 读路径

```python
async def list_for_session(sid: str) -> list[SessionBadCase]:
    cases = await crud.bad_cases.list_by_session(sid)
    counts = await crud.attributions.counts_by_case([c.bad_case_id for c in cases])
    return [to_session_bad_case(c, counts.get(c.bad_case_id, 0)) for c in cases]

async def page_attributions(wid: str, case_id: str, page: int, size: int) -> AttributionPage:
    rows = await crud.attributions.page_by_case(wid, case_id, page, size)
    return AttributionPage(items=rows, total=await crud.attributions.count_by_case(case_id))

async def get_attribution(wid: str, case_id: str, at_id: str) -> AttributionDetail:
    row = await crud.attributions.get(at_id)
    if row is None or row.bad_case_id != case_id:
        raise NotFound("ATTRIBUTION_NOT_FOUND")
    compare = await crud.candidates.latest_trigger_compare(row.probe_id)
    return to_detail(row, compare)
```

- 归因由两张既有表组成：`bad_case_analysis` 表达 case↔归因多行关联，`probe_reports` 保存对象·版本结论与缓存元数据；没有关联行 = 未归因，`probe_reports.conclusion` 决定「可归因 / 非该对象问题」。
- `BadCase` 附带的 `attributionCount` 按 [05 §3.10](05-api-design.md) 的唯一口径：经 `bad_case_analysis JOIN probe_reports` 去重的 `(probe_type, probe_object, object_version)` 三元组数（[06 §4.2.1](06-database-design.md)）；不是 case 自身 `object_type/object_name/object_version` 的行数。供左栏「尚未归因 / N 条归因」。
- `triggerCompare` 取自该归因最近一次关联的候选（`evolution_run_candidates` 的 `object_trigger_at / case_trigger_at`）。

### 4.2 深链与归属校验

- `GET /bad-cases/{badCaseId}` 可选 `sessionId` 参数；不一致 → `409 BAD_CASE_SESSION_MISMATCH`（与 V1 相同的服务端校验）。
- 错误详情左栏一次取 `/sessions/{sid}/bad-cases`（含计数），选中 case 后再分页取归因；不做「整页一次拉完」。
- V2 `BadCase` 不再内联单条 `analysis`；`/analysis`、`/sessions/{sid}/probes` 与 `/probes/{id}` 进入兼容期，仅供历史客户端读取。历史导入的归因行通过 `attribution_engine='legacy-probe-import'` 区分。

## 5. 自进化（`service/evolution`）

### 5.1 状态机（unit 游标）

```text
unit 0  选择范围         done when unit >= 1
unit 1  Session 关联     done when unit >= 2
unit 2  潜在 bad case    done when unit >= 3
unit 3  对象归因         done when unit >= 4
unit 4  聚类与严重度     done when unit >= 5
unit 5  迭代优化         done when unit >= 5 + M（M = 簇数；每推进一次 +1 轮）
unit 6  测试集终评       done when unit >= 5 + M + 1
```

```mermaid
stateDiagram-v2
    [*] --> S0: 创建 run（unit=0）
    S0 --> S1: 范围确认（unit=1）
    S1 --> S2: Session 关联（unit=2）
    S2 --> S3: 潜在筛选（unit=3）
    S3 --> S4: 对象归因（unit=4）
    S4 --> S5: 聚类与严重度（unit=5）
    S5 --> S5: 每轮迭代（unit+1，直到 5+M）
    S5 --> S6: 全部轮次完成（unit=5+M）
    S6 --> [*]: 终评完成（unit=5+M+1）
```

`status` 映射与前端不推算的约定不变（[05 §3.6](05-api-design.md)）：`range / sessions / potential / attribution / clusters / iteration / final`，进度公式 `5 + M + 1`。历史 V1 run 只由 `build_step_payload` 的兼容分支映射为同样的七步 DTO。

### 5.1.1 可取消暂停

用户控制状态独立于执行状态：`running → pause_requested → paused → running`。控制服务统一暂停请求、检查点确认及继续入队。暂停事务先持久化意图，同时选出该 run 正在执行的 stage job 与 `attribution_batch` 子 job；事务提交后由进程内 runner 取消这些 task。取消沿当前 await 展开，`claude_cli`、git 子进程与 httpx 请求按各自清理路径收尾，handler 以 `yielded` 完成，`acknowledge` 随即确认 `paused`，不再等待 1800 秒级模型调用或 Git 推送自然结束。已提交、不可撤回的远端评测不取消，只继续观测。检查点保留为协作兜底；`complete`、`interrupt`、`acknowledge` 等终态收尾不被暂停取消吞掉，停机、lease 丢失与显式取消仍走 `interrupted`。确认暂停后不得开始新的外部副作用；其他 run 可以使用 worker。

prepare、advance、apply/final、blocked sweeper、eval poller、重启恢复和清理统一检查控制状态。继续在行锁事务内检查现有 queued/running job，使用冻结快照、unit、轮次状态、候选提交与远端评测 ID 确定唯一后续工作。候选提交、推送和提交评测均沿用持久化产物，禁止因继续而重做。暂停取消只中止等待，不把 job 记为 `failed`/`interrupted`：job 以 `completed` 结束且 `result.yielded=true`；blocked 与暂停交错时保留真实执行结果。

已提交评测暂停期间仍可由 poller 观测与落库，但不能 apply 或推进后续轮次；继续时先查询远端结果，再判定超时。暂停等待从本地评测等待预算扣除。暂停及待确认运行跨进程重启保留控制状态和工作区，已执行产物作为恢复依据；控制转换只在状态改变时发出持久化事件。

### 5.2 对象配置（`service/evolution/targets.py`）

- CRUD 维护 `evolution_targets`；V2 写操作要求当前空间的 `space_admin`，全局管理员直通，`member/viewer` 只读。资源级权限在 `require_workspace_role`，middleware 只负责身份与全局路由边界。
- 保存前校验：`repo_url` 可访问且 `default_ref` 可解析（`git ls-remote --exit-code <repo_url> <default_ref>`）、`sub_dir` 非空且不以 `..` 越界；失败 → `422 REPO_INVALID`。
- 版本列表：拉取/更新仓库缓存到 `data/repos/{target_id}`，执行 `git tag --list`；V1 也允许 `git ls-remote --tags` 只读查询。
- 唯一约束 `(workspace_id, object_type, object_name)` → 同空间重复新增 `409 TARGET_EXISTS`，不同空间可各自配置；删除时若有进行中 run → `409 TARGET_IN_USE`。

### 5.3 创建 run：同步校验 → 入队

`POST /runs` 只做快速校验和建行，不 clone、不聚类：

```python
async def request_run(cond: RunCondition, mode: str = "full") -> RunAccepted:
    cfg = await targets.get_enabled(cond.workspace_id, cond.target_type, cond.target_name) \
        or raise Conflict("TARGET_NOT_CONFIGURED")
    validate_policy(cond.policy)                                  # custom 至少一条规则
    sessions = await matcher.associated_sessions(cfg, cond)        # 只计数，快速失败
    if not sessions:
        raise Conflict("NO_ASSOCIATED_SESSIONS")
    candidates = await matcher.potential_cases(cfg, sessions, cond.policy)
    if not any(candidate.included for candidate in candidates):
        raise Conflict("NO_POTENTIAL_MATCHED")

    run_id = ulid()
    async with db.transaction():
        await crud.runs.insert(
            id=run_id, mode=mode, status="preparing",
            workspace_id=cond.workspace_id,
            potential_policy=cond.policy.model_dump(), cache_enabled=cond.cache_enabled,
            engine_key=cond.engine_key or mode,
            attribution_engine=cond.attribution_engine or settings.attribution_engine,
            eval_config=cond.eval or default_eval_config(),
            progress_unit=0, evolution_object_id=cfg.id,
            target_type=cond.target_type, target_name=cond.target_name,
            target_version=cond.target_version or cfg.default_ref,
            repo_url=cfg.repo_url, sub_dir=cfg.sub_dir,
        )
    job = await jobs.submit("evolution_prepare", {"run_id": run_id, "condition": cond.model_dump()}, ref_id=run_id)
    return RunAccepted(run_id=run_id, job_id=job.id, status="preparing")
```

- `POST /runs` 返回 `202 {runId, jobId, status:"preparing"}`；前端立即跳详情，不等 clone。
- 向导预览端点（`preview/target-hint` 与 `preview/sessions|potential|attribution`）与启动共用同一条件归一化与同一 `PotentialMatcher`；预览只读、不写候选/归因。
- 创建期快照决定运行期行为：`engine_key`、`attribution_engine`、`eval_config`、`policy`、`cache_enabled`、`repo_url`、`sub_dir`、每个成员的 `blocks`/`has_separator` 都落定，运行期不再读请求方或全局配置的当前值。
- 仓库不可用/ref 不存在 → prepare 阶段失败；run 置 `failed`，`error_stage=clone`。
- 工作区目录 `data/workspaces/{run_id}`，run 结束不自动删（便于复现）；清理策略见 §6。

### 5.4 执行引擎：`EvolutionEngine` 基类 + 工厂（七步流程的完整收口）

七步是一个完整流程，组织上收口为一个类层级：**能力边界由 `stages()` 声明，阶段编排写在"拥有该阶段"的类里**——`prepare` 骨架与生命周期在基类，迭代阶段（advance/apply/finalize/retry）只在 `FullEvolutionEngine`；随实现代际变化的钩子放在真正使用它的子类。每个阶段方法仍是一个短 job（activity）——不 sleep、不占 worker、可恢复状态全落 DB，并发与崩溃恢复语义不变；这是 durable execution 的穷人版：job handler ≈ activity，DB 表 ≈ 执行历史，`eval_poller` ≈ 定时器触发。**替换实现 = 新增子类 + 工厂注册一个 `engine_key`**，前端、API、表结构零改动。

```text
service/evolution/engine/
  base.py          # EvolutionEngine 抽象基类：生命周期（stages/handle/gateway）+ prepare 骨架
  full.py          # FullEvolutionEngine：完整自进化（占位 patch / decide / final）
  cluster_only.py  # ClusterOnlyEngine：prepare 后即终态
  factory.py       # EngineFactory：engine_key → engine 类（fail fast 注册表）
```

```python
# base.py —— 基类：生命周期 + prepare 骨架（所有引擎共有）
class EvolutionEngine(ABC):
    KIND_TO_METHOD = {"evolution_prepare": "prepare"}

    def __init__(self, run, deps: EngineDeps): ...     # run 由工厂装载；deps = crud / jobs / events / settings

    # ===== PUB：engine 之外只允许调这三个 =====
    @abstractmethod
    def stages(self) -> list[str]:
        """本引擎支持的 stage key（= job.kind）；handle 只分发这里声明的阶段。"""

    async def handle(self, job) -> None:
        if job.kind not in self.stages():
            raise ConfigError(f"{type(self).__name__} 不支持阶段 {job.kind}")   # fail fast
        await getattr(self, self.KIND_TO_METHOD[job.kind])(job)

    def gateway(self) -> EvalGateway:          # eval_poller 用；默认由 run.eval_config 构造，子类可覆盖
        return build_eval_gateway(self.run.eval_config)

    # ===== INTERNAL：prepare 骨架（所有引擎共有）+ 它的 4 个钩子 =====
    async def prepare(self, job): ...            # 范围→Session→潜在→归因→聚类/严重度→setup_workspace→build_rounds→收口→kickoff
    @abstractmethod async def setup_workspace(self, run) -> Workspace | None: ...
    @abstractmethod async def build_rounds(self, run) -> None: ...
    @abstractmethod def final_status(self) -> str: ...
    @abstractmethod async def kickoff(self, run, clusters) -> None: ...
```

`prepare` 模板的全貌（迭代阶段见 §5.6 / §5.8，均在 `FullEvolutionEngine`；V2 七段细节见 §5.11）：

```python
    async def prepare(self, job) -> None:
        run = self.run                                   # 工厂已按 engine_key 装载
        cond = RunCondition(**job.payload["condition"])

        await self.matcher.validate(run, cond)           # target / policy / window

        # ① Session 关联（unit 0 → 1）
        sessions = await self.matcher.associated_sessions(run, cond)
        await events.record(run.id, "sessions_linked", stage="prepare", step_index=1,
                            message=f"关联 {len(sessions)} 个 Session", payload=summary)
        await crud.runs.set_progress(run.id, progress_unit=1)

        # ② 潜在筛选（unit 1 → 2）：候选全量落库（含 excluded）
        candidates = await self.matcher.potential_cases(run, sessions, cond.policy)
        await crud.candidates.insert_many(run.id, candidates)
        await events.record(run.id, "potential_computed", stage="prepare", step_index=2, payload=hits)
        await crud.runs.set_progress(run.id, progress_unit=2)

        # ③ 对象归因（unit 2 → 3）：缓存命中复用、未命中计算并 upsert
        await self.attribution.run(run, candidates, cond.cache_enabled)
        await crud.runs.set_progress(run.id, progress_unit=3)

        # ④ 聚类与严重度（unit 3 → 4）
        async with db.transaction():
            clusters = cluster_probes(attributed_case_titles(candidates))
            await crud.clusters.bulk_insert(cluster_rows)
            await crud.cluster_members.bulk_insert(member_rows)   # (probe_cluster_id, probe_id)
            await crud.runs.set_progress(run.id, progress_unit=4)
        await events.record(run.id, "clusters_created", stage="cluster", step_index=4)

        # ⑤ 建轮次与收口（unit 4 → 5）
        ws = await self.setup_workspace(run)             # 钩子①：clone / 建 run 分支
        async with db.transaction():
            await self.build_rounds(run)                 # 钩子②：按 rank 建迭代轮
            await crud.runs.mark_prepared(run.id, status=self.final_status(), progress_unit=5,
                                          stats=summarize(sessions, candidates), ...)
        await self.kickoff(run, clusters)                # 钩子③：是否提交 evolution_advance
```

两个执行引擎：

```python
# full.py —— 完整自进化：迭代阶段与迭代钩子只在这里
class FullEvolutionEngine(EvolutionEngine):
    KIND_TO_METHOD = {**EvolutionEngine.KIND_TO_METHOD,
                      "evolution_advance": "advance_one_round",
                      "evolution_apply": "apply_eval",
                      "evolution_finalize": "finalize",
                      "evolution_retry": "retry"}

    def stages(self):
        return ["evolution_prepare", "evolution_advance",
                "evolution_apply", "evolution_finalize", "evolution_retry"]

    # ---- prepare 钩子 ----
    async def setup_workspace(self, run):
        cache = RepoCache.ensure_by_url(run.repo_url)  # 本地仓库缓存
        return Workspace.prepare(repo_path=cache.path, sub_dir=run.sub_dir,
                                 ref=run.target_version, run_id=run.id)   # clone → 建 evo/... 分支
    async def build_rounds(self, run):
        # 按 rank（严重度降序）建迭代轮：evolution_rounds.seq 即执行顺序
        await crud.evolution_rounds.bulk_insert_pending(run.id)
    def final_status(self): return "running"
    async def kickoff(self, run, clusters):
        if clusters:
            await jobs.submit("evolution_advance", {"run_id": run.id}, ref_id=run.id)

    # ---- 迭代阶段：只在 Full 存在（§5.6 / §5.8）----
    async def advance_one_round(self, job): ...        # 模板见 §5.6
    async def apply_eval(self, job):
        round = await evolution_rounds.get(job.payload["evolution_round_id"])
        await self.apply_round(round)                  # retry 复用同一个 apply_round
    async def apply_round(self, round): ...            # §5.8 的 apply 模板（入参是轮次，不是 job）
    async def finalize(self, job): ...                 # 模板见 §5.8
    async def retry(self, job): ...                    # §5.8.1：分发到 apply_round / finalize / 重推 candidate

    # ---- 迭代钩子：只有 Full 需要 ----
    async def make_patch(self, run, round_): return placeholder_patch(run, round_.cluster_id)
    def decide(self, result) -> Decision:                                  # V1：采纳外部 verdict
        return Decision(result.accepted, decision_sentence(result, result.accepted))
    async def build_final(self, run): return build_placeholder_final(run)

# cluster_only.py —— 仅聚类预览：只声明并实现 prepare
class ClusterOnlyEngine(EvolutionEngine):
    def stages(self): return ["evolution_prepare"]

    async def setup_workspace(self, run): return None  # 不 clone、不建分支
    async def build_rounds(self, run): pass            # 不建 evolution_rounds
    def final_status(self): return "completed"         # 聚类完成即终态，归入历史组
    async def kickoff(self, run, clusters): pass       # 不进入迭代
    # 没有 advance/apply/finalize/retry，也没有 make_patch/decide/build_final：
    # 这些方法及其 kind 不在本引擎契约里；若收到对应 job，handle 直接 ConfigError。
```

```python
# factory.py —— 唯一选择点（fail fast）
class EngineFactory:
    _REGISTRY = {"full": FullEvolutionEngine, "cluster_only": ClusterOnlyEngine}

    @classmethod
    def for_run(cls, run, deps: EngineDeps) -> EvolutionEngine:
        try:
            return cls._REGISTRY[run.engine_key](run, deps)
        except KeyError:
            raise ConfigError(f"unknown engine_key: {run.engine_key}")  # 新增引擎必须显式注册
```

JobRunner 的 evolution handler 只剩装配，五个 `evolution_*` kind 一个入口：

```python
async def evolution_dispatch(job) -> None:
    run = await crud.runs.get(job.ref_id) or raise NotFound("RUN_NOT_FOUND")
    await EngineFactory.for_run(run, deps).handle(job)
```

- **公开面只有三个**：`stages()` / `handle()` / `gateway()`（`pub` 标注如上）；`prepare` 与迭代阶段只由 `handle` 派发，四个 prepare 钩子与三个迭代钩子只由所在类的模板调用——外部（JobRunner、`eval_poller`）不直接碰阶段方法。
- **能力由 `stages()` 声明**：`handle` 第一步校验 `job.kind ∈ stages()`，未声明的 kind 立即 `ConfigError`（fail fast + 告警日志）。`ClusterOnlyEngine` 只声明 `["evolution_prepare"]`，迭代阶段的方法在它身上**根本不存在**——不是靠空实现或状态判断来"挡住"，而是契约上就没有。
- **测试看护**（[§11](#11-测试清单)）：① `ClusterOnlyEngine` 收到 `evolution_advance/apply/finalize/retry` → `ConfigError`；② 每个引擎的 `stages()` 恰好覆盖 `KIND_TO_METHOD` 的键；③ `gateway()` 默认值来自 `run.eval_config`；④ 工厂对未注册 `engine_key` 抛错。
- **扩展方式**：新增执行类型（m6 的真实执行器 `LlmEvolutionEngine`、增量补簇 `incremental`、只筛选的 `dry_run`）= 新子类（按需选择继承 `EvolutionEngine` 或 `FullEvolutionEngine`）+ 声明 `stages()` + 注册一行；`engine_key` 随 run 落库（[06 §5.2](06-database-design.md)），历史 run 永远由当时的引擎复现，不受后续注册表变更影响。
- **为什么是 ABC 模板方法而不是 Protocol**：七步流程的差异是"同一编排里的若干钩子"，编排本身有共享实现，Protocol 表达不了；纯出站接缝（`PayloadSource`、`EvalGateway`）才用 Protocol（接口 + 实现成对，见 [04 §5](04-backend-architecture.md)）。
- **钩子只放在使用它的类里**：`make_patch` / `decide` / `build_final` 只有 Full 用，就只在 Full 声明；基类不留"仅部分子类需要"的抽象方法（那会逼 ClusterOnly 写空实现或抛异常的桩——Template Method 里这属于把钩子错当抽象步骤）。
- **事件记录由各阶段模板所在类统一调用**：prepare 的事件在基类，advance/apply/finalize 的事件在 Full；子类（钩子实现）不直接调 `events.record`，保证 F20 执行日志不因子类遗漏而缺行。
- `eval_poller` / `blocked_sweeper` 是进程级基础设施循环，不属于 engine；但遇到具体 run 时同样经 `EngineFactory.for_run` 解析，用 `engine.gateway` 调外部评测（§5.7）。
- `POST /cluster-previews` 与 `POST /runs` 共用同一入口；差异全部收敛在 `ClusterOnlyEngine`：不建 workspace、不建 `evolution_rounds`、不提交 advance；聚类与 `confidence`/`severity` 落库后 run 直接 `completed`（终态，归入历史组），前端轮询到 `completed` 再拉 `steps/clusters`（[08 §11](08-frontend-implementation.md)）。
- `Workspace.prepare`：按 target + ref 维护 `data/repos/{target_id}/{sha256(ref)[:16]}` 裸缓存（tag/分支保留该 ref 全历史，完整 SHA 用 depth 1），从缓存本地克隆 → 建 `evo/{YYYYMMDD}-{run_id}` 分支；远端已有 run 分支时显式 fetch 后 `switch --track`，push 前先补齐远端 commit 再做 ancestry 校验。push 目标按 provider 自动 fork / `HE_GIT_PUSH_URL` / `repo_url` 解析，prepare 把派生目标写入 `run.push_repo_url`，eval 复用；详见 [Git 工作区与推送](../../docs/git-workspace.md)。
- 推送的托管平台差异收敛在 `GitPushProvider`：`GitPushProviderFactory` 按 `HE_GIT_PUSH_PROVIDER` 选择 `GitHubProvider` / `GitLabProvider`；父类定义 `remote_url` / `auth_environment` / `ensure_fork` / 公共 `push_ref` / `remote_ref`，子类实现 URL、API、fork 与认证。`HE_GIT_PUSH_TOKEN` 通过 `GIT_ASKPASS` 注入 git 子进程，不写 URL/DB/事件/日志；新增平台只加子类与注册项，不改 prepare/candidate/final 状态机。
- prepare 只读 run 快照（`repo_url` / `sub_dir` / `target_version` / `engine_key` / `eval_config`），不读 `evolution_targets` 的当前值；target 配置后续变更不影响已创建的 run。
- `TYPE_IMPACT = {"error": 9, "prompt": 7, "model": 5}`：建簇时写入 `probe_clusters.impact` 并固化；聚类步写入 `confidence / severity / rank`（簇级占位，按 `probe_cluster_type`）。这些列落库后 `build_step_payload` 只读，不在接口层重算。
- 第 4/5 步必须是独立写库点：归因步骤写单条结论，聚类步骤写簇级 `confidence / severity / rank`，**之后才**按 rank 顺序创建 `evolution_rounds`。不能把归因和聚类合并成一次不可恢复的内存步骤。
- `attribution_step` / `cluster_step` 各自独立事务、各记一条 `step_advanced` 事件；当前在 prepare 模板内顺序调用，后续需要独立重跑时可拆成独立 job，接口与表不变。

### 5.5 归因结论分组（legacy 词法保留）

```python
ATTRIBUTION_HYBRID_ALGORITHM = "hybrid-attribution-llm-v1"
ATTRIBUTION_DRAFT_MAX_CHARS = 240

def build_attribution_drafts(probes: list[ProbeForCluster]) -> list[Cluster]:
    # ProbeForCluster = (probe_id, attribute_type, probe_description)
    drafts = []
    for attr in ("model", "prompt", "error", "flow", "context"):
        for probe in sorted(
            (p for p in probes if p.attribute_type == attr),
            key=lambda p: p.probe_id,
        ):
            summary = headline(probe.probe_description, ATTRIBUTION_DRAFT_MAX_CHARS)
            drafts.append(Cluster(
                type=attr,
                description=f"{attr} 类问题 · {summary or attribution_missing(probe)}",
                probes=[probe.probe_id],                       # 一归因一草稿，不做词法合并
            ))
    return drafts
```

- **分组信号取归因结论**：`probe_reports.probe_description` 是唯一分组文本；每条 `attributed` probe 生成一个单 probe draft，词法层不再按 bad case 标题合并。`non_target` 仍不进入簇。
- **确定性**：draft 按 `model` / `prompt` / `error` / `flow` / `context` 类目顺序、`probe_id` 升序排列，结果与数据库行序无关；重复 `probe_id` 先按 `(attribute_type, probe_description)` 去重。
- **描述生成**：draft 摘要是空白归一化后的归因结论，截断到 240 字符；结论为空时生成带 `probe_id` 的唯一兜底文本，避免无证据 probe 被同质文本合在一起。draft 描述不是任何成员 bad case 标题。
- **审查层负责根因合并**：`cluster.review` 收到 N 个单 probe draft，只允许按“同一处修改可覆盖全部成员”的根因合并、命名、写摘要（§5.5.2）；同根因可跨实例合并，不同根因即使标题相同也保持分开。
- **legacy 词法保留**：`cluster_probes` / `lexical-jaccard-v1` 仅服务无 agent 的离线/测试路径与旧 run 读取；生产装配始终绑定 provider，默认走归因分组。旧 `hybrid-lexical-llm-v1` run 的步骤读取与历史 hash 不变。
- **复现参数**：`clusters_created` 记录 `algorithm`、`draftCount`、`draftSummaryMaxChars`、`grouping` 与簇结果 hash；legacy 词法路径继续记录 `similarityThreshold`。`confidence` / `impact` / `severity` / `rank` 仍按 [06 §5.3](06-database-design.md) 计算并固化。
- 只替换分组输入与描述生成，继续写 `probe_clusters` / `probe_cluster_probes`，表、关联和 API 字段不变。

### 5.5.1 AI Agent Provider 出站适配层（`third_party_api/ai_agent`）

自进化的审查、评分与 patch 生成依赖模型能力；所有模型出站调用收口到一个「父类定义接口 + 子类实现细节 + 工厂按配置选择」的适配层，当前唯一真实子类是 Claude Code（复用生产部署的 `claude` CLI），未来换 OpenCode 或直连模型 API 只新增子类。

```python
class AIAgentProvider(ABC):
    """出站 AI 代理后端统一接口；父类只定义契约，不提供实现。"""

    provider_id: ClassVar[str]            # claude-code / opencode / model / fake

    @abstractmethod
    async def analyze(self, request: AnalysisRequest) -> AnalysisResult: ...
    """无副作用结构化分析；结果必须通过调用方传入的 JSON Schema"""

    @abstractmethod
    async def edit_workspace(self, request: EditRequest) -> EditResult: ...
    """产出编辑计划；确定性应用由 patch source 在临时镜像上执行，diff 以 git 为准"""

    async def run_skill(self, request: SkillRunRequest, *, diagnostics: dict) -> int: ...
    """在隔离目录运行冻结 Skill，返回 token 数，并将本次公开诊断写入 diagnostics"""

    @abstractmethod
    async def health_check(self) -> ProviderHealth: ...
```

- **接口按能力而非厂商划分**：`analyze`（结构化分析）与 `edit_workspace`（受控工作区编辑）是两个稳定能力面；聚类审查、簇置信度、严重度都是 `analyze` 的不同任务键（`cluster.review` / `cluster.score` / `severity.score`），接口数量不随环节膨胀。主接口不含 `embed`：向量化是分组层（§5.5.2）的升级能力，以可选能力接口 `SupportsEmbedding` 扩展。
- **归一化返回**：用量（model、tokens、cost_usd）、会话 id、latency、可重试标志是结果对象的固定字段；错误折叠为 `AgentProviderError(retryable, provider_id, detail)`。
- **工厂与配置**：注册表 + `build_agent_provider(settings)`；选择键 `AI_AGENT_PROVIDER`（`AliasChoices` 兼收 `HE_AI_AGENT_PROVIDER`，校验器限定注册表内的值，未知值启动即红）。子配置段 `HE_AI_AGENT_*`（CLI 路径、CLI settings 显式路径、失败策略、超时、预算、可选模型选择 `AI_AGENT_MODEL`——空白视为 unset，配置后 analyze/edit argv 显式 `--model`、新建 Skill 默认模型随配置，冻结快照显式模型仍优先、`HE_AI_AGENT_NATIVE_SCHEMA` 可选快路径开关）。装配点在 `main.py`，与 `patch_source_factory` 同款姿势。
- **fake 先行**：确定性 `FakeAIAgentProvider` 注册 `"fake"`，全部单测与 CI 走 fake；真实 CLI 只在 e2e 冒烟触碰。子类进程管理复用 git workspace 的姿势：`create_subprocess_exec` + `start_new_session=True` + `wait_for`，SIGINT 优雅终止后 `killpg(SIGKILL)`，退出码 143 识别为「已取消」。
- **能力协议（显式声明）**：子类以 `capabilities: ClassVar[frozenset[str]]`（`analyze` / `edit` / `skill`）声明能力面，`supports_skills` 声明优先，未声明的旧子类保留「按 `run_skill` 覆盖推导」的兼容路径——缺失能力可枚举而非静默降级。`ProviderHealth.auth`（`ok` / `missing` / `unknown`）是结构化鉴权状态：`unknown` 表示探测未到达可用部署（二进制缺失或探测失败），`ok`/`missing` 表示二进制可用并按凭据来源判定；preflight 输出能力行 `provider=… skills=yes/no auth=… bin=present/missing`（`bin` 即「探测到可用二进制」）。装配统一经 `from_settings()` 类方法钩子，后端在钩子里解析自己的配置命名空间。
- **中立技能布局**：平台定义 `work/skills/<name>/` 中立布局，上游任务文本引用 `skills/<name>/SKILL.md`（不含斜杠命令语法）；`stage_skill(work, name, files)` 钩子由 provider 决定铺盘与调用形态，返回可选「原生前缀」拼在任务文本前——`ClaudeCodeProvider` 建 `.claude/skills/<name>` 链接并返回 `/{name} `，通用后端返回空串即可零适配接入（复用 `claude_cli` 传输）。服务层归因装配只做「校验冻结文件 → 调 `stage_skill` → 平台 writer 契约换写 → 写 case 输入」，不出现任何厂商路径或斜杠字面量；case-tools 模式从中立布局读取冻结 `SKILL.md`。重放语义不变：`{"claude", "...ClaudeBackend"} → "claude-code"` 别名与 `skill_model_identity` 相等校验保持原状，旧快照补跑用新任务文本视为执行语义演进。
- **配置通用入口**：`HE_AI_AGENT_BIN` / `HE_AI_AGENT_SETTINGS` 是 provider 无关的二进制与 settings 入口，校验沿用旧名（空 bin 启动红、空 settings 视为 unset）；旧 `HE_AI_AGENT_CLAUDE_BIN` / `HE_AI_AGENT_CLAUDE_SETTINGS` 保留为 deprecated 别名，读取经 `effective_ai_agent_bin` / `effective_ai_agent_settings` 归一——仅旧名、仅新名、两者并存三种组合行为确定（新名以 `None` 表「未设置」，并存时严格优先）。`EDIT_PLAN_FILENAME` 收敛为 `contracts.py` 包级共享常量（`claude_code` re-export 保持旧导入路径），`PERMISSION_MODE` 从 `base.py` 下移至 `claude_code.py`。
- **凭据零感知**：模型端点与 key 在 `~/.claude` 由部署管道管理（M15），服务进程不读取任何生产凭据。

### 5.5.2 聚类三层：分组 / 审查 / 评分

规模红线：**review 输入为 O(N) 一次、输出 O(K)**；成员列表由代码持有，代表采样有上限，N 只决定 review 的输入草稿数。超过 `ATTRIBUTION_REVIEW_MAX_DRAFTS = 200` 时按类目分批，每批各自完整分区，批次事实写 `degraded`；不静默退回标题聚类。

- **① 分组层（O(N)，无 LLM）**：默认对每条 `attributed` probe 用自己的归因结论生成一个单 probe draft（§5.5），draft 携带 `member_id`；分组与后续审查都按 `(member_id, type)` 隔离，不同成员的草稿不合并，产出 N 个草稿；`lexical-jaccard-v1` 仅保留给无 agent 的离线/测试路径和旧 run。向量化升级位：`SupportsEmbedding`（未来 `model` 子类实现）以语义相似合并词面不同语义相同的结论，收缩 N、缩小 review 输入，附带产出簇内紧密度作评分层统计信号。向量化只替换分组与相似召回，不替换身份归因（归因靠对象锚点与时序的精确匹配）。降级：embedding 不可用 → 回归因单 draft。
- **② 审查层（一次调用，输入 O(N)、输出 O(K)，`analyze(task="cluster.review")`）**：审查 item 必须同类型且同成员；输出校验发现跨成员合并即整批降级为按 `(type, member)` 的确定性桶。输入 = N 个单 probe draft 的结论摘要（≤240 字符/草稿）+ 每个 draft 1 条代表 case；任务只允许按共同根因合并草稿、命名、写摘要，**禁止按实例名、数据集前缀、标题模板或类目合并**。输出 schema 用**草稿键引用**（`{"from": ["D1","D2"], "title": …}`），成员由代码按 `from` 展开——输出量 O(K)，守恒是构造性的。硬闸：**草稿划分完整性**（每个输入草稿在输出 `from` 里恰好出现一次）+ 只合并不拆分 + 同 type 才能合并；违反 → 整批按类目兜底并记 `degraded`，绝不落 N 个单例簇。
- **③ 评分层（O(K×s)，两次调用失败隔离）**：输入 = 最终簇摘要 + 代表样本 + 确定性统计量（成员数、时间跨度；标题不再参与紧密度计算）。`cluster.score`（簇置信度直评 0–1，rubric 锚定 + `evidence_refs ⊆ 输入` 引用校验，写 `probe_clusters.confidence`，降级回类目常量）与 `severity.score`（维度 0–10 + CoT grader，`overall` 为决策分、公式分对照进 metrics、CVSS 式向量串可审计，降级回 `cluster_severity()` 公式）分开执行。
- **归因置信度不上模型**：归因行 `probe_reports.confidence`（case 级归因置信度）改为证据完整度规则分（时间序可比 / 错误签名匹配 / 版本直证三信号计票映射区间），零模型调用；逐条模型分留作预算开关，不进默认路径。
- 落库：新 run 的算法标识为 `hybrid-attribution-llm-v1`（embedding 上线后 `hybrid-embed-llm-v1`），随 run 快照可回放；旧 run 的 `hybrid-lexical-llm-v1` 读取行为不变。成本形态：正常每 run 恰好 3 次 analyze + patch 阶段 edit 调用；超过 review 上限时按类目分批会增加 review 调用，并记 `degraded`，不静默回退。
- 失败策略：`HE_AI_AGENT_FAILURE_POLICY` 默认按 provider 推导（`fake` → `degrade`，其余 → `strict`）。`strict` 下任一任务失败在记录 `ai_agent_call(outcome=error)` 后抛 `ClusterAIFailure`，run 在聚类阶段显式失败，不写兜底 confidence/severity、不写成功口径的 `clusters_created`；`degrade` 仅用于 `fake` 或显式配置，review 失败时按类目生成兜底簇并写 `degraded` 事件。`/steps/clusters` 暴露 `algorithm`/`failurePolicy`/`degraded`/`failure`，失败 run 的聚类步骤保持可读；run 卡片与终评按 `degraded` 标“聚类降级”，不显示“自进化有效”。

### 5.5.3 结构化提交通道（`submission.py`）与 JSON 可靠性防线

`analyze` 的结构化收货不依赖任何 CLI 的内部机制（如 Claude Code 的 `--json-schema`）：provider 层公共组件 `third_party_api/ai_agent/submission.py` 实现「agent 写宽松字面量文件、确定性解析器收货」的通道，所有 CLI 后端共享。

- **机制**：`prepare()` 在任务目录预置 `schema.json` 与指令片段，工具白名单只有 `Write(./result.json5)`；agent 把结论写进 `result.json5`（JSON5 宽松格式：注释、尾逗号、单引号、裸键）——「用 JS 生成 JSON」的真实价值是字面量容错 + 确定性序列化，且不执行任何模型代码。`collect()` 读文件 → JSON5 解析（失败走 json-repair 抢救）→ 规范化 → 任务模型 `model_validate`（语义 validator 在此执行）；失败则 `feedback_prompt()` 生成「哪个字段、违反什么约束」的回喂文案，子类重试 ≤1 轮；Claude Code 以无状态新调用回喂，不复用 `--resume`（`--no-session-persistence` 使会话不可 resume）。
- **六层防线**：0 契约设计（Pydantic 单一事实源，跨字段语义规则放 validator 不塞 schema）→ 1 提交通道（自建字面量通道，默认）→ 2 服务端校验 → 3 json-repair 兜底（仅回退路径）→ 4 有限重试与降级（不静默落库半成品）→ 5 可观测（提交文件解析失败率、回喂重试次数入 `ai_agent_call` 事件）。
- **`--json-schema` 仅为可选快路径**：`HE_AI_AGENT_NATIVE_SCHEMA=true` 且 capability 探测支持时 ClaudeCodeProvider 可改用 CLI 原生通道（`structured_output` 字段 + 内部回喂重试）；默认关闭，统一走自建通道保证行为一致、测试一套。`model` 子类直连 API 时，API 级结构化输出是公开契约，直接使用。

### 5.5.4 Edit 指令式 patch（EditPlan + `edits.py`）

patch 生成采用 SkillOpt 式编辑指令（对齐 [microsoft/SkillOpt](https://github.com/microsoft/SkillOpt) 的 `Edit`/`Patch` 结构）：agent 不直接改仓库文件，而是提交结构化编辑计划，经 §5.5.3 通道收货、由确定性应用器执行、以 `git diff` 收结果——意图态（可审计、可计数）与结果态（git 真值）合一。

```json5
// <workspace>/.harness-evolution/edits.json5 —— agent 在 edit 阶段唯一可写的文件
{
  summary: "fetch 超时 30s→120s 并增加一次重试",
  edits: [
    { op: "replace",                       // append | insert_after | replace | delete
      file: "skills/fetch-github-file/config.json",
      target: "\"timeoutSeconds\": 30",    // 锚文本：文件内必须存在且唯一，可以是跨行文本块
      content: "\"timeoutSeconds\": 120",
      rationale: "三条 case 均为 30s 超时，同一根因" }
  ]
}
```

- **成员作用域**：轮次继承簇的 `member_id`；`allowed_paths` 只含该成员 `sub_dir`，prompt 写明成员；patch 文件必须落在成员目录内；commit 主题/“## 问题”写成员；对象级（`member_id=null`）保留成员并集兜底。跨成员修改拆成不同成员簇/轮次，不静默合并。
- **执行流**：agent 以只读工具（Read/Grep/Glob）探索 → 写 `edits.json5`（submission 通道收货）→ 语义校验（`file ∈ allowed_paths`；锚**存在且唯一**（`text.count` 不重叠计数），可以是单行或多行文本块；多义按 `ambiguous` 拒绝；`len(edits) ≤ edit_budget`（默认 8，SkillOpt learning-rate 等价物：prompt 约束 + 硬截断））→ `edits.py` 确定性应用（replace 首个匹配 / insert_after 块末行之后 / append 追加，逐条 status 报告、后续编辑的锚实时复查）→ `git diff` 收真实改动 → `PatchBundle{files, note=intent.summary, intent=EditPlan, report=逐条状态}` → candidate 提交（`Harness-Patch-Hash` trailer）→ 把提交产生的真实 diff 回写 `round.patch.diff` → push → eval。提交文件解析失败或 `EditPlan` 校验失败按 §5.5.3 用 `feedback_prompt()` 回喂一次（总调用 ≤2，第二次仍失败才终止）；应用期的锚多义仍直接拒绝，不触发回喂。
- **模型可见契约**：`EditOp` 是按 `op` 判别的四类不可变模型（append 无 target、delete 无 content，replace/insert_after 需要 target+content），派生 JSON Schema 直接表达每种 op 的必填与禁填字段。能进 schema 的约束前置到字段（`summary`/`rationale`/`content` 的 `min_length`，`file` 的第一层形状 `pattern`）；schema 表达不了的规则（锚唯一、受保护目录、`content` 行数、`edit_budget`）由 `_edit_prompt()` 逐条写成正面契约，与 validator 一一对应，避免再出现「规则只活在 validator」的缺口。旧持久化 intent 里的禁止字段显式 `null` 在校验前归一为缺失，非 `null` 值仍拒绝。
- **失败可观测**：edit 提交失败时 `AgentProviderError.detail` 经 `sanitize_detail` 脱敏、限长后写入 `run_failed` 事件的 `error_detail`；同一 detail 追加到抛给 job runner 的 `ConfigError` 文本，job error 不再只有泛化 message。事件 message 仍保持 `str(error)`，不落 prompt、模型正文、提交文件原文或绝对路径；字段级 detail 只含 validator 的字段位置与约束消息，剔除 Pydantic 默认的 `input_value`。
- **拒绝处理**：评测 reject 沿用既有状态机结束该轮并清理候选，不自动开启下一轮，也不注入 `--resume` 反馈或 rejected-edit buffer（2026-11-23 决定：失败即拒绝，避免 round 生命周期改造）；accept → 并入 run 分支。
- **安全闸**：agent 工具面 = 只读 + 写一个 json5 文件（`dontAsk` 模式，无文件编辑权限）；`.harness-evolution/` 排除在 diff scope 外；应用器只在临时镜像上写入，越界/失败编辑不会触达仓库，因此无需 `git checkout -- .` 回滚；diff + intent + report 落 round patch，intent 轮次的 diff 同时进入 `candidate_committed` 事件（事件载荷超长时截断，落库值不截断）。声明（intent）与实际（diff）的对照本身是审计信号。
- **patch source 接入**：新增第三种模式 `agent-edit` 注册进 `PATCH_SOURCE_MODES` 与工厂，沿用「run 冻结配置优先、env 兜底」的选择语义；`PatchSource` 增加 `build_bundle()`（默认实现包装旧 `build()` 为单文件 bundle，旧实现零改动）。

### 5.6 单轮执行：candidate → push → 提交评测（`FullEvolutionEngine.advance_one_round`）

push 是评测的前置条件，不再等 run 结束后统一 push。

```text
run 分支：      evo/{YYYYMMDD}-{run_id}
candidate ref： evo-candidate/{YYYYMMDD}-{run_id}-r{round_seq}
```

```python
# full.py —— advance 阶段（仅 FullEvolutionEngine）：编排与事件在这里；patch 内容与评测接入是钩子
async def advance_one_round(self, job):
    run = self.run
    if run.status != 'running':
        return
    round = await evolution_rounds.next_pending(run.id)
    if round is None:
        await jobs.submit('evolution_finalize', {'run_id': run.id}, ref_id=run.id)
        return

    ws = Workspace(run.workspace_path)
    await evolution_rounds.mark_patching(round.id, started_at=now())
    candidate_ref = f'evo-candidate/{run.branch_name.removeprefix("evo/")}-r{round.seq}'
    ws.create_candidate(run.branch_name, candidate_ref)   # 从已接纳基线拉临时本地分支，远端落 refs/heads

    patch = await self.make_patch(run, round)             # 钩子：V1 占位 → 真实 LLM/规则
    ws.apply(patch)
    candidate = ws.commit(build_candidate_message(run, round))
    await evolution_rounds.mark_candidate(round.id, candidate_ref, candidate.hash, candidate.message)

    await evolution_rounds.mark_pushing(round.id)        # 进入 pushing，push 失败时本轮停在此状态
    try:
        await push_with_retry(ws, candidate.hash, candidate_ref)  # 3 次 / 5s
    except GitPushError as e:
        await block_run(run, stage='push', error=e,
                        retryable=is_transient_git_error(e))
        raise RunBlocked('push blocked')

    submission = await self.gateway().submit(EvalRequest(
        run_id=run.id, evolution_round_id=round.id, repo_url=run.repo_url,
        ref=candidate_ref, commit=candidate.hash,
        target_type=run.target_type, target_name=run.target_name,
        target_version=run.target_version,
        cluster_id=round.cluster_id,
        idempotency_key=f'{run.id}:{round.seq}:{candidate.hash}',
    ))
    await evolution_rounds.mark_evaluating(
        round.id, eval_external_id=submission.eval_id,
        eval_status='evaluating',
        eval_next_poll_at=now() + timedelta(seconds=settings.eval_poll_seconds),
    )
    await events.record(run.id, 'eval_submitted', stage='eval', evolution_round_id=round.id,
                        message=f'已提交评测 {submission.eval_id}', payload={'ref': candidate_ref})
```

```python
async def push_with_retry(ws, commit: str, ref: str):
    for attempt in range(1, 4):
        try:
            await ws.push_commit(commit, ref)
            return
        except GitPushError as e:
            if attempt == 3 or not is_transient_git_error(e):
                raise
            await asyncio.sleep(5)
```

```python
async def block_run(run, stage: str, error: Exception, retryable: bool,
                    retry_attempts: int = 0):
    delay = (1, 5, 15)[retry_attempts] if retryable and retry_attempts < 3 else None
    await runs.mark_blocked(
        run.id, stage=stage, error=sanitize(str(error)),
        retry_attempts=retry_attempts,
        next_retry_at=now() + timedelta(minutes=delay) if delay else None,
    )
    await events.record(run.id, "run_blocked", stage=stage, level="warn",
                        message=f"{stage} 失败，流程暂停", error=error)
```

- 立即重试只针对网络/超时/远端 5xx 等瞬时错误；认证、权限、分支保护、non-fast-forward 立即失败。
- push 失败后 **不提交评测**，本轮停在 `pushing`，run 进入 `blocked`。
- `blocked_stage=push`，`retry_attempts=0`；瞬时错误设置 `next_retry_at=now+1min`，永久错误 `next_retry_at=NULL`。
- 自动退避由 `blocked_sweeper` 处理：1min / 5min / 15min 各 1 次 push；3 次仍失败则不再自动重试。
- 手动 `POST /runs/{rid}/retry` 会立即入队；成功则继续，失败重新进入 blocked。

### 5.7 评测接入与轮询（gateway 由上游入参决定）

**gateway 由注册表按快照选择**：`POST /runs` / `POST /cluster-previews` 的 body 可带可选的 `eval` 配置（如 `{"mode": "ai-eval-platform", "baseUrl": "...", "apiKeyRef": "HE_EVAL_API_KEY"}`——密钥永远走 env 引用，配置值不落库）；建行时把 provider 选择与 target 的 `validationProjectId`/`testProjectId`/`primaryMetricKey`/`subDir` 一起快照到 `evolution_runs.eval_config`，缺省用全局 `HE_EVAL_*` 构造。`third_party_api/eval_gateway/factory.py` 的 `EvalGatewayFactory` 持有 provider 注册表；`BaseEvalGateway(ABC)` 承载冻结配置、鉴权、超时与错误边界，平台子类只做协议与字段映射。`engine.gateway()` 按该快照构造，同一进程内不同 run 可接不同评测平台；换平台只加子类与注册一行。

评测等待不能放在 JobRunner 的 handler 里 `sleep`，否则单 worker 会被占住。用独立轻量循环：

```python
async def eval_poller_loop():
    while not stopped:
        due = await list_due_evals(now())   # rounds + evolution_evaluations, next_poll_at<=now
        for item in due:
            engine = EngineFactory.for_run(await runs.get(item.run_id), deps)
            gw = engine.gateway()                                  # 该 run 的评测接入（创建期快照）
            status = await gw.get_status(item.eval_external_id)
            if status.status in ('queued', 'running'):
                await set_next_poll(item, now() + timedelta(minutes=5))
            elif status.status == 'completed':
                measurement = await gw.get_result(item.eval_external_id)
                await save_measurement(item, measurement)
                if item.is_round:
                    await jobs.submit('evolution_apply', {'evolution_round_id': item.id}, ref_id=item.run_id)
            elif status.status in ('failed', 'timeout'):
                await block_run_by_id(item.run_id, stage='eval', error=status.message)
        await asyncio.sleep(30)
```

- 轮询间隔 `HE_EVAL_POLL_SECONDS=300`；扫描节奏 30s，只查 `next_poll_at<=now` 的行。
- `next_poll_at` 落库，进程重启后可继续，不依赖内存 sleep。
- 超时兜底按执行时间计费：平台返回 `running` 时以 `started_at` 为执行起点（缺失则回退 `eval_started_at`），验证集基线与逐轮候选用 `HE_EVAL_TIMEOUT_SECONDS`（默认 2h），测试集基线与测试集终评用 `HE_EVAL_TEST_TIMEOUT_SECONDS`（默认 6h）。
- 排队不消耗执行预算：平台状态为 `queued` 时只检查 `HE_EVAL_QUEUE_TIMEOUT_SECONDS`（默认 6h，从 `eval_started_at` 起算），超时以排队超时阻塞；若下一次轮询已看到 `running` 但回看排队时长仍超上限，同样按排队超时结束。平台状态请求连续可重试失败、无法判断阶段时，也只按排队上限兜底，不把提交时刻当执行起点。`eval_polled` / `eval_timeout` 事件带 `startedAt`、`elapsedSeconds`、`queueSeconds`、`progressPercent`，可直接区分排队与执行。超时与网关返回的 `failed/timeout` 走同一条 `blocked(stage=eval)` 路径。
- `eval_poller` 只做 DB 读写和外部 HTTP，不执行 git，也不持有 JobRunner 全局锁。
- 评测失败/超时 → `run.status=blocked`、`blocked_stage=eval`；不自动重新提交，等 `/retry` 或人工处理。
- AI 评测平台的 launch 走异步契约：`submit` 发送 `Prefer: respond-async`，把 `launch_id` 作为形如 `launch:<uuid>` 的耐久外部句柄存入 `eval_external_id`，finalize handler 立即返回。`eval_poller` 的下一次轮询读取 `GET /api/v1/eval-launches/{id}`：准备阶段映射为 `queued`（走排队预算），失败映射为 `failed`（带平台错误码），`done` 后用 `run_id` 走既有 run status/results，并通过条件更新把 `eval_external_id` 提升为 run id。旧平台不返回 `launch_id` 时仍按同步 `run_id` 处理。

评测适配层（ABC 父类 + 注册表 + 平台子类）：

```python
class BaseEvalGateway(ABC):
    async def submit(self, req: EvalRequest) -> EvalSubmission: ...
    async def get_status(self, eval_id: str) -> EvalStatus: ...
    async def get_result(self, eval_id: str) -> EvalMeasurement: ...
```

- `EvalRequest` 携带 purpose、模板 ID、subDir、尝试次数与 lineage；`EvalSubmission` 可带平台 warnings；`EvalMeasurement` 只有主指标值、方向与原始指标项。
- `AiEvalPlatformGateway` 封装 launch、status、results、错误信封与服务令牌；状态 11 态折 5 态，`partial` 受最低完成率护栏，`paused_budget` 直接失败。
- 401/403/404/422 判不可重试并保留平台错误码；5xx、429 与网络错误标 `retryable`，poller 只推迟下一次轮询。
- 裁决不依赖平台 verdict：`get_result` 只返回测量值，service 层 `eval_gate.py` 与基线比较；fake 与真实平台走同一套门控。
- run 级评测（验证集基线、测试集基线、测试集终评）存 `evolution_evaluations`，与逐轮评测共用 poller；基线失败同样 `blocked(stage=eval)`，`/retry` 清理后重提。验证集基线在发布第 1 轮前提交；测试集基线与测试集终评都留到全部轮次终态后的终评环节，二者并发在途。

### 5.8 应用评测结果、重试与终评（`FullEvolutionEngine.apply_round` / `finalize` / `retry`）

裁决在 service 层 `eval_gate.py`：轮次 N 的基线取最近一个已接纳轮的候选分，没有则取 `validation_baseline`；候选必须按指标方向严格优于基线，平票拒绝。接纳后基线顺延到该轮候选分，拒绝时 run 分支与基线都不动。测试集只在全部迭代终结后出现：`evolution_finalize` 同时提交测试集基线与测试集终评，两者都完成后才写 `evolution_finals`；`init_score` 取测试集基线分、`best_score` 取测试集终评分，`verdict` 要求有接纳轮且终评分严格更优。

- 没有接纳轮时 `test_final` 不回退 `base_commit`。终评环节先在 run 分支创建一个不修改任何 skill 文件的空结果 commit，消息带 `Harness-Run-Id` 与 `Harness-Verdict: no-acceptance`，并记录验证集初始/最佳分、指标与各轮决策；推送后作为测试集终评对象。结果 commit 的哈希存 `evolution_runs.result_commit`，重试复用同一 commit。
- 启动与迭代路径不再提交 `test_baseline`；旧 run 若已有 completed 的测试集基线直接复用，缺失时在终评补交。
- poller 只在 `test_baseline` 与 `test_final` 都不在途时重新入队 `evolution_finalize`；任一失败仍走 `blocked(stage=eval)`，`/retry` 只清理并重提失败项。

```python
# full.py —— apply 阶段：apply_eval 只解包 job，核心是 apply_round（retry 复用）
async def apply_eval(self, job):
    round = await evolution_rounds.get(job.payload['evolution_round_id'])
    await self.apply_round(round)

async def apply_round(self, round):
    run = self.run
    ws = Workspace(run.workspace_path)
    result = await evolution_rounds.get_eval_result(round.id)
    await evolution_rounds.mark_deciding(round.id)

    decision = self.decide(result)               # 钩子：V1 external-verdict → 真实阈值/规则
    if decision.accepted:
        # 1) 先在 candidate 上 amend：改写 subject 并追加"为什么接纳"
        final = ws.amend(build_accepted_message(run, round, result, decision))
        await ws.force_push_candidate(final.hash, round.candidate_ref)  # --force-with-lease
        # 2) 回到 run 分支并 fast-forward 到接纳后的 candidate
        await ws.switch(run.branch_name)
        await ws.fast_forward(run.branch_name, final.hash)
        await ws.push_branch(run.branch_name)
        await ws.delete_remote_ref(round.candidate_ref)
        await ws.delete_local_branch(round.candidate_ref)
        await evolution_rounds.accept(round.id, result.candidate_score, final.hash, final.message)
    else:
        await ws.delete_remote_ref(round.candidate_ref)
        await ws.switch(run.branch_name)             # 回到已接纳基线，不 reset 掉之前轮次
        await ws.delete_local_branch(round.candidate_ref)
        await evolution_rounds.reject(round.id, result.candidate_score)
        # 拒绝不改写 commit message（理由进 cluster_rejected 事件 payload）

    await events.record(run.id,
                        'cluster_accepted' if decision.accepted else 'cluster_rejected',
                        stage='apply', evolution_round_id=round.id,
                        message=decision.reason, payload={'reason': decision.reason})
    await jobs.submit('evolution_advance', {'run_id': run.id}, ref_id=run.id)
```

```python
@dataclass
class Decision:
    accepted: bool
    reason: str        # 一句话人话理由：写进 commit message 与 cluster_accepted/rejected 事件


def decision_sentence(result, accepted: bool) -> str:      # V1：把分数比较翻成人话
    cmp_word = "高于" if accepted else "未高于"
    verdict = "接纳" if accepted else "拒绝"
    return (f"候选分 {result.candidate_score:.1f} {cmp_word}基线 {result.current_score:.1f}"
            f"（{result.delta:+.1f}），按 external-verdict 规则{verdict}")
```

- 接纳时 run 分支 **只 fast-forward，不 force-push**；candidate ref 上才允许 `--force-with-lease`。
- 拒绝时删除 candidate ref，切回 run 分支；run 分支 HEAD 不变，不 reset 之前已接纳轮次。
- patch 阶段失败（生成 / 落盘 / commit）：可重试错误走 `block_run(stage='patch')`，run `blocked`、本轮停在 `patching`；不可恢复错误把本轮置 `failed`、run 置 `failed`（`error_stage` 按子步骤记 `patch` / `commit`）。重试从 `patching` 重新生成 patch，不进入 push/eval。
- `HE_GIT_PUSH=false` 时 candidate 仍真实落盘并 commit，但本轮以 `status=skipped`、`push_status=skipped` 停住，run 的 `push_status` 同样为 `skipped`；不调用远端 push，也不进入评测。
- candidate 删除失败不阻塞流程：记 warn 日志，并把 `cleanupError` 写进 `cluster_accepted` / `cluster_rejected` 事件的 `payload`（事件类型严格以 [06 §5.7](06-database-design.md) 枚举为准，不新增 event_type），后续 `clean-candidates` 清理。
- 若 accept 阶段 push candidate/run 分支失败：走同一 `block_run` + `RunBlocked`，run 进入 `blocked`，保留 candidate ref 和评测结果；`/retry` 从 apply 继续，不重新评测。
- 因此 `apply_round` 内所有 push 也必须包在 `try/except GitPushError` 中，不能落入 JobRunner 的通用 `run_failed` 分支。

#### 5.8.1 阻塞重试策略

```text
push 失败（瞬时错误）
  → 3 次立即（间隔 5s）
  → 仍失败：run.blocked, blocked_stage=push
  → next_retry_at = now + 1min
  → blocked_sweeper 到点入队 evolution_retry（1 次 push）
  → 失败：+5min
  → 失败：+15min
  → 仍失败：next_retry_at=NULL，保持 blocked
```

- 自动退避每次只做 1 次 push；`evolution_retry` 先把 `retry_attempts += 1` 再执行，失败后按 `1min → 5min → 15min` 安排下一次；第 3 次后 `next_retry_at=NULL`。
- 初始 `block_run` 不重置为“无重试”：`retry_attempts=0`，首次失败后 1min 进入第一次退避；手动 `/retry` 才把计数重置为 0。
- 手动 `POST /runs/{rid}/retry` 立即入队；`push` 阶段按正常 3 次立即重试，`eval` 阶段重新 submit；成功则继续，失败重新进入 blocked。
- `retry` 是 Full 的阶段方法：按 `blocked_stage` + 现场状态分发，两种"继续"情形都不重新评测、不重跑迭代：`push` 且本轮已有评测结果 → 调 `self.apply_round(round)` 继续（重推 amended candidate / run 分支）；final 已落库 → 调 `self.finalize` 继续（最终 push）；否则重推当前 candidate。`eval` → 重新 submit 评测（新 evalId）。
- 认证/权限/分支保护/non-fast-forward 等永久错误不进入自动退避；直接 `blocked` + `next_retry_at=NULL`，等人工修复后 `/retry`。
- `eval` 失败/超时不自动重试；`/retry` 重新 submit 评测（新 evalId），旧的 `eval_external_id` 保留在事件 payload 中。
- 手动重试会重置自动退避计数；若再次进入同一阶段失败，重新从 3 次立即 + 1/5/15min 开始。
- 所有登录用户可调用 `/retry`；同一 run 已有 retry job 时返回 `202 {jobId, reused:true}`，不重复入队。

- 终评（`finalize` 阶段；终评内容 `build_final` 是钩子）：

```python
# full.py —— finalize 阶段
async def finalize(self, job):
    run = self.run
    await finals.insert(run.id, await self.build_final(run))   # 变异点：占位 → 真实终评
    ws = Workspace(run.workspace_path)
    ws.validate_for_push(run)                 # 分支命名/基线/工作区干净/trailer
    await ws.push_branch(run.branch_name)     # accepted commits 每轮已推，最后再校验一次
    await runs.complete(run.id, finished_at=now(), push_status='succeeded')
```

- 终评写入先落库；run 分支最终 push 成功后才把 run 置 `completed`。
- 写 final 前先提交测试集基线与测试集终评；两者完成后才落 `evolution_finals`。无接纳轮时先创建并推送空结果 commit（不改 skill 文件），再把它作为 `test_final` 对象。
- 最终 push 失败同样进入 `blocked(stage=push)`，保留 final 与 run 分支，`/retry` 继续，不重新跑迭代。

**commit message 约定**：推送后不可变，按"**不了解本项目的人也能读懂**"写——人读的叙事在上，机器 trailer 在下。两个 builder：`build_candidate_message(run, round)` 与 `build_accepted_message(run, round, result, decision)`，结构固定为 **subject → 问题 → 分析 → 改动 →（接纳后）为什么接纳 → 追溯 → trailer**。

candidate（未评测，假设式）：

```text
evolve(deep-research@v2.0.0): 针对「检索索引读取失败」的候选变更

## 问题
deep-research 在读取快照前未校验 userTurn 字段，子 agent 直接按索引读取导致越界，
表现为检索索引读取失败（ENOENT）。来源问题：bc-050b-03、bc-050b-11。

## 分析
1. 从 bad_case 的 reason 与 meta_data 定位到索引读取步骤。
2. 同批次有校验的 subagent 未报错，说明是步骤缺失而非环境问题。
3. 修复思路：读取前校验快照字段，缺失时回退到最近一次有效轮次。
…（完整推导见下方归因链接）

## 改动
- skills/deep-research/SKILL.md（+3 / −0；patch sha256:1f2a…）
- 注意：V1 为占位 patch，内容不是真实修复，仅用于贯通流程。

## 状态
候选变更，尚未评测；评测完成后本消息会被 amend 改写为结论。

## 追溯
- 自进化运行：[evo-20261023-01](https://harness.example.com/evolution/runs/evo-20261023-01?step=iteration)
- 问题簇：[C1 检索索引读取失败](https://harness.example.com/evolution/runs/evo-20261023-01?step=clusters&cluster=C1)
- 根因归因：
    - [pr-050b-03](https://harness.example.com/sessions/050b81ba-…/errors?case=bc-050b-03&tab=attr)（检索索引读取失败）
    - [pr-050b-07](https://harness.example.com/sessions/2b7e9d4f-…/errors?case=bc-2b7e-01&tab=attr)（索引未校验快照字段）
- 来源问题：
    - [bc-050b-03](https://harness.example.com/sessions/050b81ba-…/errors?case=bc-050b-03&tab=desc)（session：研究"用户数据驱动自进化"提到的所有方法）
    - [bc-050b-11](https://harness.example.com/sessions/050b81ba-…/errors?case=bc-050b-11&tab=desc)（session：同上）
- 基线：`9f3c2a1f`（tag `v2.0.0`）

---
Harness-Run-Id: evo-20261023-01
Harness-Cluster-Id: C1
Harness-Round: 2
Harness-Attributions: AT-01J9…, AT-01J8…
Harness-Bad-Cases: bc-050b-03, bc-050b-11
Harness-Base-Commit: 9f3c2a1f…
Harness-Patch-Hash: sha256:1f2a…
Harness-Created-At: 2026-10-23T09:40:12+08:00
```

接纳后 amend（subject 改为断言式，追加"为什么接纳"）：

```text
evolve(deep-research@v2.0.0): 修复检索索引未校验导致的越界读取

## 问题
…（与 candidate 相同，事实不变）

## 分析
…

## 改动
…

## 为什么接纳
候选分 87.2 高于基线 84.6（+2.6），按 external-verdict 规则接纳。

## 追溯
…（同 candidate：运行 / 簇 / 根因归因 / 来源问题逐条缩进）

---
Harness-Run-Id: evo-20261023-01
Harness-Cluster-Id: C1
Harness-Round: 2
Harness-Attributions: AT-01J9…, AT-01J8…
Harness-Bad-Cases: bc-050b-03, bc-050b-11
Harness-Base-Commit: 9f3c2a1f…
Harness-Patch-Hash: sha256:1f2a…
Harness-Evaluated-Commit: ab12…（评测时的 candidate commit）
Harness-Verdict: accepted
Harness-Decision-Rule: external-verdict
```

- **subject 说人话**：`evolve(对象@版本): <一句话问题/结论>`，≤ 72 字符；candidate 用假设式（"针对…的候选变更"），接纳后改写为断言式（"修复…"）；正文事实部分不改写。
- **"为什么接纳"是一句话**：`Decision.reason` 由 engine 的 `decide()` 生成，把分数比较翻成人话（V1：`候选分 87.2 高于基线 84.6（+2.6），按 external-verdict 规则接纳`）；规则标识另写 `Harness-Decision-Rule` trailer 供机器筛选；真实执行器换阈值/多指标规则时，下游（message、"为什么接纳"段、`cluster_accepted` 事件）形状不变。
- **链接规则**：URL 前缀取 `HE_WEB_BASE_URL`（[04 §9](04-backend-architecture.md)，由 `.env` 注入、不落库），路径按 [05 §5](05-api-design.md) 深链拼接（run → `?step=…`、簇 → `?step=clusters&cluster={id}`、问题 → `/sessions/{sid}/errors?case=…&tab=desc|attr`）；**未配置时只输出 ID、不输出链接**（避免相对路径死链）。链接只含 ID，不含任何 token/凭据。
- **多来源逐行**：归因（对象·版本）与来源问题（bad case）可能有多条，每条独立一行、缩进一级（4 空格 / 一个 tab）；同一行不并列多个链接。
- **截断与脱敏**：归因 `reasoning` 超过 30 行或 3000 字符时按行截断并附"完整推导见归因链接"；strip HTML；不写 payload 原文、token、环境变量（与 [09 R15](09-review-guide.md) 同一清单）。
- **trailer 只在末尾**：`Harness-Run-Id` 必填（push 校验依赖）；`Job-Id` / `Step` / 耗时等已落 `evolution_run_events` 的字段不重复进 message。
- **拒绝不改写**：rejected 轮次保留 candidate message（随后删除 candidate ref），拒绝理由进 `cluster_rejected` 事件 payload。
- `Harness-Evaluated-Commit` 记录评测时的 candidate commit（amend 后 hash 会变，但代码内容相同）。
- 每个 candidate 一次 commit；拒绝不产生合并提交，接纳只做 amend + fast-forward。
- 分支命名：run 分支在 `refs/heads` 使用 `evo/{YYYYMMDD}-{run_id}`；candidate ref 使用 `refs/heads` 下的真实分支 `evo-candidate/{YYYYMMDD}-{run_id}-r{n}`，顶级目录 `evo-candidate` 与 run 分支的 `evo` 不同名，避免 Git ref 前缀冲突；迁移前持久化的旧 `*/candidate/r{n}` ref 按 tag 语义解析与删除；新候选的本地分支与远端同名。
- push 校验：run 分支匹配 `^evo/\d{8}-.+$`、不是 `main/master`、父提交链包含 `base_commit`、工作区干净、提交带 `Harness-Run-Id`。
- 远端已有同名 candidate ref：`--force-with-lease` 只允许覆盖自己的旧值；run 分支不 force。
- 崩溃恢复：按 `evolution_rounds.status` / `eval_external_id` / `next_poll_at` 恢复；`patching` 从重新生成 patch 开始（先清理本轮 workspace 脏改动），`pushing` 从 push 继续，`evaluating` 不重复提交评测，`deciding` 从 apply 继续。

### 5.9 执行事件记录

- **事件记录由 `EvolutionEngine` 基类模板统一调用**（父类统一，子类不直接调 `events.record`）：`run_created`、`prepare_started`、`workspace_prepared`、`clusters_created`、`step_advanced`、`patch_generated`、`candidate_committed`、`candidate_pushed`、`push_started|succeeded|failed`、`push_retry_scheduled`、`eval_submitted`、`eval_polled`、`eval_completed`、`eval_failed`、`eval_timeout`、`cluster_accepted|rejected`、`run_blocked`、`run_resumed`、`final_completed`、`run_failed`、`run_interrupted`——`event_type` 严格以 [06 §5.7](06-database-design.md) 的枚举为准。patch 落库成功后先记 `patch_generated`（`files[]`、轮次序号、`note`/`intent` 是否存在），让第 6 步立即重读 `steps/iteration`；提交信息仍并入随后的 `candidate_committed` payload（`patchHash/files/durationMs`），事件不内嵌 patch 正文。失败按可重试性记 `run_blocked` 或 `run_failed`（`stage=patch`/`commit`）。
- 异常必须落库；`run.blocked` 与 `run.failed` 区分：可重试的外部失败记 `run_blocked`，不可恢复错误记 `run_failed`。
- 脱敏、截断、SSE 只通知的约定不变。

### 5.10 七步产出

| step | 服务端组装 | 数据来源 |
|---|---|---|
| 0 `range` | 条件 + 统计 | `evolution_runs`（condition/policy/cache 快照）+ `stats` |
| 1 `sessions` | 关联/跳过/待同步 + 分页行 | 候选的 `DISTINCT session_id` + `session_families` + `run.stats` |
| 2 `potential` | potential + 命中原因 | `evolution_run_candidates`（含 excluded）+ `bad_cases` |
| 3 `attribution` | 潜在/可归因/非该对象/复用缓存/缺报告/本次新增/归因失败 + 行（成功行与 `source=failed` 独立失败行） | `evolution_run_candidates` join `probe_reports`，经 `bad_case_analysis` 取 case 关联；失败行读候选 `attribution_failure` |
| 4 `clusters` | 簇 + 成员 + 严重度 | `probe_clusters` + `probe_cluster_probes` + `probe_reports` |
| 5 `iteration` | 逐轮 candidate → push → eval → accept/reject | `evolution_rounds` + 簇 + 成员（`cases[]`，一行一份归因报告） |
| 6 `final` | 终评 verdict + metrics + changes | `evolution_finals` |

- 七个端点：`GET /runs/{rid}/steps/{range|sessions|potential|attribution|clusters|iteration|final}`；共享 `build_step_payload(run, key)`，只按 key 组装对应 DTO。
- 读路径只读已落库事实（候选/归因/簇），不重跑筛选或匹配——可审计、与预览数字一致。
- `confidence` 簇级占位由聚类步写入；`severity = round(min(10, confidence × impact × reportWeight), 1)`，`reportWeight` 按成员 join 归因行统计的 distinct `bad_case_id` 计。
- 迭代轮与终评结构沿用 V1（`cases[]` 取代 `probes[]`，簇/迭代 `cases[]` 每行一份归因报告）；patch/评测仍为占位、git 流程真实。

### 5.11 V2 流程重排：七步与 prepare 管线

> 2026-11-11：自进化输入从「probe 命中」改为「空间 bad case → Session 关联 → 潜在 bad case → 对象归因 → 聚类」。新 run 一律按本节七步执行；历史 V1 run 只由服务端兼容映射为七步 DTO，不再产生新六步 run。

```text
unit 0 选择范围 range        done when unit ≥ 1
unit 1 Session 关联 sessions done when unit ≥ 2
unit 2 潜在 bad case potential done when unit ≥ 3
unit 3 对象归因 attribution  done when unit ≥ 4
unit 4 聚类与严重度 clusters done when unit ≥ 5
unit 5 迭代优化 iteration    done when unit ≥ 5 + M
unit 6 测试集终评 final      done when unit ≥ 5 + M + 1
```

`evolution_prepare` 的七段（原地替换 §5.3 的「probe 命中 → cluster_probes」）：

```python
async def prepare(self, job) -> None:
    run = self.run
    cond = RunCondition(**job.payload["condition"])
    await self._validate(run, cond)                     # target/policy/window，失败 failed(prepare)
    sessions = await self.matcher.associated_sessions(run, cond)   # 对象在哪些 Session 出现
    await self._record(run, "sessions_linked", reported=…, associated=…, skipped=…)
    candidates = await self.matcher.potential_cases(run, sessions, cond.policy)
    await self.candidates.insert_many(run.id, candidates)          # 全量落库（含 excluded）
    await self._record(run, "potential_computed", bad_cases=…, potential=…)
    await self.attribution.run(run, candidates, cond.cache_enabled)  # 缓存读写 + 引擎调用
    await self.cluster.build(run, candidates)                       # 只取 attributed，按 category 做词法聚类
    await self.build_rounds(run) if run.mode == "full" else None
    await self._finish_prepare(run)                                 # unit=5 或 completed(cluster_only)
```

- 失败语义：校验类 → `failed(error_stage=prepare)`；run 级 fatal（`ConfigError`、冻结 Skill/模型身份、目标定义、数据库写入、`PauseAtCheckpoint`/取消）→ `blocked(stage=prepare|attribution)`，`/retry` 按 stage 重入；单个成员级 case 的超时、Provider 错误、报告校验与证据读取异常（显式证据不可用仍 skip）→ case failure，写候选 `attribution_failure` 并继续推进，不阻塞批次或 run（边界见 §5.13.2）。联合归因 0 finding 的 case 级 verdict 归一与联合报告构造异常同样属于 case 级语义：前者落 `non_target`/`inconclusive` 联合行，后者记 `report_invalid`；批次因 run 级错误上抛时先持久化已分类 failure。
- 并发/幂等：候选唯一键 `(run_id, bad_case_id)` upsert；归因按缓存键 upsert；同一 run 的 prepare/advance 由 `RUN_BUSY` 串行。
- 逐条归因事件按批写（每 20 条一条 `attribution_created/reused`，payload 带 `count` 与首尾 id），避免事件表与 SSE 洪泛。
- 部分失败时 prepare 记 `attribution_partial` warn（payload `count`/`reasons`/`truncated`，本轮无新增或复用报告时 `source=empty`），不写 `run_blocked`；`stats.failed` 是失败 case 数，无复审时 `advance_unit` 到 4，启用归因复审时进入 `review` 等待确认，两者都不置 blocked。
- 事件类型新增：`sessions_linked`、`potential_computed`、`attribution_reused`、`attribution_created`（`stage=prepare`）；`blocked_stage` 新增 `attribution`。
- 历史 V1 游标只读投影：`attribution_engine='legacy-probe-import'` 的 run 不重写 `progress_unit`，读取时把六步游标映射为七步（0、1 保持原值；2–4 视为 prepared 的 5；≥5 加一）。V1 的 probe、cluster、round 数据由同一 `build_step_payload` 的兼容分支映射为七步 DTO；sessions/potential 行由 probe 与 source case 合成，缺少可比触发点时 `orderState=unknown`，不伪造顺序。
- 七步读取只读已落库事实：range/sessions 读 run 快照与候选 Session，potential/attribution 读候选与 probe 关联，clusters 只读 `included=true` 且 `conclusion='attributed'` 的成员；attribution 的 `summary.reused` 只统计本 run 候选上的 `is_cached`，不回查缓存表。

### 5.12 潜在匹配（`service/evolution/potential.py`）

```python
@dataclass(frozen=True)
class MatchCondition:
    workspace_id: str
    target_type: Literal["skill", "agent", "knowledge"]
    target_name: str
    target_version: str
    target_revision: str
    window_start: datetime
    window_end: datetime

class PotentialMatcher:
    """Single implementation shared by wizard preview, run prepare and overview."""

    async def associated_sessions(self, condition: MatchCondition) -> SessionAssociation: ...

    async def potential_cases(
        self, condition: MatchCondition, association: SessionAssociation, policy: ResolvedPolicy
    ) -> PotentialMatch: ...

    async def attribution_preview(
        self, condition: MatchCondition, match: PotentialMatch, *, cache_enabled: bool
    ) -> AttributionPreviewCounts: ...
```

判定（[06 §7.5](06-database-design.md) 的口径）：`includeSelfReport` 命中 `object_name == target.name AND bad_case_type='self'`；`includeAfterObject` 命中「bad case 触发点 > 对象进入点」；custom 取启用规则并集，`sameObjectOnly` 再按 `object_name == target.name` 过滤。`self` 与 `sameObjectOnly` 都只比较名称，不比较 `bad_cases.object_type` 或 `object_version`；同名 skill/agent 与跨版本 self 会被纳入。命中原因优先级与封闭集合 `self_report / after_object / both / policy_excluded / order_unknown` 写进候选行；`orderState` 单独表达 `comparable / unknown`。

- 查询形态：一次取空间窗口内 bad case（`bad_case_type IN ('self','discovery')`）；一次取这些根的 `session_families` 元数据；一次取已归一化根的 `agent_events JOIN agents` 对象触发事件（同时 select `object_version`、`object_revision`、skill `definition_hash` 与 `body_fingerprints`，按 session 取最早）；一次取关联 Session 的全部 agents；一次取锚点所需的 `kind=skill|agent` 事件；一次按候选取每例最新完成报告（绑定包模式）或按批量 cache key 读既有 probe（legacy rule）；一次统计历史 `non_target`。全部按 500 个标识分块，不做 per-case 查询。
- 对象总览复用同一 target resolver，但读页面不得被单个不可达/私有/慢仓库阻塞：各 version 解析并发执行并设置短有界超时；失败版本内部跳过、`byVersion` 计 0，不新增 DTO/UI 字段，回退 tag 不允许。
- 触发点身份：skill/agent/knowledge 的 `targetRevision` 都是归一化 body hash。skill/agent 的裸 git tag 由 target 内容解析器读取 `repoUrl/subDir/SKILL.md` 或 `repoUrl/subDir/AGENT.md`，按与 parser 相同的 `normalize_definition_body` 计算 `digest:<sha256>`；knowledge 由文档内容归一化或 `defaultRef` digest 给出；已带 `digest:` 原样使用。tag 保留为 `targetVersion`（显示/代码基线），`targetRevision` 写 body hash；内容读取失败返回 `TARGET_CONTENT_UNRESOLVED`，不回退到 `tag:`。`targetRevision` 只用于选定原文、写报告和确定缓存范围，不参与 Session 关联。对象进入点 = 该 Session 内 `kind` 映射 `object_type`（skill/agent/knowledge）且 `name == target_name` 的最早 `agent_events`，不要求事件版本或 revision 命中；缺少调用事件时使用 Agent 节点或 Skill 名作为出现证据。取最早时与比较同口径：双方都有 `triggered_at` 才比时间，否则按 `(tree_index, event_index)`。bad case 触发点 = [06 §7.4](06-database-design.md) 的锚点事件；`anchorKind=post_process` 时 `eventIndex=INT_MAX`、`triggeredAt=bad_case.created_at`（审计/显示），候选记录 `case_anchor_kind=post_process`，比较时直接视为「对象之后」，不依赖 created_at 与对象进入点的时间先后；`anchorKind=unknown`（上报 agent 无法解析）保持 unknown。比较规则见 [06 §7.5](06-database-design.md)；`unknown` 不满足「之后」。
- target 内容解析：skill/agent 目标按 `(repoUrl, subDir, tag)` 读取 `SKILL.md`/`AGENT.md`/`agent.md`；knowledge 目标按文档 revision 读取文档内容。skill/agent 文件必须先剥掉 YAML frontmatter（`definition_file_hash`），再复用 parser 的 `normalize_definition_body`；knowledge 文件读仍对全文归一化。优先复用 git 缓存做只读 `git show`，或使用受控的只读内容接口；按 `(repoUrl, subDir, ref)` 缓存并设置超时。失败返回 `TARGET_CONTENT_UNRESOLVED`，不回退到 `tag:`。golden fixture（public `superpowers` main `SKILL.md`）证明 resolver 与 parser 都得到 `digest:8e54…`。v6.4.1 整文件 `9080…`、去 frontmatter 后 `580c…`，与 trace 不一致，不能作为 target 版本；target 必须使用 main。当前 target 配置是无凭据公开仓库，私有仓库内容读取不在本轮。knowledge 的 `KnowledgeContentSource` 是注入缝：生产未绑定文档 Provider 时，裸 revision（非 `digest:`/`provider:`）只能返回 `TARGET_CONTENT_UNRESOLVED`；`digest:`/`provider:` 可直接启动，不静默回退。
- 关联口径：整棵 Session 树中该类型与名称的事件还要通过成员身份过滤。`MatchCondition.targets` 为每个成员携带 `MatchTarget`（`target_revision`、`blocks`、`has_separator`、`match_by_name`）：`match_by_name=true` 直接按名称接受该成员事件；有块结构的成员先做 sha256 等值短路，否则按事件的 `body_fingerprints` 做有序块匹配（见 §5.12.1）；knowledge、`digest:`/`tag:`/`provider:` 前缀输入与旧 run 快照没有块，继续按 `observed_revisions` 交集过滤。归因上下文保留每次出现的实测版本；目标版本用于选定原文、报告和缓存。兼容字段 `versionUnresolved` 在新批次为零；报告与缓存范围不变。
- Session 关联输出五个互不重叠的计数（`reported = associated + versionUnresolved + skipped + pending`）；`pending` 是没有归一化轨迹的根。`badCases` 是关联 Session 内的候选数，`potential` 是纳入数；`byReason` 五键零填充，排除行只进 summary。第 2 步只做关联、不再计算 `potentialCount`。
- policy 校验：default 携带任一开关、custom 缺任一开关、custom 同时关闭两条规则 → `422 POLICY_INVALID`。policy 语义版本固定 `v1`。绑定包模式的归因预览按最新完成报告读取，不使用 `cache_key`；legacy rule 模式才保留 `rule-v1` 的缓存键计算。

### 5.12.1 前缀指纹与有序块匹配（SKILL/AGENT，V2）

> 目标模板含 `$ARGUMENTS` 等占位符时，运行时注入正文已把占位符替换为不定长实参，两侧归一化 body 的 sha256 恒不相等；指纹只承担匹配结构，内容身份仍是 `definition_hash`——模板 digest、报告、registry 与缓存键都不变。

- 两侧归一化一致：目标侧先 `strip_definition_frontmatter` 再 `normalize_definition_body`，轨迹侧对注入正文直接 `normalize_definition_body`，同一文本得到同一行序列。`body_fingerprints(text)` 对 `body.split("\n")` 的每一行（含行尾 `\n`，末行也补）求 61-bit 行指纹，再按 `prefix[i+1] = (prefix[i]·1000003 + line_fp[i]) mod (2^61−1)` 做多项式前缀和，落库为 `prefix[1..L]` 的 16 位小写 hex。任意行区间 `[i,j)` 的指纹为 `(prefix[j] − prefix[i]·1000003^(j−i)) mod M`，O(1)；行指纹与区间指纹共用 `app/utils/definition.py`，trace 与 target 不各写一套。
- 目标侧分块：`TargetContentResolver` 读取 `SKILL.md` / `AGENT.md` 后调用 `split_template(body, separator)`，`separator` 来自 `HE_TEMPLATE_SEPARATOR`（默认 `$ARGUMENTS`，长度 1..64）。逐行判断「行内含分隔符」即分割行；分割行不属于任何块，首/末行为分割行记 `separator_edge`，相邻分割行产生的空块跳过并计 `empty_blocks`。无分隔符正文形成单块。`ResolvedTargetVersion` 携带 `blocks`、`has_separator`、`separator_edge`、`empty_blocks`；knowledge 与 `digest:`/`tag:`/`provider:` 前缀输入不读正文，`blocks=None`。
- 冻结与复用：`launch.py` 建 run 时把每个成员的 `blocks`（`{lineCount,fingerprint}[]`，不含正文与总行数）与 `has_separator` 写进 `evolution_run_targets`；`prepare.py` 从 `run.targets` 还原 `MatchTarget.blocks`，运行期不再读模板文件，后续改模板不影响已启动成员。旧 run 快照没有块结构（`blocks=NULL`、`has_separator=false`），不追溯。
- 匹配单点：`PotentialMatcher.associated_sessions_from` 对每个事件调用 `_event_matches`。`match_by_name=true` 直接接受该成员的同名事件；否则若 `MatchTarget.blocks` 非空：事件 `definition_hash` 等于 `targetRevision` 时短路命中（正文必然相同），否则用 `parse_fingerprints(event.body_fingerprints)` + `match_blocks` 做有序块匹配。`match_blocks` 的规则：块 0 等于轨迹 `[0, c₀)`；中间第 k 块在 `[cursor, total−剩余行数]` 内枚举并取最早命中，`cursor = i + cₖ`；末块唯一候选 `total−cₙ` 并锚定轨迹末行；全部块命中才返回 true，块间未知跨不限长。单块无分隔符（`whole_body`）要求 `total == c₀` 且整段相等；单块含分隔符时允许锚头或锚尾，用于兜住贴边模板。
- 退化语义（只漏配、不错配）：`match_by_name=true` 始终按名称接受；matcher 中 `blocks` 为空（knowledge、前缀输入、旧快照，或正文所有行都是分割行）时走旧 `observed_revisions` 交集路径；有块结构的成员里，事件有指纹但块对齐失败、或 `body_fingerprints=NULL`（存量未回填）且整段 sha256 不等时，均不参与关联、不自动回退名称，启动/预览与总览一致。总览对空块模板无法对齐，事件保留为未匹配（`definition_hash` 等值仍短路命中）。贴边与空块只作为诊断进入向导提示；多块的模板若首/末行是分割行，块 0 无法锚头（或末块无法锚尾）即按对齐失败处理，需显式开启成员名称匹配。
- 总览归桶：`service/overview/targets.py` 先加载逐事件的身份与指纹（`list_object_version_events`，不 distinct），对每个带 ref 的版本解析模板块（受 deadline 约束，读不到内容则没有块、事件保持未对齐），再用 `_align_events` 把对齐成功的事件记为模板 digest、失败保留实例 digest；`_with_version_stats` 在版本标签上计 `occurrences` 与 `template`，`TargetAnalysis.unmatched_versions` 统计所有未对齐的实例 digest 版本数（含带 ref 的实例行）。名称匹配成员仍走单行版本快照，不参与模板对齐。
- 向导提示：`PotentialPreviewService.target_hint()` 复用 `_resolve_condition` 的条件归一化与 `target_hint()` 投影，返回每成员 `resolved/hasSeparator/edgeSeparator/emptyBlocks/matchByName`；`suggestNameMatch` 在「有分隔符、贴边或空块、且未开名称匹配」时为 true，只是建议，不修改成员开关，也不写任何数据（端点见 §5.14）。

### 5.13 归因生成与缓存（`service/evolution/attribution.py`）

```python
class AttributionEngine(Protocol):
    key: str                                   # 参与缓存键，如 "rule-v1"
    async def attribute(self, item: AttributionInput) -> AttributionResult: ...

class AttributionRunner:
    """Owns cache lookup, upsert and reuse accounting; engines stay pure."""

    async def run(self, run, candidates, cache_enabled: bool) -> None:
        for item in (c for c in candidates if c.included):
            row, cached = await self._attribute_one(item, cache_enabled=cache_enabled)
            await self.analyses.upsert_link(item.bad_case_id, row.probe_id)
            await self.candidates.link_probe(run.id, item.bad_case_id, row.probe_id, cached)
```

- 绑定包模式的运行缓存通过 `bad_case_analysis` 关联查找同空间、对象身份与解析版本的报告，在每个候选 Badcase 内按分析完成时间及报告 ID 排序，并按 `attribution_skill_name` 分组。执行清单和批次标识用于重算写入及幂等恢复。legacy rule 模式继续走 `cache_key` 原子 upsert。
- 命中且 `cache_enabled` → 复用：`reused_count+1`、`last_reused_run_id=当前 run`、候选 `is_cached=true`，不再计算。
- run 创建时固化 `attribution_engine / cache_enabled / potential_policy`；runner 只读 run 快照，不读全局配置或请求方当前值。历史 run 的 `attribution_engine` 默认 `legacy-probe-import`，不会被 V2 runner 误用。
- 关闭缓存时以本次选定 Skill 执行，在同一事务内保存新报告、来源 Skill 和 case 关联。
- 并发同键 upsert 走方言原子语句（`ON DUPLICATE KEY UPDATE` / `ON CONFLICT DO UPDATE`），不先查后写。
- V2 首版引擎 `rule-v1`（规则引擎）：自身上报 → `attributed`，`category` 按证据判 `error|prompt`；`after_object` 且 discovery → `attributed`/`error`；证据不足或顺序不可比 → `non_target`。confidence 为证据完整度规则分（三票 0.9 / 两票 0.8 / 一票 0.5 / 零票 0.3 / 矛盾 0.2，非目标取补数），只读候选与 bad case 证据、不调用模型；`reason`/`reasoning` 为模板化文案。换真实归因只新增 Engine 子类并注册新 `key`，缓存键自动隔离。
- **簇级 confidence 与归因 confidence 是两回事**：`probe_reports.confidence` 是引擎对该 bad case 的结论置信度；聚类步写入的 `probe_clusters.confidence` 是簇级占位值（按 `probe_cluster_type`：error 0.82 / prompt 0.74 / model 0.66），`severity = round(min(10, 簇 confidence × impact × reportWeight), 1)`。两者不互相推导，避免把「单条归因的把握」误当成「整个簇的把握」。
- `non_target` 候选保留在候选表、`probe_reports` 与 `bad_case_analysis`（错误详情可见），不进簇。

### 5.13.1 对象绑定、Skill 包与后台批次

- `AttributionSkillPackageService` 负责空间 ZIP 包：校验文件数/大小/路径与 `SKILL.md`，解包到 `attribute/<workspace>/attribute_skill/uploads/<package_id>/`，把元数据写 `attribution_skill_packages`；内置包 `default-attribute-badcases` 随 API 发布，不落库。上传不自动绑定。
- `EvolutionTargetService` 在创建/更新时：`attributionPackageId` 为空则用空间默认包；显式换包时校验包属于当前空间；在同一事务里冻结目标定义原文、commit/路径与 `attribution_generation`，并登记待分析批次。历史内联提示词只在没有包时保留，不因改名或只改工程 ID 被覆盖。
- `BindingWorker` 只领取 `enabled=true` 且 `attribution_generation` 未完成的对象。每批按绑定时的截止时间取本空间 Badcase，用 `PotentialMatcher.associated_sessions` 的 presence 口径圈定 Session，逐例归档输入、执行绑定包并写 `probe_reports.attribution_skill_name / binding_generation`；重试沿用原批次，完成后按 `(bad_case_id, probe_id)` 关联。
- 后台批次与向导单次重算共用 `AttributionRunner`、`AIAgentProvider.run_skill()`、平台 `make_probe_report.py` 与报告写入逻辑；差别只在批次归属、Skill 解析和 `created_run_id`。

### 5.13.2 case 级归因失败（`service/evolution/attribution_failure.py`）

> 一个成员级归因失败是一条 case 事实，不是整批 job 的失败。失败 case 不写 `probe_reports`，只把脱敏标注写进 `evolution_run_candidates.attribution_failure`（表与 JSON 形状见 [06 §5.9](06-database-design.md)），成功报告继续进入聚类。

- **分类边界**：`TimeoutError` → `timeout`；`AgentProviderError` → `provider_error`；`AttributionReportInvalid` 或报告路径的 `ValueError` → `report_invalid`；该 case 输入准备阶段的非致命读取异常 → `evidence_unavailable`；其余单 case 异常 → `unknown`。显式 `AttributionEvidenceUnavailable` 仍按既有证据 skip 处理，不是失败标注。`ConfigError`（引擎、Skill 快照、模型身份、目标定义）、`RunBlocked`、`PauseAtCheckpoint`、取消与缓存/报告写入失败仍是 run 级 fatal，原样上抛，不写失败标注；历史 run 的 `object` scope 失败仍以既有 `OBJECT_LEVEL_ATTRIBUTION_FAILED` skip 可读（object scope 不再写新报告，新 run 不产生该 skip），不升级为 case failure。
- **Runner 汇总**：每个失败 outcome 带 `AttributionCaseFailure`（`badCaseId`、`memberId`/`memberIds`、`objectName`、`reason`、`errorType`、脱敏 `detail` ≤200 字符、`attempt`、`durationMs`、起止时间、`jobId`）；`AttributionRunSummary.failures` 与 `failureReasons` 汇总全部失败，批次结束时不因 case failure 抛 `RunBlocked`。
- **Job 与 prepare**：`attribution_jobs` 在 `failed>0` 时把 job 标 `completed`、`error=null`，observation 暴露有界 `failedCases`（≤20）、`failureReasons` 与 `failedCasesTruncated`；prepare 写 `stats.failed`、把失败标注落到候选并记录 `attribution_partial` warn（payload `count`/`reasons`/`truncated`，本轮 `created+reused==0` 时 `source=empty`），随后推进归因步。全部 case 都失败时不置 blocked，也不伪造成功或报告。
- **重试准入**：`POST /api/workspaces/{wid}/evolution/runs/{rid}/attribution-jobs/{jobId}/retry` 对 `completed` 且 `failed>0` 的 job 走独立准入：run 必须 `control_state=running`、`progress_unit=4`，且归因复审不在 `review` / `frozen` / `empty` 阶段。通过后提交新 job（`source=retry`），runner 用已关联报告键跳过成功 `(case, member)`，只补失败尾部；成功写报告后清空候选失败标注并刷新 `attributed`/`failed`/`byCategory`。run 已离开第 4 步、复审已打开/冻结、或空名单 `empty` 已终结时拒绝（409），不做历史回填。
- **读投影**：第 4 步 `StepAttributionRow` 为失败 case 追加 `source=failed`、`conclusion=failed`、`attributionId=null` 的独立行，`failure` 带完整原因；`StepAttributionSummary.failed` 计全部失败 case，`failedCases` 有界（≤20）；成功行与对象级 skip 行不变。bad case 详情用 `AttributionPage.latestFailure` 暴露最近一次失败；旧 run 无该列值时不产生失败行，历史 `run_blocked` 与 `attribution failed` 事件保持可读。

### 5.14 预览端点（`service/evolution/potential.py` + `api/evolution_workspace.py`）

| 端点 | 服务实现 | 说明 |
|---|---|---|
| `preview/target-hint` | `PotentialPreviewService.target_hint` + `target_hint()` 投影 | 第 1 步**只读**分隔符提示：返回 `{separator,members:[{objectType,objectName,resolved,hasSeparator,edgeSeparator,emptyBlocks,matchByName}],suggestNameMatch}`；`suggestNameMatch` 仅为建议，不修改成员开关、不写任何数据 |
| `preview/sessions` | `matcher.associated_sessions` + 分页（4/页） | 只列出现所选类型和名称的 Session；`reported/associated/skipped/versionUnresolved/pending` 互不重叠，`versionUnresolved` 新批次恒 0；只做关联，不算 potential |
| `preview/potential` | `matcher.potential_cases` + 分页（5/页） | `items` 只含纳入行，`total=potential`；`byReason` 含被排除行；0 → `NO_POTENTIAL_MATCHED` |
| `preview/attribution` | 绑定包模式：`bad_case_analysis JOIN probe_reports` 取每例最新完成报告；legacy rule 模式：`probe_reports.cache_key IN (...)` | **不执行归因**：绑定包模式返回 `reused`、`fresh`、`bySkill`、`missing`；`cacheEnabled=false` 时 `reused=0`、`fresh=potential`，缓存开启且零报告时启动返回 `409 NO_POTENTIAL_MATCHED`；legacy rule 保留 `fresh=potential-reused`。不接收 `engineKey` 或分页 |

- 预览与启动共用同一条件归一化（target 空间内 enabled、版本缺省 `defaultRef`、窗口合法、policy 合法）；启动再判 `NO_ASSOCIATED_SESSIONS`/`NO_POTENTIAL_MATCHED`。
- 预览端点最低 `viewer`；`preview/target-hint` 与三步预览共用条件归一化，只读。无关联 Session → `409 NO_ASSOCIATED_SESSIONS`（三段都触发），`details.summary` 带 `reported/associated/skipped/versionUnresolved/pending`；有关联但 `potential=0` → `409 NO_POTENTIAL_MATCHED`（潜在段与归因段）。
- 窗口按 `bad_cases.created_at` 的 Asia/Shanghai 日边界；无 `from/to` 默认最近 90 天，`from > to` 或超过 366 天 → `422 WINDOW_INVALID`。
- 预览只读，与缓存启动使用相同的最新报告查询，结果包含按 Skill 汇总的报告数量及缺失数量。
- target 版本缺省 `defaultRef`，最长 96；knowledge target 的 `defaultRef` 接受 revision 形式，创建/更新跳过 git `ls-remote`、`versions` 返回空列表；catalog 与 target 表单暂不展示 knowledge（仅 API 配置，选择器与 run 接线归 m10-04）。
- `cluster_only` 也走 0–4 步（聚类依赖归因），只有 `mode=full` 才建 rounds 与进入迭代。

### 5.15 空间隔离与工作空间服务（`service/workspaces` + 依赖）

```text
app/service/workspaces/
  schemas.py     # Workspace / WorkspaceListItem / WorkspaceMember / WorkspaceCredential / SessionPayload
  service.py     # WorkspaceService：CRUD、成员规则、凭据轮换、额度判定、auth/session 组装
app/db/crud/workspaces.py   # WorkspaceRepository（见下）
app/db/models/workspace.py  # 3 张表
app/api/workspaces.py       # §4.16 端点
app/api/ingest.py           # §4.17 上报（凭据鉴权）
app/api/deps.py             # require_workspace_role(wid, minimum)
```

- `require_workspace_role`：先按 `users.role=admin` 直通；否则查 `workspace_members(workspace_id,user_id)`，等级 `viewer<member<space_admin` 不足 → `403 WORKSPACE_FORBIDDEN`；空间不存在或不可见 → `404 WORKSPACE_NOT_FOUND`。
- 额度：上报事务内 `lock_quota`（MySQL `SELECT … FOR UPDATE`）→ `count_bad_cases` → 插入/upsert；upsert 已存在 `badCaseId` 不占新额度。
- 凭据：`sha256(token)` 查 `workspace_ingest_credentials`；撤销/跨空间 → `401/403`；成功时 `last_used_at` 60 秒节流更新。凭据主体不进 `principal`，只能调上报端点。
- 成员规则：空间管理员不能授 `space_admin`、不能改/移除 `space_admin` 行、不能移除最后一个空间管理员（`409 ROLE_LOCKED`）；「自任空间管理员」仅全局管理员，写入真实成员行。添加成员时通过 `member-candidates` 在服务端搜索非成员用户，不把全局用户目录下发给空间管理员。
- 装配：`main.py` 构造 repository + service 并注册 `app.state.workspaces`；`_ADMIN_ROUTE_RULES` 只加 `POST /api/workspaces`（建空间）；**targets 写操作改为空间角色判定**（空间管理员可配本空间对象），旧全局路径保持 admin。
- 目录同步默认停用：`HE_BAD_CASE_CATALOG_SYNC_ENABLED=false`；根轨迹补齐（`bad_case_root_sync`）保持启用，上报成功后标记该会话待补。
- 「可用空间」查询（`auth/session`）用 3 条 SQL：用户 + 成员行；`GROUP BY workspace_id` 的 `used`；`member_count` 批量——不做 N+1。

## 6. 任务执行与 SSE（`service/jobs.py` + `service/events.py`）

### 6.1 执行器与车道

当前的同步任务是“秒级到分钟级、同步域内同一时刻只跑一个”，归因与自进化使用独立有界车道，都跑在服务本地，**不引入队列、不单独建 jobs 目录**：

- `service/jobs.py` 提供 `JobRunner`：`submit(kind, payload, ref_id)` 落 `job_runs` 行（`queued`），由进程内 worker 执行；
- 同步域（`pull`、`sync`、`bad_case_root_sync`、`bad_case_catalog_sync`）共用全局 `asyncio.Lock` **串行**；注册了 `concurrency_limit` 的 kind 用独立 `asyncio.Semaphore` 车道：`evolution_prepare` 默认 4（`HE_EVOLUTION_PREPARE_CONCURRENCY`），`evolution_advance/apply/finalize/retry` 默认 4（`HE_EVOLUTION_CONCURRENCY`），归因批次默认 2。同 `(kind, ref_id)` 已有活跃任务时按 kind 区分：`sync` / `evolution_retry` 命中去重，service 层捕获后返回已有 job（路由层 `202 {jobId, reused:true}`，见 §2.2.1 / §5.8.1）；`evolution_prepare` / `evolution_advance` / `evolution_apply` 冲突抛 `RUN_BUSY`（409）；
- 状态与进度写 `job_runs`（`queued/running/completed/failed/interrupted` + `progress`）；
- 重启恢复：lifespan 把残留 `running` 标 `interrupted`；若 `ref_id` 指向 evolution run，同时写 `run_interrupted` 与 `job_recovered` 事件，并按同一阶段 kind 重新入队（sync 保持新 ref 重试）；各 evolution 阶段从持久检查点继续，prepare/push 先对账远端 ref；
- 租约与心跳：领取写 `lease_owner`/`lease_expires_at`/`heartbeat_at`，handler 运行期间续租，终结时清租；停机先停止接单，在 `HE_JOB_DRAIN_TIMEOUT_SECONDS` 内等待在跑 handler，超时取消并标 `interrupted`，由下次启动接管；
- 未来并行/CI：新增 executor 实现（调 CI 平台接口），`job_runs.executor='ci'`、`external_job_id` 记录远端任务 id，业务 service 不变。
- 自进化车道：`HE_EVOLUTION_PREPARE_CONCURRENCY` / `HE_EVOLUTION_CONCURRENCY` 默认 4、范围 1–8，装配时传给 `register_handler(..., concurrency_limit=…)`；车道实现不改。

```python
class JobRunner:
    def __init__(self, crud, bus):
        self._crud, self._bus = crud, bus
        self._worker_lock = asyncio.Lock()   # 同步域全局串行
        self._kind_lanes: dict[str, asyncio.Semaphore] = {}  # 标注 concurrency_limit 的 kind

    async def submit(self, kind: str, payload: dict, ref_id: str | None = None,
                     created_by: str | None = None) -> JobRun:
        await self._reject_duplicate(kind, ref_id)      # 命中抛 DuplicateJobError，service 层按 kind 转 202 reused / 409 RUN_BUSY
        job = await self._crud.job_runs.insert(
            kind=kind, ref_id=ref_id, payload=payload,
            status="queued", executor="local", created_by=created_by)
        asyncio.create_task(self._run(job.id))
        return job

    async def _run(self, job_id: str) -> None:
        pending = await self._crud.job_runs.get(job_id)
        lane = self._kind_lanes.get(pending.kind, self._worker_lock)
        async with lane:
            job = await self._crud.job_runs.claim(job_id)   # → running, started_at
            try:
                await HANDLERS[job.kind](job, self._crud, self._bus)
                await self._crud.job_runs.complete(job.id)
            except RunBlocked as e:
                await self._crud.job_runs.fail(job.id, sanitize(str(e)))
                # run 已由 block_run 标为 blocked，不能再标 failed
            except Exception as e:
                await self._crud.job_runs.fail(job.id, sanitize(str(e)))
                if job.kind.startswith("evolution") and job.ref_id:
                    await RunEventRecorder(self._crud, self._bus).record(
                        job.ref_id, "run_failed", stage=job.kind, level="error",
                        message="任务执行失败", job_id=job.id, error=e)
                    await self._crud.runs.fail(job.ref_id, stage=job.kind,
                                               message=sanitize(str(e))[:2000])
                self._bus.publish("job.failed", {"jobId": job.id, "kind": job.kind})
```

- `HANDLERS`：`sync`、`pull`、`evolution_dispatch`（五个 `evolution_*` kind 的统一入口：经 `EngineFactory` 按 run 的 `engine_key` 解析 engine，再按 `job.kind` 分发到阶段方法，见 §5.4）。
- **评测轮询不占 worker**：`service/evolution/eval_poller.py` 独立轻量循环；**退避重试**由 `service/evolution/blocked_sweeper.py` 每 30s 扫描 `blocked` + `next_retry_at`，到点入队 `evolution_retry`。
- `evolution_retry` 的自动退避每次只做 **1 次 push**；手动 `POST /retry` 可立即入队并按正常 3 次立即重试。
- `RunBlocked` 必须与普通失败区分：可重试的外部失败只置 `blocked`；`run_failed` 只用于不可恢复错误。
- 工作区清理：`data/workspaces/{run_id}` 默认保留最近 20 个 run；`app/cli.py clean-workspaces --keep 20` 手动清理；删除前检查无进行中 run。
- 任务体只做编排：更新领域表（`sync_runs` / `evolution_runs`）并发事件；业务规则在 `service/*` 里。

### 6.2 事件总线

```python
class EventBus:
    def __init__(self): self._subs: dict[str, set[asyncio.Queue]] = defaultdict(set)
    async def subscribe(self, topics) -> asyncio.Queue: ...
    def publish(self, event: str, data: dict): ...
```

- 每个 SSE 连接一个 `asyncio.Queue`（容量 100，满则丢最旧并记日志——进度事件可丢，不可阻塞）。
- **run 事件回放以 `evolution_run_events` 为准**：首连用 ticket 的 `lastEventId`，重连用 `Last-Event-ID`，按 `seq > cursor` 查库补发，再转入实时。
- **sync 不接 SSE**：scheduler/manual 只写 `job_runs`，前端轮询 `GET /acquisition/status` / `GET /jobs/{id}`。
- SSE 端点用 `sse-starlette` 的 `EventSourceResponse`，`ping` 间隔读配置。

### 6.3 SSE 端点

```python
@router.get("/events")
async def events(ticket: str, request: Request, last_event_id: str | None = Header(None)):
    grant = ticket_store.consume(ticket)          # 一次性：topics + 初始 cursor
    cursor = int(last_event_id or grant.last_event_id or 0)
    q = await bus.subscribe(grant.topics)

    async def gen():
        # 先回放 DB 事件（仅 run topics），再转入实时
        for ev in await replay_run_events(grant.topics, cursor):
            yield {"id": str(ev.seq), "event": ev.event, "data": json.dumps(ev.data)}
        while True:
            if await request.is_disconnected(): break
            try:
                item = await wait_for(q.get(), timeout=heartbeat)
                yield {"id": str(item.id), "event": item.event, "data": json.dumps(item.data)}
            except TimeoutError:
                yield {"event": "ping", "data": "{}"}    # 心跳（HE_SSE_HEARTBEAT_SECONDS），防代理断流
    return EventSourceResponse(gen())
```

- URL 只接受 `ticket`，**不再接受 `topics` 参数**；topics 由票据绑定。
- ticket 被使用即作废；过期/已用返回 `401 TICKET_INVALID` / `TICKET_EXPIRED`。
- 如果 `cursor` 已超出事件保留范围，先发 `event: reset`，前端重新拉 REST 快照。

## 7. 清单（`service/catalogs`）

- V2 `GET /workspaces/{wid}/catalogs/targets`：读本空间 `evolution_targets`（`enabled=true`），按 `object_type` 分组；配置列表与版本读取分离，单仓库失败不拖垮整页。
- V2 `GET /workspaces/{wid}/catalogs/models`：只从该空间 bad case 投影出的 Session 树聚合 `agents.model`；V2 向导不展示该清单。V1 无前缀端点只作兼容。
- 前端 `staleTime: Infinity`（[03 §7](03-frontend-architecture.md)）：靠显式失效刷新，不靠轮询——targets 配置变更失效 `["ws", wid, "catalogs"]` 与 `["ws", wid, "evolution", "targets"]`，同步完成后失效该空间的 catalogs（模型清单随归一化更新）。

## 8. 身份与鉴权（`service/identity`）

### 8.1 登录流程

```python
@router.post("/auth/login", limiter="10/minute")          # 按 IP 限速防爆破
async def login(body: LoginRequest, db: Database, response: Response):
    user = await repo.get_user_by_username(body.username.lower())
    # 用户不存在时也跑一次同参校验，让两条失败路径耗时相当（防账号枚举）
    passed = hasher.verify(user.password_hash if user else DUMMY_HASH, body.password)
    if not user or not user.is_active or not passed:
        raise Unauthorized("AUTH_INVALID")                 # 不区分"用户不存在"与"密码错"
    access = jwt_sign({"sub": user.id, "role": user.role, "mcp": user.must_change_password},
                      ttl=settings.access_ttl)             # mcp = must-change-password
    refresh = jwt_sign({"sub": user.id, "typ": "refresh", "jti": ulid()}, ttl=settings.refresh_ttl)
    response.set_cookie("refresh_token", refresh, httponly=True, samesite="strict",
                        secure=settings.is_production, max_age=settings.refresh_ttl_seconds, path="/api/auth")
    await repo.touch_last_login(user.id)
    return LoginResponse(accessToken=access, expiresIn=..., user=to_public(user))
```

- **密码校验用 `argon2-cffi` 的 `PasswordHasher`（argon2id）**：`hasher.verify(stored_hash, password)`——**哈希串在前、明文在后**；盐与参数从该 PHC 串里解析。把明文当哈希传入会抛 `InvalidHashError`，两边都是 `str`，类型检查发现不了（`verify_secret` 同样 hash 在前）。
- `DUMMY_HASH` 是启动时对固定串算好的常量哈希，只用于抹平"用户不存在"的耗时差；登录失败一律 `AUTH_INVALID`，不区分用户是否存在，防枚举。
- `to_public(user)` 只含 `{id, username, displayName, role, mustChangePassword}`，`password_hash` 不出服务。
- access token 带 `mcp`（must-change-password）声明，middleware 据此强制改密（§8.2）；改密后前端走一次 `/auth/refresh`，`refresh` 重读用户行并重签该声明，从而拿到 `mcp=false` 的新 token。
- refresh cookie 的 `path=/api/auth`：只在刷新/登出时带回，业务请求不携带（减小暴露面）。
- 登出：删 cookie + 可选把 jti 记入短期黑名单（`auth_revocations` 小表，或首版接受 refresh 自然过期）。

### 8.2 鉴权中间件

```python
PUBLIC_PATHS = {
    "/api/health", "/api/app-config",
    "/api/auth/login", "/api/auth/refresh", "/api/auth/callback",
}
TICKET_PATHS = {"/api/events"}
ALLOWED_WHEN_MUST_CHANGE = {
    "/api/auth/change-password", "/api/auth/logout", "/api/auth/me", "/api/auth/session"
}

async def auth_middleware(request, call_next):
    if request.url.path in PUBLIC_PATHS:
        return await call_next(request)
    if request.url.path in TICKET_PATHS:
        return await call_next(request)                    # 端点自行校验一次性票据
    token = bearer_token(request) or raise Unauthorized("AUTH_REQUIRED")
    try:
        claims = jwt_verify(token)
    except ExpiredSignatureError:
        raise Unauthorized("AUTH_EXPIRED")                 # 前端据此先 refresh 再重试
    if claims.get("mcp") and request.url.path not in ALLOWED_WHEN_MUST_CHANGE:
        raise Forbidden("PASSWORD_CHANGE_REQUIRED")        # 首次登录必须改密，服务端硬卡
    request.state.principal = Principal(user_id=claims["sub"], role=claims["role"])
    return await call_next(request)
```

- **鉴权全部在 middleware**（2026-10-22 决定）：公开 `/api/health`、`/api/app-config`、`/api/auth/login|refresh`，配置 IdP 时加 `/api/auth/callback`；`/api/events` 由端点校验一次性票据；`GET/POST /api/users`、`POST /api/acquisition/sync|pull`、`POST /api/workspaces` 要求全局 `role=admin`；其余业务请求要求登录。`targets` 等空间资源写操作用 `require_workspace_role`，不进入全局 admin middleware。
- **空间角色在依赖层**（V2）：`require_workspace_role(wid, minimum)` 读 `workspace_members`；`users.role=admin` 直通；不可见空间统一 404。角色不进 token，每请求现查（成员变更立即生效）。
- **强制改密也在 middleware**：`mcp` 为 true 的请求只放行改密、登出、`me` 与 `auth/session`，其余 `403 PASSWORD_CHANGE_REQUIRED`；前端守卫只是体验层，越权不依赖它（[08 §4.1](08-frontend-implementation.md)）。
- `RequestContext` = `Principal + request_id`；业务代码只读 context，不解析 header。

### 8.2.1 鉴权接入接缝（V2 预留）

```text
service/identity/
  providers.py        # AuthProvider 协议 + ProviderRegistry（按 HE_AUTH_PROVIDER 选实现）
  password.py         # PasswordProvider：现有 username/password 校验（默认）
  session_bridge.py   # 会话桥：opaque 会话 Cookie（he_session）↔ access/refresh 对
  callback.py         # OIDC 回调编排：state 校验、code 换 token、sub 匹配（email 不参与匹配）
```

```python
class AuthProvider(Protocol):
    """External identity seam: verify credentials and return a mapped user id."""

    async def authenticate(self, credentials: Credentials) -> ProviderIdentity | None: ...
```

- `users` 预置 `auth_provider` 与 `external_subject`，唯一约束为 `(auth_provider, external_subject)`；password 用户默认 provider=`password`，未来接入 Cookie/OIDC 时只回填映射，不新增用户主表。
- `ProviderIdentity` 返回 `{provider, subject, email?}`；bridge 先按唯一键匹配已有用户，匹配不到返回 `403 AUTH_NO_MAPPING`，不自动注册。
- `GET /api/auth/session`：user + workspaces（3 条 SQL，见 §5.15）；`must_change_password=true` 也可调用。
- `GET /api/auth/callback`：未配置 IdP → `501 AUTH_PROVIDER_NOT_CONFIGURED`；`state` 缺失/过期/不匹配 → `400 AUTH_STATE_INVALID`；code 换取失败 → `502 AUTH_PROVIDER_ERROR`；匹配不到 `users` → `403 AUTH_NO_MAPPING`（**不自动建号**）；成功后签发与密码登录相同的一对 token 并 302 回前端。state cookie 使用 `HttpOnly; SameSite=Lax`，业务 refresh cookie 继续 `SameSite=Strict`。
- Cookie provider 模式：浏览器只持 opaque `he_session`，bridge 查服务端 session store 后生成同样的内部 principal/access 契约；现有页面、空间权限与 SSE 票据不改。
- `ProviderRegistry` 在 `main.py` 装配时按 env 选实现；非法组合启动失败（fail fast），不静默退回 password。接入 Cookie/SSO 只改 provider、桥、callback 三处，业务与前端契约不变。
- `/api/auth/callback` 纳入登录限流键（按 IP）。

### 8.3 用户播种与管理

- 首次启动：`users` 表为空且配置了 `HE_ADMIN_USERNAME`/`HE_ADMIN_PASSWORD` → 播种 admin（幂等，已有用户则跳过）；播种时 `hasher.hash(HE_ADMIN_PASSWORD)` 入库并置 `must_change_password=true`，首次登录强制改掉 env 里的初始密码。
- `GET /api/users`（admin）：列出用户；`POST /api/users`（admin）：创建（初始密码由 admin 设置并立即哈希，`must_change_password=true`，用户首次登录必须自行改密——修改密码端点 `POST /api/auth/change-password`）。
- 改密（`POST /api/auth/change-password`）：`hasher.verify(user.password_hash, body.old_password)` 校验旧密码 → `hasher.hash(body.new_password)` 写入 `password_hash`、更新 `password_changed_at`、置 `must_change_password=false`；旧密码错 → `401 AUTH_INVALID`。响应 `204`，前端随后换 token（§8.1）。
- 首版不做注册、找回密码、SSO（V2 的接入接缝见 §8.2.1；`POST /api/users` 禁建 `admin`，全局管理员唯一，`422 ROLE_INVALID`）。

### 8.4 SSE 票据

```python
@router.post("/events/ticket")
async def issue_ticket(body: TicketRequest, principal: Principal = Depends(get_principal)):
    # body: { topics: ["run:evo-..."], lastEventId?: int }
    validate_topics(body.topics, principal)                  # 只允许 run:{rid}；资源存在且当前用户可见该 run 的空间
    ticket = ticket_store.issue(
        user_id=principal.user_id,
        topics=body.topics,
        last_event_id=body.lastEventId,
        ttl=60,
    )                                                        # 一次性、60 秒
    return {"ticket": ticket, "expiresIn": 60, "topics": body.topics}

# GET /api/events?ticket=... → 取出并作废；只按票据内 topics 订阅；
# 首连从 lastEventId 之后回放，重连用浏览器 Last-Event-ID。
```

- 票据存内存（TTL dict，含 topics/cursor）；多实例时换 Redis（同一接口）。
- **不传 jobId**：订阅单位是资源 topic（仅 `run:{rid}`；sync 不提供 SSE topic，见 [05 §4.1](05-api-design.md)）；事件里带 jobId。
- 已完成 run 不发票；前端也不应申请。
- EventSource 重连由浏览器自动带 `Last-Event-ID`；票据过期后前端重新 `POST /events/ticket` 再连。

## 9. 横切实现

| 关注点 | 实现 |
|---|---|
| 校验 | Pydantic 模型 `extra="forbid"`；路径参数用 `Annotated[str, Path(pattern=...)]` 约束 |
| 错误处理 | `register_exception_handlers`：`AppError` 族 → 对应状态码；`RequestValidationError` → 422 统一格式；其余 → 500 + request_id |
| 日志 | 每个请求一条 access log（method/path/status/duration/request_id）；服务层关键动作 info 级 |
| 只读安全 | `trajectory_payloads` 只读（pull 除外）；上游接口按契约只读；禁止把业务数据写回 payload 表 |
| 数据目录 | `HE_DATA_DIR` 必须存在且可写；启动时创建 `data/` 并 `chmod` 仅当前用户（POSIX 上） |
| 数据库 | 只依赖 `Database` 接口与 SQLAlchemy 表达式；SQLite/MySQL 切换只改 env；启动时 `health()` 失败给出明确错误 |
| 性能 | 查询全部 async；轨迹统计在解析期按 agent 累计、组装时汇总，查询只读聚合列；跨写入方的派生值（如问题数）查询时聚合；列表页 SQL 分页（未来） |
| 停机 | `lifespan` 关闭时取消任务、关闭 SSE 队列、`engine.dispose()` |

## 10. 实施顺序（后端内部依赖）

```text
config/errors/Database 接口 + 迁移
  ▼
db/models + db/crud（repository）
  ▼
identity 登录/JWT/票据
  ▼
acquisition 来源/归一化/Agent 会话树组装
  ▼
sessions 列表/会话概览/Agent 会话树 ──► contracts 导出 + 快照
  ▼
bad_cases 查询、上报写入与多归因读取
  ▼
evolution 服务 + 占位聚类 ──► contracts 导出 + 快照
  ▼
job_runs + SSE + sync scheduler
  ▼
catalogs + health + 收尾
```

V2 切片顺序（相对 V1 的增量，前置依赖严格）：

```text
workspaces 表 + require_workspace_role + 空间管理端点      （05 §4.16 / 06 §3.10–3.12 / 07 §5.15 的地基）
  ▼
上报接口（凭据 + 额度） + bad_cases.workspace_id 回填      （05 §4.17）
  ▼
归一化补 tree_index / triggered_at / object_version + 重放（06 §3.3–3.4 / 07 §2.3；必须先于潜在匹配）
  ▼
potential matcher + 预览三段端点                           （07 §5.12 / 05 §4.20）
  ▼
attribution 引擎 + 缓存 + 候选表                           （07 §5.13 / 06 §4.2）
  ▼
prepare 七步重排 + 聚类输入切换                            （06 §9 迁移之后）
  ▼
总览聚合（summary/trend/sources/targets/…）                （05 §4.18 / 06 §7.5）
  ▼
Session 列表最新 10 + total/pendingSessions                （05 §4.18 / 08 §5.2.1）
  ▼
错误详情多归因（分页 + 详情 + 深链）                        （05 §4.19 / 08 §7）
```

建议一个域一个 PR：每个 PR 带路由 + 服务 + 数据访问 + 测试 + OpenAPI 快照更新。

## 11. 测试清单

| 域 | 必测 |
|---|---|
| identity | 登录/刷新/登出、错误密码 401、过期 token、admin 边界、票据一次性；**V2**：`auth/session` 聚合（3 条 SQL、截断）、`/auth/callback` 四类失败码、provider 非法组合启动失败 |
| workspaces | 权限矩阵逐格（全局管理员/空间管理员/成员/只读 × 各端点）；成员规则（授 `space_admin` 403、改 `space_admin` 行 409、最后一个管理员 409）；额度（`=quota` 拒绝、upsert 不计增量、`quota<used` 422）；凭据（轮换后旧 401、跨空间 403、60s 节流）；不可见空间 404 |
| 上报 | 字段边界（17 字段）、幂等 upsert、并发额度、`createdAt` 超未来 422、上报后进入轨迹补齐队列 |
| overview | 口径与手算 SQL 一致；空桶补零、ISO 周跨年；>92 天日粒度降级；`pendingSessions`；对象视角三态与版本口径；索引命中（EXPLAIN 对照） |
| trigger | `triggered_at` 精确比较、缺失回退字典序、双缺失 `unknown`、对象多触发取最早、锚点缺失退化出生点 |
| potential | 默认策略两支并集、custom 5 种合法组合、`sameObjectOnly`、命中原因优先级、关联 Session 只含有触发点的 |
| attribution | 规则引擎四类结论、缓存命中/关闭、并发同键 upsert、`reused_count` 递增、`non_target` 不进簇 |
| evolution | 状态机边界（七 step）、占位聚类确定性、簇与成员落库、step 不可读 404、自动逐轮、终评字段、`/retry` 仅 blocked；engine 工厂 fail fast（未知 `engine_key`）、stages 契约（`ClusterOnlyEngine` 收到 `evolution_advance/apply/finalize/retry` → `ConfigError`；每个引擎 `stages()` 与 `KIND_TO_METHOD` 键一致）、`gateway()` 默认值来自 `run.eval_config`、迭代钩子可用 fake 子类单测 |
| acquisition | 待处理判定（runtime + hash + per-runtime parser_version）、坏行隔离、按 `(runtime_key, root_session_id, agent_id)` 取 payload、子转录挂接、145h 会话、普通 skill 不建 `agents` 行、forked skill 恰好一行且 `skill_name` 正确、整树统计四列与 payload 一致 |
| sync scheduler | 单飞锁：scheduler 与手动并发只产生一个 job；TTL 过期回收；无 pending 不提交；完成后释放 |
| session_families | 4 种排序、状态筛选、根会话 ID 精确查询、整树聚合统计（各 agent 求和）；问题数按会话聚合（无记录=0、上报后列表立即可见） |
| bad_cases | 列表/详情、session 归属 409、`metaData` 原样返回、未分析占位 |
| evolution git | 临时 git 仓库：clone、run 分支、candidate ref、push 重试（3 次立即 + 1/5/15min）、接纳 fast-forward、拒绝删 ref、run 分支不被污染 |
| eval_poller | 到期扫描、每 5min 轮询、completed→apply、failed/timeout→blocked、重启后从 `next_poll_at` 恢复 |
| blocked_sweeper | 只对可重试错误退避；1/5/15min 各一次；3 次后不再自动；`/retry` 手动恢复 |
| jobs | 串行锁、同 kind+ref 去重、重启 interrupted 恢复、job_runs 状态流转、RunBlocked 不误标 run failed |
| events | 订阅、补发、心跳、断线 |
| 数据库 | SQLite 全量通过；`-m mysql` 跑同一套 Repository/同步用例，结果一致 |
| 契约 | OpenAPI 快照、camelCase、错误码、未登录 401 |
