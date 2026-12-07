# Agent Note: analyze 超时改为子类读取的 .env 配置项

Status: implemented

[English](2026-12-07-analyze-timeout-env-config.en.md) | 中文

## Problem

单次 analyze 的硬超时长期是 `apps/api/app/third_party_api/ai_agent/base.py` 的代码常量 `ANALYZE_TIMEOUT_SECONDS = 600`。2026-11-29 的 Note [把单次 analyze 上限提高到 600 秒](2026-11-29-analyze-timeout-600.md) 记录了 300 秒触顶的生产 run，并明确当时不新增部署开关；2026-12-07 提出人再次反馈慢模型仍会撞上 600 秒并报 `cluster.review failed`（[GitHub #862](https://github.com/Shadow-Azure/harness-evolution/issues/862)），要求允许按环境配置、默认仍为 600。固定常量意味着每次调整都要重发代码。

## Decision

在 `apps/api/app/config.py` 新增 `ai_agent_analyze_timeout_seconds`（默认 600、`gt=0`），用 `AliasChoices` 接受 `AI_AGENT_ANALYZE_TIMEOUT_SECONDS` 与 `HE_AI_AGENT_ANALYZE_TIMEOUT_SECONDS`。解析放在子类 `ClaudeCodeProvider.analyze_timeout_seconds`：绑定 settings 时读配置值，未绑定 settings 时回落 `ANALYZE_TIMEOUT_SECONDS = 600`；首次 analyze 与提交缺失后的反馈重试共用该值。父类 `AIAgentProvider` 与 base 常量只保留协议与默认值，不读取配置。`.env.example` 与 `docs/ai-agent.md` 登记该键；本次不为任何部署写入非默认值。

## Alternatives considered

- **继续把常量调大**：每次换模型都要发版，且慢环境与快环境被迫共用同一上限；拒绝。
- **在父类 `AIAgentProvider` 或 base 常量处读取配置**：父类只定义出站协议，不应绑定某个后端的墙钟预算；也违背“在子类里修改”的要求；拒绝。
- **由 Deploy 注入固定值**：当前没有环境需要非默认值，注入会把部署与默认值耦合；保留为运维手工 `.env` 配置；拒绝。
- **对超时自动重试**：会重复模型调用与费用，并改动失败语义，超出本 issue；拒绝。

## Consequences

- 单次 analyze 最长等待配置值（默认 600 秒）；首次与反馈重试各自使用该预算，最坏约两倍，但重试次数不变。
- 慢模型环境可以不发版调大超时；非法（≤0 或非整数）值启动失败，不会静默缩短调用。
- 未绑定 settings 的 provider（测试或直接构造）行为不变；edit/skill 超时、SIGINT→SIGKILL 语义、strict/degrade 策略与重试次数均未改动。
- 没有 API、契约、数据库或 UI 变化；部署不注入该键。
