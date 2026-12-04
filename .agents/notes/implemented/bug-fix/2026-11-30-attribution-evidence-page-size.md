# Agent Note: 归因证据分页容量

Status: implemented

[English](2026-11-30-attribution-evidence-page-size.en.md) | 中文

## Problem

在 Linux 的受限归因模式中，Claude 必须从 `read_evidence` 的每个响应取出字节游标，再读取下一页。16 KiB 的页上限使长轨迹的串行调用消耗归因时限。内网真实长 Session 暴露了这一容量缺口。

## Decision

每页读取最多 262,144 字节。文件白名单、路径校验和 UTF-8 游标继续限定读取。为 `read_evidence` 单独声明 Claude Code 支持的最大内联文本限额，给大页及其 JSON 序列化留出空间。受限模式只有证据读取和报告写入工具，模型需要直接收到响应中的证据和游标。参见 [Claude Code 的 MCP 响应限制](https://code.claude.com/docs/en/mcp#raise-the-limit-for-a-specific-tool)。

## Alternatives considered

只提高归因超时仍会让长证据产生相同次数的模型往返。一次读取整个文件会让单次输出随证据大小增长。

## Consequences

完整读取 1 MiB 证据约需 4 次调用，原来约需 64 次。单页占用的模型上下文增大，实际耗时仍受证据内容和 Provider 影响。跟踪 [GitHub issue #682](https://github.com/Shadow-Azure/harness-evolution/issues/682)。
