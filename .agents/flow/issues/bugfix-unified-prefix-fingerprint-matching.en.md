# Unified prefix-fingerprint matching for SKILL/AGENT (configurable separator)

English | [中文](bugfix-unified-prefix-fingerprint-matching.md)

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

## Background

Problem: Claude Code Skills support `$ARGUMENTS` placeholder substitution, while object association today rests on "normalized body sha256 equality" — the evolution target reads the placeholder-bearing template from the repository, the trace-side injected body already has the placeholder replaced by the invocation arguments, and the two hashes never match: session association hits zero and runs see no potential bad cases; varying arguments also split one logical version into many `object_revision` values, inflating the overview's covered-version count and shattering the per-version distribution. The break sits in three places: the target side `TargetContentResolver` freezes `digest:<template hash>` (placeholder hashed as a literal); the trace side `claude_code._skill_injection` stores `definition_hash`/`object_revision = digest:<instance hash>` (placeholder already substituted); matching filters on the `_revision_candidates` digest intersection (`potential.py`). The m13-01 invariant "the public Skill body matches the trace definition hash" is false by construction for this class of Skills.

Request (raised 2026-12-05): unify the entire matching design — SKILL and agent both move to the prefix-fingerprint approach. Only one separator exists today (`$ARGUMENTS`); the separator is configured in GitHub secrets and deployed to `.env` by the pipeline. For each matched SKILL/agent, take the body after stripping frontmatter, treat the lines containing the separator as split lines that cut the body into blocks; at matching time, enumerate by line count over the trace fingerprint list for each block's fingerprint — **only when every block matches does the association succeed**. Separator and no-separator cases walk the same unified flow (normalized), and legacy data must stay compatible.

