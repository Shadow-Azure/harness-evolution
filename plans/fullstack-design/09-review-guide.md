# 09 · Review 指南与已决问题

> 本文是给维护者 review 用的"对照清单 + 决策清单"：先核对原型有没有被完整覆盖，再按 §2 结论进入排期。
> 前置：[README](README.md)（决策记录）· [02 功能点拆分](02-features.md)（功能明细）。

## 1. 原型 → 功能点 → 设计位置的追溯矩阵

用法：对着原型从左到右看一遍，任何一行"设计位置"为空或对不上，就是需要补的窟窿。

### 1.1 全局

| 原型元素 / 交互 | 功能点 | 设计位置 |
|---|---|---|
| 顶部导览：品牌、两大视图切换、ID 串联网提示 | F1 | [03 §6](03-frontend-architecture.md) · [08 §1](08-frontend-implementation.md) |
| 真实 ID（`badCaseId` / `attributionId` / `clusterId` / `runId`）与点击深链（新窗口、指定 tab/归因） | F2 | [05 §5](05-api-design.md) · [08 §7](08-frontend-implementation.md) |
| 健康检查、空态/加载/失败三态 | F17 | [05 §4.1](05-api-design.md) · [08 §13](08-frontend-implementation.md) |
| 登录页（用户名/密码、错误提示、登录跳转） | F18 | [05 §4.1](05-api-design.md)（auth 端点）· [08 §4](08-frontend-implementation.md) |
| 强制改密页（首登改密、成功后换 token 并放行） | F18 | [05 §4.1](05-api-design.md)（`change-password`）· [08 §4.1](08-frontend-implementation.md) · [07 §8.2](07-backend-implementation.md) |
| 顶栏工作空间切换、当前用户、角色与退出 | F18/F21/F22 | [05 §4.16](05-api-design.md) · [08 §4.2](08-frontend-implementation.md) |
| 轨迹处理状态（`GET /acquisition/status`）与后台定时 | F9 | [05 §4.8](05-api-design.md) · [08 §4.3](08-frontend-implementation.md) |
| 当前实现、V1 与 V2 的差异基线 | F21–F27 | [15 §2–§3](15-v1-v2-gap-analysis.md) |

### 1.2 Session 错误查看

