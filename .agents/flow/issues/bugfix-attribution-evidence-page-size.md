# 将归因证据的单页读取上限提高到 256 KiB

[English](bugfix-attribution-evidence-page-size.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-80
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/app/third_party_api/ai_agent/attribution_case_tools.py
  - apps/api/tests/attribution/test_case_tools.py
  - .agents/**
adr:
  - ../../notes/implemented/bug-fix/2026-11-30-attribution-evidence-page-size.md
github:
  number: 682
  url: https://github.com/Shadow-Azure/harness-evolution/issues/682
```

## 背景

内网接入后，真实长 Session 的归因读取频繁超时。Linux 显式关闭 bubblewrap 时，Claude 通过受限的 `read_evidence` 逐页读取当前 case。原来的 16 KiB 上限没有为长轨迹的串行翻页预留足够的模型往返预算。完整读取 1 MiB 证据约需 64 次工具调用。文件访问范围由当前 case 白名单和路径校验决定，与单页大小独立。

## 目标

- 将单页证据读取上限提高到 262,144 字节，使完整读取 1 MiB 证据约需 4 次调用。

## 设计依据

- [07 §5.5.1 AI Agent Provider 出站适配层](../../../plans/fullstack-design/07-backend-implementation.md) 将隔离的 Skill 执行放在 Provider 层。
- [Claude Code 的 MCP 工具响应限制](https://code.claude.com/docs/en/mcp#raise-the-limit-for-a-specific-tool) 支持按工具声明内联上限。长结果默认可能变为落盘引用，而受限归因只开放证据读取和报告提交工具。

## 实现内容

- 提高服务器每页读取上限，并为 `read_evidence` 单独声明 MCP 文本上限。
- 验证 UTF-8 字符跨页、字节游标、越权路径拒绝和 stdio 工具响应。

## 实施步骤

1. 调整读取上限及工具元数据。
2. 用合成长证据验证分页并补录 Agent Note。

## 依赖与交付边界

- 依赖现有的 Claude case tools 和 MCP stdio 服务。
- 交付范围为证据工具、归因测试和配套流程记录。

## 独立验证

```sh
pnpm verify:flow
pnpm test:api
```

- 用跨越 256 KiB 边界的合成 UTF-8 文件断言首个游标和完整往返内容，并通过 stdio 读取完整大页。
- 使用内网长 Session 复测归因耗时和翻页次数。

## 验收标准

- 单次读取最多 262,144 字节，`next_offset` 能从完整字符边界续读。
- stdio 保留大页内容与游标，路径校验继续拒绝白名单外的路径。

## 门禁与 CI

- 常规 API 测试与流程门禁。

## 非目标

- 调整归因时限、开放通用文件读取或修改 Provider 的全局 MCP 上限。
