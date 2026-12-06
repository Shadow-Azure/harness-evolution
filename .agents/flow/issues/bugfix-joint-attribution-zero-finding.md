# 联合归因 0 成员 finding 不阻塞归因批次

[English](bugfix-joint-attribution-zero-finding.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-121
milestone: bugfix
depends:
  - bugfix-117
  - bugfix-118
priority: P2
status: in-progress
scope:
  - apps/api/**
  - plans/**
  - .agents/**
adr: []
github:
  number: 846
  url: https://github.com/Shadow-Azure/harness-evolution/issues/846
```

## 背景

2026-12-06 生产仅聚类 run `01M94CA44YEDKZGXZ332H5XF8R` 在第 4 步归因阻塞，job `01M94CA4FRZBM5DS07GZ0EGYC2` 以 `attributed conclusions require category model, prompt, or error` 失败，run 置 `blocked`。联合归因 case `swe-b76c10f48f32c2aa9fd7` 的 Skill 结论是 `conclusion=attributed`、带分类，但没有产出任何成员 finding；`persist_joint` 用 `replace(result, category=None)` 构造联合行，重新触发 `AttributionResult.__post_init__` 的 attributed-without-category 校验。该 ValueError 发生在 `attribute_one` 的 case 级 try 之外，进入批次 `errors`，收尾时被当作 run 级 fatal 直接抛出（[#846](https://github.com/Shadow-Azure/harness-evolution/issues/846)）。

同一批次里已经正确分类的 `swe-ba7af8b8c52626e231f9` 超时也一起丢失了失败标注：`#828` 的 durable failure 写入在 `handle` 里、`AttributionRunner.run` 正常返回之后才执行。另外，0 finding 的 `non_target` 联合结果此前会被 `_joint_conclusion([])` 落成 `inconclusive`，与 Skill 的 case 级 verdict 不一致。

## 目标

- 0 成员 finding 的联合行按 case 级 verdict 落库：`non_target` 保持 `non_target`，`inconclusive` 保持 `inconclusive`，legacy `attributed` 但没有成员 finding 时归一为 `non_target` 并记一条 `ATTRIBUTION_WITHOUT_MEMBER` warning；三种情况都写 `outcome=unattributed`，不进入成员簇或对象簇。
- 联合报告的构造/校验异常归为 case 级 `report_invalid`，不阻塞同批其他 case；数据库写入、`ConfigError`、`RunBlocked`、暂停取消仍是 run 级 fatal。
- 批次因 run 级错误中止时，已经分类的 case failure 仍然先持久化到候选；已成功的报告保持原样，不被回滚或删除。
- 既有 timeout / provider_error / report_invalid / evidence_unavailable 行为不变，`attribution_partial` 与重试窗口不变。

## 设计依据

- [`plans/fullstack-design/18-multi-member-evolution-target.md` §5.2 绑定归因](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/18-multi-member-evolution-target.md#52-绑定归因)：0 个 finding 写 `outcome="unattributed"` 的 case 级结果，无成员结果的联合行不进入成员/对象簇；成员级失败以 case 为单位持久化。
- [`plans/fullstack-design/07-backend-implementation.md` §5.11 V2 流程重排](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/07-backend-implementation.md#511-v2-流程重排七步与-prepare-管线)：单 case 的超时、Provider、报告校验与证据读取异常写 case failure 并继续推进，只有 run 级 fatal 才阻塞。
- [#829](https://github.com/Shadow-Azure/harness-evolution/issues/829)：多成员联合归因后按对象拆分，允许 0 finding 的合法空结论。
- [#828](https://github.com/Shadow-Azure/harness-evolution/issues/828)：归因失败按 case 标注且不阻塞。

## 实现内容

- 在 `apps/api/app/service/evolution/attribution.py` 增加联合结果归一：0 finding 且 `conclusion="attributed"` 时改为 `non_target`、清空 category、补 `ATTRIBUTION_WITHOUT_MEMBER` warning；0 finding 的 `non_target`/`inconclusive` 保留 verdict，统一 `outcome=unattributed`。
- `persist_joint` 在写任何成员行之前先构造联合报告与联合写入；联合行结论改用归一后的 case 级 verdict，不再依赖 `_joint_conclusion([])` 恒为 `inconclusive`；warning 数取归一后的结果。
- `attribute_one` 把 `persist_joint` 的 `ValueError`/`AttributionReportInvalid` 转为 `report_invalid` case failure，保持数据库写入等 run 级异常继续上抛。
- `AttributionRunner.run` 在因批次错误上抛时，把已收集的 `failures` 附在异常上；`AttributionJobService.handle` 在异常路径先写 durable failure 标注再重新抛出，保证同批 timeout 等已分类失败不丢失。
- 回归用例覆盖：0 finding + attributed 落 `non_target` 联合行 + warning；0 finding + inconclusive 保持 `inconclusive`；联合报告构造失败只记该 case 的 `report_invalid`；批次异常时 timeout 失败标注仍持久化。

## 实施步骤

1. 先补联合归因与 job handler 的回归断言，确认当前代码在 0-finding attributed 与异常路径上失败。
2. 实现联合结果归一、联合行构造顺序与 case 级异常边界。
3. 实现批次异常时的 failure 标注持久化。
4. 更新 18 §5.2、07 §5.11 与 Agent Note，运行定向测试和门禁。

## 依赖与交付边界

- 依赖：bugfix-117（#828 的 per-case failure 模型）与 bugfix-118（#829 的联合归因拆分）。
- 交付边界：只改归因 runner、attribution job handler、对应测试与设计文档；不改报告 JSON 契约、数据库 schema、聚类算法、前端展示、API 路由或 run 状态机。
- 非目标：不自动解锁历史 blocked run，不回填已经离开第 4 步的 run，不改 1200 秒超时，不把 0 finding 伪装成成员报告。

## 独立验证

```sh
pnpm test:api -- tests/attribution/test_joint_attribution.py tests/attribution_jobs/test_partial_retry.py
pnpm lint:api
pnpm typecheck:api
pnpm verify:flow
pnpm lint:docs
```

- 联合归因用例：0 finding + attributed 只落一条 `targetScope=joint`、`conclusion=non_target`、`outcome=unattributed` 的联合行，`report_payload.warnings` 含 `ATTRIBUTION_WITHOUT_MEMBER`，`list_clusterable_probes` 为空。
- 异常用例：批次上抛的异常携带已分类 failure；job handler 写入候选 `attribution_failure` 后才失败，failure 行可读且没有被成功报告覆盖。
- 既有 0/1/N finding、timeout、provider_error、report_invalid、evidence skip 用例保持通过。

## 验收标准

- 0 finding 的联合归因不再触发 attributed-without-category ValueError，批次不因该 case 失败。
- `attributed`（无成员）、`non_target`、`inconclusive` 三种 0-finding 语义分别落 `non_target`/`non_target`/`inconclusive`，warning 只在 legacy attributed 归一出现，且都不进簇。
- 同批 timeout 与联合异常并存时，run 不因联合 case 阻塞；timeout 失败标注与联合结论都可读。
- 批次即使最终上抛，已分类的 case failure 仍持久化；既有成功报告、统计口径与重试行为不变。
- 变更文件落在本 issue scope 内，`pnpm verify:flow` 与定向 API 门禁通过。

## 门禁与 CI

- `pnpm test:api -- tests/attribution/test_joint_attribution.py tests/attribution_jobs/test_partial_retry.py`
- `pnpm lint:api`、`pnpm typecheck:api`
- `pnpm verify:flow`、`pnpm lint:docs`
- PR CI 的 API 静态与测试 lane。

## 非目标

- 不改前端第 4 步的展示结构或统计卡口径；本修复只保证后端落库可读。
- 不新增失败原因枚举、数据库迁移或报告 schema 版本。
- 不把 0-finding 结果写成成员 finding，也不把对象级 skip 升级为 case failure。
