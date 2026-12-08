# Agent Note: 自进化候选从 tag 改为分支推送

Status: implemented

[English](2026-12-08-candidate-branch-push.en.md) | 中文

## Problem

候选 ref 自 m5-09 起以 `refs/tags` 存储（背景见 [2026-10-28-git-candidate-workspaces](2026-10-28-git-candidate-workspaces.md)）：托管平台上候选不可见为可 checkout 的分支，无法直接开 PR 或本地比对；本地哈希分支名与远端 tag 名两次映射增加排查成本；解析、租约与删除各挂一套 tag 专用函数。维护者（2026-12-08）明确要求：候选必须是远端真实分支，与 run 分支的前缀冲突通过修改候选 ref 前缀解决，不再用 tag。

## Decision

候选 ref 改为 `refs/heads` 下的真实分支 `evo-candidate/{YYYYMMDD}-{runId}-r{n}`：顶级目录 `evo-candidate` 与 run 分支顶级目录 `evo` 不同名，永不构成 git ref 的目录前缀冲突；名字可直接读出所属 run；本地候选分支与远端同名，`candidate_local_branch` 的哈希映射只对旧格式保留。推送、租约、解析与删除按 ref 格式分流：新格式走 `refs/heads`（`ls-remote --heads`、`:refs/heads/` 删除），迁移前持久化的旧 `*/candidate/r{n}` 继续按 tag 语义解析、`--force-with-lease` 改写与删除；不做数据迁移，不批量删存量 tag，创建新候选时旧格式被格式校验拒绝。生命周期语义不变：push 仍是评测前置条件，接纳 amend + fast-forward run 分支，拒绝只删候选分支。

## Alternatives considered

继续用 tag 被提出人否决：平台不可见、不可 checkout、双名映射。把候选建成 run 分支的子路径分支（`evo/{date}-{run}/candidate/rN`）被 git 文件/目录 ref 冲突拒绝，这正是当初退到 tag 的原因；改 run 分支命名会破坏既有 run 快照与远端分支兼容。泛化顶层目录（如 `candidate/`）与既有 `evo/` 命名失去可读对应，`evo-candidate/` 前缀保持一眼可辨。

## Consequences

托管平台上每轮候选是可 checkout、可开 PR 的真实分支，排查只看一个名字；`refs/tags` 不再产生新候选。旧 run 的兼容路径由 m5-09 专门用例锁定；候选分支名进入发布校验的合法分支集合（与 `harness-candidate/{16 位哈希}` 并列）。
