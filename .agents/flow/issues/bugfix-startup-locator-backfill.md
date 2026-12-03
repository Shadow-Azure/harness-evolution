This is by an automated agent, not a human.

# 启动时自动回填缺失的轨迹来源定位符，修复存量 bad case 无法归因

[English](bugfix-startup-locator-backfill.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-101
milestone: bugfix
depends:
  - bugfix-86
  - bugfix-93
priority: P2
status: in-progress
scope:
  - apps/api/app/main.py
  - apps/api/tests/**
  - .agents/flow/**
  - .agents/notes/**
  - docs/**
  - plans/**
adr: []
github:
  number: 769
  url: https://github.com/Shadow-Azure/harness-evolution/issues/769
```

## 背景

0040/0041 升级（#701/#718）后 `trajectory_payloads` 只保留索引行与 `source_locator`，原文一律按 locator 按需重拉。0040 只加可空列，0041 容忍 NULL 定位符直接删列，部署注释把回填标注为「optional」：生产升级后管理员端点 `POST /api/acquisition/backfill-locators` 没有人调用。结果升级前同步的所有存量 bad case 行级 locator 仍为 NULL，读路径解析成 `unresolved`，`get_root` 抛 `PAYLOAD_LOCATOR_UNRESOLVED`，归因按 `AttributionEvidenceUnavailable` 跳过——提出人观察到的症状是「0040/0041 数据库升级后，老的 bad case 都因为轨迹信息的获取方式为 NULL 而无法归因」。

回填能力本身已存在且幂等（`backfill_source_locators`）：locator 为 NULL 的 `http_api` 行在 `HE_SESSION_QUERY_BASE_URL` 可推导出裸 origin 时，global 同步来源（`bad_case_root_sync.source_snapshot` 为 NULL 或 `{"kind":"global"}`、`bad_cases.session_source` 为空）会自动写入 `session_query{baseUrl, sessionId}` 定位符（`payload_store._locator_for_backfill`）。缺的不是能力，是触发：只靠管理员手动触发的端点在真实部署里就是没人跑，失败模式（升级后忘调一次）与修复动作都不可控。

## 分析过程与根因

1. 追读路径：`UpstreamPayloadStore._row_locator` 把 NULL 解析为 `UnresolvedLocator`，`_refetch` 抛 `PAYLOAD_LOCATOR_UNRESOLVED`（`apps/api/app/service/acquisition/payload_store.py:412`）；该码在 `local_attribution.EVIDENCE_UNAVAILABLE_CODES` 内，归因记 skip 并在下一轮重试，但 locator 不补就永远 skip。
2. 追写路径：`backfill_source_locators` 的选择集覆盖 `source_locator IS NULL OR source_type='http_api'`，global/空 snapshot 行落入 origin 分支写 `session_query` locator；幂等可重跑，配置补齐后能升级早先写下的 `unresolved`。
3. 追触发路径：全库只有管理员端点调用它，迁移、启动、调度器均不触发（`apps/api/tests/m9-06-runtime-parser-factory/test_runtime_migration.py:115` 的部署顺序注释把回填标为 optional）；2026-12-01 的 Agent Note 曾以「配置漂移时静默写错来源」为由否决启动自动迁移。
4. 根因：回填的唯一入口是手动端点，而它修复的恰是「升级期无人操作」留下的存量缺口；可选动作在真实运维序列里没有发生，存量行永远无法归因。

## 目标

- 配置 `HE_SESSION_QUERY_BASE_URL` 的部署在应用启动时自动完成一次幂等回填：存量 NULL locator 的 `http_api` 行写为 `session_query`，无需任何人记得调用端点。
- 回填失败不阻塞启动、不置 `database_start_error`，只留结构化 warning 日志；成功留 `{updated, unresolved, skipped}` 计数日志，保持审计能力。
- URL 未配置或不可推导出裸 origin 时启动零改写；手动端点保持原语义，继续承担 `unresolved→session_query` 的升级通道。

## 设计依据

- [11 bad-case session 同步](../../../plans/fullstack-design/11-bad-case-session-sync.md)：root 源选择、冻结 snapshot 与「report 优先、global 兜底」的来源语义。
- [16 bad-case 同步源工厂](../../../plans/fullstack-design/16-bad-case-sync-source-factory.md)：global 线开关与 `_locator_for` 的 locator 推导。
- [payload locator 与 PayloadStore Agent Note](../../notes/implemented/feature/2026-12-01-payload-source-locator-store.md)：locator 种类、回填幂等性与原「启动自动迁移被否」的决策——本 issue 推翻该否决并记录新理由。
- 上游：#701/#713（locator 与按需重拉）、#718（0041 容忍 NULL 定位符）、#759（report_url 重拉分发；本 issue 只处理存量 NULL 行）。

## 实现内容

- `main.py` lifespan 在迁移完成后新增启动 phase `locator-backfill`：`http_origin(HE_SESSION_QUERY_BASE_URL)` 可推导时调用一次 `backfill_source_locators`，成功记 `locator.backfill`（含 `{updated, unresolved, skipped}`），异常记 warning（event `locator.backfill_failed`）后继续启动。
- 守卫只在应用装配处（`main.py`）：服务层推导规则、locator 格式、手动端点全部不动。
- 测试（`apps/api/tests/bugfix-101-startup-locator-backfill/`）三例组合：预置 NULL locator 的 `http_api` 行 + 配置 URL → lifespan 进入后写为 `session_query`；未配置 URL → 行保持 NULL；monkeypatch 回填抛错 → 启动完成且 `database_start_error is None`。
- Agent Note 更新 payload locator 一篇：把「回填不做启动自动迁移」的被否备选改写为当前决策（启动 tick 自动触发 + 手动端点保留），中英成对并重录；architecture.md 预算内不再加句，现状由该 Note 承载。

## 实施步骤

1. `main.py` 增加启动 phase、origin 守卫与非阻塞异常处理。
2. 新增组合级测试三例并跑通既有回填/迁移用例。
3. 更新 Agent Note（推翻原被否备选，记录部署事实与新理由），中英成对并重录。
4. `pnpm record:i18n` 重录受影响配对。
5. 跑本地门禁，提交 PR 并等待 CI 通过。

## 依赖与交付边界

- 依赖：bugfix-86（locator 存储与幂等回填）、bugfix-93（0041 容忍 NULL 定位符）。
- 只加启动触发与守卫；不改 `backfill_source_locators` 推导规则、locator 联合类型与 0040/0041 迁移。
- 非目标：不为 `session_query` 回源绕开 bad-case sync source 工厂（`HE_BAD_CASE_SYNC_PROVIDER` 依赖另案）；不重建已丢失的 payload 索引行；不改归因错误码与 UI。

## 独立验证

```sh
pnpm test:api -- tests/bugfix-101-startup-locator-backfill
pnpm test:api -- tests/bugfix-86-payload-source-locator-store
pnpm lint:api
pnpm typecheck:api
pnpm verify:flow
pnpm lint:docs
```

- 三例组合测试分别证明「NULL→session_query」「无 URL 零改写」「回填失败不阻塞启动」。
- `tests/bugfix-86-payload-source-locator-store` 既有用例全绿，证明端点语义未变。
- 部署后对任一存量 bad case 触发归因，`evidenceSkipReasons` 不再出现 `PAYLOAD_LOCATOR_UNRESOLVED`。

## 验收标准

- [ ] 配置 `HE_SESSION_QUERY_BASE_URL` 后服务启动一次即完成存量回填，重复启动幂等（第二次启动 `updated=0`）。
- [ ] URL 未配置时启动不改写任何行。
- [ ] 回填异常只产生 warning 日志，应用照常就绪。
- [ ] 存量 bad case 归因不再出现 `PAYLOAD_LOCATOR_UNRESOLVED`，提出人确认后关闭 issue。

## 门禁与 CI

- `pnpm test:api -- tests/bugfix-101-startup-locator-backfill tests/bugfix-86-payload-source-locator-store`、`pnpm lint:api`、`pnpm typecheck:api`
- `pnpm verify:flow`、`pnpm lint:docs`
- CI 必须执行测试，覆盖率不低于 80%。

## 非目标

- 不改 locator 推导规则、存储格式、0040/0041 迁移与手动端点契约。
- 不处理 `session_query` 回源对 `HE_BAD_CASE_SYNC_PROVIDER` 的可用性依赖（另案）。
- 不为丢失的 payload 索引行做数据恢复。
- 不新增或调整 UI 文案、错误码展示。
