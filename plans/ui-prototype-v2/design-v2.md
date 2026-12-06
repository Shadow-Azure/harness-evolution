# Harness Evolution V2 前端原型设计

> 可点击原型：`harness-evolution.html`。本目录从 `plans/14-15-ui-prototype` 完整拷贝后迭代；V1 文件保留为对照基线。所有数据为打桩样例，不进入生产代码。

## 1. 目标与范围

V2 在 V1 的「Session 错误查看 × 自进化」单页原型上增加四类能力：

1. 多用户登录与角色（唯一全局管理员 + 普通用户，不开放注册）。
2. 多工作空间、成员与空间管理员、bad case 上报额度。
3. 工作空间总览：按 `object_name` / 时间维度看 `self` 与 `discovery`，并支持组合筛选的分页列表与下钻。
4. 把归因从错误详情页移入自进化启动流程；错误详情承载「一个 bad case × 多个进化对象」的归因集合。

V2 不是重做一套设计系统。原型的目标是验证信息架构和交互，因此尽可能复用 V1 的壳层、视觉 token、卡片、表格、流程图和演化详情组件。

## 2. 与 V1 的连续性

### 2.1 直接复用

| V1 资产 | V2 处理 |
|---|---|
| 顶栏、品牌、页签下划线选中态、`--bg/--card/--blue/--purple` 等 token | 原样保留；只在右侧增加工作空间切换器与用户菜单 |
| Session 卡片、状态点、密度条、统计条、家族树 React Flow | 原样保留；列表默认改为最新 10 条，搜索改为回车精确查询 |
| 错误详情左右分栏、执行流、问题描述 / 归因分析双 Tab | 保留布局；左栏由错误卡改为可折叠的 bad case 组，组内增加归因分页列表 |
| 自进化列表 run-card、详情 panel/stepper/cluster/diff/eval/commit | 列表改为紧凑行，详情组件保留；流程步骤改为「选择范围 → Session 关联 → 潜在 bad case → 对象归因 → 聚类与严重度排序 → 迭代 → 终评」 |
| 启动向导 modal、条件摘要条、分页表格 | 保留 modal 结构；新增 Session 关联与潜在策略预览 |
| 进化对象配置 targets 表格与编辑弹窗 | 保留；配置按工作空间隔离 |
| 亮色、13px 正文、圆角 8–12px、低饱和边框、红/橙/紫语义色 | 全部沿用，新增页面不引入第二套色彩 |

### 2.2 V2 新增但仍使用 V1 语言

- 登录页是独立的轻量卡片，左侧说明、右侧账号列表；品牌色和圆角与主应用一致，没有换成深色营销页。账号列表只用于原型演示，生产登录页保留同样的双栏信息层级但只渲染用户名/密码表单，不枚举账号。
- 工作空间总览沿用 V1 的 `statstrip` 数字条、`card panel`、`chip`、`table.rep`、`pager` 语言；图表只用 V1 的蓝/紫两色。
- 空间管理沿用 V1 的 `targets` 表格、`evov/modal` 弹窗、`btn` 与 `badge`；没有另造一套后台框架。
- 新增的权限提示、只读态、空态使用 V1 的 `.waiting` / `.empty` 语气。

### 2.3 迁移表

| V1 | V2 | 迁移动作 |
|---|---|---|
| `I-XXXX-NN` / `R-XXXX-NN` 双 ID | `BC-<空间>-NNN` bad case ID；`AT-…` 归因 ID | 旧深链参数 `issue/report` 仍可解析到对应 bad case；新深链用 `case/at` |
| `?page=session&view=errors&sid=&issue=&dtab=` | `?page=session&view=errors&ws=&sid=&case=&dtab=&at=` | 保留 `sid` 与 `dtab` 语义；新增 `ws` 以明确空间 |
| 错误详情 `ERROR_META` 内嵌唯一归因 | `bad_case_attributions` 集合，按对象版本多条 | 单条旧结论作为迁移数据写入默认对象版本；视图改为集合 |
| 自进化输入「问题报告」 | 自进化输入「时间段内该空间的 bad case + 关联 Session」 | 报告聚类改为归因后聚类；来源表改用归因报告（附 bad case 链接） |
| 全局 `targetConfigs` | 按 `workspace_id` 隔离的 targets | 配置读写都带 workspace 约束 |
| 无空间上下文的 URL | `/workspaces/:workspaceId/*` 等价 query | 旧路由按「用户最近访问且有权限的空间」重定向；解析不到时进入空间选择 |

