# 贯通模型对单条归因结论的置信度

[English](bugfix-local-attribution-confidence.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-112
milestone: bugfix
depends:
  - bugfix-18
priority: P2
status: in-progress
scope:
  - attribute-badcases/**
  - apps/api/app/service/**
  - apps/api/app/db/crud/**
  - apps/api/app/third_party_api/ai_agent/attribution_case_tools.py
  - apps/api/tests/**
  - apps/web/src/**
  - packages/contracts/**
  - tests/e2e/**
  - .agents/flow/issues/bugfix-local-attribution-confidence*
  - .agents/notes/implemented/bug-fix/2026-11-22-attribution-rule-confidence*
  - attribute/README*
  - plans/fullstack-design/07-backend-implementation.md
adr:
  - ../../notes/implemented/bug-fix/2026-11-22-attribution-rule-confidence.md
github:
  number: 811
  url: https://github.com/Shadow-Azure/harness-evolution/issues/811
```

## 背景

本地归因执行器把每条报告写为零分，详情与步骤四将未计分的历史报告显示为 0%。

## 目标

让模型根据本例证据评估对所选结论的把握，报告、数据库和页面使用模型给出的同一个分数。

## 设计依据

[后端实施 §5.5.2](../../../plans/fullstack-design/07-backend-implementation.md#552-聚类三层分组--审查--评分) 定义单例证据评分和簇级评分的边界。

## 实现内容

模型在归因时同时给出结论及 0 到 1 的数值。脚本要求传入 `--confidence`，工具与服务端按同一契约校验。读接口解释历史缺分标记，页面显示“未提供”。

## 实施步骤

1. 将置信度加入模型指令、脚本参数、工具输入和报告复核。
2. 对齐报告、入库与读接口的分数。
3. 用三态结论、冻结快照、历史记录和页面用例验收。

## 依赖与交付边界

三信号规则属于离线规则引擎。旧执行快照沿用冻结的脚本契约，历史报告及反馈版本保留原值。

## 独立验证

运行 `pnpm test:api -- tests/test_attribution_confidence.py tests/attribution/test_local_runtime.py tests/attribution/test_case_tools.py` 和 `pnpm contract:check`。合成候选在文件、数据库和详情中同分，带缺分标记的历史报告返回 null。

## 验收标准

三种结论均接受模型给出的有限分数，包括 0 和 1。缺分和非法值会被新脚本拒绝。缓存复用原报告，步骤四和错误详情区分真实零分与未提供。

## 门禁与 CI

运行 API 与 Web 的相关测试、类型检查、契约检查和流程门禁。

## 非目标

簇级模型评分、低置信入簇门槛及历史报告批量重算单独管理。
