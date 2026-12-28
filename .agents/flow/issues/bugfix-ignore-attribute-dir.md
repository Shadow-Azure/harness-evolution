# 在 .gitignore 中忽略 attribute 目录

[English](bugfix-ignore-attribute-dir.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-130
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - .gitignore
  - attribute/README*
  - docs/attribution-workspace*
  - docs/README*
  - docs/architecture*
  - scripts/doc-budgets.manifest.json
  - .agents/flow/issues/bugfix-ignore-attribute-dir*
  - .agents/notes/implemented/process/2026-12-28-ignore-attribute-dir*
adr: [../../notes/implemented/process/2026-12-28-ignore-attribute-dir.md]
github:
  number: 878
  url: https://github.com/Shadow-Azure/harness-evolution/issues/878
```

## 背景

仓库根目录的 `attribute/` 是开发环境归因运行数据的默认落盘位置，API 会在其中写入 Skill 快照、证据归档、日志与报告。`.gitignore` 通过 `attribute/`、`/attribute/*` 和三条 README 白名单排除了运行数据，同时跟踪 `attribute/README*.md` 三份说明文档，因此 `attribute` 目录仍出现在仓库树中。用户要求将整个 `attribute` 目录加入 `.gitignore`。说明文档是常驻现状文档，按「一个事实一个 home」应放在 `docs/`，不能随运行目录一起被忽略或丢失。

## 目标

- 根 `.gitignore` 用单条 `attribute/` 规则忽略整个目录，不再为说明文档设置白名单。
- 将三份归因工作目录说明文档迁入 `docs/`，登记进文档地图、词数预算与双语配对，内容不丢失。
- 文档引用与预算登记随迁移更新，门禁通过。

## 设计依据

- [07 后端实现 §归因 Skill 包目录](../../../plans/fullstack-design/07-backend-implementation.md)：归因包默认落盘到 `attribute/<workspace>/attribute_skill/uploads/<package_id>/`，运行目录不属于源码与文档。
- [docs/AGENTS.md](../../../docs/AGENTS.md)：一个事实一个 home，现状文档进 `docs/`，常驻文档登记预算与索引。
- [.gitignore](../../../.gitignore)：仓库忽略规则的唯一来源。

## 实现内容

- `.gitignore` 删除 `!/attribute/`、`/attribute/*` 与三条 README 白名单，只保留 `attribute/`。
- 将 `attribute/README.md`、`attribute/README.en.md`、`attribute/README.i18n.yaml` 迁为 `docs/attribution-workspace.md`、`docs/attribution-workspace.en.md`、`docs/attribution-workspace.i18n.yaml`，更新语言切换与首段表述。
- `docs/README.md`/`docs/README.en.md` 登记新文档；`docs/architecture.md`/`.en.md` 的工作目录链接改指新页；`scripts/doc-budgets.manifest.json` 的预算键改为 `docs/attribution-workspace.md`。
- 新增 Agent Note 记录迁移与忽略决策。

## 实施步骤

1. 迁移三份文档并更新语言切换与首段表述。
2. 精简 `.gitignore` 的 attribute 规则。
3. 更新文档地图、架构链接与词数预算，重录双语配对。
4. 跑文档与流程门禁并提交 PR。

## 依赖与交付边界

- 依赖：无。
- 交付边界：只改 `.gitignore`、上述三份文档、文档地图/架构链接、词数预算、流程记录与 Agent Note；不改运行时代码，不改历史 flow issue 的 scope，不清理其它已跟踪内容。

## 独立验证

```sh
git check-ignore -v attribute/ws/attribute_output/batch/case/probe_report.json attribute/README.md
git ls-files attribute
pnpm verify:docs
pnpm verify:flow
```

- `git check-ignore` 命中 `.gitignore` 的 `attribute/`。
- `git ls-files attribute` 为空，仓库不再跟踪 `attribute/` 下任何文件。
- 文档与流程门禁通过。

## 验收标准

- 仓库只通过单条 `attribute/` 忽略整个运行目录，新文件与目录均不会出现在 `git status` 中。
- 说明文档可在 `docs/attribution-workspace*.md` 阅读，文档地图、预算与双语配对均登记且一致。
- `docs/architecture*.md` 链接可达，门禁通过。

## 门禁与 CI

- `pnpm verify:docs`、`pnpm verify:flow`、`pnpm lint:docs`、`pnpm test:gates`。

## 非目标

- 不修改归因代码，不迁移历史运行数据。
- 不改历史 flow issue 的 scope。
