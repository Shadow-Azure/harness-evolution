# 将单次 AI 分析调用上限从 300 秒提高到 600 秒

[English](bugfix-analyze-timeout-600.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-79
milestone: bugfix
depends: []
priority: P2
status: ready
scope:
  - apps/api/app/third_party_api/ai_agent/base.py
  - apps/api/app/third_party_api/ai_agent/claude_code.py
  - apps/api/tests/**
  - .agents/**
adr: []
github:
  number: 678
  url: https://github.com/Shadow-Azure/harness-evolution/issues/678
```

## 背景

2026-11-29 09:40:57（+08:00），生产 workspace `01M7KJ05ENF9784GPBDV544VB0` 启动 full run [01M8JFCRZ5Y935231XGC0QYD4X](http://8.149.232.63/workspaces/01M7KJ05ENF9784GPBDV544VB0/evolution/runs/01M8JFCRZ5Y935231XGC0QYD4X)：对象 `skill:codespec-subagent-driven-development`、版本 `openspec-cn-main-copy-ar-a7ec200-claude-core`、窗口 `2026-10-30`~`2026-11-28`。

run 在 09:45:58 于第 5/7 步「聚类与严重度」失败，错误为：

```text
cluster.review failed: AgentProviderError: claude-code analysis call was cancelled
```

事件显示 `cluster.review` 的 `ai_agent_call` 为 `outcome=error`、`latencyMs=300420`；`/steps/clusters` 为 `failurePolicy=strict`、`clusters=0`。单次 `analyze` 的硬上限由 `apps/api/app/third_party_api/ai_agent/base.py` 的 `ANALYZE_TIMEOUT_SECONDS = 300` 固定；进程在 300s 被 SIGINT→SIGKILL、归一为 `cancelled`，真实 provider 的 strict 策略（#521）再把 `ClusterAIFailure` 传播成 run failed。

这不是输入规模问题：同对象、同版本、同窗口的上一 run `01M8H33…TMGR0B` 在 2026-11-28 20:48 用 110.6s 完成同一 `cluster.review`（34,327 输入 / 11,499 输出 token，`MiniMax-M3.1-Flash[1m]`），本次 24/24 缓存复用、19 个归因草稿与其一致，说明调用本来在预算内，但慢尾会超过 300s。提出人要求把该上限提高到 600 秒，避免慢尾直接把整 run 判失败。

## 目标

- 将单次 `analyze` 的硬上限从 300 秒提高到 600 秒；首次调用与失败后的反馈重试共用同一常量。
- 只改常量与配套测试/说明，不改变 `edit`/skill 时限、失败策略或重试语义。
- 用单测锁定 600，并在 Agent Note 记录本次生产证据与影响。

## 设计依据

- [`plans/fullstack-design/07-backend-implementation.md` §5.5.1 AI Agent Provider 出站适配层](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/07-backend-implementation.md)：`analyze` 是稳定的结构化分析能力面，单次调用由 provider 硬超时约束；本 issue 只调整该上限，不改能力协议。
- [Agent Note：Claude Code analyze 的提交工具面与写权限](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/bug-fix/2026-11-23-claude-analyze-tool-surface.md)：说明 `ANALYZE_TIMEOUT_SECONDS` 用尽后进程组被 SIGINT→SIGKILL、归一为 `cancelled` 的既有语义；本次沿用。
- 真实模式 strict 策略的既有契约见 issue #521；本 issue 不修改该契约。

## 实现内容

- 在 `apps/api/app/third_party_api/ai_agent/base.py` 将 `ANALYZE_TIMEOUT_SECONDS` 从 `300` 改为 `600`；`claude_code.py` 的首次 `analysis` 调用与反馈重试都引用该常量，因此一起生效。
- 将 `apps/api/tests/test_ai_agent_factory.py` 中 `ANALYZE_TIMEOUT_SECONDS == 300` 的断言改为 600。
- 在 `apps/api/tests/test_ai_agent_claude_code.py` 确认 analyze 传给 runner 的 `timeout_seconds` 等于 `ANALYZE_TIMEOUT_SECONDS`，并避免再写死数字。
- 新增 Agent Note，记录 2026-11-29 的 300s 触顶证据、600s 新预算与影响：单次 `analyze` 最长等待 600s，若提交缺失触发反馈重试，最坏约 1200s；job runner 每 15s 续租，不受该时长影响。

## 实施步骤

1. 修改 `ANALYZE_TIMEOUT_SECONDS` 为 600，确认 `claude_code.py` 两处调用均引用常量。
2. 更新测试断言并补充常量引用的回归断言。
3. 新增 Agent Note，记录证据、决策与最坏耗时。
4. 运行门禁并提交 PR（标题带 `(#N)`）。
5. 合并后按流程把本 issue 置为 done 并关闭。

## 依赖与交付边界

- 依赖：无。
- 非目标：不把超时改成部署配置；不改 `EDIT_TIMEOUT_SECONDS=1800` 或 skill 超时；不为 `cancelled` 增加自动重试；不改 strict 策略、事件契约或 API/UI。
- 交付边界：改动落在 `base.py`、`claude_code.py` 的注释、相关测试与 `.agents/**`；若文档确有硬编码 300，可在 `docs/**` 内做等价更新，并在 PR 说明。

## 独立验证

```sh
pnpm verify:flow
pnpm lint:api
pnpm typecheck:api
pnpm test:api
```

- `pnpm test:api` 中 `test_ai_agent_factory` 断言 `ANALYZE_TIMEOUT_SECONDS == 600`，`test_ai_agent_claude_code` 断言 analyze 的 runner 超时等于该常量，全部通过。
- `pnpm lint:api`、`pnpm typecheck:api`、`pnpm verify:flow` 无报错。
- 生产验证（可选、非本 PR 门禁）：若新 run 仍有超时，`ai_agent_call.latencyMs` 应接近 600000 而非 300000。

## 验收标准

- `ANALYZE_TIMEOUT_SECONDS` 为 600，首次 analyze 与反馈重试都使用 600s 上限。
- 单测覆盖新值与常量引用；CI 全绿。
- Agent Note 已新增并说明证据、影响与最坏耗时。
- 改动范围与 `scope` 一致，未引入配置项、重试或策略变化。

## 门禁与 CI

- `pnpm verify:flow`、`pnpm lint:api`、`pnpm typecheck:api`、`pnpm test:api`，由常规 CI lane 执行。
- 不涉及 OpenAPI 契约变更，无需 `pnpm contract:generate`。

## 非目标

- 不把 300/600 秒做成 `HE_AI_AGENT_*` 部署开关。
- 不调整聚类 strict/degrade 策略或失败语义。
- 不修改评测、推送、编辑等其他阶段超时。
- 不重试或恢复已失败的 run。