Design discussion evolution (2026-12-03 ~ 12-05): the body-hash break → 10-line sliding-window hashes with positional verification (rejecting set-intersection matching for its forged-anchor problem) → prefix fingerprints (a two-level Rabin–Karp rolling hash: any line-range fingerprint is an O(1) subtraction of two prefix values, verified by walking the real Skill `pr-review` line by line with genuinely computed fingerprints — homomorphic property, both segment hits, tamper rejection) → the tail-anchored two-segment scheme (#776) → this issue's **unified block model**: a configurable separator, multi-separator support, and no-separator members folded into the same flow. Standing decisions: fingerprints are matching structure only, identity and evidence remain sha256 (definition_hash, template digest, registry, cache keys untouched); with unified matching the matcher no longer carries the digest-candidate fork.

## Goals

- Configurable separator: a new `HE_TEMPLATE_SEPARATOR` (default `$ARGUMENTS`), GitHub secrets → pipeline → `.env`; only target-side blocking uses it — the trace side never sees the separator, so changing it needs no replay and no backfill.
- SKILL/agent unified: after stripping frontmatter + normalization, split the body on separator lines and freeze the block list (line count + range fingerprint per block) into the run member snapshot; the trace side is isomorphic for both (skill from injected body, agent from prompt-snapshot body) with the same prefix-fingerprint table structure.
- Trace parsing computes and persists a line-fingerprint prefix-sum list for every skill/agent injection into the new `agent_events.body_fingerprints` column.
- Unified matching as ordered block matching with three rules: block 0 anchored at the trace start, middle blocks enumerated in order taking the earliest hit, the last block anchored at the trace end; **all blocks matching → association succeeds**; the unknown spans (separator lines + expanded arguments) are unbounded.
- Legacy data compatibility: fingerprint lists cannot be derived from old hashes (one-way), so backfill runs via parser version bump + `replay_scope=all` global replay; sessions with unreachable/missing locators permanently fall back to name matching; historical run snapshots and report identities are not retrofitted.
- Overview bucket key = `(name, digest)`: flagged members normalize aligned events' digest to the template digest into one bucket, failures keep the instance digest; version rows gain `occurrences`, and the frontend renders only matched versions, folding unmatched ones into a single count.
- Documentation and design sections updated on both languages; the implementation PR adds an Agent Note (two-level algorithm parameters, doctrine boundary) and backfills `adr`.

## Design authority

- [05 §4.20 Evolution preview and launch (V2)](../../../plans/fullstack-design/05-api-design.md#420-自进化预览与启动v2): target version resolution, `targetRevision` freezing, and the preview contract; this issue adds blocking in the resolver and freezes the block list into the snapshot.
- [05 §4.18 Overview and workspace session list (V2)](../../../plans/fullstack-design/05-api-design.md#418-总览与空间-session-列表v2): the target card version key and `byVersion` contract; this issue adds `occurrences` to version rows and changes the bucket key for flagged members.
- [06 §7.5 V2 semantics](../../../plans/fullstack-design/06-database-design.md#75-v2-口径空间--触发点--潜在--归因三态): object presence, trigger points, and the three-state attribution semantics; this issue changes neither the states nor the semantics, only the identity source for Skill/Agent events.
- [07 §5.12 Potential matching](../../../plans/fullstack-design/07-backend-implementation.md#512-潜在匹配serviceevolutionpotentialpy): where `PotentialMatcher` queries and filters revisions; block matching lands in the same single filter point.
- [08 §6 Workspace overview page](../../../plans/fullstack-design/08-frontend-implementation.md#6-工作空间总览页pagesoverviewindexvuev2): the target analysis card's version distribution and filter; this issue adds occurrences and unmatched-count rendering.
- Agent Notes [attribution identity moves to normalized body hash and post-process anchors](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/architecture/2026-11-18-body-hash-attribution-post-process.md) and [member-level name-match switch](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/architecture/2026-11-27-member-name-match-switch.md): the content-derived identity doctrine and the `matchByName` semantics; prefix fingerprints extend the content-derived doctrine and name matching remains an explicit fallback.
- This issue supersedes #776 (the two-segment prefix-fingerprint scheme converges into the unified block model, adding agents, multi-separator support, and a configurable separator); algorithm feasibility was verified by walking the real Skills `pr-review`, `pr-review-fix`, and a fictional multi-separator sample line by line with genuinely computed fingerprints. The implementation PR folds the semantics into sections 05/06/07/08 and `docs/architecture`.

## Three-scenario walkthrough (line-by-line genuinely computed values)

All fingerprints below are genuinely computed by the two-level algorithm: `line_fingerprint` derives a 61-bit per-line value (bytes incl. the trailing newline, LINE_BASE=333331), and `prefix[i]` is the polynomial prefix sum over the first i line fingerprints (BASE=1000003); any line-range fingerprint is `(prefix[j] − prefix[i]·BASE^(j−i)) mod M`. Long body lines are clipped for display (fingerprints are computed over the full lines); `←` marks unknown-span positions.

### Scenario 1 · single separator (real Skill pr-review)

Template of 58 lines with the separator on 0-based line 3 → block 0 = lines [0, 2), block 1 = lines [3, 58). Arguments (2 newlines): `1234` / `fix/auth-retry-loop` / `重点检查超时重试与幂等`; the substituted trace body has 60 lines.

Template (`←` marks the split line):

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

Trace body (lines 3~5 are the unknown span; all other lines match the template line for line, shifted by 3):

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

Matching:

1. Block 0 head anchor: `prefix_T[2] = 1e6956cae581bd4c` equals the frozen prefix fingerprint `1e6956cae581bd4c` ✓;
2. Block 1 tail anchor: unique start `i = 60 − 55 = 5`, `range_T(5, 60) = 17348cb6fe40a240` equals the frozen suffix fingerprint `17348cb6fe40a240` ✓;
3. Every block hit → **association succeeds**; the unknown span is trace lines [2, 5) — 3 lines, unbounded.

The event's prefix fingerprint list (60 valid values, persisted as `body_fingerprints`):

| line i | prefix[i] | content of line i (clipped) |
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

### Scenario 2 · no separator (real Skill pr-review-fix)

Body of 1 line (no separator → one block equal to the whole body, fingerprint `04b0d7f5116f9204`). With no arguments the trace body matches the template (1 line); block 0 is anchored at both ends: `range_T(0, 1) = 04b0d7f5116f9204` equals the block fingerprint → **hit ✓**. Head+tail anchoring on a single block is semantically equivalent to the old sha256 exact match — no-separator members thereby join the unified flow.

```text
  1  使用subagent修改当前PR中还未修复的检视意见。对于每个检视意见。先调用subagent分析检视意见说的是否有道理。如果有问题，提问和我进行讨论…   ← 单块 = 整个 body
```

### Scenario 3 · multi-separator (fictional release-checklist, 13-line body, 2 separators)

Separator lines (0-based): [2, 6] → three blocks: block 0 = lines [0, 2) fingerprint `0dd137dd7f486165`, block 1 = lines [3, 6) fingerprint `0b915dcbffacd170`, block 2 = lines [7, 13) fingerprint `0609b52a1f129830`. Both separators are replaced with multi-line arguments (`v2.4.0` / `rc.1` and `变更日志补充` / `迁移说明待补`), expanding the trace body to 15 lines.

Template (`←` marks split lines):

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

Trace body (lines 3~4 and 7~8 are the two unknown spans):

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

Matching:

1. Block 0 head anchor: `range_T(0, 2) = 0dd137dd7f486165` equals block fingerprint `0dd137dd7f486165` ✓, cursor = 2;
2. Block 1 enumerated by line count (3-line block, cursor from 2, earliest hit wins):

| candidate start i | range_T(i, i+3) | result |
|---:|---|---|
| 2 | 1a4af85cab241770 | ✗ |
| 3 | 0d1a718475b6acca | ✗ |
| 4 | 0b915dcbffacd170 | hit ✓ |
| 5 | 1a0516a7353098f1 | ✗ |
| 6 | 1b047f684e7f6497 | ✗ |
| 7 | 072db5e6305b92dd | ✗ |
| 8 | 09699c24e977ebac | ✗ |
| 9 | 180223e79d114010 | ✗ |
| 10 | 119d3d105f1c3a69 | ✗ |
| 11 | 1f93e3ec0dcb620f | ✗ |
| 12 | 10fc17d659e32a96 | ✗ |

   Earliest hit i = 4 → cursor = 7;
3. Block 2 tail anchor: unique start `i = 15 − 6 = 9`, `range_T(9, 15) = 0609b52a1f129830` equals the block fingerprint ✓;
4. All 3 blocks hit in order → **association succeeds**; the two unknown spans are lines [2, 4) and [7, 9), unbounded.

The event's prefix fingerprint list (15 valid values):

| line i | prefix[i] | content of line i (clipped) |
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

## Prototype walkthrough (before / after)

Same prototype (`plans/ui-prototype-v2/harness-evolution.html`), same demo identity and workspace (`?u=admin&ws=ws-harness`), 1440×900 viewport, light theme. Demo data is stubbed: a single-separator member report-writer with 5 versions (the template fingerprint seen 14 times, an instance fingerprint seen twice, and three single-occurrence versions).

| Before (current prototype: version rows list fingerprints one by one, no unmatched stats) | After (this issue: row labels show the matched branch/tag with `×occ`, an "unmatched N versions" count row at the end of the distribution, and an unmatched sub-line in the covered-version cell) |
| --- | --- |
| [![Before: 5 version rows listed individually](https://github.com/Shadow-Azure/harness-evolution/releases/download/unified-fingerprint-evidence-20261205/before-card.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/unified-fingerprint-evidence-20261205/before-card.png) | [![After: matched versions listed one by one, unmatched folded into a single count](https://github.com/Shadow-Azure/harness-evolution/releases/download/unified-fingerprint-evidence-20261205/after-card.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/unified-fingerprint-evidence-20261205/after-card.png) |

Launch wizard step 1 gains a separator hint (separator detected → prefix-fingerprint association and the name-matching suggestion; absent before):

| Before (no separator hint) | After (separator hint) |
| --- | --- |
| [![Before: wizard without separator hint](https://github.com/Shadow-Azure/harness-evolution/releases/download/unified-fingerprint-evidence-20261205/before-wizard.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/unified-fingerprint-evidence-20261205/before-wizard.png) | [![After: wizard with separator hint](https://github.com/Shadow-Azure/harness-evolution/releases/download/unified-fingerprint-evidence-20261205/after-wizard.png)](https://github.com/Shadow-Azure/harness-evolution/releases/download/unified-fingerprint-evidence-20261205/after-wizard.png) |

Prototype changes: the target analysis card's version distribution renders matched versions only — row labels show the matched branch/tag with `×occ` (the fingerprint hash is not displayed, compared internally only); unmatched instance fingerprints are not separate rows — they appear as an "unmatched N versions" count row at the end of the distribution (the covered-version stat cell shows the matched count with an "unmatched N" sub-line, and the footnote notes the failed fingerprint alignment); launch wizard step 1 renders an info callout for separator-bearing members (icon + title + one-line description). Screenshots were captured by `plans/ui-prototype-v2/evidence/unified-fingerprint/capture.mjs` (the script and screenshots ship with the implementation PR).

## Implementation

### Separator configuration

- `apps/api/app/config.py` adds `template_separator` (default `$ARGUMENTS`); `.env.example` documents `HE_TEMPLATE_SEPARATOR`; GitHub secrets → pipeline → `.env`.
- Only target-side blocking uses the separator; trace-side parsing never sees it → changing the separator triggers no replay and no backfill, and only affects later launch freeze structures.

### Trace-side parsing (unified prefix table for skill/agent)

- `apps/api/app/utils/definition.py` adds the two-level fingerprint helper: `line_fingerprint(line)` (line incl. trailing newline, LINE_BASE=333331, 61-bit) and `body_fingerprints(lines)` (polynomial prefix sum over per-line values with BASE=1000003, returning `prefix[0..L]`). A line-range fingerprint is `(prefix[j] − prefix[i]·BASE^(j−i)) mod M`, O(1).
- Skill injections (`_skill_injection`) and agent definitions (prompt-snapshot body) both compute the prefix list, passed through evidence into the new `agent_events.body_fingerprints` column (JSON, 61-bit hex); hashes only, never body text.
- Implementation pitfall surfaced during the calculation: the prefix sum must advance per **line** — a byte-level prefix sum paired with line-count exponents yields wrong range fingerprints; the two-level structure makes the line count the exponent.
- Alembic migration; parser version bump and claude_code `replay_scope` raised to `all` so replay backfills existing roots; batch by workspace when the budget would be exceeded (reusing the bugfix-84 bounded replay mechanism).

### Target side: split-line blocking and freezing

- `TargetContentResolver` parses SKILL.md/AGENT.md, finds split lines via `HE_TEMPLATE_SEPARATOR` → cuts blocks (a separator line joins the adjacent unknown span and forms no block; empty blocks from adjacent separators are skipped and logged) → freezes the block list `{lineCount, fingerprint}[]` into the run member snapshot (no body text, no template total line count).
- The wizard preview API returns hint fields for members containing the separator (detected, degeneration risk, name-matching suggestion) without flipping member switches.

### Matching layer: ordered block matching (unified path)

- The single filter point of `associated_sessions_from` switches to ordered block matching and drops the digest-candidate fork (a sha256 whole-body equality check may remain as an implementation shortcut for no-separator members, semantically equivalent):
  - Block 0 head anchor: `range_T(0, c₀) == fp₀` (requiring at least `c₀` trace lines);
  - Middle block k: enumerate i within `[cursor, L′ − remaining]`, take the earliest i with `range_T(i, i+cₖ) == fpₖ`, advance `cursor = i + cₖ`;
  - Last block tail anchor: `i = L′ − cₙ` (unique candidate), `range_T(i, L′) == fpₙ`;
  - All blocks hit → association succeeds; any block missing → the event does not associate.
- Degradation semantics: missing fingerprints (legacy data not yet backfilled), anchor gaps from empty blocks, or a failed alignment — members with `matchByName` enabled fall into the name-matching branch, disabled members drop out; the degradation reason stays observable in recorded run fields.
- Overview bucket key = `(name, digest)`: flagged members record aligned events as the template digest, failures keep the instance digest; the version row contract gains `occurrences` (the digest's event count).

### Frontend: version stats count matched versions only

- `TargetDetailCard.vue` renders matched versions only in the version distribution (aligned → template digest bucket); row labels show the matched branch/tag with `×occ` (the fingerprint hash is not displayed in the UI, compared internally only); unmatched instance fingerprints are not separate rows — they appear as an "unmatched N versions" count row at the end of the distribution (the covered-version stat cell shows the matched count with an "unmatched N" sub-line, and the footnote notes the failed fingerprint alignment); the version filter dropdown stays complete. The wizard renders flagged-member info callouts (icon + title + one-line description) from the contract fields.

### Contracts and documentation

- `packages/contracts`, OpenAPI, and generated types update with `occurrences` and hint fields; `docs/architecture` gains the fingerprint matching semantics in both languages via `pnpm record:i18n`; sections 05/06/07/08 gain matching subsections; the implementation PR adds an Agent Note (two-level algorithm parameters, doctrine boundary) and backfills `adr`.

## Legacy data compatibility and upgrade

Compatibility doctrine: no destructive migration of existing data; after the upgrade every member (separator or not) walks unified block matching; old events without fingerprints take the degradation semantics first (misses only, never wrong matches), replay refills precise capability on a best-effort basis via locators; historical run and report identities are not retrofitted.

- Existing `agent_events` rows: the new `body_fingerprints` column is NULL, so block matching cannot run → members with `matchByName` enabled fall into name matching, disabled members drop out of association — consistent with pre-upgrade behavior, with no regression. Once backfilled, they gain precise capability uniformly.
- `trajectory_payloads` is the only raw material for backfill and stores no bytes (only `content_hash` + `source_locator`, refetched by locator on read): `local_file` requires the original file to still exist (append-only transcripts that grow rebuild events from the new content and update the hash — an existing mechanism whose trigger surface `replay_scope=all` enlarges, an acceptable data refresh); `report_url`/`trajectory_api` require the remote to remain reachable; legacy rows with `source_locator IS NULL` are treated as unresolved on read and can never be backfilled (the #769 startup tick already did one idempotent pass), so those sessions only get the name fallback. Backfill is best-effort: `sync_runs` progress, `MISSING_PAYLOAD_SOURCE`, and waived counts are the observable non-backfillable rate.
- Reprocessing of legacy data is a fully automatic global replay: the parser version bump moves every existing root into pending and `replay_scope=all` replays them in one pass; the parser computes fingerprint lists uniformly for every skill/agent injection regardless of evolution-target configuration, so one replay refills every session. After replay, the next launch / overview aggregation picks the lists up automatically; old runs whose frozen snapshots lack the block structure are treated as not flagged and are not retrofitted — gaining the capability requires a fresh launch.
- Fingerprints cannot be derived from old `definition_hash` values (one-way) and can only be recomputed from the original body — payload reachability is therefore the sole prerequisite for backfill.
- Overview and historical attribution links: `TargetContentResolver` always froze the full-template hash, so old attribution reports already carry the template digest as `object_version` and align naturally with the new template bucket; inside the backfill window, not-yet-backfilled events count as unmatched (a single count), and statistics drift as replay progresses — expected drift, called out in the release note.
- Contracts and schema: only a nullable JSON column and default-valued response fields are added — additive for old web builds and old API consumers; the migration reuses the existing nullable-column pattern and rewrites no historical rows.
- Upgrade sequence: alembic migration (nullable, short) → deploy the new code (parser bump + `replay_scope=all`) → replay backfills in batches while monitoring progress and missing counts. The guarantee inside the backfill window is that no wrong association can appear — only misses or the name fallback; workspaces that need legacy sessions covered immediately can enable `matchByName` and turn it back off once backfill restores precise capability.

## Implementation steps

1. Parsing layer: two-level fingerprint helper, skill/agent injection evidence and the `body_fingerprints` column migration, parser bump and replay backfill, plus the workspace-scoped manual backfill management entry; evidence unit tests and fixtures for the three scenarios.
2. Configuration and target side: `HE_TEMPLATE_SEPARATOR`, resolver blocking and snapshot freezing, wizard preview hint fields; contract generation and migration tests.
3. Matching layer: unified ordered block matching (dropping the digest fork) and degradation semantics; extend m10-02, m13-01, bugfix-skill-name-match tests (three-scenario hits, tamper rejection, edge cases, switch on/off matrix).
4. Overview: version discovery after snapshot, template-digest folding, `occurrences` contract and projection; extend m11-03/m11-04 tests.
5. Frontend: matched-version rendering and unmatched-count rendering; component tests.
6. Documentation and Agent Note; run all gates; open the implementation PR (title contains `(#N)`).

## Dependencies and boundary

- Dependencies: m13-01 (body-hash identity and golden tests), bugfix-73 (the member-level `matchByName` degradation prerequisite), bugfix-84 (bounded replay mechanism) — all done.
- Delivers: the two-level fingerprint helper and column migration, separator configuration, blocking and snapshot freezing, unified block matching, the backfill management entry, overview folding and `occurrences`, frontend matched-version rendering and unmatched count, documentation and the Agent Note.
- This issue supersedes the two-segment scheme of #776; disposing of #776 (closing or marking superseded) is the maintainer's call and is not part of this issue's delivery.
- Does not touch the attribution runtime's Skill freezing and packaging identity, `targetRevision`, cache keys, or report content identity; does not touch knowledge association (this issue unifies skill/agent only); does not implement payload re-alignment backfill; does not flip any member switch automatically.

## Verification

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

- Three-scenario fixture assertions: single separator (multi-line arguments) → all blocks hit and session association is no longer zero; no separator → the single block hits with head+tail anchors (semantics of the old exact match, golden invariant tests green); multi-separator → block 1 enumerates to its true position and the ordering constraint rejects misaligned content.
- Negative assertions: tampering any non-span line → the corresponding block fingerprint differs → rejected; changing any line of a no-separator member's body → the single block differs → rejected.
- Degradation assertions: edge separators, missing fingerprints → `matchByName` on → name hit, off → drops out of association; wizard hint fields correct.
- Overview fixture assertions: the flagged member's version row is a single `(name, template digest)` with correct `occurrences`; the unmatched count is correct; the covered-version stat shows the true value; the dropdown stays complete.
- Replay and management entry assertions: existing roots finish replay with non-empty `body_fingerprints` and unchanged `definition_hash`; roots with `source_locator IS NULL` record `MISSING_PAYLOAD_SOURCE` and are skipped; a root-limited manual backfill replays only the requested roots.
- Contracts and flow: `contract:check`, `verify:flow`, `verify:flow --diff`, `verify:docs` all green.

## Acceptance

1. SKILL/agent walk unified ordered block matching: all three scenarios (no separator / single separator / multi-separator) hit on real data and potential bad cases are no longer permanently zero.
2. The separator takes effect via `HE_TEMPLATE_SEPARATOR` (secrets → `.env`) with the trace side unaware; changing the separator triggers no replay.
3. Association requires every block to hit; any block failure rejects; tampered and misaligned content cannot pass (positions pinned + whole-segment fingerprints).
4. Degenerate cases (edge separators, missing fingerprints, failed alignment) split strictly on the `matchByName` switch; the launch hint is visible and never flips switches automatically.
5. Overview: the flagged member's bucket is a single `(name, template digest)` row with correct `occurrences`; unmatched versions fold into a single count; the covered-version stat shows the true value; the dropdown stays complete.
6. Trace-side `body_fingerprints` persists and replay backfills existing data; no injected body or argument text is ever stored.
7. Contracts and generated types sync; architecture docs and sections 05/06/07/08 update in both languages with re-recorded pairing; the Agent Note backfills `adr`.

## Gates and CI

- API: `pnpm lint:api`, `pnpm typecheck:api`, focused `pnpm test:api` (directories above); DB migration tests; Web: `pnpm lint:web`, `pnpm typecheck:web`, `pnpm test:web`; contracts: `pnpm contract:generate` / `pnpm contract:check`; E2E cases for overview/targets as needed.
- Flow: commit and PR titles contain `(#N)`; `pnpm verify:flow`, `pnpm verify:flow -- --diff origin/main`, and `pnpm verify:docs` pass; the issue follows the bugfix milestone state machine.
- Agent Note: the implementation PR adds the unified prefix-fingerprint matching decision record (two-level algorithm parameters, doctrine boundary, separator configuration) and backfills `adr`; no run logs, production sessions, or credentials enter the repository.

## Non-goals

- No support for named arguments (`$1`, variables declared in frontmatter `arguments:`); no support for configuring multiple distinct separators (a single separator, appearing multiple times, is handled as multiple blocks).
- No parse-time template injection and no launch-time payload re-alignment backfill.
- No change to the attribution runtime (frozen skill, packaging, executor) identity or content, reports, or cache keys.
- No change to knowledge association (this issue unifies skill/agent only); no global "name first" automatic fallback; no automatic `matchByName` flips.
- No migration or recomputation of historical reports and attribution conclusions.
- No retrofitting of historical run snapshots (old runs never gain the block structure automatically); no synthetic backfill for roots whose locator is missing or unreachable — those sessions permanently stay on the name fallback.