| 原型元素 / 交互 | 功能点 | 设计位置 |
|---|---|---|
| 左栏：标题 + 会话数量 | F3 | [02 §2.1](02-features.md) · [08 §5](08-frontend-implementation.md) |
| 搜索框（root session ID，回车查询；清空后回车恢复最新 10） | F3 | [05 §4.18](05-api-design.md) · [08 §5.2.1](08-frontend-implementation.md) |
| 状态 chips：全部 / 完成 / 有失败 | F3 | [05 §4.2](05-api-design.md)（`status`） |
| 排序下拉：最新 / 用户轮次 / 消息 / 子 agent | F3 | [05 §4.2](05-api-design.md)（`sort`） |
| 会话卡：状态点、标题、时间、repo chip、时长、工具数、子 agent 数、根会话 ID | F3 | [05 §3.1](05-api-design.md)（`SessionListItem`）· [13 §3.3](13-root-session-id.md) |
| 会话卡：5 项统计（用户轮次/消息/工具失败/Skill/问题） | F3 | [05 §3.1](05-api-design.md)（`stats`） |
| 会话卡：失败密度条 + 问题密度条（每百消息，3 满格） | F3 | [06 §7.3](06-database-design.md)（口径）· [08 §5.3](08-frontend-implementation.md)（绘制） |
| 右栏头：状态点 + 标题 + meta（开始时间/根会话 ID/repo/时长/模型/状态徽章） | F4 | [05 §3.1](05-api-design.md) · [13 §3.4](13-root-session-id.md) |
| 右栏 CTA：打开错误详情（原「打开时间线」随 F7 裁撤移除） | F4 | [08 §1](08-frontend-implementation.md) · [08 §5.4](08-frontend-implementation.md) |
| 9 项统计条（用户轮次/消息/工具/失败/子 agent/Skill/Token/失败密度/问题密度） | F4 | [05 §3.1](05-api-design.md) |
| Agent 执行流图：默认 lane DAG（bar=日志行区间、A1/A1.1 深度、跨 lane 并发、BC marker） | F5 | [03 §8.3](03-frontend-architecture.md) · [08 §3](08-frontend-implementation.md) |
| Agent 执行流图：全部 lane 展开，小窗口滚轮缩放 / 拖拽平移 / 适应 / 1:1 | F5 | [08 §3](08-frontend-implementation.md) |
| Agent 执行流图：结构树切换、选中态与深链共享 | F5 | [08 §3](08-frontend-implementation.md) |
| Agent 执行流图：问题卡 `self` / `discovery` 锚定，DAG 高亮 BC 而不裁剪分支 | F5/F8 | [05 §3.2](05-api-design.md)（`events`）· [08 §3.2](08-frontend-implementation.md) |
| 时间线页与 `打开时间线` 入口 | ~~F7~~ | **已裁撤**：V2 不实现时间线；执行流只保留 DAG/结构树 |
| 问题列表：`badCaseId` 截短、reason、状态、上报对象、metaData 事实 chips | F6 | [05 §3.4](05-api-design.md) · [08 §3.4](08-frontend-implementation.md) |
| 问题列表：点击「定位 ↗」→ 画布滚动 + 高亮 + 聚焦 | F6 | [08 §3.4](08-frontend-implementation.md) |
| 问题列表：`badCaseId` 点击新窗口打开问题描述 tab | F2/F6 | [05 §5](05-api-design.md) |
| 时间线页（面包屑/过滤 chips/用户轮次头/提问卡/消息卡/展开折叠/跳转） | ~~F7~~ | **已裁撤（2026-10-22）**：不实现，理由与替代见 [02 §2.1](02-features.md) · [08 §5.4](08-frontend-implementation.md) |
| 错误详情左栏：错误数量、session 标题/根会话 ID、返回 Session | F8 | [08 §7](08-frontend-implementation.md) · [13 §3.1](13-root-session-id.md) |
| 错误详情左栏：可折叠 bad case 组（ID/状态/上报对象/归因数）+ 组内归因子项分页 | F8/F27 | [05 §3.9/§4.19](05-api-design.md) · [08 §7.2](08-frontend-implementation.md) |
| 错误详情右栏头：meta（含根会话 ID）、返回 Session（原「打开时间线」移除） | F8 | [08 §7.1](08-frontend-implementation.md) · [13 §3.2](13-root-session-id.md) |
| 执行流面板：未选时完整；选中时保留全部并发分支并高亮对应 BC/节点，不过滤整棵树 | F8 | [08 §7.2](08-frontend-implementation.md) |
| 双 Tab：问题描述 / 归因分析 | F8 | [08 §7.3](08-frontend-implementation.md) |
| 问题描述：badCaseId、reason、状态 chip、metaData facts、上报对象 | F8 | [05 §3.4](05-api-design.md) |
| 归因：可归因 / 非该对象问题 / 尚未归因 | F8/F27 | [05 §3.9/§4.19](05-api-design.md) · [08 §7.3](08-frontend-implementation.md) |
| 归因：对象·版本、分类、结论说明、推导过程（Markdown）、触发点对照 | F8/F27 | [05 §3.9](05-api-design.md)（`AttributionDetail`） |
| 归因：未归因空态与快捷启动自进化 | F8/F27 | [08 §7.3](08-frontend-implementation.md) |
| 不实现：卡片「查看原始 JSON」overlay（原属时间线卡片） | — | **首版裁剪**，见 §2 问题 Q3 |

### 1.3 自进化

