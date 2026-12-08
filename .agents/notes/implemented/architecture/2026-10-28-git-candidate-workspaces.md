# Agent Note: 自进化 Git workspace 与 candidate 生命周期

Status: implemented

[English](2026-10-28-git-candidate-workspaces.en.md) | 中文

## Problem

启动向导此前只会创建 `preparing` run 和占位的 prepare job；它既不校验引擎注册表，也不会 clone 冻结版本、建立 run 分支、写筛选/聚类/归因/排序状态或生成可评测的 candidate。缺少这些真实边界时，运行详情只能显示 fixture，无法证明 candidate 来源、远端位置和接纳后的 fast-forward 关系。

## Decision

启动在写库前通过 `EngineFactory.is_registered` 校验 `engine_key`，未注册值返回 `422 ENGINE_INVALID`。真实 prepare 按冻结的 run 快照读取 probe，复用现有查询、聚类和演进仓储：完整模式先建立隔离 workspace 与 `evo/{YYYYMMDD}-{run_id}` 分支，再以独立事务完成聚类、簇级置信度和严重度/rank，按 rank 创建轮次并把 run 推入 `running`；cluster-only 只完成前两步的只读事实，不 clone 或建轮次，随后进入 `completed`。

Git 操作只通过 argv 进程边界执行，禁用 terminal prompt，所有诊断先脱敏再进入日志/事件。cache 按 target + ref 存放在 `data/repos/{target_id}/{sha256(ref)[:16]}`，只 fetch 目标 ref；run workspace 是 `data/workspaces/{run_id}`。缓存 origin 与 run 当前 `repo_url` 不一致时整体重建，避免把旧仓库对象发布到新远端。sub dir、ref、base commit、run 分支、clean state、父链和 trailer 在每次发布前校验；`HE_GIT_PUSH=false` 时所有远端写入统一跳过，仅保留本地生命周期。candidate 内容由确定性占位 patch 真实落盘并 commit，message 固定包含问题、分析、改动、追溯和 `Harness-Run-Id` 等 trailer；推送最多立即重试三次、间隔五秒，失败同时持久 `push_failed` 与 `blocked(push)` 并保留 candidate。

`HE_GIT_PUSH` 是远端写入的总开关，`HE_GIT_PUSH_URL` 可把写入指向可写 fork；组合根把同一个 workspace 实例传给 prepare、candidate 和 retention；只提供 prepare 的测试注入显式关闭后续 candidate 调度，不会回退到默认真实 manager。Git 超时或任务取消时先终止并回收整个子进程组，再返回可重试错误，避免旧 push 与下一次重试重叠。Git 失败通过统一分类器落到状态机：任何 push 失败进入 `blocked(push)`，可重试 patch/commit 进入 `blocked(patch)`，永久 patch/commit 进入 failed，并在持久状态中保留 `patch`/`commit` 原始 error stage。

run 的 `push_status` 是最近一次 push 的聚合状态：candidate 发布成功时与 round 同事务写 `succeeded/pushedAt`，终态失败与 round 同事务写 `failed/pushError`，push block 也同步该聚合字段；因此 RunDetail 工作区与迭代卡不会在正常、失败或本地模式下互相矛盾。

`HE_GIT_PUSH=false` 时 candidate 仍真实落盘并 commit，但同一事务把 round 置为 `status=skipped`、`push_status=skipped`，并把 run 的 `push_status` 置为 `skipped`；不会记录伪 push 成功，也不会进入评测。RunDetail 与迭代卡统一显示“本地候选/未推送”，避免把本地候选误读为远端已发布。该模式不新增事件类型，`candidate_committed` 保留为最后的事实事件。

候选 ref 是 `refs/heads` 下的真实分支 `evo-candidate/{date}-{run}-rN`，顶级目录与 run 分支的 `evo` 不同名，避开 git 的 ref 前缀冲突（2026-12-08 起，见 [2026-12-08-candidate-branch-push](2026-12-08-candidate-branch-push.md)；此前曾存于 `refs/tags`）。本地候选分支与远端同名。迁移前持久化的旧 `evo/{date}-{run}/candidate/rN` tag 按旧语义解析与清理。这样接受时仍可对 candidate 执行精确 `--force-with-lease`，随后切回 run 分支、只允许 fast-forward、非 force 推送并删除候选分支；拒绝时只删除候选分支，run 分支和已接纳轮次不变。accepted/rejected 是吸收态，相反方向或再次改写返回 stage conflict。

接纳本身也是可重放状态机：首次尝试从 evaluated commit amend；失败后只复用已验证同一 tree、`Harness-Evaluated-Commit`、`Harness-Run-Id` 和 accepted verdict 的本地/run 分支提交，已存在的远端 candidate 与 run 分支步骤视为幂等成功。run 分支发布成功后，远端/本地 candidate 删除都只是 best-effort；失败写入 `cluster_accepted.payload.cleanupError`，不会把已落地的接纳改成 blocked。只有 reject 切回 run 分支失败仍阻断。

prepare handler 结束后，组合根通过 terminal lifecycle 自动排队 `evolution_advance`，由生产 handler 从真实持久轮次发布第一轮 candidate；持久层用条件更新原子 claim 一个 pending 轮次，前序轮次仍为 patching/pushing/evaluating/deciding/failed 时后续 pending 轮次不会越序，accepted/rejected 后才解锁下一轮，并发或重复 advance 也只允许一次发布。该 hook 仍先释放既有 sync job 锁，并执行保留活动 run 的 workspace 清理。prepare 的 0–4 cursor 每个 checkpoint 都可恢复，轮次插入和最终 `running` 标记在重试时不会重复候选或覆盖已接纳分支。

## Alternatives considered

直接把 candidate 建成 run 分支的子分支会被 Git 的文件/目录 ref 冲突拒绝；candidate 可见名改为独立前缀分支的决策见 [2026-12-08-candidate-branch-push](2026-12-08-candidate-branch-push.md)；把 run 分支和 candidate 都改成 force push 会让已接纳历史可被覆盖。集中放在调用方做 workspace、patch 和 Git 校验会让未来引擎绕过 branch/base/clean/trailer 边界，因此这些校验留在统一 Git workspace 服务。

## Consequences

prepare、candidate 和接纳/拒绝现在都有真实文件、commit、远端 ref、持久轮次与事件证据，可用临时 bare remote 完整复现。run 分支初始建立即发布，candidate 分支承载每轮临时对象；m5-10 仍需在 evaluation 完成后继续下一轮并决定终态，m5-11 仍需自动退避和崩溃恢复。V1 patch、confidence 和评测分数仍为占位，但执行路径、状态机和安全边界是真实实现。
