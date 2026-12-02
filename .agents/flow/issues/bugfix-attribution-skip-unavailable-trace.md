This is by an automated agent, not a human.

# 归因 runner 跳过上游轨迹不可回拉的 bad case 并继续完成批次

[English](bugfix-attribution-skip-unavailable-trace.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-91
milestone: bugfix
depends: []
priority: P2
status: ready
scope:
  - apps/api/**
  - apps/web/**
  - packages/contracts/**
  - tests/**
  - .agents/**
  - plans/ui-prototype-v2/**
  - docs/**
adr: []
github:
  number: 726
  url: https://github.com/Shadow-Azure/harness-evolution/issues/726
```

## 背景

自 #701、#704 起，`trajectory_payloads` 只保存索引与来源定位符，原文按需从上游重拉（Agent Note `implemented/feature/2026-12-01-payload-source-locator-store.md`、`implemented/feature/2026-12-02-root-streaming-replay-passthrough.md`）。归因取证因此有两条路径（`LocalAttribution.prepare_inputs`）：已有冻结输入归档时直接读 `input_badcase.json`、`session_tree.json`、`traces.json`，不访问上游；没有归档时读归一化 Session 树，再由 `UpstreamPayloadStore.get_root` 按定位符重拉该 root 的全部 agent 轨迹。

没有归档、上游轨迹又拉不回来时，当前整批归因会失败。`LocalAttribution._session_evidence` 在 Session 树为空时抛 `ValueError("attribution Session tree unavailable")`；`UpstreamPayloadStore.get_root` 在 root 下所有 agent 都失败时抛 `AppError`（单 agent 失败已记 `payload.refetch_skip` 并跳过）；`AttributionRunner.run` 把这类异常计入 `failed`，等兄弟 case 跑完后仍 `raise` 第一条错误，run 停在归因阶段（`RunBlocked`），绑定批次按失败重试，3 次后消耗绑定。结果是一条没有上游轨迹的 bad case 让同批所有有轨迹的 case 也无法完成归因，重试反复卡在同一条。

生产已经出现这种批次：上游只保留有限窗口的轨迹，历史 bad case 的原文可能已被清理。业务需要的是跳过这一条、保留其余 case 的归因结果，并说明这一条为什么被跳过。当前原型把这类跳过项只渲染成“跳过”徽标，仍显示报告 ID、分类与置信度，也没有说明原因；用户无法判断这些 case 是被跳过还是尚未归因。

## 目标

- 把“取证不可用”从普通失败中区分出来：Session 树缺失，或该 root 的上游轨迹整体重拉失败，且没有冻结输入归档。
- 对这类 case 只跳过它本身：不写 probe、不写缓存、不产生归因结论；同批其余有轨迹的 case 继续归因，批次完成，run 推进到下一阶段，绑定代次正常收尾。
- 为每个跳过 case 记录有界原因（原因码 + 简短说明），汇总到归因 job 的结果/进度观测、run 事件和日志，用户能看到跳过数量与原因。
- 在自进化第 4 步对象归因显示跳过数量、原因和具体 case；跳过行不显示归因报告 ID、分类与置信度，正常行不变。
- 跳过不是终态：case 仍未归因，后续重试或重算在轨迹恢复后重新尝试。
- 非取证类错误（报告校验、Skill 快照、写库、配置等）保持现状，照旧失败并阻塞，不放宽为跳过。

## 设计依据

- [07 §2 原始轨迹接入与归一化](../../../plans/fullstack-design/07-backend-implementation.md)：pending 判定、root 级重放与按定位符重拉；本 issue 只区分取证失败，不改拉取与归一化。
- [07 §5.13 归因生成与缓存](../../../plans/fullstack-design/07-backend-implementation.md)：`AttributionRunner` 的逐 case 循环、缓存复用与 run 候选指针；跳过必须沿用“无 probe = 未归因”的现有语义。
- [07 §5.13.1 对象绑定、Skill 包与后台批次](../../../plans/fullstack-design/07-backend-implementation.md)：绑定批次与 run 共用同一 runner，跳过要在两条入口行为一致。
- [06 §4.2 `bad_case_analysis` / `probe_reports`](../../../plans/fullstack-design/06-database-design.md)：归因结论与关联的唯一来源；本 issue 不为跳过新增归因行，避免把“未分析”伪装成结论。
- Agent Note `implemented/feature/2026-12-01-payload-source-locator-store.md` 与 `implemented/feature/2026-12-02-root-streaming-replay-passthrough.md`：原文按定位符重拉，单 agent 失败降级为跳过。
- GitHub issue [#701](https://github.com/Shadow-Azure/harness-evolution/issues/701)、[#703](https://github.com/Shadow-Azure/harness-evolution/issues/703)、[#704](https://github.com/Shadow-Azure/harness-evolution/issues/704)：payload 只存索引、定位符重拉与删列口径。

## 前端原型对比

原型覆盖自进化第 4 步「对象归因」：当部分 bad case 因上游轨迹无法回拉被跳过时，用户能直接看到跳过数量、原因和具体 case，而不是只看到没有报告的表格行。

| 修改前 · 当前原型：跳过项只有「跳过」徽标，仍显示报告 ID、分类与置信度 | 修改后 · 轨迹不可用跳过归因：数量、原因与逐行状态 |
| --- | --- |
| ![修改前 · 当前原型](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/evidence-726-skipped-attribution-20261202/plans/ui-prototype-v2/evidence/skipped-attribution/before-attribution.png) | ![修改后 · 轨迹不可用跳过归因](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/evidence-726-skipped-attribution-20261202/plans/ui-prototype-v2/evidence/skipped-attribution/after-attribution.png) |

- 汇总：新增“跳过 · 轨迹不可用 N”统计；只有存在跳过时出现，正常归因统计不变。
- 说明：表格上方出现一条原因说明，明确“上游轨迹无法回拉、未生成报告、不进入聚类、其余 case 继续、重试时会重新尝试”。
- 逐行：跳过行的归因报告 ID、分类、置信度显示为“— / 未归因 / —”，结果来源显示“跳过 · 轨迹不可用”；正常行仍显示缓存/重算与结论。
- 边界：跳过不是归因结论，不写入报告，也不粉饰为“非该对象问题”。

## 实现内容

- `apps/api/app/service/evolution/attribution.py`：新增 `AttributionEvidenceUnavailable` 异常（携带闭集 `reason` 与有界 `detail`）；`AttributionRunner.run` 的逐 case 任务只捕获该异常并记为跳过，不再进入 `errors`；其余异常维持现有“兄弟 case 跑完后抛出”的行为。
- `AttributionRunSummary` 与 `AttributionRunProgress` 增加跳过计数与有界跳过清单（`badCaseId`、`reason`、`detail`）；`_progress` 把跳过计入 `completed`，保证进度推进到 1；清单按固定上限截断并记录截断数。
- `apps/api/app/service/evolution/local_attribution.py`：`_session_evidence` 把“Session 树为空”和 `UpstreamPayloadStore.get_root` 的定位符/上游不可用类 `AppError`（`PAYLOAD_LOCATOR_UNRESOLVED`、`UPSTREAM_NOT_AVAILABLE`、`UPSTREAM_INVALID_RESPONSE`、`SESSION_QUERY_UNAVAILABLE`、`SESSION_SOURCE_REQUEST_FAILED`、`SESSION_SOURCE_TIMEOUT`）转换为 `AttributionEvidenceUnavailable`；冻结归档缺失之外的归档读取错误、报告校验错误与写库错误不变。
- `apps/api/app/service/evolution/attribution_jobs.py`：`AttributionJobObservation` 增加跳过数量与原因桶；`handle` 把 runner 的跳过结果写入 `job_runs.result`，`_view` 从结果读回，`run_for_prepare` 同步映射到 `AttributionRunSummary`。
- `apps/api/app/service/evolution/prepare.py`：`_record_attribution_batches` 增加一条 `attribution_skipped` run 事件，payload 只含跳过数量、原因桶与截断标记，不含轨迹内容。
- `apps/web/src/pages/evolution/components/StepAttribution.vue`：按“前端原型对比”在存在取证跳过时增加“跳过 · 轨迹不可用 N”统计、原因说明与逐行“跳过 · 轨迹不可用”状态；跳过行不展示归因报告 ID、分类和置信度，正常行不变。
- `packages/contracts`：按 API 模型变化运行 `pnpm contract:generate`；不新增归因结论枚举值，跳过的 case 不产生 probe。
- 绑定批次（`apps/api/app/service/evolution/binding_worker.py`）不新增目标状态字段；跳过计入日志事件，批次按现有 `complete` 收尾，后续新的绑定代次或显式重算仍会因无 probe 重新匹配该 case。

## 实施步骤

1. 失败测试先行：构造一条 Session 树缺失和一条 root 全部 agent 重拉失败的 case，断言当前 runner 抛错；实现后断言两条被跳过、其余 case 正常写 probe、summary 与 job 结果含原因。
2. 引入 `AttributionEvidenceUnavailable` 与 `local_attribution` 的窄分类，补单测覆盖六个 `AppError` 码与“非取证错误仍抛出”。
3. 改 runner 的逐 case 循环、进度、summary 与缓存/指针路径；断言跳过不写 probe、不写 `evolution_run_candidates.probe_id`，重试会重新处理。
4. 改 job observation、prepare 事件与 run 结果，补 job 级集成测试。
5. 按“前端原型对比”落地 web 显示并补测试；契约再生成，补一条 Agent Note 记录“跳过不是归因结论”的取舍。
6. 跑独立验证与门禁，自检一遍“跳过只在取证不可用时发生”。

## 依赖与交付边界

- 依赖：无，基于已合入的 #701、#704 的“原文按需重拉”现状。
- 非目标：不改上游拉取、定位符解析与 replay；不为跳过新增 `probe_reports` 行或新的结论枚举；不把跳过当作永久排除；不改变普通失败的重试与阻塞语义；不做 UI 重设计。

## 独立验证

```sh
pnpm test:api -- apps/api/tests/attribution apps/api/tests/attribution_jobs apps/api/tests/test_attribution_confidence.py
pnpm typecheck:api
pnpm typecheck:web && pnpm lint:web
pnpm contract:generate && pnpm contract:check
pnpm verify:flow && pnpm lint:docs
node plans/ui-prototype-v2/evidence/skipped-attribution/capture.mjs before
node plans/ui-prototype-v2/evidence/skipped-attribution/capture.mjs after
```

- 构造 3 条 case：1 条冻结归档可用、1 条上游轨迹可重拉、1 条上游轨迹整体不可用；批次 `created` 为 2、`evidenceSkipped` 为 1，job 状态 `completed`。
- 不可用 case 在 `probe_reports` 与 `evolution_run_candidates.probe_id` 中都没有新增；重跑同一批次仍会尝试它。
- 非取证错误（例如 Skill 报告字段非法）仍使批次失败，并保留既有兄弟 case 先持久化的行为。
- run 事件包含 `attribution_skipped` 的数量与原因，web 归因步骤出现跳过提示。
- 同一视口、同一主题、同一运行（EV-20261109-01 第 4 步）下，修改前截图只有“跳过”徽标，修改后截图出现跳过统计、原因说明与逐行“跳过 · 轨迹不可用”。

## 验收标准

- 单条上游轨迹不可回拉的 case 不再阻塞同批其它 case；批次完成且 run 能推进到下一阶段。
- 跳过原因可从 job 结果与 run 事件读到；原因码有界，不包含轨迹原文或上游凭据。
- 被跳过的 case 没有 probe、缓存与候选指针，后续重试会重新尝试。
- 非取证错误仍按现有语义失败，两类错误在测试中可区分。
- 自进化第 4 步在存在跳过时显示跳过数量、原因说明和逐行状态；跳过的 case 不显示报告 ID、分类与置信度。
- 契约、类型、flow 与 docs 门禁通过。

## 门禁与 CI

- `pnpm test:api`、`pnpm typecheck:api`、`pnpm typecheck:web`、`pnpm lint:web`、`pnpm contract:check`、`pnpm verify:flow`、`pnpm lint:docs`；不新增门禁。
- 若 job 观测字段进入 OpenAPI，必须重跑 `pnpm contract:generate` 并提交生成物。
- 原型与截图由 `plans/ui-prototype-v2/evidence/skipped-attribution/capture.mjs` 生成；不新增门禁。

## 非目标

- 不做上游轨迹的本地缓存或重新入库。
- 不把跳过做成永久排除，也不给跳过 case 伪造 `inconclusive` 结论。
- 不改绑定批次的失败预算与目标状态字段。
- 不覆盖“冻结输入归档损坏”的独立处理。
- 本 issue 的原型 PR 不修改 `apps/**` 运行时代码；实现由后续 PR 按原型落地，也不做归因页面整体重设计。
