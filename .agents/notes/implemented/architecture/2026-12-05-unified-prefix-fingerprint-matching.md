# Agent Note: SKILL/AGENT 统一前缀指纹匹配

Status: implemented

[English](2026-12-05-unified-prefix-fingerprint-matching.en.md) | 中文

## Problem

Claude Code 用 `$ARGUMENTS` 把 Skill 调用参数替换进注入正文。进化对象从仓库读到的是含占位符的模板，轨迹里落的是替换后的实例正文：两侧归一化 body 的 sha256 恒不相等，`digest:` 候选集合交集因此漏配，总览把同一逻辑版本按实参长度碎成多个「实例 digest」版本行，`targetRevision` 冻结的模板桶拿不到潜在 bad case。实参长度不定（多行、含换行），滑窗/集合式哈希又无法同时满足「位置钉死」与「未知跨不限长」。

## Decision

- 匹配结构改为两层前缀指纹：`line_fingerprint` 对含行尾换行的单行按 UTF-8 字节做 61-bit 滚动哈希（模 2^61−1，BASE 333331）；`body_fingerprints` 对归一化正文逐行做多项式前缀和（BASE 1000003），落 16 位 hex。任意行区间指纹 = `(prefix[j] − prefix[i]·BASE^(j−i)) mod M`，O(1)。
- 目标侧按 `HE_TEMPLATE_SEPARATOR`（默认 `$ARGUMENTS`）找分割行：分割行不属于任何块，相邻分割行产生的空块跳过并计入诊断；无分隔符正文是单块。块列表 `{lineCount, fingerprint}` 冻结进 `evolution_run_targets.blocks`，同时冻结 `has_separator`（单块且无分隔符时要求整段相等，等价旧 sha256）。
- 轨迹侧 skill 注入与 agent prompt snapshot 正文在既有归一化处顺带计算指纹，经证据绑定落到 `agent_events.body_fingerprints`；`definition_hash`、模板 digest、registry 与缓存键仍用 sha256，指纹只是匹配结构。
- 匹配统一为按序块匹配：块 0 锚头、中间块在剩余范围内枚举最早命中、末块锚尾，全部命中才关联；`match_blocks` 是唯一实现，`associated_sessions_from` 是唯一过滤单点。sha256 整体等值作为无分隔符短路，不新增分叉。
- 退化语义：指纹缺失（旧数据未回填）、空块或对齐失败时，成员 `matchByName` 开则落名称匹配，关则不参与关联；知识库与 `digest:` 前缀输入没有内容可切块，继续走旧候选集合路径。
- 总览先加载事件再对齐：对齐成功的事件记为模板 digest 桶，失败保留实例 digest；版本行新增 `occurrences` 与 `template`，flagged 成员额外返回 `separator` 与 `unmatchedVersions`，前端只展示已匹配版本并把未匹配并入单一计数。
- 回填：parser 版本升到 9 且 claude-code `replay_scope=all`，一次升级把全部存量根重放补齐指纹；`POST /api/acquisition/replay` 增加 `workspaceId`，按空间解除 waiver 并把 sync job 限定为这些根，`rootIds` 路径同样把 job 限定为请求的根。

## Alternatives considered

- **10 行滑窗哈希 + 位置化验证**：固定窗口在未知跨长度变化时锚点漂移，需要额外位置表；两层前缀和用区间相减直接得到任意块指纹。
- **集合式存在性匹配**：只验证块「出现过」，同一模板里重复段落会被误锚；按序块匹配把顺序与首尾位置钉死。
- **#776 两段式前缀指纹**：只能处理单分隔符且不分块，agent 与多分隔符场景要另开路径；统一块模型让无分隔符成员走同一流程。
- **继续用 body hash 等值**：带占位符的模板与实参替换后的正文永远不相等，是问题本身。
- **把指纹当身份**：报告、缓存键与历史版本会随匹配结构调整而漂移；只让指纹决定「是否同一段内容」，身份仍由 sha256 承担。
- **按 workspace 有界重放**：新列无法从旧哈希推导，只重放最近的根会让旧会话永久缺失指纹；改为全量重放 + 按 workspace 的手动回填入口。

## Consequences

- 启动路径从「按名称关联」收紧为「带指纹事件必须对齐」：用旧版本技能产生的会话不再与 `main` 启动关联，这是内容派生身份的目标语义；`matchByName` 仍是显式出口。
- 回填窗口内 NULL 指纹事件只有整段 sha256 等值可命中，其余无法对齐；成员未开 `matchByName` 时不关联（只漏配、不错配），总览「未匹配」计数随回填推进下降，属预期漂移。
- 分隔符只影响之后的启动冻结，改配置不触发重放；轨迹侧永远不感知分隔符。
- 指纹列表只存哈希不存正文；行数与区间指纹足以定位块，但无法还原实参。
- 总览的模板块解析受 deadline 约束，读不到内容的版本回退旧路径，不阻塞页面。