| 原型元素 / 交互 | 功能点 | 设计位置 |
|---|---|---|
| 列表：标题、说明、启动按钮 | F10 | [08 §8](08-frontend-implementation.md) |
| 列表："正在执行"组（脉冲 + 数量）与"历史记录"组 | F10 | [05 §4.10](05-api-design.md)（`running/history`） |
| run 卡：对象 chip、时间窗、策略/缓存 chip、关联 Session/潜在/可归因/复用统计 | F10 | [05 §3.5](05-api-design.md)（`RunCard`） |
| run 卡：进行中进度条 + 阶段文案 + 百分比 | F10 | [05 §3.5](05-api-design.md)（`progress`） |
| run 卡：已完成 best vs 初始 + Δ + 接纳 patch 数 + 有效/无收益徽章 | F10 | 同上（`final`） |
| 列表空态："当前没有正在执行的自进化" | F10 | [08 §8](08-frontend-implementation.md) |
| 向导：四步指示器 | F11 | [08 §9.1](08-frontend-implementation.md) |
| 向导 step1：对象类型分段控件、名称/版本级联、时间段、潜在策略 | F11 | [05 §4.20](05-api-design.md) · [08 §9.2](08-frontend-implementation.md) |
| 向导 step1：提示文案内「配置页」链接 → 进化对象配置页 | F19 | [05 §4.11](05-api-design.md) · [08 §9.2](08-frontend-implementation.md) · [08 §9.5](08-frontend-implementation.md) |
| 配置页：列表/新增/编辑/删除，repoUrl/subDir/defaultRef/validationProjectId/testProjectId/enabled，测试工程合并列 | F19 | [05 §4.11](05-api-design.md) · [08 §9.5](08-frontend-implementation.md) · [14](14-target-project-ids.md) |
| 向导 step1 → step2：Session 关联 | F11 | [05 §4.20](05-api-design.md) |
| 向导 step1：下一步恒可点 + 必填字段级校验（标红 + 框下提示） | F11 | [08 §9.2](08-frontend-implementation.md) |
| 向导 step2：零关联空态（前进禁用） | F11 | [05 §4.20](05-api-design.md) · [08 §9.2](08-frontend-implementation.md) |
| 向导 step3：潜在 bad case 表、命中原因与版本未知标记 | F11 | [05 §4.20](05-api-design.md) · [08 §9.2](08-frontend-implementation.md) |
| 向导 step4：缓存开关、复用/新增/非该对象统计与两个出口 | F11 | [05 §4.20](05-api-design.md) · [08 §9.2](08-frontend-implementation.md) |
| 详情：返回列表、标题、状态徽章、preparing/blocked | F13 | [05 §4.10](05-api-design.md)（`status/blockedStage`） |
| 详情：目标与输入 panel（8 项 kv + 类型分布条 + 图例） | F13 | [05 §3.5](05-api-design.md)（`stats/byAttributeType`） |
| 详情：工作区信息（分支/base commit/路径） | F13 | [05 §3.5](05-api-design.md)（`workspace`）· [08 §10.2](08-frontend-implementation.md) |
| 详情：7 步 stepper、当前查看标注、点击规则（已完成/进行中可点） | F13 | [05 §3.5](05-api-design.md)（`steps[].status/clickable`）· [08 §10.2](08-frontend-implementation.md) |
| 第 1 步：范围、策略与统计 | F13 | [05 §3.6](05-api-design.md)（step 0 `range`） |
| 第 2/3 步：Session 关联表、潜在 bad case 表 | F13 | [05 §3.6](05-api-design.md)（step 1/2） |
| 第 4 步：对象版本归因表与缓存来源 | F13 | [05 §3.6](05-api-design.md)（step 3） |
| 第 5 步：聚类与严重度（顺序/类型/来源数/严重度） | F13 | [05 §3.6](05-api-design.md)（step 4） |
| 第 6 步：迭代卡（patch → push → eval → 决策：接纳 ff / 拒绝删 candidate） | F13 | [05 §3.6](05-api-design.md)（step 5）· [07 §5.6](07-backend-implementation.md) |
| 第 7 步：verdict 横幅、修改点清单、指标对比表 | F13 | [05 §3.6](05-api-design.md)（step 6） |
| 第 7 步：分支名、push 状态、blocked 阶段与重试 | F13 | [05 §4.10](05-api-design.md)（`workspace/pushStatus`）· [08 §10.2](08-frontend-implementation.md) |
| 执行日志：准备/候选/push/eval/阻塞/重试事件时间线、异常详情 | F20 | [05 §4.15](05-api-design.md) · [08 §10.4](08-frontend-implementation.md) |
| 失败/中断：状态徽章、错误摘要、刷新后仍可查 | F20 | [06 §5.7](06-database-design.md) · [08 §10.2](08-frontend-implementation.md) |
| 仅聚类页：banner、目标与输入面板、聚类列表、一键转完整自进化 | F12 | [05 §4.12](05-api-design.md) · [08 §11](08-frontend-implementation.md) |
| 进度实时更新（SSE） | F14 | [04 §7.3](04-backend-architecture.md) · [05 §4.14](05-api-design.md) · [08 §2.6](08-frontend-implementation.md) |
## 2. 已决设计问题（按原讨论顺序）

> 以下结论于 2026-10-24 固化；实现时以本节结论和链接章节为准。

### Q1. UI 控件库与主题（已定）

- **背景**：参考报告用 Element Plus；原型是纯自研亮色样式（CSS 变量令牌）。
- **已定（2026-10-24）**：Element Plus 只用于表单控件、弹窗、日期、分页与消息，布局和业务组件自研，保证与原型视觉一致。
- **范围**：首版只做亮色；令牌结构保留暗色扩展位。

### Q2. 自动逐轮推进（已定）

- **已定（2026-10-23）**：生产 UI 删除按钮；`POST /advance` 端点删除；后台自动逐轮推进。
- 由 `eval_poller` + `blocked_sweeper` + `/retry` 处理评测等待与失败恢复。

### Q3. 「查看原始 JSON」overlay（已定不纳入）

