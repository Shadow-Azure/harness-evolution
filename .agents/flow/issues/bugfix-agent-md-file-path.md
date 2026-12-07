# Agent 目标支持直接指向 Markdown 定义文件

[English](bugfix-agent-md-file-path.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-125
milestone: bugfix
depends: []
priority: P2
status: ready
scope:
  - apps/api/**
  - apps/web/**
  - packages/**
  - docs/**
  - plans/**
  - .agents/**
adr: [../../notes/implemented/bug-fix/2026-12-07-agent-md-file-path.md]
github:
  number: 861
  url: https://github.com/Shadow-Azure/harness-evolution/issues/861
```

## 背景

Agent 目标配置目前只接受目录形式的子目录，服务端固定读 `{sub_dir}/AGENT.md`（兼容 `agent.md`）作为定义。这与 Agent 的实际形态不一致：Claude Code 的 subagent 本身就是一个 Markdown 文件（如 `.claude/agents/explore.md`，YAML frontmatter + 正文），仓库里并不存在以 AGENT.md 命名的文件。评测平台适配层已经容忍 `agents/<name>.md` 形式（`_platform_asset_path` 会剥掉 `.md`），但目标校验、内容解析、workspace 目录检查与候选补丁允许路径仍按目录处理，直接填 `agents/explore.md` 会在 `subdirectory` 阶段报「target subdirectory is not a directory」，或读成 `agents/explore.md/AGENT.md` 返回 `TARGET_CONTENT_UNRESOLVED`。

## 目标

- agent 成员的子目录字段兼容两种形式：目录形式读 `{sub_dir}/AGENT.md`（兼容 `agent.md`），文件形式把该 `.md` 文件本身作为定义。
- 文件形式全链路可用：目标版本解析（body hash）、定义冻结快照、workspace 准备检查、候选补丁允许路径。
- skill 与 knowledge 成员维持目录形式不变：skill 本就是「目录 + SKILL.md」约定，knowledge 子目录是文档范围前缀。
- 前端表单与向导文案说明两种形式，错误提示不再误导为只能填目录。

## 设计依据

- [18 §多成员进化目标](../../../plans/fullstack-design/18-multi-member-evolution-target.md)：成员级 `sub_dir` 与定义冻结「逐成员读 `{sub_dir}/SKILL.md` 或 `AGENT.md`」的现状；本 issue 在该约定上为 agent 追加文件形式。
- [15 §V1/V2 差距分析](../../../plans/fullstack-design/15-v1-v2-gap-analysis.md)：agent body 取 `AGENT.md`（兼容 `agent.md`）计算 `definition_hash`；文件形式只是改变定义文件的定位方式，body hash 口径不变。
- [05 §API 设计 targetVersion 口径](../../../plans/fullstack-design/05-api-design.md)：裸 git ref 读 `repoUrl/subDir/SKILL.md` 或 `AGENT.md` 算 `digest:` 的稳定错误语义；文件形式沿用同一 resolver 与错误面。
- [Claude Code 官方文档：创建自定义 subagent](https://code.claude.com/docs/en/sub-agents)：subagent 是 `.claude/agents/<name>.md` 单文件定义。

## 实现内容

1. 新增 `service/evolution` 内共享的路径判定 helper：`subDir` 以 `.md`（大小写不敏感）结尾时视为文件形式，拆成父目录 + 文件名；否则维持目录形式。
2. `targets.py` 成员校验：仅 agent 成员接受文件形式；skill/knowledge 的 `.md` 结尾子目录仍报 `sub_dir_format`。
3. `target_content.py` 解析：agent 文件形式直接读该文件并按原口径 `definition_file_hash` 计算 `digest:`，失败仍返回 `TARGET_CONTENT_UNRESOLVED`；目录形式行为不变。
4. `target_definition.py` 冻结：文件形式读该文件，快照 `path` 记录实际文件路径。
5. `third_party_api/git/workspace.py`：`git cat-file -t` 校验按文件形式接受 `blob`，目录形式仍要求 `tree`。
6. `patch_source.py` 允许路径：文件形式放行该文件本身与其子树（候选补丁仍写 `{sub_dir}/.harness-evolution/`）。
7. 前端 `TargetFormDialog`：agent 成员的子目录输入占位符与提示说明两种形式；`LaunchWizard` 错误文案同步。

## 实施步骤

1. 写路径判定 helper 与成员校验改动，补校验单测。
2. 改 resolver 与 freeze 的文件形式读取，补解析单测。
3. 改 workspace 检查与补丁允许路径，补集成单测。
4. 改前端表单提示与向导文案，补组件测试。
5. 新增 Agent Note；跑门禁并提交 PR。

## 依赖与交付边界

- 依赖：无。
- 交付边界：agent 目标定义文件定位与上述四个后端模块、目标表单/向导文案、对应测试与 Agent Note；不改数据库列、不改 OpenAPI 字段、不改匹配口径。
- 非目标：skill/knowledge 不支持文件形式；不支持远端 URL 或仓库外路径；不改 body hash 归一化；不迁移存量配置。

## 独立验证

```sh
cd apps/api && uv run pytest tests/m28-01-multi-member tests/m13-01-body-hash-attribution -q
pnpm test:web -- TargetFormDialog
pnpm verify:flow && pnpm test:gates
```

- 预期：agent 成员 `subDir=agents/explore.md` 通过校验、按文件解析出 `digest:`、workspace 检查通过、补丁允许路径包含该文件；skill 成员填 `.md` 结尾子目录仍被拒；目录形式全部回归不变。

## 验收标准

- agent 成员目录与文件两种形式在版本解析、冻结、workspace、补丁四个环节行为一致且有测试锁定。
- skill/knowledge 的目录约束与现有错误码不变，`sub_dir_format` 仍覆盖非法路径。
- 前端两种形式提示可见，向导错误文案不再声称 agent 只能是目录。
- 全量相关门禁绿：`pnpm test:api`、`pnpm lint:api`、`pnpm typecheck:api`、`pnpm test:web`、`pnpm verify:flow`。

## 门禁与 CI

- `pnpm test:api`、`pnpm lint:api`、`pnpm typecheck:api`、`pnpm typecheck:web`、`pnpm test:web`。
- `pnpm verify:flow`、`pnpm test:gates`、`pnpm record:i18n` 配对检查。

## 非目标

- 不让 skill 或 knowledge 目标接受单文件定义。
- 不支持仓库内 `.md` 之外的扩展名，也不引入仓库外或远端文件引用。
- 不改动 Session 关联、body hash 匹配与缓存键口径。
