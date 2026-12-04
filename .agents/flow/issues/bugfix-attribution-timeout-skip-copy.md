# 归因 Skill 超时提高到 1200 秒并区分对象级跳过原因

[English](bugfix-attribution-timeout-skip-copy.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-110
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/app/config.py
  - apps/api/app/service/evolution/attribution.py
  - apps/api/tests/**
  - apps/web/src/pages/evolution/components/**
  - .env.example
  - tests/e2e/**
  - plans/**
  - .agents/**
adr: []
github:
  number: 804
  url: https://github.com/Shadow-Azure/harness-evolution/issues/804
```

## 背景

生产 run `01M8ZE64EW3R0KTTQ490VWREQ4`（进化对象含 `code-generator` 与 `codespec-subagent-driven-development` 两个成员）有 4 条对象级潜在 bad case。第 4 步的 2 条对象级报告分别解析到成员并生成 `prompt` 报告；另 2 条对象级 Skill 调用在 600 秒上限处超时，job 记录为 `OBJECT_LEVEL_ATTRIBUTION_FAILED`。

页面把 `OBJECT_LEVEL_UNATTRIBUTED` 与 `OBJECT_LEVEL_ATTRIBUTION_FAILED` 合并显示为「对象级未归因 2 个」，文案却只解释「未定位到单一成员」，把执行超时误报成候选没有归属。同一页面还存在口径差异：统计卡「对象级已归因」取 `summary.objectLevelAttributed`（本 run 为 0），运行面板「对象级」取 job 的 `objectLevelAttributed`（本 run 为 2）。分析见 [#802](https://github.com/Shadow-Azure/harness-evolution/issues/802)；提出人已决定把归因 Skill 单次超时上限提高到 1200 秒。

#783 之后，新 run 不再产生 `OBJECT_LEVEL_UNATTRIBUTED`，`_object_level_skip` 已无调用点，但历史 job 仍可能携带该原因，需要保留展示兼容。

## 目标

- 把 `attribution_timeout_seconds` 默认值从 600 秒提高到 1200 秒；`HE_ATTRIBUTION_TIMEOUT_SECONDS` 覆盖语义保持不变。
- 第 4 步按原因拆分对象级跳过：历史 `OBJECT_LEVEL_UNATTRIBUTED` 与当前的 `OBJECT_LEVEL_ATTRIBUTION_FAILED`（报告失败/超时）分别计数、分别文案。
- 展示 `evidenceSkips[].detail` 的脱敏摘要，让操作者能看到「超时」而不是只看到「未定位到单一成员」。
- 消除统计卡与运行面板的对象级计数口径歧义：运行面板改为「对象级输入」，并保留说明。
- 删除无调用点的 `_object_level_skip`；`OBJECT_LEVEL_UNATTRIBUTED` 保留为历史原因并加注释。
- 补配置默认值、前端提示与历史兼容测试；更新 `.env.example`、受影响的流程文档与 Agent Note。

## 设计依据

- [`plans/fullstack-design/18-multi-member-evolution-target.md` §5.2 绑定归因](../../../plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因)：对象级候选走 object scope，报告失败只写显式 skip，不阻塞同批成员级报告。
- [`plans/fullstack-design/18-multi-member-evolution-target.md` §6.4 run 详情](../../../plans/fullstack-design/18-multi-member-evolution-target.md#64-run-详情)：第 4 步按「进化对象 · 归因成员」展示，对象级报告标「对象级」，无报告的对象级候选标「对象级 · 未归因」。
- [V2 原型第 4 步](../../../plans/ui-prototype-v2/harness-evolution.html)：对象级已归因/未归因统计、成员分布与行内「对象级 · 未归因」的既有视觉。
- [#802](https://github.com/Shadow-Azure/harness-evolution/issues/802)：生产证据、原因拆分与 1200 秒决定。
- [Agent Note：多成员对象级归因报告与存量修复](../../notes/implemented/feature/2026-12-04-object-level-attribution-reports.md)：object scope、失败显式 skip 与前端语义。
- [Agent Note：归因 Skill 超时提高到 1200 秒并区分对象级跳过原因](../../notes/implemented/bug-fix/2026-12-04-attribution-timeout-1200.md)：1200 秒决定、失败仍显式 skip、历史原因保留与前端提示边界。

## 实现内容

### 1. 超时上限

- `apps/api/app/config.py` 的 `attribution_timeout_seconds` 默认值改为 1200。
- `.env.example` 的 `HE_ATTRIBUTION_TIMEOUT_SECONDS` 注释改为默认 1200。
- 新增单测锁定默认值，并确认环境变量覆盖仍生效；不改 `ANALYZE_TIMEOUT_SECONDS` 或其他阶段超时。
- 同步 `.agents/flow/issues/bugfix-evolution-pause-latency.md` 中「归因批次 600s / 最长约 10 分钟」的现状描述为 1200s / 最长约 20 分钟；英文侧同步。

### 2. 第 4 步提示拆分

- `StepAttribution.vue` 把 `objectLevelSkipped` 拆成 `objectLevelUnattributed` 与 `objectLevelFailed` 两个 computed；`evidenceUnavailableSkipped` 仍只统计非对象级原因。
- banner 分别渲染：
  - `OBJECT_LEVEL_UNATTRIBUTED`：保留「对象级未归因 N 个：按进化对象关联，未定位到单一成员…」的历史文案；
  - `OBJECT_LEVEL_ATTRIBUTION_FAILED`：显示「对象级报告失败 N 个：归因执行未完成（含超时），已按显式跳过处理」。
- 在 banner 内增加折叠的失败明细：从 `latestJob.observation.evidenceSkips` 取对象级失败项，展示 `badCaseId` 与已脱敏的 `detail`，最多展示 5 条并说明截断；不新增接口。
- 运行面板的「对象级」改为「对象级输入」，加 `title` 说明它统计对象级输入中产出报告的条数（含最终解析到成员的报告），与统计卡的「对象级已归因」区分。

### 3. 死代码与历史兼容

- 删除 `attribution.py` 中无调用点的 `_object_level_skip`。
- `OBJECT_LEVEL_UNATTRIBUTED` 与 `EVIDENCE_UNAVAILABLE_REASONS` 保留，供历史 job 观测与前端展示；在常量处注释「历史原因，新 run 不再产生」。
- 不修改 `AttributionRunSummary`、`StepAttributionSummary` 或 job 观测字段的定义，不新增契约变更。

### 4. 测试

- API：默认 1200、环境变量覆盖、对象级失败仍记 `OBJECT_LEVEL_ATTRIBUTION_FAILED`、删除死代码后既有对象级测试全绿。
- Web：历史 `OBJECT_LEVEL_UNATTRIBUTED` 提示保持；`OBJECT_LEVEL_ATTRIBUTION_FAILED` 显示新文案与 detail；两者同时存在时都显示；运行面板显示「对象级输入」且不误导统计卡。
- 组件测试更新现有 `StepAttributionJobs.test.ts` 的提示断言；必要时补 `StepContent.test.ts` 的运行面板断言。

## 实施步骤

1. 先写配置默认值与前端原因拆分的失败测试（RED）。
2. 改 `config.py`、`.env.example` 与 `StepAttribution.vue`，更新组件测试到 GREEN。
3. 删除 `_object_level_skip`，补历史原因注释，跑对象级归因测试。
4. 更新 `bugfix-evolution-pause-latency` 的现状表与 Agent Note，重录 i18n。
5. 跑门禁并提交 PR；按 `pr-review` / `pr-review-fix` 处理检视意见。
6. 用真实浏览器做第 4 步冒烟，覆盖「历史未归因」与「报告失败/超时」两种 banner；截图与原型对照后写入 PR 描述（不入库）。

## 依赖与交付边界

- 依赖：无；#783 的对象级报告路径已合入。
- 不需要购买或接入外部资源；测试使用 fake provider、组件测试与本地浏览器。
- 非目标：不实现 skipped 候选的重试/存量修复（另开 issue）、不改归因归属与 object scope、不回填历史 run、不改数据库/契约、不改评测或聚类。

## 独立验证

```sh
pnpm test:api -- tests/test_app_config.py tests/attribution
pnpm test:web -- src/pages/evolution/components/StepAttributionJobs.test.ts src/pages/evolution/components/StepContent.test.ts
pnpm typecheck:api
pnpm typecheck:web
pnpm lint:api
pnpm lint:web
pnpm test:gates
pnpm verify:flow
pnpm contract:check
```

- `Settings().attribution_timeout_seconds == 1200`；设置 `HE_ATTRIBUTION_TIMEOUT_SECONDS=150` 时为 150。
- `OBJECT_LEVEL_ATTRIBUTION_FAILED` 的 banner 含「对象级报告失败」与超时 detail，不含「未定位到单一成员」；`OBJECT_LEVEL_UNATTRIBUTED` 仍含历史文案。
- 运行面板显示「对象级输入」；统计卡仍显示「对象级已归因」。
- 全部命令通过；`pnpm verify:flow` 绿。

## 验收标准

- 归因 Skill 默认超时为 1200 秒，环境变量覆盖仍有效。
- 第 4 步能区分「历史对象级未归因」与「对象级报告失败/超时」，并展示脱敏 detail。
- 运行面板与统计卡的对象级计数不再用同一措辞表达不同口径。
- 死代码删除，历史 `OBJECT_LEVEL_UNATTRIBUTED` 仍可展示。
- 相关 API/Web 测试与门禁通过；冒烟截图覆盖两种 banner 并与原型对照。

## 门禁与 CI

- `pnpm verify:flow`、`pnpm verify:docs`、`pnpm test:gates`、`pnpm test:api`、`pnpm test:web`、`pnpm typecheck:api`、`pnpm typecheck:web`、`pnpm lint:api`、`pnpm lint:web`、`pnpm contract:check`。
- 覆盖率不低于 80%；新增 Agent Note 并保持中英成对。

## 非目标

- 不实现 `OBJECT_LEVEL_ATTRIBUTION_FAILED` 的重试或已离开归因阶段 run 的修复入口。
- 不把 1200 秒做成新的配置项或改变超时的跳过语义。
- 不改对象级报告的归属、聚类算法、报告契约或数据库结构。
- 不修改生产数据、不重跑生产 run、不把生产 Session 内容或截图写进仓库。
