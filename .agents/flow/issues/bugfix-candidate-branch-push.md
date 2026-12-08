# 自进化候选推送改用分支：新前缀避让 run 分支，弃用 refs/tags

[English](bugfix-candidate-branch-push.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-127
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/**
  - tests/**
  - plans/**
  - docs/**
  - .agents/**
  - scripts/**
adr: [../../notes/implemented/architecture/2026-12-08-candidate-branch-push.md]
github:
  number: 870
  url: https://github.com/Shadow-Azure/harness-evolution/issues/870
```

## 背景

提出人诉求（2026-12-08）：自进化推送迭代时，每轮候选不再用 tag 推送，候选必须是远端真实分支；候选 ref 与 run 分支的前缀冲突通过修改候选 ref 前缀解决，而不是靠 `refs/tags` 命名空间绕开。

分析过程——现状：run 分支 `evo/{YYYYMMDD}-{runId}` 以分支推送（`_push_run_branch` 写 `{head}:refs/heads/{branch}`，只 fast-forward 不 force）；每轮候选 `evo/{date}-{runId}/candidate/r{N}` 名字是分支路径形态，实际却以 tag 推送：`push_candidate` 写 `{commit}:refs/tags/{ref}`，接纳 amend 用 `--force-with-lease=refs/tags/{ref}` 租约改写，`remote_tag_commit` 以 `ls-remote --tags` 解析，`_delete_remote_tag` 以 `:refs/tags/{ref}` 删除；本地候选工作分支另用哈希名 `harness-candidate/{sha256 前 16 位}`（`candidate_local_branch`），与远端 tag 名互不相认。

分析过程——当初选 tag 的理由（Agent Note `2026-10-28-git-candidate-workspaces`）：git 不允许 `refs/heads/evo/{date}-{run}` 与更长前缀的 `refs/heads/evo/{date}-{run}/candidate/r{N}` 并存，候选可见名要保持 `.../candidate/rN` 就只能进 `refs/tags`。分析过程——tag 方案的代价：托管平台上候选不可见为一根可 checkout 的分支，无法直接基于候选开 PR 或本地比对；候选的运维动作（列分支、拉取、diff）都要绕 tag 语义；本地哈希名与远端名两次映射增加排查成本；解析、租约与删除各挂一套 tag 专用函数。

## 目标

- 新候选 ref 是 `refs/heads` 下的真实分支，前缀与 run 分支无路径冲突；常规路径不再向 `refs/tags` 写任何新候选。
- 候选生命周期语义不变：commit → push 候选 → 评测 → 接纳 amend + fast-forward run 分支 / 拒绝删候选分支；push 仍是评测前置条件，失败进 `blocked(push)` 退避，`/retry` 可恢复。
- 候选改写仍只能改写自己的 ref：接纳 amend 场景继续用 `--force-with-lease` 精确租约，远端 ref 被外部移动时拒绝接纳。
- 在途历史 run 兼容：`candidate_ref` 为旧 `*/candidate/r{N}` 格式时按旧 tag 语义解析、重推与清理，不做数据迁移。
- 前缀约束固化：候选 ref 有格式校验，禁止 `main`/`master` 等保护名，禁止与 run 分支同名或构成其路径前缀。

解决方案——候选分支命名采用 `evo-candidate/{YYYYMMDD}-{runId}-r{N}`（例 `evo-candidate/20261208-ab12cd34-r1`）：顶级目录 `evo-candidate` 与 run 分支顶级目录 `evo` 不同名，`refs/heads` 下两者永不构成目录前缀冲突；名字可直接读出所属 run；本地分支直接用同名，废除 `candidate_local_branch` 哈希映射。实现可在满足上一条约束的前提下微调具体形态。

## 设计依据

- [07 §5.6 单轮执行](../../../plans/fullstack-design/07-backend-implementation.md#56-单轮执行candidate--push--提交评测fullevolutionengineadvance_one_round)：candidate → push → 评测的 git 链路与失败分类边界；本 PR 同步修订该节内 candidate ref 命名与 `refs/tags` 存储的表述。
- [07 §5.8.1 阻塞重试策略](../../../plans/fullstack-design/07-backend-implementation.md#581-阻塞重试策略)：push 失败 `blocked(push)` 与退避语义，本 issue 保持不变。
- [06 §5.5 evolution_rounds](../../../plans/fullstack-design/06-database-design.md#55-evolution_rounds--每簇的迭代轮)：`candidate_ref` 列注释中 tag/head 命名空间分工的表述；本 PR 同步修订。
- [01 §6 部署形态与扩展路径](../../../plans/fullstack-design/01-architecture.md#6-部署形态与扩展路径)：远端产物为 run 分支 + 每轮临时 candidate ref 的总述；本 PR 同步修订。
- [README 决策表 D6/D14](../../../plans/fullstack-design/README.md)：自进化 git 流程与边界决策行；本 PR 同步修订。

## 实现内容

1. `apps/api/app/third_party_api/git/workspace.py`：候选 ref 校验正则改为新前缀格式；`push_candidate` 推 `{commit}:refs/heads/{ref}`，接纳 amend 用 `--force-with-lease=refs/heads/{ref}:{expected}`；候选远端解析改走 `ls-remote --heads`；接纳/拒绝删除改 `git push {remote} :refs/heads/{ref}`；本地候选分支直接用候选分支名，移除 `candidate_local_branch` 哈希映射及其调用点。
2. `apps/api/app/service/evolution/git_candidate.py`：`candidate_ref` 生成改为 `evo-candidate/{date}-{runId}-r{seq}`；恢复路径从持久化 `candidate_ref` 重建 `CandidateWorkspace` 时按格式识别新旧 ref。
3. 兼容旧数据：DB 中 `candidate_ref` 匹配旧 `*/candidate/r{N}` 格式时，解析、租约校验与删除按旧 tag 语义执行（含残留 tag 清理），不迁移数据、不批量删存量 tag。
4. 测试：更新 `tests/m5-09-git-candidate`、`tests/m5-10-placeholder-eval`、`tests/m5-11-evolution-recovery`、`tests/bugfix-11-prepare-resume`、`tests/bugfix-09-git-push-provider`、`tests/bugfix-63-real-eval`、`tests/m12-03-real-patch-eval`、`tests/m24-01-git-single-ref-workspace` 中的候选 ref 字面量；新增断言：候选位于远端 `refs/heads`、接纳/拒绝后候选分支被删、`refs/tags` 无新候选、旧格式 tag 兼容路径可用、非法前缀（`main`/`master`、run 分支名、路径前缀冲突）被格式校验拒绝。
5. 文档：`docs/git-workspace.md`（缓存与克隆、推送节）与 `docs/git-workspace.en.md` 成对更新；`plans/fullstack-design` 的 06/07/01/README D6/D14 相关表述同 PR 修订。
6. Agent Note：新增决策记录说明从 tag 改为分支的诉求与理由，并引用 2026-10-28 旧 Note 的前缀冲突分析；按规则在 `.agents/notes/` 落 bilingual 一对。

## 实施步骤

1. 挂本 issue，开分支实现 workspace 层 ref 格式、推送、解析与删除改造。
2. 改 `git_candidate.py` 候选 ref 生成与恢复路径，兼容旧格式。
3. 更新上述测试集字面量并补新断言，跑聚焦 pytest。
4. 同步修订 `plans/fullstack-design` 与 `docs/git-workspace.md` 双语，重录 i18n。
5. 新增 Agent Note bilingual 一对。
6. 跑门禁（见门禁与 CI），提 PR（标题含 `(#N)`），由提出人确认候选分支形态。

## 依赖与交付边界

- 依赖：无前置 issue；恢复与兼容逻辑基于现有持久化字段 `candidate_ref` / `candidate_commit`。
- 交付边界：`apps/api/app/third_party_api/git/`、`apps/api/app/service/evolution/git_candidate.py`、对应测试、`docs/git-workspace.md` 双语、`plans/fullstack-design` 相关章节、Agent Note。
- 非目标：见下节。

## 独立验证

```sh
cd apps/api && uv run pytest tests/m5-09-git-candidate tests/m5-10-placeholder-eval tests/m5-11-evolution-recovery tests/bugfix-11-prepare-resume tests/bugfix-09-git-push-provider tests/bugfix-63-real-eval tests/m12-03-real-patch-eval tests/m24-01-git-single-ref-workspace -q
pnpm test:api
pnpm verify:flow && pnpm verify:docs
```

- 预期：临时 bare remote 上 `git for-each-ref refs/heads` 出现 `refs/heads/evo-candidate/{date}-{runId}-r1` 且 `refs/tags` 无新候选；接纳后 run 分支 fast-forward 且候选分支被删；拒绝只删候选分支、run 分支不动；`HE_GIT_PUSH=false` 与 push 失败退避行为不变；旧 `*/candidate/rN` tag 兼容用例通过。

## 验收标准

- 常规路径下远端候选 ref 全部位于 `refs/heads`，前缀与 run 分支无冲突；`ls-remote --tags` 不再出现新候选 tag。
- 接纳 amend + fast-forward、拒绝删除、崩溃恢复、push 失败 `blocked(push)` 语义与现状一致，既有用例全绿。
- 历史 run 的旧 tag 候选在接纳/拒绝路径上可正确解析与清理，无数据迁移。
- 非法候选前缀（保护名、与 run 分支同名或前缀冲突）被格式校验拒绝并有测试锁定。
- `docs/git-workspace.md` 双语与设计文档章节同步修订，`verify:docs` 绿。

## 门禁与 CI

- `pnpm lint:api`、`pnpm typecheck:api`、`pnpm test:api`、`pnpm test:gates`。
- `pnpm verify:flow`、`pnpm verify:docs`、`pnpm record:i18n -- .agents\flow\issues\bugfix-candidate-branch-push.md`。
- PR 标题含 `(#N)`（`flow:sync` 回填远端编号后）。

## 非目标

- 不改 patch 生成、评测契约、聚类与前端展示；评测网关收到的 `ref` 字段只是值变化，字段语义不变。
- 不改 run 分支命名（`evo/{date}-{runId}`）与其 fast-forward 推送语义。
- 不迁移历史 DB 数据，不批量删除存量候选 tag，只在实际触达的接纳/拒绝/恢复路径清理。
- 不改 `HE_GIT_PUSH` / `HE_GIT_PUSH_URL` / provider fork 机制与凭据策略。
