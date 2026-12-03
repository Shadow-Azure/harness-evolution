# Agent Note: 同仓多成员作为一个进化对象

Status: implemented

[English](2026-11-26-multi-member-target.en.md) | 中文

## Problem

同一个代码仓常同时提供多个 skill / agent，它们共享仓库、基线、测试工程与归因 Skill，bad case 也来自同一批 Session。改造前 `evolution_targets` 一行承载一个对象，唯一约束是 `(workspace_id, object_type, object_name)`，作用域、测试工程和绑定归因都挂在行上。要把一组对象一起配置和进化，只能建 N 条配置：共享字段重复填写，bad case 归属分散，一次 run 只能针对一个对象，patch 与评测也只覆盖一个目录。最简单的替代——把成员塞进 JSON 列——又无法对成员做唯一约束和按成员 join。候选行与归因报告上的对象/成员归属由 [把潜在关联与归因归属提升到进化对象](2026-12-02-evolution-object-association.md) 记录；本 Note 记录成员模型本身。

## Decision

- 新增 `evolution_target_members`（`target_id`、`seq`、对象身份、`sub_dir`、冻结定义）与 `evolution_run_targets`（run 的成员快照）；`evolution_run_candidates` 增加 `object_type/object_name/object_revision`。共享字段留在 `evolution_targets`，旧对象列保留一版写首个成员。
- 服务层保存时逐成员校验名称与子目录、拒绝同一进化对象内重复；成员表上的 `(target_id, object_type, object_name)` 唯一索引保证对象内唯一，冲突返回 `422 REPO_INVALID`（`reason=member_duplicated`）。同一成员可由多个进化对象选择，跨进化对象唯一约束已删除，`MEMBER_ALREADY_CONFIGURED` 保留一版枚举但不再产生。
- 保存进化对象只做一次 `git ls-remote`，逐成员冻结 `{sub_dir}/SKILL.md` 或 `AGENT.md`。绑定快照存 `members[]`，匹配条件带 `targets[]`：任一成员出现的 Session 都关联，每个 case 用自身对象的入口点比较，报告写入 `(evolution_object_id, member_id)` 归属；旧 probe（无归属）的缓存键保持逐字不变，新 probe 的键额外带进化对象与成员。
- 启动向导改选进化对象并发送 `evolutionObjectId`（`targetId` 为保留一版别名）。run 创建时同事务写 `run_targets`；prepare 逐成员 `git cat-file` 校验目录，任一缺失以 `stage="subdirectory"` 失败；patch 的 `allowed_paths` 与评测 `asset_paths` 覆盖全部成员，提交主题和提示词列出成员。
- 投影按“进化对象 + 成员”两级：catalog 增加 `targets[]`，run card/detail 增加 `targets[]` 与 `workspace.subDirs`，第 1/2/3 步显示成员，总览一条进化对象一行并合并成员行，case 表以「进化对象 · 成员」展示命中成员。

## Alternatives considered

- **每个成员一条配置 + 向导多选**：用户已否决；配置重复、bad case 归属分散，并被迫引入“主对象”。
- **只做批量填表、run 仍单对象**：解决不了“一起进化”的核心诉求。
- **把成员做成 JSON 列**：无法对成员做唯一约束与按成员 join，绑定和总览都要拆 JSON。
- **跨仓库成员**：一个 run 只有一个 `base_commit`；跨仓需要多仓 run 模型，超出本 issue。
- **每成员独立测试工程或独立评测**：评测平台一次 launch 只认一个模板与一个指标；多资产是同一模板下的路径覆盖。

## Consequences

- 旧列继续写首个成员供 V1 读端点和历史 run 兜底；历史进化对象由 0035 回填为单成员进化对象，历史 run 回填 `run_targets`。无 run 的历史 probe 归属列为 null，按对象名对所有匹配的进化对象可见；0042 的 downgrade 不恢复跨进化对象唯一约束。
- 成员定义逐成员冻结，进化对象改动会重置绑定 generation；旧 probe 缓存键不变，新 probe 的键带进化对象与成员。
- 总览按进化对象聚合；同一 case 在不同进化对象下分别计数，成员作为 chip 与 case 表列展示。
- 后台绑定失败仍整批记录并按 generation 重试；完成 case 不重复。
- 旧列收紧或删除、跨仓成员、每成员独立评测工程留到后续版本。
