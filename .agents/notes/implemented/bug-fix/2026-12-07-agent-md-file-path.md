# Agent Note: Agent 目标定义接受单文件形式

Status: implemented

[English](2026-12-07-agent-md-file-path.en.md) | 中文

## Problem

目标配置把 agent 成员的 `subDir` 固定为「目录，其下必须有一个 `AGENT.md`」，而 Agent 的真实形态是单个 Markdown 文件：Claude Code 的 subagent 就是 `.claude/agents/<name>.md`（frontmatter + 正文），仓库里通常不存在 `AGENT.md` 这个文件。结果用户按真实仓库填写 `agents/explore.md` 时，目标版本解析会去找 `agents/explore.md/AGENT.md` 返回 `TARGET_CONTENT_UNRESOLVED`，workspace 准备在 `subdirectory` 阶段报「target subdirectory is not a directory」，配置根本无法使用。评测平台适配层早已容忍 `agents/<name>.md`（`_platform_asset_path` 剥掉 `.md`），校验与解析却比它严格，两层自相矛盾。

## Decision

- agent 成员的 `subDir` 兼容两种形式：目录形式读 `{sub_dir}/AGENT.md`（兼容 `agent.md`），文件形式把以 `.md`（大小写不敏感）结尾的路径本身当作定义。判定逻辑收敛在 `service/evolution/definition_path.py` 的 `split_definition_file_path`，校验、内容解析、冻结共用同一判定。
- 文件形式只放宽给 agent：skill 本就是「目录 + SKILL.md」约定，knowledge 的 `subDir` 是文档范围前缀，两者对 `.md` 结尾的 `subDir` 仍报 `sub_dir_format`。
- 全链路对齐：`TargetContentResolver` 与 `TargetDefinitions.freeze` 直接读该文件并沿用原 body hash 口径；workspace 的 `git cat-file -t` 检查对文件形式接受 `blob`；补丁允许路径沿用 `X/**` 语义（applier 已把 `X/**` 视为含 `X` 本身），无需改动。
- body hash、Session 关联、缓存键与错误面（`TARGET_CONTENT_UNRESOLVED` + reason）全部不变，文件形式只改变定义文件的定位方式。

## Alternatives considered

- **把 `subDir` 拆成 `dir` + `file` 两个字段**：否决。数据库列、OpenAPI、前端表单都要动，迁移成本远超收益；目录形式已经隐含「子目录 + 固定文件名」的映射，文件形式只是让这个隐含映射显化。
- **对 skill/knowledge 一起放开文件形式**：否决。skill 的真实形态就是目录（`SKILL.md` + 附属资源），knowledge 的 `subDir` 不是定义路径而是检索范围，放开只会引入与真实形态不符的配置面。
- **只在前端把 `.md` 路径转换成目录 + 文件名**：否决。校验在后端，绕过校验的转换会掩盖矛盾而不是解决它，且服务端解析仍会拼出错误路径。

## Consequences

- 用户可以直接把 Claude Code 仓库的 `.claude/agents/<name>.md` 路径填进 agent 成员，版本解析、冻结、workspace、候选补丁四个环节行为一致，各有测试锁定。
- 以 `.md` 结尾的真实目录名（如 `docs/faq.md/`）不能再作为 skill/knowledge 成员的 `subDir`；这是有意收紧，不是回归，因为该形态从未被定义语义覆盖。
- Windows 检出的路径长度仍是 git 内容读取的既有约束（mirror 路径超过 `MAX_PATH` 时 `git show` 报 Filename too long）；本 issue 的 worktree 曾因此触发过一次，与本决策无关，留作独立观察项。关联：[issue](../../../flow/issues/bugfix-agent-md-file-path.md)。