- 原型：overlay 组件挂在时间线卡片上（"查看原始载荷"），时间线裁撤后该入口不复存在。
- **已定（2026-10-24）**：首版不纳入。后续若做诊断证据查看，按 `(sessionId, agentId, lineNo)` 从 `trajectory_payloads.payload` 回读（见 [06 §3.0](06-database-design.md)）；不恢复消息/内容块明细表。

### Q4. 用户与空间权限界面范围（V2 已定）

- 全局身份：`users.role=admin/member`；全局管理员唯一，`POST /users` 禁止创建第二个 admin，不开放注册。
- **空间权限**：全局管理员管理空间与空间管理员；空间管理员管理本空间额度、成员（管理员以下角色）、对象与自进化；成员/只读按能力收口。
- AuthProvider/Cookie/SSO 只替换身份来源，不改变 `auth/session` 的 `user + workspaces` 契约；外部身份按 sub 匹配（email 不参与自动关联），不自动建号。

### Q5. 轨迹归一化的触发方式（已定）

- 现状：后台 scheduler 默认每 60s 处理 pending；`POST /api/acquisition/sync` 仅 admin/运维立即处理，幂等返回已有 jobId。
- **已定（2026-10-24）**：定时 + 单飞锁；无 pending 跳过；手动仅 admin。

### Q6. 上游轨迹查询契约（已定）

- **已定（2026-10-24）**：[05 §10](05-api-design.md) 是本服务定义的客户端契约，`HttpApiSource` 与 mock 契约联调按该契约实现；不把它解释为真实上游已承诺该契约。
- **边界**：真实上游就绪时以其实现为准；主版本不兼容时先评审并适配，不静默放宽校验。

## 3. 评审重点（高风险设计，建议逐条确认）

| # | 风险点 | 为什么重要 | 设计中的对策 |
|---|---|---|---|
| R1 | lane DAG 与结构树双视图 | 原型默认已是 lane DAG，旧 Vue Flow 节点树/折叠/过滤会偏离目标 | DAG 用纯 TS laneModel + transform 画布；Vue Flow 只保留结构树；全部 lane 展开，选中只高亮（[03 §8.3](03-frontend-architecture.md) · [08 §3](08-frontend-implementation.md)） |
| R2 | 多归因关联与缓存 | 1:1 残留会丢失对象版本结论，错误缓存键会跨空间串结果 | `bad_case_analysis` 一对多 + `probe_reports.cache_key` 唯一；迁移与并发 upsert 测试（[06 §4.2](06-database-design.md)） |
| R3 | SSE 与 REST 的一致性 | 事件与查询结果可能短暂不一致 | 事件只做通知/追加；run 事件从 `evolution_run_events` 回放，REST 是事实源（[04 §7.3](04-backend-architecture.md)） |
| R4 | 七步状态机 | 前端推算会与后端漂移 | 状态由后端算，`status/clickable` 直出（[07 §5.1](07-backend-implementation.md)） |
| R5 | 契约生成物 | 手工同步必漂移 | OpenAPI 快照 + `contract:check` CI（[05 §6](05-api-design.md)） |
| R6 | 深链 ID 校验 | 前缀猜 session 会串会话 | 解析后用 `sessionId` 校验，不匹配报 409（[05 §5](05-api-design.md)） |
| R7 | 归一化幂等、runtime 与重放 | 重复处理会脏数据；不同 runtime 的版本不能混比 | `(runtime_key, root_session_id, agent_id)` + payload hash + per-runtime `parser_version`；事务内先删后写（[07 §2.2](07-backend-implementation.md)） |
| R8 | SQLite / MySQL 行为差异 | 本地绿、切库红 | 双库 CI（`-m mysql`）+ SQL 纪律（不用方言语法、索引列 VARCHAR、JSON 不查 SQL），见 [06 §1.1](06-database-design.md) |
| R9 | 上游查询接口不存在 / 契约漂移 | pull 来源一直空着或解析失败 | 契约先行（[05 §10](05-api-design.md)）；脚本 payload 先跑通；上游响应头声明版本，不兼容拒绝启动 |
| R10 | `trajectory_payloads` 结构与预期不一致 | 归一化整批失败 | 单条隔离 + 表名可配 + 结构校验前置；parser 工厂按轨迹 `can_parse` 选择（[07 §2.7](07-backend-implementation.md)） |
| R11 | 占位 patch/评测被误当真实结论 | 演示后被当成产品能力 | 占位逻辑集中在 `service/evolution`，有单测锁定行为；聚类是确定性词法算法，算法版本/阈值随 run 事件落库，不承诺语义等价 |
| R12 | git 操作失败/仓库配置错误 | run 卡住或提交丢失 | 保存配置与启动 run 双重校验；candidate 先 commit、接纳 amend + fast-forward、拒绝删 candidate（run 分支不 reset）；失败标 `failed` 并保留工作区；push 前校验分支命名与 base |
| R13 | push 失败（凭据/远端冲突/网络） | 评测平台拿不到 candidate，流程阻塞 | candidate 推临时 ref；3 次立即 + 1/5/15min 退避；仍失败 run blocked，保留 candidate，`/retry` 恢复；run 分支不回滚 |
| R14 | 执行异常只存在日志/内存，刷新即丢 | 无法定位失败原因 | 所有过程与异常写 `evolution_run_events`；job 边界统一捕获；启动扫描残留 `running` 记 `interrupted` |
| R15 | 异常详情泄露密钥/环境/密码 | 安全风险 | `error.detail` 脱敏（HE_*、token、URL 凭据、`password`/`password_hash`）并截断 8KB；接口只返回脱敏内容；密码与哈希不写任何 payload 列；commit message 同样脱敏且只含 ID（[06 §3.8](06-database-design.md) · [07 §5.8](07-backend-implementation.md)） |
| R16 | 定时与手动同时触发同步 | 重复处理/并发写同一 session | `sync_lock` 单飞 + TTL；手动幂等返回已有 `jobId`；`job_runs` 仅一个活跃 sync |
| R17 | 多 AI agent runtime 接入 | 把新 agent 结构塞进 Claude normalizer 会形成不可维护的 if/else，并混用版本 | `TraceParserFactory.for_trace` + `can_parse` 轨迹选型；`runtime_key` 作为身份/存储键；会话级 parser；per-runtime parser version；未知/歧义选型 fail fast（[07 §2.6](07-backend-implementation.md)） |
| R17 | 评测接口长时间不返回/超时 | 单 worker 被占、页面误以为卡死 | `eval_poller` 每 5min 轮询、`next_poll_at` 落库、超时置 `blocked(eval)`；`/retry` 重新提交 |

