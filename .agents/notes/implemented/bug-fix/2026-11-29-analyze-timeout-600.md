# Agent Note: 单次 analyze 调用上限提高到 600 秒

Status: implemented

[English](2026-11-29-analyze-timeout-600.en.md) | 中文

## Problem

2026-11-29 09:40:57（+08:00），生产 workspace `01M7KJ05ENF9784GPBDV544VB0` 的 full run `01M8JFCRZ5Y935231XGC0QYD4X` 在第 5/7 步「聚类与严重度」失败，错误为 `AgentProviderError: claude-code analysis call was cancelled`（[GitHub #678](https://github.com/Shadow-Azure/harness-evolution/issues/678)）。`cluster.review` 的 `ai_agent_call` 记录 `outcome=error`、`latencyMs=300420`，正好撞上 `ANALYZE_TIMEOUT_SECONDS = 300`；传输层在超时后对进程组发 SIGINT、宽限期后 SIGKILL，并把结果归一为 `cancelled`，真实 provider 的 strict 策略再把 `ClusterAIFailure` 传播成 run failed。

这不是输入规模或缓存问题：同一对象、同一版本、同一窗口的上一个 run `01M8H33…TMGR0B` 用 110.6s 完成同一调用（34,327 输入 / 11,499 输出 token，`MiniMax-M3.1-Flash[1m]`），本次 24/24 缓存复用、19 个归因草稿一致。调用本来在预算内，只是慢尾超过了 300s；一次慢调用不应把整条 run 判失败。首次调用与提交缺失后的反馈重试共用这一常量，重试也面对同样的慢尾。300s 是代码常量而非部署开关，见 [Claude Code analyze 的提交工具面与写权限](2026-11-23-claude-analyze-tool-surface.md)。

## Decision

把 `apps/api/app/third_party_api/ai_agent/base.py` 的 `ANALYZE_TIMEOUT_SECONDS` 从 300 提高到 600，首次 `analysis` 调用与反馈重试都沿用这一常量；不改传输层的 SIGINT→SIGKILL 语义，不改 `EDIT_TIMEOUT_SECONDS = 1800` 与 skill 时限，不改 strict/degrade 失败策略，也不为 `cancelled` 增加自动重试。`apps/api/tests/test_ai_agent_factory.py` 锁定常量为 600，`apps/api/tests/test_ai_agent_claude_code.py` 用常量而不是字面量断言首次调用与重试的超时。

## Alternatives considered

- **保持 300s，让慢尾失败**：本次生产失败正是 300s 硬顶造成的，继续保留会把已知可完成的调用重新判失败；拒绝。
- **把超时改成 `HE_AI_AGENT_*` 部署开关**：需要新增配置、文档与启动校验，且当前只有一个明确需求值；拒绝。
- **对 `cancelled` 自动重试**：会重复已消耗的模型调用与费用，并改变失败语义；本 issue 明确不改重试语义；拒绝。
- **延长到 1800s 与 edit 对齐**：没有证据表明 analyze 需要 edit 级预算，过长的单调用会放大资源占用和故障发现时间；拒绝。

## Consequences

- 单次 `analyze` 最长等待 600s；若首次提交缺失触发一次反馈重试，最坏约 1200s。job runner 每 15s 续租，不被该时长打断。
- 超过 600s 仍未完成的调用仍按原语义失败为 `cancelled`，strict 策略与错误契约不变；本次只把慢尾的成功窗口从 300s 放宽到 600s。
- 没有 API、契约、UI 或部署配置变化；测试与 Agent Note 随常量一起更新。
