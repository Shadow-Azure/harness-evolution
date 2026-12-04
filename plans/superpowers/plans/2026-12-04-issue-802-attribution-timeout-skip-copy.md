# 归因超时 1200 秒与对象级跳过提示拆分实现计划（#802 / #804）

> `.agents/flow/issues/bugfix-attribution-timeout-skip-copy.md` 与 GitHub #804 是实现契约；#802 是生产分析。交互问题从 `plans/fullstack-design` 取答案，不询问提出人。

**目标：** 把归因 Skill 单次超时上限从 600 秒提高到 1200 秒；第 4 步区分历史的 `OBJECT_LEVEL_UNATTRIBUTED` 与当前的 `OBJECT_LEVEL_ATTRIBUTION_FAILED`（报告失败/超时），展示脱敏明细；运行面板改用「对象级输入」，与统计卡「对象级已归因」区分；删除无调用点的 `_object_level_skip`，保留历史原因兼容。

**架构：** 超时只改 `Settings.attribution_timeout_seconds` 默认值与 `.env.example`，执行器链路不变。前端只改 `StepAttribution.vue`：拆分 skip 原因计数、按原因渲染 banner、用 `evidenceSkips` 做有界明细、运行面板改标签；不新增 API/契约。历史原因保留在封闭集合与前端分支中，保证旧 job 观测仍可读。

**Scope：** `apps/api/app/config.py`、`apps/api/app/service/evolution/attribution.py`、`apps/api/tests/**`、`apps/web/src/pages/evolution/components/**`、`.env.example`、`plans/**`、`.agents/**`。不改数据库、契约、聚类或归属语义。

## 交互问题的设计答案

| 问题 | 答案来源 | 决定 |
|---|---|---|
| 超时上限改到多少？ | #802 决策（2026-12-04） | 1200 秒；保留 `HE_ATTRIBUTION_TIMEOUT_SECONDS` 覆盖与 1–3600 边界 |
| 失败/超时是否改成重试？ | #802 建议与 18 §5.2 | 本次不实现；继续显式 skip，重试/存量修复另开 issue |
| 历史 `OBJECT_LEVEL_UNATTRIBUTED` 是否删除？ | #802 兼容要求 + 旧 job 观测 | 保留常量与文案；只删除无调用点的 `_object_level_skip` |
| 统计卡与运行面板如何统一？ | #802 分析 + 18 §6.4 + 原型 | 不动后端定义；运行面板改「对象级输入」并加说明，统计卡保持「对象级已归因」 |
| 明细从哪里来？ | 现有 job 观测 | `latestJob.observation.evidenceSkips[].detail`，服务端已脱敏，前端只做有界展示 |
| 是否新增接口/契约？ | 现有字段已覆盖 | 不新增；不跑 `contract:generate` |
| 是否改 UI 设计？ | 原型第 4 步 + #804 | 不改布局/颜色；banner 内加原生 `<details>` 明细 |
| 资源采购？ | 无外部依赖 | 不需要；fake provider + 本地浏览器冒烟 |
| 合并方式？ | 交付规则 | 人合并；不启用 auto-merge |

## Task 1: 后端超时与死代码（RED → GREEN）

- [ ] `apps/api/app/config.py` 默认值 600 → 1200，保留边界与 env 覆盖。
- [ ] `.env.example` 的 `HE_ATTRIBUTION_TIMEOUT_SECONDS` 示例与说明改为 1200。
- [ ] 删除 `attribution.py` 的 `_object_level_skip`；修正 `run()` 的过时 docstring；给 `OBJECT_LEVEL_UNATTRIBUTED` 加历史原因注释。
- [ ] `apps/api/tests/test_app_config.py`：默认 1200、`HE_ATTRIBUTION_TIMEOUT_SECONDS=150` 覆盖。
- [ ] `apps/api/tests/attribution_jobs/test_evidence_skip.py`：历史原因观测 round-trip。
- [ ] 不改其他超时（尤其 `ANALYZE_TIMEOUT_SECONDS`、同步预算 600）。

## Task 2: 前端原因拆分与明细

