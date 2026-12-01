# Agent Note: 有界 parser 版本重放

Status: implemented

[English](2026-12-01-bounded-version-replay.en.md) | 中文

## Problem

`source_records.parser_version` 每次都和 runtime 的当前 parser 版本比较。parser 版本是类常量，任何一次升级都会让该 runtime 的全部历史 payload 进入 pending。原文按需从上游重拉的方案下，整库重读会变成整库重下：并发 5、单请求约 1 秒时，1 万行约 33 分钟，10 万行约 5.6 小时、约 75 GB。升级本身只改了少量解析规则，不值得为全部历史付出这个成本；但悄悄跳过又会让总览与 Session 页的口径不一致而不可见。

## Decision

版本升级只重放每空间最新 200 个有 bad case 的 root，取并集后按开始时间截全局前 1000；其余 stale 行写独立字段 `source_records.version_waived = 新版本`，`parser_version` 保持旧值。pending 的版本分支改为 `parser_version < current AND COALESCE(version_waived, 0) < current`，因此豁免不冒充已处理，也不影响内容 hash 变化触发的重放。

豁免只在检测到版本上升时执行一次：`parser_version_state` 记录每个 runtime 上次见到的版本，首启只写基线；`replay_scope = recent | all | none` 让 parser 声明自己的升级是否值得重放（默认 `recent`）。三条路径会解豁免并在下一次重放中重新计算：bad case 上报或目录同步落到某空间、bad case root sync claim、归因读取证据；管理员另有 `POST /api/acquisition/replay {rootIds}`。手动 `POST /api/acquisition/sync` 不解豁免，避免一次常规操作把整库重新拉起来。

空间改知识根（D3）沿用同一取舍：只清该空间最新 `per_workspace` 个上报 root 的 `parser_version`，其余 stale root 记 `version_waived`。未归一化的上报 root 没有 `started_at` 可排序，但也没有派生树可保留，因此直接清游标，等它归一化时重放。状态接口新增 `waived` 与 `parserVersions`，Session 详情新增 `parserVersion`，前端对旧版本显示"派生口径 vN"，让不一致可见而不是静默。

## Alternatives considered

- 按 payload 计 200 个：重放以 root 为原子单位，200 个 payload 只能凑出约 12 个完整会话，且空间之间不公平。
- 全局 200 个上限：空间数增长时先建的空间会长期占满配额，后建空间几乎得不到重放。
- 被豁免的老会话后台慢补：会长期占用上游带宽与调度，且补完前口径仍然不一致；本方案选择不补、把不一致显式标出。
- 跳过时直接把 `parser_version` 写成新版本：游标会撒谎，之后该 root 有 bad case 也不会重算；独立 `version_waived` 字段避免这一点。
- 手动 sync 也解豁免：管理员点一次常规同步就会触发整库重下，违背本决策的成本上界。

## Consequences

被豁免的 root 永久停在旧 parser 版本，直到被 touch；总览与 Session 页的口径差异会存在，但可通过 `parserVersion` / `waived` 观察。上限是成本护栏而不是完整性保证：热点空间里最旧的 bad case 可能永远不进 frontier，需要管理员显式 replay。`parser_version_state` 是单进程假设；多实例部署仍需只让一个调度器执行检测与豁免。后续若需要真正的跨实例协调或慢补，应在新 Note 中重新评估，而不是在现有 service 里加隐藏分支。
