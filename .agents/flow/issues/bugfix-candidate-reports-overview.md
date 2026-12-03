# 在候选规则配置中复用工作区 bad case 列表

[English](bugfix-candidate-reports-overview.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-104
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/web/src/**
  - apps/api/app/**
  - apps/api/tests/**
  - packages/contracts/**
  - tests/e2e/**
  - plans/ui-prototype-v2/harness-evolution.html
  - plans/evidence/candidate-rules-overview/**
  - .agents/flow/issues/bugfix-candidate-reports-overview*
  - .agents/notes/**
adr:
  - ../../notes/implemented/feature/2026-11-26-target-candidate-sources.md
github:
  number: 773
  url: https://github.com/Shadow-Azure/harness-evolution/issues/773
```

## 背景

用户在编辑来源规则时需要核对工作区上报、触发点、轨迹状态和已有归因。精简卡片只展示单个来源的部分字段。

## 目标

在规则配置右侧按类型和标签筛选上报。结果沿用总览的九列表格与分页，支持查看整个工作区或单张来源卡。

## 设计依据

[API 设计 §4.18 工作区 bad case 列表](../../../plans/fullstack-design/05-api-design.md#418-总览与空间-session-列表v2)

## 实现内容

复用总览表格、分页和工作区查询。按卡片查看时使用所选时段、精确来源身份、上报类型和标签。预览中的类型为单选，多个标签取并集，再与类型取交集。标签计数按当前类型在分页前统计。查看全部来源恢复工作区范围，左侧草稿独立保存。

## 实施步骤

1. 让分页查询和计数共用来源身份与标签条件。
2. 将筛选接入配置弹窗与 V2 原型的对象入口，用 seed 上报验证筛选、分页、详情链接和返回全部来源。

## 依赖与交付边界

使用现有工作区可见范围与归因计数。规则的轨迹顺序由候选匹配器判断。

## 独立验证

```sh
node --test tests/e2e/issue-723-candidate-labels.test.mjs
```

## 验收标准

初始列表和总览显示同一页上报。按卡片查看时列表及总数同时收窄，翻页保持范围。重置后可继续编辑同一草稿。

## 门禁与 CI

`pnpm contract:check`、`pnpm typecheck:web`、来源 API 测试及浏览器测试。

## 非目标

新增对象向导继续使用单列布局与临时查看弹窗。
