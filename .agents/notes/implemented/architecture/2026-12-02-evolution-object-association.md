# Agent Note: 把潜在关联与归因归属提升到进化对象

Status: implemented

[English](2026-12-02-evolution-object-association.en.md) | 中文

## Problem

潜在 bad case 的关联此前不是进化对象上的显式关系：候选行的归属由 run 间接表达，`probe_reports` 只有 `probe_object`，没有进化对象 id，也没有进化对象内成员 id。于是「同一成员在不同进化对象下是不同归属」无法表达，而跨进化对象成员唯一约束又把「同一成员被多个进化对象选择」封死。这个约束原本只是为了让旧的对象→进化对象反查有单值答案，代价是把身份压在成员层。`evolution_targets` 本身已经是进化对象表，缺的是候选与归因行上的归属列，而不是一张新表。设计权威见 [18 §1.3](../../../../plans/fullstack-design/18-multi-member-evolution-target.md)；多成员模型见 [同仓多成员作为一个进化对象](2026-11-26-multi-member-target.md)。

## Decision

- `evolution_targets.id` 直接作为进化对象 ID，保留 `evolution_targets` / `evolution_target_members` 表名，不新增 `evolution_objects` 或潜在关联表；成员表的 `target_id` 就是进化对象外键。
- `evolution_run_candidates` 增加 `evolution_object_id`、`member_id`，候选行以 `(evolution_object_id, bad_case_id)` 记录该 case 在进化对象下的归属（`included` 区分潜在命中）；`probe_reports` 增加 `evolution_object_id`、`member_id`，归因以 `(evolution_object_id, member_id, bad_case_id)` 表达归属。同一 case 可以同时是多个进化对象的候选并各自生成报告，同一成员可以出现在多个进化对象里。
- `evolution_runs.target_config_id` 与 `evolution_run_targets.target_config_id` 改名为 `evolution_object_id`；绑定快照的成员项与 run 目标项携带 `member_id`，归因 manifest、缓存键和查询都带进化对象与成员两列。
- 删除 `uq_evolution_targets_workspace_object` 与 `uq_evolution_target_members_workspace_object` 两条跨进化对象唯一约束，保留 `(target_id, object_type, object_name)` 与 `(target_id, seq)`；同一进化对象内重复成员仍返回 `422 REPO_INVALID`（`reason=member_duplicated`），`MEMBER_ALREADY_CONFIGURED` 保留一版枚举但不再产生。
- 旧对象入口 `enabled_objects` 返回全部启用匹配；需要使用单一进化对象的旧路径（`enabled_object`、probe query、潜在预览）只接受单匹配，多条返回 `409 EVOLUTION_OBJECT_AMBIGUOUS` 并在 details 列出候选 id、成员与 workspace，不再默认取第一条。新请求字段用 `evolutionObjectId`，`targetId` 作为一版别名；两者同时出现且不一致时拒绝。
- 总览按进化对象读取候选与归因，同一 case 在不同进化对象下分别计数；潜在 case 表展示「进化对象 · 成员」。
- 迁移 0042 从 run 回填候选与 probe 的归属；无 run 的历史 probe 保持 null，旧 `cache_key` 不迁移也不冲突。

## Alternatives considered

- **新增 `evolution_objects` 表或潜在关联表**：`evolution_targets` 已是进化对象表，候选行已按 run 物化潜在关联；再加一层只增加 join、迁移与双写，不带来新的身份。
- **保留跨进化对象成员唯一约束，遇到复用时自动合并或拆分进化对象**：把自然复用当成错误，并要求一套未设计的合并流程；本 issue 只放开约束，不做合并。
- **多条启用匹配时默认取 default workspace 或第一条**：会把潜在预览与启动静默指向错误进化对象；改为显式 409 让前端选择。
- **重写历史 probe 与 cache key**：历史行无法无损确定成员归属，重写会破坏缓存与审计；保留 null 与旧 key，新行带两列。

## Consequences

- 同一 case 在多个进化对象下各写候选与报告，存储与归因成本随对象数增长；workspace 汇总不默认去重。
- 旧 probe 的 `evolution_object_id` 为 null，按对象名对每个匹配的进化对象可见，UI 需与带归属的报告区分；迁移只从 `created_run_id` 回填，无 run 的行保持 legacy。
- 跨进化对象唯一约束的删除不可逆；downgrade 0042 只恢复列名，不恢复约束，因为多行可能已共享同一成员。
- 历史 `targetId` 客户端仍可用一版，但新代码只发 `evolutionObjectId`；`MEMBER_ALREADY_CONFIGURED` 客户端以前收到 409，现在保存成功。
- 同一成员被多个对象绑定时，归因报告与缓存按对象/成员隔离，互不覆盖；绑定批次仍按进化对象领 claim。