## 3. 身份与权限

### 3.1 账号模型

- 全局管理员只有一个账号，原型中为 `林澈 / admin@harness.dev`；不提供注册入口。
- 普通用户由管理员创建或由预留的鉴权接入映射；角色为 `user`。
- 空间角色放在 `workspace_members`：`space_admin` / `member` / `viewer`。全局管理员在任意空间拥有管理权限，且可以被加入某个空间成为空间管理员。

### 3.2 权限矩阵

| 能力 | 全局管理员 | 空间管理员 | 成员 | 只读成员 |
|---|---:|---:|---:|---:|
| 创建/删除工作空间、调整初始额度 | ✓ | — | — | — |
| 查看有权限的空间与数据 | ✓ | ✓ | ✓ | ✓ |
| 调整当前空间额度、上报凭据 | ✓ | ✓ | — | — |
| 查看空间归因包、提示词、目录及绑定对象，下载 ZIP | ✓ | ✓ | ✓ | ✓ |
| 上传及删除未绑定的自定义归因包 | ✓ | ✓ | — | — |
| 添加成员、授予成员/只读 | ✓ | ✓ | — | — |
| 任命/撤销空间管理员 | ✓ | — | — | — |
| 配置进化对象、启动自进化 | ✓ | ✓ | — | — |
| 查看 Session、bad case、归因、运行历史 | ✓ | ✓ | ✓ | ✓ |

原型在界面上隐藏无权限入口，同时在 `v2SetPage` / `evWizardOpen` / `startEvolutionFromCase` 做前端护栏；生产必须在服务端按 `workspace_id + user_id` 再校验一次。

### 3.3 鉴权接入预留

登录页和「空间管理 → 鉴权接入」展示了最小接入契约：

```text
GET  /api/auth/session   -> 200 { user, workspaces[], truncated }
POST /api/auth/login     -> body {username, password}；200 {accessToken, expiresIn, user}，
                            并写 refresh_token Cookie（HttpOnly; SameSite=Strict; 14 天）
POST /api/auth/refresh   -> 读取 refresh Cookie，200 {accessToken, expiresIn}
POST /api/auth/logout    -> 204 + 清除 refresh Cookie
GET  /api/auth/callback  -> SSO/OIDC 回调，按 sub/email 匹配用户
```

前端只依赖 `GET /api/auth/session` 的 `user + workspaces` 结构；登录页只渲染用户名/密码表单，不读取用户目录，也不提供演示账号选择。演示账号只存在于原型。用户信息存储、Cookie 刷新、401 重放属于接入层，不进入页面组件。`POST /api/auth/register` 不提供。

## 4. 工作空间

### 4.1 数据与额度

- `workspaces`：`id / name / mark / quota / createdAt / status`。
- `workspace_members`：`workspace_id / user_id / role / joinedAt`，唯一约束防重复。
- `workspace_ingest_credentials`：只存凭据摘要，支持轮换/撤销。
- 额度是 bad case 的累计数量上限，创建时设置、创建后可调整；达到上限时写入返回 `409 QUOTA_EXCEEDED`，不自动丢弃旧数据。

原型中 `ws-harness` / `ws-agent` / `ws-research` 三个空间的 `used` 直接由样例 bad case 计算，避免“额度数字与列表数量不一致”的假数据问题。

### 4.2 上报接口

每个空间生成独立地址：

```text
POST /api/workspaces/{workspaceId}/bad-cases
Authorization: Bearer <workspace credential>
Content-Type: application/json
```

请求体使用 camelCase `BadCaseIngest` 契约：`badCaseId / sessionId / badCaseType / objectName / objectType / title / reason / createdAt` 必填，`objectVersion / badCaseAgentId / triggerLine / metaData / source / sessionSource` 可选。空间身份只从 URL 与服务端凭据解析；body 不接受 `workspaceId` / `workspace_id`，多带会返回 `422`。原型在「上报接入」页展示地址、凭据、额度与请求示例，并支持复制。

### 4.3 空间管理交互

