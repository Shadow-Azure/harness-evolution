# 多成员对象的对象级归因报告与存量修复

[English](bugfix-object-level-attribution-reports.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-106
milestone: bugfix
depends:
  - bugfix-102
  - bugfix-68
priority: P2
status: in-progress
scope:
  - apps/api/app/**
  - apps/api/tests/**
  - apps/api/alembic/**
  - apps/api/scripts/**
  - apps/web/src/**
  - packages/contracts/**
  - tests/e2e/**
  - scripts/**
  - plans/**
  - .agents/**
  - package.json
adr: []
github:
  number: 783
  url: https://github.com/Shadow-Azure/harness-evolution/issues/783
```

## 背景

生产进化对象 `01M8WRB9Y7RMGKPYJE1345VADE` 含 `agent:code-generator` 与 `skill:codespec-subagent-driven-development` 两个成员。新 run 第 3 步的 4 条潜在 case 全部是对象级（`member_id=null`），第 4 步却全部投影为 `source=skipped`，没有生成任何归因结论；旧 run 的 4 条 case 则被历史 `_target_for` 首成员兜底持久化为 `code-generator`，当前部署不重写已存在的报告与候选指针，页面继续展示旧归属。

运行列表卡片只显示一个成员是独立的前端缺陷：`EvolutionRunCard.targets[]` 已经返回两个成员，`RunCard.vue` 只读取 `run.target`。第 7 步的评测平台提交失败是另一条独立错误链，不属于本 issue。

设计权威是 `plans/fullstack-design/18-multi-member-evolution-target.md` §5.2/§6.4：潜在关联是对象级，成员只是归因结论。PR #777 已落地“候选对象级 + 显式跳过”的降级；本 issue 补齐对象级报告与存量修复，不把对象级 case 重新归到首成员。

## 目标

- 多成员对象中无法归属单一成员的对象级候选生成一条对象级归因报告，带分类、结论与描述，并进入第 5 步聚类。
- 为已存在的多成员旧 run 提供可重入、可审计的存量修复路径，清理首成员兜底指针后重新归因。
- 运行列表、第 4 步、第 5/6 步一致展示对象级与成员级结果；列表卡片展示全部成员。
- 评测平台提交失败保持独立，不因本 issue 被吞掉或误标。

## 设计依据

- [`plans/fullstack-design/18-multi-member-evolution-target.md` §5.2](../../../plans/fullstack-design/18-multi-member-evolution-target.md)：潜在关联对象级、成员级归因结论、对象级报告与 executor 契约。
- [`plans/fullstack-design/18-multi-member-evolution-target.md` §6.4](../../../plans/fullstack-design/18-multi-member-evolution-target.md)：run 详情四层展示。
- 上一轮实现与限制：`.agents/notes/implemented/feature/2026-12-03-multi-member-object-level-attribution.md`。

## 实现内容

- 归因执行器新增 object scope：对象级候选构造带进化对象 id/name 与全部成员清单的输入，不再在 `_build_input` 前跳过；`AttributionInput`、executor 契约与报告 manifest 标记 `scope=object`。
- 对象级报告以 `member_id=null`、`evolution_object_id` 非空持久化，`StepAttributionRow.objectLevel=true` 且保留 `category/conclusion/description`；`AttributionRunSummary` 区分对象级新增/复用与对象级跳过。
- 新增 `pnpm attribution:repair -- --run <runId> [--dry-run]`：识别候选 `member_id=null`、报告 `member_id` 等于 `run.targets[0].member_id` 的历史首成员兜底，事务内清空候选 `probe_id` 并重新入队；输出审计日志与 dry-run 清单。
- `RunCard.vue` 用 `run.targets[]` 渲染全部成员 chip，空时回退 `run.target`；第 4 步对象级报告显示“对象级 · 分类”，第 5/6 步对象级来源 case 不显示成员名。
- 更新契约、前端测试、API 单测与真实浏览器 E2E；更新 Agent Note 与设计文档。

## 实施步骤

1. 补 `AttributionInput` / executor / report manifest 的对象级 scope 与成员清单，先写失败测试再实现。
2. 改归因 runner：对象级候选进入 `_build_input` 与 executor，生成对象级报告；失败仍写显式 skip，不阻塞成员级报告。
3. 改 `stages.py` 投影、`AttributionRunSummary`、契约与 `RunCard`/`StepAttribution`/`StepCaseTable`。
4. 实现修复 CLI、dry-run 与审计；在合成多成员 fixture 上覆盖旧首成员指针清理与幂等。
5. 补 E2E、Agent Note、设计文档 18 §5.2/§6.4 与验证限制。

## 依赖与交付边界

- 依赖：bugfix-102（#772 的多成员候选与对象级投影基础）、bugfix-68（多成员对象模型）。
- 非目标：不改评测平台提交协议；不在本 PR 批量改写历史报告正文；不为每个成员 fan-out 完整归因。

## 独立验证

```sh
pnpm test:api -- tests/attribution tests/evolution
pnpm test:web -- src/pages/evolution
pnpm contract:check
pnpm test:e2e -- --pattern "multi-member|object-attribution"
pnpm attribution:repair -- --run <runId> --dry-run
pnpm verify:flow
```

- 对象级报告 `member_id=null`、`objectLevel=true`、`category` 非空；旧首成员指针被清理后不再出现；列表卡片显示两个成员；E2E 通过。

## 验收标准

- 新多成员 run 的对象级 case 不再全部 `skipped`：至少生成一条对象级报告，第 4 步可见分类/结论，第 5 步可进入聚类。
- 旧 run 经修复 CLI 后第 4 步不再全部是 `code-generator`；合法成员报告保留，首成员兜底指针被清理。
- 运行列表卡片对同一 run 显示全部成员 chip。
- 第 7 步评测提交失败仍作为独立错误呈现。

## 门禁与 CI

- `pnpm verify:flow`、`pnpm verify:docs`、`pnpm contract:check`、`pnpm test:api`、`pnpm test:web`、`pnpm test:e2e`。
- 覆盖率不低于 80%，新增/更新 Agent Note 与 i18n 配对。

## 非目标

- 不修改评测平台或最终评测提交协议。
- 不把对象级 case 重新归到首成员。
- 不承诺一次 PR 批量修复所有历史 run；先交付可审计 CLI 与单 run 验收。
