# SKILL/AGENT 统一前缀指纹匹配（分隔符可配置）

[English](bugfix-unified-prefix-fingerprint-matching.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-116
milestone: bugfix
depends:
  - m13-01
  - bugfix-73
  - bugfix-84
priority: P2
status: in-progress
scope:
  - .agents/**
  - apps/api/alembic/**
  - apps/api/app/api/**
  - apps/api/app/config.py
  - apps/api/app/db/**
  - apps/api/app/main.py
  - apps/api/pyproject.toml
  - apps/api/app/service/acquisition/**
  - apps/api/app/service/evolution/**
  - apps/api/app/service/overview/**
  - apps/api/app/utils/definition.py
  - apps/api/tests/**
  - apps/web/src/**
  - packages/contracts/**
  - docs/architecture.md
  - docs/architecture.en.md
  - docs/architecture.i18n.yaml
  - plans/**
  - tests/e2e/**
  - .env.example
  - scripts/**
adr:
  - ../../notes/implemented/architecture/2026-12-05-unified-prefix-fingerprint-matching.md
github:
  number: 820
  url: https://github.com/Shadow-Azure/harness-evolution/issues/820
```

## 背景

问题描述：Claude Code 的 Skill 支持 `$ARGUMENTS` 占位符替换，而当前的对象关联建立在"归一化 body 的 sha256 全等"上——进化对象从仓库读到的是含占位符的模板，轨迹注入正文里占位符已被替换为实参，两侧哈希恒不相等：Session 关联零命中、run 拿不到潜在 bad case；实参每次不同又把同一逻辑版本碎成多个 `object_revision`，总览「覆盖版本」虚高、按版本分布打散。断裂点在三处：目标侧 `TargetContentResolver` 冻结 `digest:<模板哈希>`（占位符字面量参与哈希）；轨迹侧 `claude_code._skill_injection` 落 `definition_hash`/`object_revision = digest:<实例哈希>`（占位符已替换）；匹配用 `_revision_candidates` 的 digest 交集过滤（`potential.py`）。m13-01 的不变量「公开 Skill 正文与 trace definition hash 一致」对该类技能恒为假。

我的诉求（提出人 2026-12-05）：统一整套匹配设计——SKILL/agent 全部走前缀指纹方式。分隔符目前只存在一个（`$ARGUMENTS`），分隔符在 GitHub secrets 中配置、部署流水线时落到 `.env`；对要匹配的 SKILL/agent，取剥掉 frontmatter 后的 body，找到包含分隔符的行直接作为分割行，把 body 切成块；匹配时对这些块的指纹，去轨迹的指纹列表中按行数枚举匹配，得到最终结果——**所有块都成功匹配才认为关联成功**。有分隔符与没有分隔符的情况统一走同一套流程（归一化），且老数据要兼容。

方案讨论演进（2026-12-03 ~ 12-05）：body hash 断裂 → 10 行滑窗哈希 + 位置化验证（否决了集合式存在性匹配的假锚问题）→ 前缀指纹（Rabin–Karp 两层滚动哈希：任意行区间的指纹可由两个前缀值 O(1) 相减得到，以真实技能 `pr-review` 的逐行数值演算复核了同态性质、双段命中与篡改拒配）→ 尾锚定两段方案（#776）→ 本 issue 的**统一块模型**：分隔符可配置、支持多分隔符、无分隔符成员纳入同一流程。配套决策：指纹只作匹配结构，身份与证据仍用 sha256（definition_hash、模板 digest、registry、缓存键不动）；关联统一后匹配器不再有 digest 候选分叉。

## 目标

- 分隔符可配置：新增 `HE_TEMPLATE_SEPARATOR`（默认 `$ARGUMENTS`），GitHub secrets → 流水线 → `.env`；只有目标侧分块使用它，轨迹侧完全不感知——改分隔符不需要重放轨迹、不需要回填。
- SKILL/agent 统一：剥 frontmatter + normalize 后按分隔符行切块，块列表（行数 + 区间指纹）冻结进 run 成员快照；轨迹侧两者同构（skill 来自注入正文、agent 来自 prompt snapshot 正文），同一张前缀指纹表结构。
- 轨迹侧解析为每个 skill/agent 注入计算并持久化行指纹前缀和列表（normalize 后逐行求行指纹再做多项式前缀和），落到 `agent_events.body_fingerprints` 新列。
- 匹配统一为按序块匹配三条规则：块 0 锚定轨迹起点、中间块顺序枚举最早命中、末块锚定轨迹末行；**全部块命中 → 关联成立**；未知跨（分割行 + 实参展开）长度不限。
- 老数据兼容：指纹列表无法从旧哈希推导（单向），靠 parser 版本 bump + `replay_scope=all` 全量重放回填；locator 不可达/缺失的会话永久走名称兜底；历史 run 快照与报告身份不追溯。
- 总览版本桶键 = `(name, digest)`：flagged 成员对齐成功的事件 digest 归一为模板 digest 一桶、失败保留实例 digest；版本行新增 `occurrences`，前端只展示已匹配版本，未匹配并入单一计数显示。
- 双侧文档与设计章节同步；实现 PR 新增 Agent Note（两层算法参数、教义边界）并回填 `adr`。

## 设计依据

- [05 §4.20 自进化预览与启动（V2）](../../../plans/fullstack-design/05-api-design.md#420-自进化预览与启动v2)：目标版本解析、`targetRevision` 冻结与 preview 契约；本 issue 在 resolver 增加分块并在快照中冻结块列表。
- [05 §4.18 总览与空间 Session 列表（V2）](../../../plans/fullstack-design/05-api-design.md#418-总览与空间-session-列表v2)：对象卡版本键与 `byVersion` 契约；本 issue 为版本行增加 `occurrences` 并改 flagged 成员的桶键。
- [06 §7.5 V2 口径](../../../plans/fullstack-design/06-database-design.md#75-v2-口径空间--触发点--潜在--归因三态)：对象出现、触发点与三态口径；本 issue 不改三态，只改 Skill/Agent 事件的关联身份来源。
- [07 §5.12 潜在匹配](../../../plans/fullstack-design/07-backend-implementation.md#512-潜在匹配serviceevolutionpotentialpy)：`PotentialMatcher` 的查询与 revision 过滤位置；块匹配落在同一过滤单点。
- [08 §6 工作空间总览页](../../../plans/fullstack-design/08-frontend-implementation.md#6-工作空间总览页pagesoverviewindexvuev2)：单对象分析卡的版本分布与筛选；本 issue 增加 occurrences 与未匹配计数渲染。
- Agent Note [归因身份改为归一化 body hash 与后处理锚点](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/architecture/2026-11-18-body-hash-attribution-post-process.md)与[成员级名称匹配开关](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/architecture/2026-11-27-member-name-match-switch.md)：内容派生身份教义与 `matchByName` 语义；前缀指纹是内容派生身份的延伸，名称匹配仍只是显式出口。
- 本 issue 取代 #776（两段式前缀指纹方案收敛为统一块模型，agents 与多分隔符纳入、分隔符改为可配置）；算法可行性已用真实技能 `pr-review`、`pr-review-fix` 与虚构多分隔符样例逐行真实计算复核。实现 PR 同步把语义补进 05/06/07/08 与 `docs/architecture`。

## 三种场景示例（逐行真实数值演算）

以下指纹值均为两层算法逐行真实计算：`line_fingerprint` 对单行（含行尾换行）按 LINE_BASE=333331 求 61-bit 行指纹，`prefix[i]` 为前 i 行行指纹序列按 BASE=1000003 的多项式前缀和；任意行区间指纹 = `(prefix[j] − prefix[i]·BASE^(j−i)) mod M`。正文长行截断显示（指纹基于完整行内容），`←` 标出未知跨位置。

### 场景一 · 单分隔符（真实技能 pr-review）

模板 58 行，分隔符在 0-based 第 3 行 → 块 0 = 行 [0, 2)、块 1 = 行 [3, 58)。实参（2 个换行）：`1234` / `fix/auth-retry-loop` / `重点检查超时重试与幂等`，替换后轨迹正文 60 行。

模板（`←` 为分割行）：

```text
  1  # PR 结构化检视
  2  
  3  对 **$ARGUMENTS**（缺省：当前分支对应的 PR）执行以下流程。全程中文。检视文档落 `plans/`（语料之外，无双语 / 预算 / 骨…   ← 分割行（含分隔符）
  4  
  5  ## 核心诉求：通俗易懂、举例说明，辅助用户理解变更
  6  
  7  检视文档的第一使命不是罗列事实，而是让用户**读懂这个 PR 在做什么、为什么这么做**。后续所有步骤、章节、汇报均服务于此：
  8  
  9  - **通俗易懂**：抽象机制配一个生活化比喻（如“传话员 / 插座 / 公告板”这类），术语首次出现给一句白话解释，不堆术语墙
 10  - **举例说明**：论断跟着具体例子走——真实调用链、真实交互场景、真实的“输入 → 输出”；讲“这是什么”之前先讲“你什么时候会碰到它”
 11  - **辅助理解**：分析落在实现思路层面（为什么这么设计、取舍是什么、放弃了什么），不是复述代码；用户读完应能回答三个问题——这个 PR 解决什么问…
 12  
 13  ## 第一步：收集事实（不靠记忆，全部实测）
 14  
 15  1. `gh pr view <N> --json title,body,baseRefName,headRefName,additions,dele…
 16  2. `git diff --name-status <base>...<head>`——逐文件 A/M/D 状态；开头统计“共 X = 新增 A +…
 17  3. PR 描述里的验证声明与人工验收清单原样提取
 18  4. 读 `docs/AGENTS.md` 与 `.agents/notes/README.md`——检视产出的分流规则以它们为准
 19  
 20  ## 第二步：通读关键源码
 21  
 22  - 按变更的核心数据流通读主线文件（入口 → 各层 → 底层壳），行号锚点必须来自实际 Read，不估
 23  - 第三方 / 框架行为主张必须实测：包数据用 `gh api repos/<owner>/<repo>` + `npm view` + tarbal…
 24  - 未读完的文件在导读地图里标 ◻，不假装读过
 25  
 26  ## 第三步：生成检视文档 `plans/yyyy-mm-dd-pr<N>-review.md`
 27  
 28  结构（体例，各节按 PR 实际情况裁剪）：
 29  
 30  - 元信息：检视对象 / owning Note / 实现计划 / 日期
 31  - §0 变更文件树与职责：按架构故事排序，每组标 A/M 计数 + 每文件一行职责，成组文件（双语三件套 / vendor 源码 / 测试）折叠
 32  - §1 一页速览：一句话 + 一个比喻 + 交付块表 + 验证基线
 33  - §2 架构导览：分层小节，论断带 `文件:行号` 锚点；支撑性基础件（注入缝、类型声明、微型工具）也要讲清机制
 34  - §3 数据流走查：一条端到端主线剧本（启动 → 核心交互 → …），每步带锚点
 35  - §4 导读地图：分层文件表，✅ 已通读 / ◻ 待细读，检视过程实时更新
 36  - §5 人工验收清单：从 PR 描述提取，checkbox
 37  - §6 讨论点：每条固定五段——**位置**（file:line）/ **现象** / **问题** / **预判**（初步看法，供拍砖）/ **结…
 38  - §7 分流表：发现 → 定性 → 去处 → 状态（已决的标 ✅ 并写明日期与理由）
 39  - §8 链接：PR / owning Note / 实现计划 / 后续 PR
 40  - §9 文件级代码分析（逐文件累积，体例见下）
 41  
 42  ## §9 单文件体例（变更代码块驱动，用户要靠它理解实现思路）
 43  
 44  1. 职责一句话 + 变更形态（A/M/D；M 的前身用 `git show <base>:<path>` 拉出来对照）
 45  2. 关键依赖解读：第三方包讲清“官方第一方还是社区 / 构建期打包还是运行时加载 / 在本文件干什么”，配一个帮助理解的比喻
 46  3. 变更代码块分析：**旧代码 vs 新代码对照块**，每块讲“这在做什么、为什么这么写”（讲变更，不是复述最终文件）；实现思路总结 ≤ 三行
 47  4. 检视发现：无发现也明说；已知弱点写明根源与接受理由
 48  
 49  ## 检视纪律
 50  
 51  - **不替用户拍板**：讨论点给预判不给结论；已决事项记录日期、理由、实测数据留档（将来重评估的起点）
 52  - **分流口诀**（以 docs/AGENTS.md 为准）：bug → 修复 PR / postmortem；理由与取舍 → 更新 owning …
 53  - **新增依赖类提议**：先过本仓库环境无关硬约束（dep-allowlist 白名单、零 `node:` 引用、构建期可打包、tarball 实测…
 54  - 框架级隐患要指明修法与建议归属阶段；当前无实害的发现如实标注“无实害”，不制造紧迫感
 55  
 56  ## 第四步：汇报
 57  
 58  向用户输出：文档路径 + 最值得先讨论的 2–3 个点（一句话理由）+ 建议下一步（跑人工验收 / 逐条拍板 §6 / 继续钻 §4 的 ◻ 文件）。…
```

轨迹正文（行 3~5 为未知跨；其余行与模板逐行一致，整体右移 3 行）：

```text
  1  # PR 结构化检视
  2  
  3  对 **1234   ← 未知跨（实参展开）
  4  fix/auth-retry-loop   ← 未知跨（实参展开）
  5  重点检查超时重试与幂等**（缺省：当前分支对应的 PR）执行以下流程。全程中文。检视文档落 `plans/`（语料之外，无双语 / 预算 / 骨架门禁…   ← 未知跨（实参展开）
  6  
  7  ## 核心诉求：通俗易懂、举例说明，辅助用户理解变更
  8  
  9  检视文档的第一使命不是罗列事实，而是让用户**读懂这个 PR 在做什么、为什么这么做**。后续所有步骤、章节、汇报均服务于此：
 10  
 11  - **通俗易懂**：抽象机制配一个生活化比喻（如“传话员 / 插座 / 公告板”这类），术语首次出现给一句白话解释，不堆术语墙
 12  - **举例说明**：论断跟着具体例子走——真实调用链、真实交互场景、真实的“输入 → 输出”；讲“这是什么”之前先讲“你什么时候会碰到它”
 13  - **辅助理解**：分析落在实现思路层面（为什么这么设计、取舍是什么、放弃了什么），不是复述代码；用户读完应能回答三个问题——这个 PR 解决什么问…
 14  
 15  ## 第一步：收集事实（不靠记忆，全部实测）
 16  
 17  1. `gh pr view <N> --json title,body,baseRefName,headRefName,additions,dele…
 18  2. `git diff --name-status <base>...<head>`——逐文件 A/M/D 状态；开头统计“共 X = 新增 A +…
 19  3. PR 描述里的验证声明与人工验收清单原样提取
 20  4. 读 `docs/AGENTS.md` 与 `.agents/notes/README.md`——检视产出的分流规则以它们为准
 21  
 22  ## 第二步：通读关键源码
 23  
 24  - 按变更的核心数据流通读主线文件（入口 → 各层 → 底层壳），行号锚点必须来自实际 Read，不估
 25  - 第三方 / 框架行为主张必须实测：包数据用 `gh api repos/<owner>/<repo>` + `npm view` + tarbal…
 26  - 未读完的文件在导读地图里标 ◻，不假装读过
 27  
 28  ## 第三步：生成检视文档 `plans/yyyy-mm-dd-pr<N>-review.md`
 29  
 30  结构（体例，各节按 PR 实际情况裁剪）：
 31  
 32  - 元信息：检视对象 / owning Note / 实现计划 / 日期
 33  - §0 变更文件树与职责：按架构故事排序，每组标 A/M 计数 + 每文件一行职责，成组文件（双语三件套 / vendor 源码 / 测试）折叠
 34  - §1 一页速览：一句话 + 一个比喻 + 交付块表 + 验证基线
 35  - §2 架构导览：分层小节，论断带 `文件:行号` 锚点；支撑性基础件（注入缝、类型声明、微型工具）也要讲清机制
 36  - §3 数据流走查：一条端到端主线剧本（启动 → 核心交互 → …），每步带锚点
 37  - §4 导读地图：分层文件表，✅ 已通读 / ◻ 待细读，检视过程实时更新
 38  - §5 人工验收清单：从 PR 描述提取，checkbox
 39  - §6 讨论点：每条固定五段——**位置**（file:line）/ **现象** / **问题** / **预判**（初步看法，供拍砖）/ **结…
 40  - §7 分流表：发现 → 定性 → 去处 → 状态（已决的标 ✅ 并写明日期与理由）
 41  - §8 链接：PR / owning Note / 实现计划 / 后续 PR
 42  - §9 文件级代码分析（逐文件累积，体例见下）
 43  
 44  ## §9 单文件体例（变更代码块驱动，用户要靠它理解实现思路）
 45  
 46  1. 职责一句话 + 变更形态（A/M/D；M 的前身用 `git show <base>:<path>` 拉出来对照）
 47  2. 关键依赖解读：第三方包讲清“官方第一方还是社区 / 构建期打包还是运行时加载 / 在本文件干什么”，配一个帮助理解的比喻
 48  3. 变更代码块分析：**旧代码 vs 新代码对照块**，每块讲“这在做什么、为什么这么写”（讲变更，不是复述最终文件）；实现思路总结 ≤ 三行
 49  4. 检视发现：无发现也明说；已知弱点写明根源与接受理由
 50  
 51  ## 检视纪律
 52  
 53  - **不替用户拍板**：讨论点给预判不给结论；已决事项记录日期、理由、实测数据留档（将来重评估的起点）
 54  - **分流口诀**（以 docs/AGENTS.md 为准）：bug → 修复 PR / postmortem；理由与取舍 → 更新 owning …
 55  - **新增依赖类提议**：先过本仓库环境无关硬约束（dep-allowlist 白名单、零 `node:` 引用、构建期可打包、tarball 实测…
 56  - 框架级隐患要指明修法与建议归属阶段；当前无实害的发现如实标注“无实害”，不制造紧迫感
 57  
 58  ## 第四步：汇报
 59  
 60  向用户输出：文档路径 + 最值得先讨论的 2–3 个点（一句话理由）+ 建议下一步（跑人工验收 / 逐条拍板 §6 / 继续钻 §4 的 ◻ 文件）。…
```

匹配演算：

1. 块 0 锚头：`prefix_T[2] = 1e6956cae581bd4c` = 冻结前缀段指纹 `1e6956cae581bd4c` → 相等 ✓；
2. 块 1 尾锚定：起点唯一 `i = 60 − 55 = 5`，`range_T(5, 60) = 17348cb6fe40a240` = 冻结后缀段指纹 `17348cb6fe40a240` → 相等 ✓；
3. 全部块命中 → **关联成立**；未知跨 = 轨迹行 [2, 5)，3 行，长度不限。

该事件的前缀指纹列表（60 个有效值，即落库的 `body_fingerprints`）：

| 行号 i | prefix[i] | 第 i 行内容（截断） |
|---:|---|---|
| 1 | 0027a3fbe6098c74 | # PR 结构化检视 |
| 2 | 1e6956cae581bd4c |  |
| 3 | 15357e534a55c7d7 | 对 **1234 |
| 4 | 1334671fcceec60a | fix/auth-retry-loop |
| 5 | 016716b68d81bf66 | 重点检查超时重试与幂等**（缺省：当前分支对应的 PR）执行以下流程。全程中文。检视文档落… |
| 6 | 06884cdcb3480ef6 |  |
| 7 | 0ffe4e29db816a57 | ## 核心诉求：通俗易懂、举例说明，辅助用户理解变更 |
| 8 | 14291c210b69e321 |  |
| 9 | 04ddd648d7bb3e04 | 检视文档的第一使命不是罗列事实，而是让用户**读懂这个 PR 在做什么、为什么这么做**。… |
| 10 | 059280a75e3c9526 |  |
| 11 | 029c8c6e4551dfd9 | - **通俗易懂**：抽象机制配一个生活化比喻（如“传话员 / 插座 / 公告板”这类），… |
| 12 | 0a2ba113019a9d41 | - **举例说明**：论断跟着具体例子走——真实调用链、真实交互场景、真实的“输入 → 输… |
| 13 | 0e436bda059037a6 | - **辅助理解**：分析落在实现思路层面（为什么这么设计、取舍是什么、放弃了什么），不是… |
| 14 | 0f39c2f1e5d8299f |  |
| 15 | 006e0ff837293197 | ## 第一步：收集事实（不靠记忆，全部实测） |
| 16 | 0c776798f66a1d0a |  |
| 17 | 146c8b2ec3d6e0fe | 1. `gh pr view <N> --json title,body,baseRefN… |
| 18 | 0701dab14b8d0bfb | 2. `git diff --name-status <base>...<head>`——… |
| 19 | 07117dea28290601 | 3. PR 描述里的验证声明与人工验收清单原样提取 |
| 20 | 0077eb1f0435a87a | 4. 读 `docs/AGENTS.md` 与 `.agents/notes/README… |
| 21 | 10d1c758cea0c526 |  |
| 22 | 004ed0659814da74 | ## 第二步：通读关键源码 |
| 23 | 1c4ea504fa9339fa |  |
| 24 | 15ace06116bea2dd | - 按变更的核心数据流通读主线文件（入口 → 各层 → 底层壳），行号锚点必须来自实际 R… |
| 25 | 0473efc4d2464a35 | - 第三方 / 框架行为主张必须实测：包数据用 `gh api repos/<owner>… |
| 26 | 170c9a2fc46b7fd3 | - 未读完的文件在导读地图里标 ◻，不假装读过 |
| 27 | 10d92d709c7ed7e5 |  |
| 28 | 0f96429c011af2e7 | ## 第三步：生成检视文档 `plans/yyyy-mm-dd-pr<N>-review.… |
| 29 | 18a3b7b1783d8f34 |  |
| 30 | 0a19c1be7a5128fa | 结构（体例，各节按 PR 实际情况裁剪）： |
| 31 | 02d9fb245678fe75 |  |
| 32 | 0cc7fcc7483e1019 | - 元信息：检视对象 / owning Note / 实现计划 / 日期 |
| 33 | 0e9a6e70a373fbc4 | - §0 变更文件树与职责：按架构故事排序，每组标 A/M 计数 + 每文件一行职责，成组… |
| 34 | 11edc601ac97704f | - §1 一页速览：一句话 + 一个比喻 + 交付块表 + 验证基线 |
| 35 | 06bc61ce12020992 | - §2 架构导览：分层小节，论断带 `文件:行号` 锚点；支撑性基础件（注入缝、类型声明… |
| 36 | 0809dd689d794a0c | - §3 数据流走查：一条端到端主线剧本（启动 → 核心交互 → …），每步带锚点 |
| 37 | 1a407e3ffe529eab | - §4 导读地图：分层文件表，✅ 已通读 / ◻ 待细读，检视过程实时更新 |
| 38 | 1eedba6b6ac8764f | - §5 人工验收清单：从 PR 描述提取，checkbox |
| 39 | 12b7a34a95dafc3c | - §6 讨论点：每条固定五段——**位置**（file:line）/ **现象** / … |
| 40 | 010917a3dba5f72d | - §7 分流表：发现 → 定性 → 去处 → 状态（已决的标 ✅ 并写明日期与理由） |
| 41 | 08dc5fc6dad3f1c3 | - §8 链接：PR / owning Note / 实现计划 / 后续 PR |
| 42 | 11face76dd0d9512 | - §9 文件级代码分析（逐文件累积，体例见下） |
| 43 | 16d5a1e517133a8b |  |
| 44 | 1ffddbfcff80f948 | ## §9 单文件体例（变更代码块驱动，用户要靠它理解实现思路） |
| 45 | 15fac5a4ba4d0f1f |  |
| 46 | 15548adef9c3d65e | 1. 职责一句话 + 变更形态（A/M/D；M 的前身用 `git show <base>… |
| 47 | 18ecb98e3fe502f1 | 2. 关键依赖解读：第三方包讲清“官方第一方还是社区 / 构建期打包还是运行时加载 / 在… |
| 48 | 0d5ecdd5ad2cd2d2 | 3. 变更代码块分析：**旧代码 vs 新代码对照块**，每块讲“这在做什么、为什么这么写… |
| 49 | 08007117cd971ef6 | 4. 检视发现：无发现也明说；已知弱点写明根源与接受理由 |
| 50 | 15aac81694f65732 |  |
| 51 | 0b7ebcce8d877582 | ## 检视纪律 |
| 52 | 1ef2f57bd962c045 |  |
| 53 | 0e3cb538f39260cf | - **不替用户拍板**：讨论点给预判不给结论；已决事项记录日期、理由、实测数据留档（将来… |
| 54 | 1fc7eb95c06ce917 | - **分流口诀**（以 docs/AGENTS.md 为准）：bug → 修复 PR /… |
| 55 | 0796ca9777fd0d0a | - **新增依赖类提议**：先过本仓库环境无关硬约束（dep-allowlist 白名单、… |
| 56 | 040bbcb91168724e | - 框架级隐患要指明修法与建议归属阶段；当前无实害的发现如实标注“无实害”，不制造紧迫感 |
| 57 | 0492200b2e61f455 |  |
| 58 | 188b43adb38d3915 | ## 第四步：汇报 |
| 59 | 0b130406bef40ea3 |  |
| 60 | 0d3bf005870cbc3f | 向用户输出：文档路径 + 最值得先讨论的 2–3 个点（一句话理由）+ 建议下一步（跑人工… |

### 场景二 · 无分隔符（真实技能 pr-review-fix）

正文 1 行（无分隔符 → 单块 = 整个 body，指纹 `04b0d7f5116f9204`）。无实参调用时轨迹正文与模板一致（1 行），块 0 既锚头又锚尾：`range_T(0, 1) = 04b0d7f5116f9204` = 块指纹 → **命中 ✓**。单块头尾双锚在语义上等价于旧的 sha256 精确匹配——无分隔符成员由此纳入统一流程。

```text
  1  使用subagent修改当前PR中还未修复的检视意见。对于每个检视意见。先调用subagent分析检视意见说的是否有道理。如果有问题，提问和我进行讨论…   ← 单块 = 整个 body
```

### 场景三 · 多分隔符（虚构 release-checklist，13 行，2 个分隔符）

分隔符行（0-based）：[2, 6] → 切 3 块：块 0 = 行 [0, 2) 指纹 `0dd137dd7f486165`, 块 1 = 行 [3, 6) 指纹 `0b915dcbffacd170`, 块 2 = 行 [7, 13) 指纹 `0609b52a1f129830`。两处分隔符各替换为多行实参（`v2.4.0` / `rc.1` 与 `变更日志补充` / `迁移说明待补`）后轨迹正文 15 行。

模板（`←` 为分割行）：

```text
  1  # 发布前检查清单
  2  
  3  对版本 **$ARGUMENTS** 执行发布前检查。逐项确认并在结束时输出结论。   ← 分割行（含分隔符）
  4  
  5  ## 检查项
  6  
  7  - 变更日志已更新，且包含 $ARGUMENTS 相关条目   ← 分割行（含分隔符）
  8  - 测试全部通过（验证 / 测试两套工程）
  9  - 归因报告无未处理讨论点
 10  
 11  ## 输出
 12  
 13  结论写入发布工单，并 @ 值班 reviewers。
```

轨迹正文（行 3~4 与 7~8 为两个未知跨）：

```text
  1  # 发布前检查清单
  2  
  3  对版本 **v2.4.0   ← 未知跨 1
  4  rc.1** 执行发布前检查。逐项确认并在结束时输出结论。   ← 未知跨 1
  5  
  6  ## 检查项
  7     ← 未知跨 2
  8  - 变更日志已更新，且包含 变更日志补充   ← 未知跨 2
  9  迁移说明待补 相关条目
 10  - 测试全部通过（验证 / 测试两套工程）
 11  - 归因报告无未处理讨论点
 12  
 13  ## 输出
 14  
 15  结论写入发布工单，并 @ 值班 reviewers。
```

匹配演算：

1. 块 0 锚头：`range_T(0, 2) = 0dd137dd7f486165` = 块指纹 `0dd137dd7f486165` → 相等 ✓，cursor = 2；
2. 块 1 按行数枚举（3 行块，cursor 从 2 起，取最早命中）：

| 候选起点 i | range_T(i, i+3) | 结果 |
|---:|---|---|
| 2 | 1a4af85cab241770 | ✗ |
| 3 | 0d1a718475b6acca | ✗ |
| 4 | 0b915dcbffacd170 | 命中 ✓ |
| 5 | 1a0516a7353098f1 | ✗ |
| 6 | 1b047f684e7f6497 | ✗ |
| 7 | 072db5e6305b92dd | ✗ |
| 8 | 09699c24e977ebac | ✗ |
| 9 | 180223e79d114010 | ✗ |
| 10 | 119d3d105f1c3a69 | ✗ |
| 11 | 1f93e3ec0dcb620f | ✗ |
| 12 | 10fc17d659e32a96 | ✗ |

   最早命中 i = 4 → cursor = 7；
3. 块 2 尾锚定：起点唯一 `i = 15 − 6 = 9`，`range_T(9, 15) = 0609b52a1f129830` = 块指纹 → 相等 ✓；
4. 全部 3 块按序命中 → **关联成立**；两个未知跨 = 行 [2, 4) 与 [7, 9)，长度不限。

该事件的前缀指纹列表（15 个有效值）：

| 行号 i | prefix[i] | 第 i 行内容（截断） |
|---:|---|---|
| 1 | 0d2f8c47ccafd6ec | # 发布前检查清单 |
| 2 | 0dd137dd7f486165 |  |
| 3 | 0bacddd0100a9a8f | 对版本 **v2.4.0 |
| 4 | 0dff699746e979d9 | rc.1** 执行发布前检查。逐项确认并在结束时输出结论。 |
| 5 | 12eeca8de442828a |  |
| 6 | 1255a4ec38c237d2 | ## 检查项 |
| 7 | 0ac663d6328f7e1c |  |
| 8 | 15d4bc98712341be | - 变更日志已更新，且包含 变更日志补充 |
| 9 | 1485ee8ebda774bd | 迁移说明待补 相关条目 |
| 10 | 00bdadd5ea40009b | - 测试全部通过（验证 / 测试两套工程） |
| 11 | 0569a7de096a972e | - 归因报告无未处理讨论点 |
| 12 | 1df0bac8cd9401cf |  |
| 13 | 0a80dabc115fd2af | ## 输出 |
| 14 | 0922c05098ab43fd |  |
| 15 | 1add49f203a974f1 | 结论写入发布工单，并 @ 值班 reviewers。 |

## 原型对照（修改前 / 修改后）

同一原型（`plans/ui-prototype-v2/harness-evolution.html`）、同一演示身份与工作空间（`?u=admin&ws=ws-harness`）、1440×900 视口、浅色主题。演示数据为打桩样例：单分隔符成员 report-writer 的 5 个版本（模板指纹桶出现 14 次、实例指纹出现 2 次以及 3 个出现 1 次的单次版本）。

| 修改前（当前原型：版本行逐条罗列指纹，无未匹配统计） | 修改后（本 issue：行标签显示分支名/tag + ×occ，分布区末尾「未匹配 N 个版本」计数行，覆盖版本格附未匹配小字） |
| --- | --- |
| [![修改前：5 个版本行逐条罗列](https://github.com/Shadow-Azure/harness-evolution/releases/download/unified-fingerprint-evidence-20261205/before-card.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/unified-fingerprint-evidence-20261205/before-card.png) | [![修改后：已匹配版本逐条展示，未匹配并入单一计数](https://github.com/Shadow-Azure/harness-evolution/releases/download/unified-fingerprint-evidence-20261205/after-card.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/unified-fingerprint-evidence-20261205/after-card.png) |

启动向导第 1 步同步增加分隔符提示（检测到分隔符 → 说明启用前缀指纹关联与名称匹配建议；修改前无此提示）：

| 修改前（无分隔符提示） | 修改后（分隔符提示） |
| --- | --- |
| [![修改前：向导无分隔符提示](https://github.com/Shadow-Azure/harness-evolution/releases/download/unified-fingerprint-evidence-20261205/before-wizard.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/unified-fingerprint-evidence-20261205/before-wizard.png) | [![修改后：向导显示分隔符提示](https://github.com/Shadow-Azure/harness-evolution/releases/download/unified-fingerprint-evidence-20261205/after-wizard.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/unified-fingerprint-evidence-20261205/after-wizard.png) |

原型对应改动：目标分析卡的版本分布只渲染已匹配版本——行标签显示匹配的分支名/tag 并带 `×occ`（指纹哈希不展示，仅内部比对）；未匹配实例指纹不单独成行，在分布区末尾以「未匹配 N 个版本」计数行呈现（「覆盖版本」统计格显示已匹配数并附「未匹配 N」小字，脚注注明未通过指纹对齐）；启动向导第 1 步对含分隔符成员渲染 info callout 提示（图标 + 标题 + 一行描述）。截图由 `plans/ui-prototype-v2/evidence/unified-fingerprint/capture.mjs` 捕获（实现 PR 一并提交该脚本与截图）。

## 实现内容

### 分隔符配置

- `apps/api/app/config.py` 新增 `template_separator`（默认 `$ARGUMENTS`），`.env.example` 登记 `HE_TEMPLATE_SEPARATOR`；GitHub secrets → 流水线 → `.env` 注入。
- 只有目标侧分块使用分隔符；轨迹侧解析不感知 → 修改分隔符不触发重放、不影响已回填数据，只影响之后的 launch 冻结结构。

### 轨迹侧解析（skill/agent 统一前缀表）

- `apps/api/app/utils/definition.py` 新增两层指纹 helper：`line_fingerprint(line)`（单行含行尾换行，LINE_BASE=333331，61-bit）与 `body_fingerprints(lines)`（行指纹序列按 BASE=1000003 做多项式前缀和，返回 `prefix[0..L]`）。行区间指纹 = `(prefix[j] − prefix[i]·BASE^(j−i)) mod M`，O(1)。
- skill 注入（`_skill_injection`）与 agent 定义（prompt snapshot 正文）统一计算前缀列表，经证据传递后落 `agent_events.body_fingerprints`（JSON，61-bit hex）新列；只落哈希不落正文。
- 实现要点（演算中踩过的坑）：前缀和必须以**行**为单位推进——字节级前缀和配行数指数会算错区间指纹；两层结构保证行数即指数。
- Alembic 迁移；parser 版本 bump 并将 claude_code 的 `replay_scope` 提为 `all`，重放补齐存量根；超预算按 workspace 分批（复用 bugfix-84 有界重放机制）。

### 目标侧：分割行分块与冻结

- `TargetContentResolver` 解析 SKILL.md/AGENT.md 后按 `HE_TEMPLATE_SEPARATOR` 找分割行 → 切块（含分隔符的整行并入相邻未知跨，不形成块；相邻分割行产生的空块跳过并记诊断）→ 块列表 `{lineCount, fingerprint}[]` 冻结进 run 成员快照（不含正文、不含模板总行数）。
- 向导 preview API 对含分隔符的成员返回提示字段（检测到分隔符、退化风险、名称匹配建议），不自动改成员开关。

### 匹配层：按序块匹配（统一路径）

- `associated_sessions_from` 的同一过滤单点改为按序块匹配，删除 digest 候选集合分叉（sha256 整体等值可保留为无分隔符成员的实现短路，语义等价）：
  - 块 0 锚头：`range_T(0, c₀) == fp₀`（要求轨迹行数 ≥ c₀）；
  - 中间块 k：在 `[cursor, L′ − 剩余]` 内枚举 i，`range_T(i, i+cₖ) == fpₖ` 取最早命中，`cursor = i + cₖ`；
  - 末块锚尾：`i = L′ − cₙ`（唯一候选），`range_T(i, L′) == fpₙ`；
  - 全部块命中 → 关联成立；任一块找不到 → 该事件不参与关联。
- 退化语义：指纹缺失（旧数据未回填）、空块导致锚缺失、或对齐失败时，成员 `matchByName` 开启则落名称匹配分支，未开启则不参与关联；降级原因进诊断字段。
- 总览版本桶键 = `(name, digest)`：flagged 成员对齐成功的事件 digest 记为模板 digest，失败保留实例 digest；版本行契约新增 `occurrences`（事件出现次数）。

### 前端：版本统计只计已匹配版本

- `TargetDetailCard.vue` 的版本分布只渲染已匹配版本（对齐成功 → 模板 digest 桶），行标签显示匹配的分支名/tag 并带 `×occ`（指纹哈希不在界面展示，仅用于内部比对）；未匹配的实例指纹不单独成行，在分布区末尾以「未匹配 N 个版本」计数行呈现——「覆盖版本」统计格显示已匹配版本数并附「未匹配 N」小字，脚注注明「未匹配 N 个实例指纹（未通过指纹对齐）」；版本筛选下拉保持全量。向导提示按契约字段渲染 info callout（图标 + 标题 + 一行描述）。

### 契约与文档

- `packages/contracts`、OpenAPI 与生成类型随 `occurrences`、提示字段更新；`docs/architecture` 双语补指纹匹配语义并 `pnpm record:i18n`；05/06/07/08 章节补小节；实现 PR 新增 Agent Note（两层算法参数、教义边界）并回填 `adr`。

## 老数据兼容性与升级

兼容总则：存量数据不做破坏性迁移；升级后所有成员（含无分隔符）统一走块匹配；旧事件指纹缺失时先走降级语义（只漏配、不错配），replay 按 locator 尽力回填恢复精确能力；历史 run 与报告身份不追溯。

- `agent_events` 存量行：新列 `body_fingerprints` 为 NULL，块匹配无法执行 → `matchByName` 开启的成员落名称匹配、未开启不参与关联，与升级前行为一致，无回归。回填完成后统一获得精确能力。
- `trajectory_payloads` 是回填的唯一原料且不存正文（只有 `content_hash` + `source_locator`，读侧按 locator 重拉）：`local_file` 要求原文件仍在（转录追加导致内容变长时按新内容重建并更新哈希，既有机制，`replay_scope=all` 放大触发面，属可接受的数据刷新）；`report_url`/`trajectory_api` 要求远端可达；`source_locator IS NULL` 的历史行永远无法回填（#769 已幂等补过一轮），只能名称兜底。回填尽力而为：`sync_runs` 进度、`MISSING_PAYLOAD_SOURCE` 与 waived 计数为可观测指标。
- 重新处理是全自动全局重放：parser bump 使所有存量根 pending，一次重放统一补齐全部会话的指纹列表（与进化对象配置无关）；重放后下一次 launch / 总览聚合自动生效。旧 run 冻结快照无块结构，视为不 flagged，不追溯；获得新能力需重新 launch。
- 指纹无法从旧 `definition_hash` 推导（单向），必须回原始正文重算——payload 可达性是回填的唯一前提。
- 总览与历史归因链接：`TargetContentResolver` 冻结的一直是模板全文哈希，老报告 `object_version` 本就是模板 digest，归桶后天然对齐；回填窗口内未回填事件以实例 digest 计为未匹配（单一计数呈现），统计随回填推进漂移属预期，release note 写明。
- 契约与表结构：只新增 nullable JSON 列与带默认值的响应字段，加法兼容；迁移复用 nullable 列模式，不重写历史行。
- 升级时序：alembic 迁移 → 部署（parser bump + `replay_scope=all`）→ replay 分批回填并监控进度与缺失计数。回填窗口内不会产生错误关联，只会漏配或名称兜底；需要立即覆盖历史 session 的工作空间可开启 `matchByName`，回填后恢复精确能力，开关可再关。

## 实施步骤

1. 解析层：两层指纹 helper、skill/agent 注入证据与 `body_fingerprints` 列迁移、parser bump 与 replay 回填、按 workspace 的手动回填管理入口；补证据单测与三场景 fixture。
2. 配置与目标侧：`HE_TEMPLATE_SEPARATOR`、resolver 分块与快照冻结、向导提示字段；契约生成与迁移测试。
3. 匹配层：统一按序块匹配（删除 digest 分叉）与退化语义；扩展 m10-02、m13-01、bugfix-skill-name-match 测试（三场景命中、篡改拒配、贴边、开关矩阵）。
4. 总览：版本发现挪到 snapshot 后、归模板桶、`occurrences` 契约与投影；扩展 m11-03/m11-04 测试。
5. 前端：已匹配版本渲染与未匹配计数渲染、提示渲染；组件测试。
6. 文档与 Agent Note；全部门禁；实现 PR（标题含 `(#N)`）。

## 依赖与交付边界

- 依赖：m13-01（body hash 身份与 golden 测试）、bugfix-73（成员级 `matchByName` 降级前提）、bugfix-84（有界重放机制），均已 done。
- 交付：两层指纹 helper 与列迁移、分隔符配置、分块冻结、统一块匹配、回填管理入口、总览归桶与 `occurrences`、前端已匹配渲染与未匹配计数、文档与 Agent Note。
- 本 issue 取代 #776 的两段式方案；#776 的处置（关闭或标记取代）由维护者决定，不在本 issue 交付范围内。
- 不改归因运行时的 Skill 冻结与打包身份，不改 `targetRevision`、缓存键与报告内容身份，不改 knowledge 的关联（skill/agent 统一，knowledge 不动），不实现 payload 反向对齐回填，不自动开启任何成员开关。

## 独立验证

```sh
pnpm test:api -- tests/m9-02-trace-metadata-completion-parser tests/m10-02-potential-matcher tests/m13-01-body-hash-attribution tests/bugfix-unified-fingerprint tests/bugfix-skill-name-match
pnpm test:web -- target
pnpm lint:api
pnpm typecheck:api
pnpm typecheck:web
pnpm contract:generate
pnpm contract:check
pnpm verify:flow
pnpm verify:flow -- --diff origin/main
pnpm verify:docs
```

- 三场景 fixture 断言：单分隔符（多行实参）→ 全部块命中、session 关联数不再为 0；无分隔符 → 单块头尾锚定命中（语义同旧精确匹配，golden 不变量测试全绿）；多分隔符 → 块 1 枚举命中且顺序约束生效（中间块内容错位时拒配）。
- 负例断言：篡改任一非跨行 → 对应块指纹不等 → 拒配；无分隔符成员 body 任意一行被改 → 单块不等 → 拒配。
- 退化断言：贴边（首/末行为分隔行）、指纹缺失 → `matchByName` 开 → 名称命中，关 → 不参与关联；向导提示字段正确。
- 总览 fixture 断言：flagged 成员版本行为一行 `(name, 模板 digest)` 且 `occurrences` 正确；未匹配计数正确；「覆盖版本」真实值；下拉全量。
- 回放与管理入口断言：存量根重放后 `body_fingerprints` 非空且 `definition_hash` 不变；`source_locator` 为 NULL 的根记 `MISSING_PAYLOAD_SOURCE` 跳过；按 root 限定的手动回填只重放请求的根。
- 契约与流程：`contract:check`、`verify:flow`、`verify:flow --diff`、`verify:docs` 全绿。

## 验收标准

1. SKILL/agent 统一走按序块匹配：三场景（无分隔符 / 单分隔符 / 多分隔符）真实数据命中，潜在 bad case 不再恒为 0。
2. 分隔符经 `HE_TEMPLATE_SEPARATOR` 配置（secrets → `.env`）生效，轨迹侧不感知；修改分隔符不触发重放。
3. 全部块命中才关联成立；任一块失败即拒配；篡改与错位内容无法通过（位置钉死 + 整段指纹）。
4. 退化场景（贴边、指纹缺失、对齐失败）严格按 `matchByName` 分流；launch 提示可见且不自动改开关。
5. 总览：flagged 成员归模板桶一行、`occurrences` 正确；未匹配版本并入单一计数；「覆盖版本」真实值；下拉全量。
6. 轨迹侧 `body_fingerprints` 落库且重放回填存量；不落任何注入正文或实参文本。
7. 契约与生成类型同步；架构文档与 05/06/07/08 双语更新并重录配对；Agent Note 回填 `adr`。

## 门禁与 CI

- API：`pnpm lint:api`、`pnpm typecheck:api`、聚焦 `pnpm test:api`（上述目录）；DB 迁移测试；Web：`pnpm lint:web`、`pnpm typecheck:web`、`pnpm test:web`；契约：`pnpm contract:generate` / `pnpm contract:check`；E2E 按需补总览/目标用例。
- 流程：提交与 PR 标题含 `(#N)`；`pnpm verify:flow`、`pnpm verify:flow -- --diff origin/main`、`pnpm verify:docs` 通过；状态流转遵循 bugfix milestone 状态机。
- Agent Note：实现 PR 新增前缀指纹统一匹配决策记录（两层算法参数、教义边界、分隔符配置）并回填 `adr`；不把运行日志、生产 Session 或凭据写入仓库。

## 非目标

- 不支持具名参数（`$1`、frontmatter `arguments:` 定义的变量）；不支持配置多个不同分隔符（单一分隔符，多处出现按多块处理）。
- 不实现解析期模板注入，也不做 launch 期 payload 反向对齐回填。
- 不改归因运行时（frozen skill、打包、执行器）的身份与内容，不改报告与缓存键。
- 不改 knowledge 的关联身份（本 issue 统一的是 skill/agent），不引入全局「名称优先」自动回退，不自动开启 `matchByName`。
- 不迁移、不重算历史报告与归因结论。
- 不追溯历史 run 快照（旧 run 不自动获得块结构）；不为 locator 缺失或不可达的存量根构造合成回填，这些 session 永久走名称兜底。