- 全局管理员看到全部空间表：额度使用、空间管理员、成员数、进入/成员/额度操作。
- 空间管理员只看到当前空间的额度与成员，不能创建空间。
- 创建空间时选择初始空间管理员（可多选，包括自己）；一个空间允许多个管理员。
- 成员页可添加成员、改成员/只读；全局管理员可任命空间管理员，空间管理员只能授予管理员以下权限。
- 当前账号不是空间管理员时，提供「把自己设为空间管理员」按钮（对应“管理员可以给自己加为某个空间的管理员”）。

### 4.4 归因 Skill

空间管理提供包资源库。空间管理员可上传含唯一 UTF-8 `SKILL.md` 的 ZIP、下载或删除未绑定的自定义包。所有可读成员都可选择列表中的一项，查看提示词、归档目录和绑定对象。平台内置 `attribute-badcases`，上传者为 `default`。

总览中的对象表单从当前空间选择归因包。保存启用对象的新绑定后，后台分析截至绑定时已上报的 Badcase，每个匹配 Session 逐 case 产出报告。对象列表展示所绑定的 Skill。原型使用演示数据，完整数据流程见[对象绑定归因](../fullstack-design/02-features.md#对象绑定归因)。

## 5. 工作空间总览

### 5.1 指标与筛选

- 顶部 `statstrip`：bad case 总数、自身存在问题、发现前置步骤问题、关联 Session、bad case 上报来源数、额度使用。
- 时间：近 7 / 30 / 90 天或自定义区间；粒度：日 / 周 / 月。选择近 7 天时默认切到日粒度，30/90 天默认周粒度；用户仍可手动改粒度。
- `bad case 上报来源` 多选；不选表示全部，多选表示并集。来源 chip 可逐项移除。
- 图表按时间桶堆叠自身存在问题（蓝）/ 发现前置步骤问题（紫）；下方按来源列出总量与两类占比，并可展开 `bad case 上报来源 × 时间` 明细矩阵。
- 列表筛选独立于图表：时间段、`bad case 上报来源`、`bad_case_type` 都可为空；空值不限制。分页 8 条/页。

### 5.1.1 页面文案

- `self` 展示为「自身存在问题」。
- `discovery` 展示为「发现前置步骤问题」。
- `object_name` 展示为「bad case 上报来源」。
- 内部字段仍保留原名，展示层统一映射。

### 5.2 下钻

点击列表行：

```text
?page=session&view=errors&ws=<ws>&sid=<session>&case=<badCase>&dtab=desc
```

进入当前空间的 Session 错误详情，并选中该 bad case 的「问题描述」Tab。左侧自动展开该 bad case 的归因列表。

### 5.3 双视角：bad case / 进化对象

- 总览标题下方用二级 Tab 切换「bad case 总览」「进化对象总览」，共享空间与时间上下文。
- 布局沿用 bad case 总览：左侧趋势图 + 下方不同进化对象的潜在 bad case 分布，右侧原「空间额度」位置改为分页的进化对象列表，底部仍是潜在 bad case 列表。
- 进化对象总览展示：对象数、关联 Session、潜在 bad case、已分析（是该对象 / 非该对象）、未分析。
- 右侧对象列表保持紧凑，每项只显示对象/版本、关联 Session、潜在 bad case；三种状态的数量与占比统一在图表下方分布中展示。可直接新增、编辑、移除，每页 5 个，超过时分页。
- 已停用的进化对象仍出现在右侧列表末尾，作为独立分组置灰并标注「已停用」；只展示对象/版本与归因 Skill，不进入对象数、图表、分布、详情选择器、筛选与潜在 bad case 列表等任何统计口径。启用、编辑与移除入口保留；点击启用后对象回到正常列表并重新进入统计。
- 新增/编辑进化对象的弹窗中，每个成员行（子进化对象）带独立「名称匹配」开关，默认关闭；关闭时按定义正文摘要匹配，开启时按名称关联并忽略同名不同正文的版本差异。开关按成员保存，不再使用部署级环境变量；类型、名称、子目录与开关同处一行，共享块不变。
- 对象卡的候选规则入口紧贴对象标题、位于成员与统计之前，为整行控件：滑杆图标、「候选规则」标签、状态 chip（默认 / 默认＋自定义 · N 条 / 仅自定义 · N 条）与右侧「调整 →」。入口不再以页脚分隔线呈现，而是作为对象自身配置与标题放在一起；整行可点，悬停与键盘聚焦有反馈。默认中性、默认＋自定义紫、仅自定义蓝；停用对象保留入口并降低 chip 对比度。
- 趋势图支持多选进化对象、时间范围、粒度，以及多选查看信息（是该对象 / 非该对象 / 未分析）。
- 不同进化对象分布按对象聚合潜在 bad case 数量，柱长按最大值归一，显示是该对象/非该对象/未分析三种状态。
- 列表支持进化对象、上报来源、状态、时间段筛选；已分析记录展示归因报告 ID，可点击跳转归因分析。
- 候选规则弹窗的来源规则在选定来源对象后增加「标签」下拉多选：标签取该对象在当前时间窗、当前上报类型下的上报标签（含无标签），默认全选；触发器只占一行，展开后带搜索、全选/清空与逐项取消，列表限高滚动，至少保留一个，切换来源对象或上报类型时重置为新集合的全选。保存后标签写入规则并参与候选匹配；未设置标签等同全部，旧策略无需迁移。右侧「来源已上报的 bad case」按规则标签过滤，原标签筛选行改为只读摘要并提示回到来源规则调整。原型见 [候选来源标签多选证据](evidence/candidate-source-labels/after-candidate-rules.png)，背景见 [#723](https://github.com/Shadow-Azure/harness-evolution/issues/723)。

## 6. Session 错误查看

- 进入页面只请求当前空间最新 10 个 root Session；标题显示「最新 10 / 总数」，不默认拉全量树。
- 搜索框接收 root session ID，回车精确查询（允许 ID 子串）；命中后左侧替换为该结果并选中。
- 清空输入再回车恢复最新 10 个。
- 未命中时左侧与右侧都显示明确的空态，不保留旧选中。
- 选中 Session 后才加载概览与执行流；只保留「打开错误详情」，不再提供「打开时间线」。
- 执行流默认小窗口 lane DAG（日志行区间、`A1/A1.1` 深度、跨 lane 并发、BC marker、全部 lane 展开、缩放/平移）；结构树保留为切换视图。

## 7. 归因进入自进化

### 7.1 流程状态

```text
选择进化对象 + 版本 + bad case 时间段
  → 找出该空间在时间段内上报了 bad case 的 Session
  → 判断对象版本是否在这些 Session 中出现（出现才关联）
  → 对关联 Session 找对象触发点与所有 bad case 触发点
  → 按潜在策略筛选潜在 bad case
  → 对每个潜在 bad case 按每个成员生成成员级归因报告（一个 case 可有多份）
  → 按（成员 × 根因）聚类，不同成员的问题不合并；同一 case 可进入多个成员簇
  → 每个成员簇逐轮生成只改该成员的 patch / 评测 / 接纳
  → 测试集终评
```

原型把 Session 关联与潜在 bad case 拆成向导第 2、3 步：第 2 步只看关联 Session（分页），第 3 步只看潜在 bad case（分页），第 4 步才做归因预览与启动。

运行详情的聚类步骤先按成员分组，再按严重程度降序展示簇卡片；每簇有且只有一个成员标签、标题与聚类问题描述，可折叠，展开后在簇下方列出该成员的来源归因报告（报告 ID、归因问题描述、进化对象/成员、分类、来源 bad case 链接、报告时间），默认展开第一簇。同一 bad case 若同时归因到多个成员，会在多个成员簇里各出现一次，但不与另一成员的结论合并。

### 7.1.1 成员级归因、聚类与 patch

多成员进化对象的三段投影必须使用同一个成员身份：

- **归因**：每个潜在 bad case 对每个相关成员各生成一份报告；报告带成员、分类、结论与独立置信度。第 4 步按 case 分组：每个 case 都有一行统一组头（case ID、case 对象与固定的报告数/失败/无报告 badge），其下是该 case 的报告行；单报告、多报告、失败与无报告共用同一布局，不因归因结果数量改变结构。每份报告占用一行元信息 + 一行全宽描述；描述默认两行，溢出时原位展开；组间实线，组内报告之间虚线；对象级报告仅在无法归属任何成员时兜底。
- **聚类**：聚类键是 `(归因成员, 根因)`，同一 case 的多份成员报告分别进入各自成员的簇；簇卡片只显示一个成员标签，页面按成员分组，不出现同时含两个成员来源的簇。
- **Patch**：每个轮次继承簇的成员，`allowed_paths` 只含该成员子目录，生成的 patch 文件必须落在该成员目录内；commit 主题与「## 问题」写该成员，不写全部成员。

前后原型对照使用同一 demo run `EV-20261109-01`（成员 `deep-research`、`code-review`）、同一 1440×900 视口与同一模拟完成态；截图与 `capture.mjs` 在 [`evidence/member-scope`](evidence/member-scope/)。设计依据见 18 §5.2/§5.4 与 07 §5.5.2/§5.5.4。

### 7.1.1 聚类等待态与零结果

第 5 步在聚类进行中且尚未产出问题簇时，卡片不显示只有一行提示的空态，而是把等待原因、运行进度与预期结果一起说清楚：

- 状态头：运行中显示脉冲与「正在聚类与严重度排序」，暂停显示「聚类已暂停」与继续执行提示；右上角为「进行中 / 暂停中 / 已暂停」徽标。
- 进度：读取 `run.progress` 显示整体进度条与百分比，不伪造聚类子进度。
- 三阶段清单：归因结论已就绪（附条数）→ 按根因聚类（进行中 / 已暂停 / 等待暂停）→ 计算严重度并排序（待聚类完成）。
- 问题簇骨架：两张虚线占位卡示意结果形态，避免等待时只剩空白；暂停时骨架不闪动。
- 底部：说明聚类在后台继续、完成后自动刷新，并提供「查看执行日志」与「刷新」。
- 聚类完成但结果为零时，改为中性的「聚类完成，没有生成问题簇」，说明第 6 步不会进入迭代，并给出回到第 4 步或查看日志的入口；运行失败时显示中断原因入口，不再与等待态混用。

等待态只表达运行事实，不把「尚未生成」写成「没有可聚类的归因结论」；演示入口为 `harness-evolution.html?u=admin&page=evo&demo=clustering`。

实现上，关联表只列对象出现过的 Session；未出现的 Session 只在统计中计为“跳过”，不进入表格。潜在 bad case 默认策略：

```text
(object_name == target.name && bad_case_type == self)
OR (bad_case.trigger_line > object.trigger_line)
```

即「对象自身 self 上报」并集「触发点在对象触发点之后」。自定义策略在默认规则上叠加：

- 是否包含对象自身 self；
- 是否包含触发点在对象之后的 bad case；
- 是否仅纳入同 `object_name`。

策略作为运行快照保存，历史运行详情可解释每个候选的命中原因。

### 7.2 缓存

向导按空间、对象版本和 Badcase 选择最近一次完成的报告，然后按归因 Skill 分组。开启缓存时跳过缺报告的候选。关闭缓存时选择空间中的包重新分析当前候选。单次选择保持对象绑定，后续可复用新产出的报告。

### 7.3 非该对象问题

如果潜在 bad case 无法归因到当前对象（触发时序、输入来源或证据不支持），该对象版本的结论记为「非该对象问题」。它不是“未分析”，也不是对 bad case 的否定；同一 bad case 仍可以归属于其他对象。

### 7.4 启动版本输入与校验

启动向导第 1 步的「版本」是输入优先的组合框，不是只能选的 tag 下拉：

- **建议列表**：当前 target 的 `defaultRef` 与 tag 列表；`defaultRef` 不在 tag 列表时仍以「基线」建议出现。
- **默认值**：`defaultRef`，缺省时取第一个 tag。
- **直接输入**：接受 tag、分支名和 commit SHA；输入值就是提交的 `targetVersion`，不要求命中建议列表。
- **校验时机**：点「下一步：关联 Session」和最终「启动自进化」时执行。先校验 git ref 格式（非空、≤96 字符、无空白/`..`/`@{`/`~^:?*[` 等非法字符，且不以 `-`、`/`、`.` 或 `.lock` 结尾）；失败停在第 1 步并显示字段错误。格式通过后，服务端用 git 判断该 ref 在仓库中是否存在：缓存 mirror 上执行 `git rev-parse --verify <ref>^{commit}`，远端 ref 缺失时先按需刷新 mirror；tag、分支和 commit 都必须解析到 commit。不存在返回 `TARGET_CONTENT_UNRESOLVED`（reason `ref_not_found`）；仓库不可达或超时同样走 `TARGET_CONTENT_UNRESOLVED`（reason `repo_unreachable` / `content_timeout`），都回到第 1 步并显示可操作错误。`REPO_INVALID` 仍是对象配置保存时的校验错误。存在后再读取 `SKILL.md` / `AGENT.md` 并计算 body hash；不得回退到 tag 猜测。
- **身份不变**：版本身份仍是 body hash；tag 只是建议和显示值，不改变匹配与缓存语义。

### 7.4.1 时间段快捷预设

第 1 步的「bad case 时间段」把「近 7 天 / 近 30 天 / 近半年」三个胶囊按钮与开始/结束日期放在同一行；点选后把具体日期写进两个输入框，不提交相对范围：

- **计算口径**：结束日固定为今天（含当天）；近 7 天从今天往前 6 天，近 30 天从今天往前 29 天，近半年从今天往前 6 个自然月（目标月没有对应日时收敛到月末）。起止日期都按闭区间参与过滤。
- **只填值不锁定**：点选后仍可继续修改任一端；当前 `from/to` 命中某个预设时高亮该胶囊，手动改成其他日期后取消高亮，不增加额外的「自定义」按钮。
- **视觉层级**：选中态只用浅蓝底、蓝色文字和描边，不占用主按钮的实心蓝；日期输入框仍是主要编辑面，胶囊只承担快捷填入。说明文字收敛为字段下方一句，空间不足时胶囊换行到日期输入上方。
- **校验与请求不变**：仍走 Step 1 原有的必填与 `from <= to` 校验，再进入 Session 关联；快捷预设不改变请求字段、潜在匹配口径或缓存键。
- **今天取值的边界**：原型数据固定在 `V2_TODAY = 2026-11-10`，原型以该日为「今天」；生产以浏览器当前日期计算。演示日期不是业务默认值，也不写入运行快照。
- **可访问性**：胶囊按钮组使用 `role=group`，当前预设设置 `aria-pressed`；点选只更新输入值与胶囊态，不重建表单，焦点留在原按钮。

### 7.5 预览等待与超时反馈

启动向导的三个 `preview/*` 请求是同步的；第 1 步可能先读目标版本内容（本地 mirror 缓存为空时从远端仓库克隆），再关联 Session。冷缓存或慢网络下这一步最多等到服务端读取上限（当前约 20 秒）后超时，入口不能只把「下一步」置灰。

- **立即反馈**：点击「下一步」后，主按钮立即改成当前阶段文案（如「正在读取目标版本…」）并带 spinner；表单保留但整体置灰，避免用户在等待中改动条件。
- **阶段可见**：表单上方显示只读进度卡，逐项列出本次请求的阶段（第 1 步：读取目标版本 → 关联 Session；第 2 步：筛选潜在 bad case；第 3 步：检查归因缓存），当前阶段高亮并显示已等待秒数。原型演示会把已完成阶段打勾；生产因服务端未上报子阶段，不会出现「已完成」状态。
- **预期管理**：文案写明「通常 2–5 秒；首次读取需要先克隆仓库，服务端单次读取上限约 20 秒，超时会给出重试」，并说明后续命中本地 mirror 会更快。不要用假进度条或倒计时，也不要把超过服务端上限的等待承诺成会成功。
- **超时**：`TARGET_CONTENT_UNRESOLVED`（`content_timeout` / `timeout`）显示在进度卡内：说明服务端读取达到上限、这不是 Session 数据为空，并提供「重试解析」与「返回修改条件」；版本字段保持红色。`repo_unreachable`、`ref_not_found` 等其他 reason 仍保留字段级红字。
- **可取消**：等待中提供「取消等待」，回到原步骤并保留已填条件；服务端请求可能继续，前端丢弃结果。前端不设独立 watchdog，请求因代理或网络挂起时用取消等待退出；只有服务端返回 `content_timeout` / `timeout` 才显示超时卡。
- **可访问性**：等待卡 `role=status`，超时卡 `role=alert`；不把每秒变化的 elapsed 放进 live region（生产对 elapsed 加 `aria-hidden`），避免读屏每秒播报；卡片出现/失败时滚动到可见位置。主按钮 disabled 时仍显示阶段文案。
- **范围**：只有步骤前进的预览套用进度卡；步骤内分页、第 4 步缓存刷新和启动仍用原来的禁用态。

原型用 `wzsim=loading` / `wzsim=timeout` 固定等待与超时状态，便于同一场景截图；正常点击会在 4 秒后自动进入下一步。生产 `LaunchWizard.vue` 已按本节实现：等待卡、阶段按钮、取消等待、超时卡与重试/返回。服务端尚未上报子阶段，所以第 1 步的「读取目标版本」保持进行中、「关联 Session」保持等待，不伪造完成状态；取消只丢弃前端结果，已发出的请求可能继续。

### 7.6 自进化运行列表

运行列表把进行中与历史运行放在同一个列表里，按创建时间倒序，每页 10 条。列表卡头部左侧是标题与说明，右侧是创建时间范围、状态、对象、策略四个筛选项和「重置」；底部右侧是「共 N 条 · 第 X / Y 页」与上一页/下一页。筛选项均可选，组合时取交集；任一筛选变化回到第 1 页，没有命中时显示空态和重置入口。进行中与历史只由状态徽标、状态筛选和创建时间区分，列表本身不分组。

每行分三块：主区依次是标题与状态徽标、对象与范围元信息、进度或终评；右侧固定 344px，首行是开始时间与暂停/继续按钮，其下是 3 列 × 2 行的统计；运行中的进度条占主区第三行。行内信息包括：对象 chip（配置名@版本）、对象数、bad case 时间段、工作空间、潜在策略、缓存开关、关联 Session、bad case、潜在 bad case、可归因、复用归因、已跑轮次、开始时间、阶段与总进度、终评 best/初始/Δ/接纳数。标题单行省略并用 `title` 保留全文；空间、策略与「不复用缓存」用中性的纯文本，只有对象类型与开启的缓存保留 chip。

状态徽标紧贴标题；运行中在列表里只显示「正在执行」，步骤与百分比由进度条文案承担。暂停/继续按钮放在右侧时间行，按钮旁的进度保留说明只出现在详情页头。创建时间筛选按 `run.createdAt` 的自然日闭区间；状态取正在执行（含准备中）、已暂停、已完成、失败；对象按运行快照的成员名匹配，多对象运行命中任一成员；策略取默认/自定义潜在策略。原型用 12 条打桩运行覆盖两页与各筛选组合，生产沿用同一交互，页大小与筛选参数由工作空间运行列表接口 `GET /api/workspaces/{wid}/evolution/runs` 的 `from/to/status/object/policy/page/pageSize` 承接，响应为 `{items,total,page,pageSize,objects}`（详见 05 §3.5 与 08 §8）。前后对照见 [issue #757](https://github.com/Shadow-Azure/harness-evolution/issues/757) 中的截图，截图脚本在同目录 `capture.mjs`。

### 7.7 仅聚类运行详情（五步）

仅聚类是完整自进化的前五步，不是另一套页面：它复用运行详情的页头、目标与输入面板、stepper 与步骤内容，只把 stepper 收为「选择范围 → Session 关联 → 潜在 bad case → 对象归因 → 聚类与严重度」五步，去掉「迭代优化」与「测试集终评」。页头状态徽标显示「仅聚类」，tab 文案为「五步详情」；工作区（分支 / 推送 / 评测）不展示，因为仅聚类不生成 patch、不推送、不评测。

页头下方保留一条紧凑的中性模式说明：「仅聚类分析 · 展示该对象在所选条件下识别出的问题，未执行 patch 生成与评测迭代。」右侧是「以这批问题启动自进化 →」；聚类完成前按钮禁用并提示「聚类完成后可启动完整自进化。」，完成后用同一对象、版本、时间段与策略创建完整 run。运行列表卡为仅聚类运行增加「仅聚类」状态、`第 X/5 步` 进度文案和聚类数统计，完成态写「聚类完成 · N 个簇 · 未执行 patch / 评测迭代」。

第 4 步展示对象归因，第 5 步复用运行详情的 `cluster-waiting`：等待中显示运行进度、三阶段清单与问题簇骨架，完成后再显示簇列表；没有迭代与终评节点。原型入口为 `harness-evolution.html?u=admin&page=evo#/run/EV-20261206-01`，等待态加 `clusterwait=1`，截图脚本在同目录 `evidence/cluster-only-5-step/capture.mjs`。

## 8. 错误详情：一个 bad case × 多条归因

- 左栏从 V1 的错误卡改为可折叠的 bad case 组：
  - 父行：`#no`、bad case ID、标题、object_name、self/discovery、归因数。
  - 展开后：按「进化对象 · 版本」列出归因子项（结论、时间、缓存标记），每页 2 条。
- 点击父行 → 问题描述 Tab；点击归因子项 → 归因分析 Tab，并定位到该条归因。
- 问题描述正文按 Markdown 渲染：段落、列表、行内代码、强调、链接、代码块有层级，单换行保留；禁用原始 HTML、外链加固，Markdown 图片降级为 alt 文本；无 Markdown 语法的纯文本仍是普通段落。
- 右栏保留执行流；选中 bad case 时保留全部并发分支，只高亮对应 BC 和定位线，不过滤其它分支和 lane。
- 归因分析展示：结论（可归因 / 非该对象问题）、分类、对象版本、运行 ID、时间、缓存来源、置信度、策略、对象触发点 vs bad case 触发点、推导过程与结论边界。
- 运行详情第 4 步的对象归因表不再重复「结论 / 分类」，改为：来源 bad case、归因报告 ID、分类、问题现象/描述、结果来源、置信度；归因对象版本保留在第 4 步标题中，不在表格内重复。
- 没有归因的 bad case 显示“尚未归因”，说明归因在自进化流程中生成；有权限的用户可直接以该 bad case 启动自进化。

## 9. 数据与契约边界

建议新增/扩展：

| 表 | 关键字段 |
|---|---|
| `workspaces` | `id, name, mark, quota, status, created_at` |
| `workspace_members` | `workspace_id, user_id, role, joined_at` |
| `workspace_ingest_credentials` | `workspace_id, credential_hash, created_at, revoked_at` |
| `bad_cases` | 现有字段 + `workspace_id`，`object_name`、`bad_case_type`、`trigger_line`、`created_at` 建索引 |
| `bad_case_attributions` | `bad_case_id, object_identity, object_version, conclusion, category, policy_version, model_version, run_id, is_cached, created_at` |
| `evolution_runs` | 现有字段 + `workspace_id, potential_policy, cache_enabled, attribution_snapshot` |
| `evolution_run_candidates` | `run_id, session_id, bad_case_id, object_trigger_line, bad_case_trigger_line, included_reason, cached_attribution_id` |

所有读接口在服务端追加 `workspace_id` 约束；前端 query key 也以 `workspaceId` 开头，切换空间不得复用旧空间缓存。

## 10. 路由与兼容

```text
/workspaces/:workspaceId/overview
/workspaces/:workspaceId/overview?object=...&type=...&from=...&to=...&page=
/workspaces/:workspaceId/sessions
/workspaces/:workspaceId/sessions/:sessionId/errors?badCaseId=...&tab=problem|attribution&attributionId=...
/workspaces/:workspaceId/evolution
/workspaces/:workspaceId/evolution/:runId
/workspaces/:workspaceId/settings/{workspace,members,ingestion,auth}
/workspaces/:workspaceId/admin?tab=attribution-skills
```

迁移期旧 `/sessions/**`、`/evolution/**` 按“用户最近访问且有权限的空间”重定向；解析失败进入空间选择页，不静默选择第一个空间。旧 `issue/report` 深链先解析到 bad case 再重定向；一旦历史数据允许多归属，停止自动猜测。

## 11. 原型验收与边界

- 已验证：登录 / 空间切换 / 总览筛选与分页 / 总览下钻 / 最新 10 条与空态 / 错误详情多归因折叠与分页 / 向导四步与缓存 / 第 5 步聚类等待态与零结果 / 空间创建与额度调整 / 成员添加与角色 / 上报接入 / 鉴权接入。
- 渲染：headless Chrome 1440/1600 宽，无 console error；执行流依赖 CDN 的 React / React Flow。
- 未实现：真实鉴权、持久化、统计聚合 SQL、上报写入事务、归因算法、SSO 回调、跨空间 403/404 的服务端测试。前端权限仅是体验护栏。
