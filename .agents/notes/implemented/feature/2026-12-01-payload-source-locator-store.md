# Agent Note: 轨迹来源定位符与按需重拉的 PayloadStore

Status: implemented

[English](2026-12-01-payload-source-locator-store.en.md) | 中文

## Problem

数据库只存索引行与原文，`trajectory_payloads.source_type` 只有 `script | http_api`，不记 URL 或文件路径：一旦原文被删，没有任何行能说明"去哪重拉"。三条写路径（本地导入、pull、bad-case 同步）各自知道来源却没有落库；bad-case 路径的来源虽然冻结在 `bad_case_root_sync.source_snapshot`，也只是服务内部状态，不是行级定位符。同时 session-query 的轨迹调用是进程级串行锁，而查询侧已确认可承受并发 5，串行只浪费吞吐。

## Decision

`trajectory_payloads` 新增 `source_locator JSON NULL`，存严格判别联合：`local_file`（绝对路径）/ `trajectory_api`（origin + sessionId + agentId）/ `session_query`（origin + sessionId）/ `report_url`（≤2048 的 `{sessionId}` 模板 + runtime，可携带上报模板自带的短时签名 query `run/exp/sig`）/ `unresolved`。三条写路径各自填 locator；本地导入由 `LocalAgentPayload.source_path` 推导 `local_file`，pull 由 `package_to_payloads` 产出 `trajectory_api`，bad-case 同步按冻结 snapshot 产出 `report_url` 或 `session_query`。`PayloadStore`（`service/acquisition/payload_store.py`）定义 `put`（只算 hash 与行数，不存字节）/ `get` / `get_root`：按 locator 重拉，sha256 与索引行一致则直接返回，不一致则更新索引行的 hash 与行数——`source_records.processed_hash` 随之失配，复用现有重放语义把该 root 送回 pending。`report_url` 4xx/超时回退 `session_query` 并记 `payload.refetch_fallback`；`unresolved` 抛新稳定错误码 `PAYLOAD_LOCATOR_UNRESOLVED`。存量行由幂等回填 `backfill_source_locators` 补齐（http_api 按 `source_snapshot` 推导，script 标 `unresolved`），经全局管理员端点 `POST /api/acquisition/backfill-locators` 触发；应用启动在迁移完成后自动执行同一回填——`HE_SESSION_QUERY_BASE_URL` 能推导出裸 origin 才跑，失败只记 `locator.backfill_failed` warning、不置 `database_start_error`，成功日志保留 `{updated, unresolved, skipped}` 计数（#769）。session-query 的进程级 `asyncio.Lock` 换成实例级 `asyncio.Semaphore(HE_SESSION_QUERY_CONCURRENCY)`，默认 5、范围 1–16。`PayloadStore` 的 report/global 重拉与 root 同步共用 `SnapshotSessionFetcher`：`report` 快照走上报模板，`global` 快照走工厂源；global 源未配置不影响 report 源（#759）。

## Alternatives considered

在 locator 里存 token、Authorization 头被否：定位符进数据库备份与日志，任何凭据落库都会把"可重拉"变成"可泄露"；上游认证始终由客户端在请求时从环境注入。`report_url` 的签名查询串曾被一并拒绝，但平台上报的 `sessionUrlTemplate` 只用 query 里的 `run/exp/sig` 授权（无 header），拒绝它会让所有 report 源同步失败（#749）；现只允许 `report_url` 携带模板自带的短时签名，token/Authorization 字段与 userinfo 仍拒绝。把并发预算做成每调用方各自 5 被否：bad-case 同步与重放共享同一上游，各自 5 实际是翻倍压上游；信号量放在 `HttpSessionQuerySource` 实例上，所有持有该实例的调用方天然共享。「回填只由管理员端点触发」是原决策，被 #769 推翻：生产升级到 0041 后无人调用端点，存量 NULL 行永久停在 `PAYLOAD_LOCATOR_UNRESOLVED`——依赖运维记住一次可选动作的修复路径在真实升级序列里没有发生；启动 tick 复用同一幂等回填、同一守卫与同一组计数日志，可审计性不降级。直接把现有读者切到 `PayloadStore` 被否：那是 #704 的切读动作，本 issue 只加不改，`payload` 列继续双写。

## Consequences

`payload` 列继续写、现有读者零改动；`get` 目前没有生产调用方，属为切读铺路。内容漂移的重拉会改索引行 hash，下次同步把该 root 送回 pending，重放量随上游追加频率自然增长。本地 `local_file` 定位符记录开发机绝对路径，仅限非生产环境有效，服务迁移后即为 `unresolved` 等价物。多实例部署时信号量仍是进程内预算，上游全局限额需跨进程协调，本版按单实例设计。回填对 `session_query_base_url` 未配置的 http_api 行只能写 `unresolved`，配置补齐后需再次触发回填——幂等设计允许直接重跑：回填选择集包含 locator 为 NULL 或 unresolved 的 http_api 行，重跑按当前配置重新推导，已正确推导的行不动。与 issue 措辞的一个偏差：`report_url` 回退实际覆盖 4xx（401/403 除外，直接抛出）、重试耗尽后的 5xx 与超时，不只是"4xx/超时"；5xx 也回退是因为全局源可能仍然可用。`report_url` 的签名 query 随每个 payload 行落库；签名 7 天后过期，过期后按 locator 重拉会 401（`SESSION_SOURCE_UNAUTHORIZED` 不在 report→session_query 回退集合内）；不写行级 locator、回退 root 快照的方案 B 留作后续可选。 `report_url` 重拉只依赖始终构造的 report 客户端；即使 `HE_BAD_CASE_SYNC_PROVIDER` 未配置，report 源仍可产出归因证据；`session_query` 仍按原错误码 `SESSION_QUERY_UNAVAILABLE` 失败。启动回填在 URL 缺失或不可推导为裸 origin 时零改写；URL 漂移会留下旧 origin 的 locator，重跑回填按当前配置重新推导。