- [ ] `StepAttribution.vue` 拆分 `objectLevelUnattributed` / `objectLevelFailed`；`objectLevelSkipped` 只用于「取证不可用」扣减。
- [ ] `evidenceReasonSummary` 排除两种对象级原因，避免失败原因混入「取证不可用」。
- [ ] banner 保留历史文案；新增「对象级报告失败 N 个：归因执行未完成（含超时）…」。
- [ ] `<details>` 明细：仅 `OBJECT_LEVEL_ATTRIBUTION_FAILED`，最多 5 条，展示 badCaseId + 脱敏 detail，标注省略数。
- [ ] 运行面板「对象级」→「对象级输入」+ title；旧 job 缺字段时回退 0。
- [ ] 统计卡标签/值不变；行内「对象级 · 未归因」不变。
- [ ] `StepAttributionJobs.test.ts` 覆盖历史、失败、混合原因、5 条上限、旧 job 无明细；必要时补 `StepContent.test.ts` 统计断言。

## Task 3: 文档与 Agent Note

- [ ] 新增 Agent Note：记录生产证据、1200 秒决定、失败仍显式 skip、不重试/不回填、旧原因保留、前端提示拆分。
- [ ] 更新 `.agents/flow/issues/bugfix-evolution-pause-latency.md` / `.en.md` 的 600s / 10 分钟为 1200s / 20 分钟。
- [ ] `pnpm record:i18n` 重录 flow issue、Agent Note 与 pause-latency 三个配对。
- [ ] `plans/superpowers/plans/2026-12-04-issue-802-attribution-timeout-skip-copy.md` 随 PR 入库。

## Task 4: 验证与交付

- [ ] `pnpm test:api -- tests/test_app_config.py tests/attribution tests/attribution_jobs`。
- [ ] `pnpm test:web -- src/pages/evolution/components/StepAttributionJobs.test.ts src/pages/evolution/components/StepContent.test.ts`。
- [ ] `pnpm typecheck:api`、`pnpm typecheck:web`、`pnpm lint:api`、`pnpm lint:web`、`pnpm test:gates`、`pnpm verify:flow`、`pnpm verify:docs`、`pnpm contract:check`。
- [ ] 提交 PR（标题含 `(#804)`，描述引用 #802、关闭 #804），等 CI；失败修复重跑。
- [ ] `pr-review` 产出检视文档；`pr-review-fix` 处理需修复的意见。
- [ ] 本地启动应用，真实浏览器冒烟第 4 步两种 banner；截图与原型对照写入 PR 描述（不入库）。
- [ ] 人合并 PR；合并后关闭 #804 与 #802（如 #802 的恢复路径另开 issue，则在关闭说明中写明）。

## 风险与边界

- 生产 `.env` 若显式设置 `HE_ATTRIBUTION_TIMEOUT_SECONDS=600`，新默认值不会生效；部署说明中提示检查。
- `binding_worker` 以 `timeout + 180` 计算 claim 租约，1200 秒后为 1380 秒；stale claim 窗口变长，但不改代码。
- 1200 秒仍是上限，慢尾仍可能超时；不保证本 run 的 2 条历史 skipped 被回填。
- `evidenceSkips` 服务端最多 20 条、前端最多 5 条；计数以 reason bucket 为准。
- 旧 job 可能没有 `evidenceSkips` / `objectLevelAttributed`；前端必须可选链与 0 回退。
- 历史 `OBJECT_LEVEL_UNATTRIBUTED` 不能删除；只删除无调用点的 helper。
- 不实现重试/库存修复、不改归属/聚类/契约/数据库；这些是后续 issue。

## 验证基线

```sh
pnpm test:api -- tests/test_app_config.py tests/attribution tests/attribution_jobs
pnpm test:web -- src/pages/evolution/components/StepAttributionJobs.test.ts src/pages/evolution/components/StepContent.test.ts
pnpm typecheck:api && pnpm typecheck:web
pnpm lint:api && pnpm lint:web
pnpm test:gates
pnpm verify:flow
pnpm verify:docs
pnpm contract:check
```

预期：默认 1200 且 env 覆盖 150 生效；失败 banner 含「对象级报告失败」与超时 detail、不含「未定位到单一成员」；历史 banner 保留原文；运行面板显示「对象级输入」；全部命令通过。