## 4. 确认后的下一步

```text
你 review 本文档集
  ▼
按 §2 的 Q1–Q6 结论进入排期
  ▼
重排 roadmap / milestone / issue
  ▼
更新 .agents/flow/ 并跑 verify:flow
  ▼
按 issue 顺序开始实现
```

- milestone 讨论会基于 [02 §4 阶段切分建议](02-features.md) 与现有 roadmap 的 M2/M3/M4 进行重组（例如把"骨架与契约"单独成阶段）；具体草案见 [10 路线图重排草案](10-roadmap-draft.md)。
- 每个里程碑会给出验收标准（对应本文 §1 的追溯矩阵），不写"实现完成"这种无法验证的描述。

## 5. Review checklist（快速勾选用）

- [ ] 功能覆盖：§1 矩阵里没有"未覆盖"的功能（除 Q3 的 overlay）
- [ ] 数据边界：轨迹全局归一化 / bad case 空间上报 / 对象版本归因由自进化 run 写三类归属认可
- [ ] 演示数据：`fixtures` + seed，运行时不打桩的方式认可
- [ ] 技术选型：Vue 3 / Vue Flow / Element Plus / FastAPI / SQLAlchemy 全部认可
- [ ] 契约：OpenAPI 生成 + CI 校验方案认可
- [ ] 数据库：MySQL 主库 + SQLite 测试的 `Database` 双实现与切换方式认可
- [ ] 部署与身份：SaaS 单实例 + JWT/Cookie 会话 + 工作空间隔离 + AuthProvider 接入缝认可
- [ ] 轨迹来源：契约先行（05 §10）+ 第三方写 `trajectory_payloads`、本服务只归一化的方式认可
- [ ] 范围：时间线页面裁撤（F7 不做）、归因进自进化后按归因结果聚类确认
- [ ] 自进化：对象配置（repoUrl/defaultRef/子目录）、candidate 先 push 临时 ref 再评测、接纳 amend+fast-forward、拒绝删 candidate、push 失败 blocked + 1/5/15min 退避
- [ ] 执行日志：过程/异常落库、事件 API、前端日志与失败/中断展示认可
- [ ] SSE：`preparing/running` 页面级订阅、ticket 绑定 topics/cursor、blocked/终态关闭、断线从 DB 回放
- [ ] 自进化执行：准备异步、自动逐轮、评测前 push、candidate ref、blocked + 3 次立即 + 1/5/15min 退避、`/retry`
- [ ] 前端结构：API 按域拆、页面专属组件 co-locate、IconRenderer、node/jsdom 测试配置认可
- [x] 设计问题：Q1–Q6 已有结论
