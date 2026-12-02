# report 源签名 sessionUrlTemplate 被 locator 拒绝，新轨迹同步失败

[English](bugfix-report-url-locator-signed-query.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-94
milestone: bugfix
depends:
  - bugfix-86
priority: P2
status: backlog
scope:
  - apps/api/**
  - .agents/**
  - plans/**
adr:
  - ../../notes/implemented/feature/2026-12-01-payload-source-locator-store.md
github:
  number: 749
  url: https://github.com/Shadow-Azure/harness-evolution/issues/749
```

## 背景

2026-12-02 21:40:04（+08:00），生产 bad case `swe-31d26398caa9f2cc7fde`（session `b6940864-5473-40af-8480-45453d34ceb4`，标题 `[SWE-bench] astropy__astropy-14369 · unresolved`）进入 `syncStatus=failed`、`lastError=BAD_CASE_SYNC_FAILED`；23:02:30 最后一次尝试，下一次重试 00:02:30，`retryable=true`，Session 至今不可读。

根因是 #709（12-02 01:38 +08:00 部署）引入的 `ReportUrlLocator` 与评测平台的签名 `sessionUrlTemplate` 不兼容：

- 评测平台 `Shadow-Azure/ai-eval-platform` 的 `backend/app/services/self_evolution.py#build_session_url_template` 固定生成 `{publicBase}/api/v1/self-evolution/sessions/{sessionId}?run=...&exp=...&sig=...`；query 里的 `sig` 就是下载授权，有效期 7 天。harness 上报入口 `BadCaseSessionSource` 只拒绝 userinfo 与 fragment，允许 query，因此这个模板能正常入库。
- 该 root 首次 claim 时 `latest_report_source` 选中 report 源并冻结 `source_snapshot`；`_sync_root` 先成功取到 envelope，随后在 `_payload_from_info` 的参数里调用 `_locator_for` 构造 `ReportUrlLocator`。`payload_store.py` 的 `_require_template` 明确拒绝 `urlsplit(rendered).query`，抛 `pydantic.ValidationError`。
- `bad_case_sync.py#_stable_error` 只把 `AppError` / `UnsupportedTraceRuntime` 映射为稳定码，其它异常兜底成 `BAD_CASE_SYNC_FAILED`；该码不在 `_NON_RETRYABLE_ERRORS`，于是按 1h 退避无限重试。异常发生在 `write_local_payloads` 之前，没有任何 payload 行落库，也没有 replay 错误。
- 当前部署的全局 session-query / bad-case provider 未配置：21 个 `not_scored` case 跨当天多次重启仍为 `SESSION_QUERY_UNAVAILABLE`。该 root 只能走 report 源，所以 #709 之后所有带签名 `sessionSource` 的新上报都会稳定失败；本 case 是部署后第一个新上报，因此也是唯一一个 `failed`。

本地用 uv + pydantic 复现同一模板：`ValidationError: Value error, template must be a credential-free http(s) URL`。

需求方决定先用方案 A：放宽 `ReportUrlLocator` 接受 query，让来自评测平台的 report 源 root 恢复同步。方案 B（report 模板不写行级 locator，重拉回退 `bad_case_root_sync.source_snapshot`）改动更大，暂不实施。

## 目标

- `ReportUrlLocator` 接受评测平台形状的签名模板（`.../{sessionId}?run=&exp=&sig=`），同时继续拒绝 userinfo、`token`/`authorization`/`headers` 字段与非 http(s) 模板。
- 新的 report 源 bad case（root + 全部 subagent）能完成同步并变成 `ready`；本 issue 部署后 `swe-31d26398caa9f2cc7fde` 恢复正常。
- 模型与解析测试覆盖带签名 query 的模板，避免回归；`source_locator` 的读写 round-trip 保留 query。
- 同步更新 #709 的 Agent Note（中英成对）与相关设计文档中“locator 不含签名查询串”的表述，记录本次取舍。

## 设计依据

- [16 bad-case 同步源工厂](../../../plans/fullstack-design/16-bad-case-sync-source-factory.md)：report 源首次 claim 冻结 snapshot、`_locator_for` 按 kind 产出 locator。
- [11 bad-case session 同步](../../../plans/fullstack-design/11-bad-case-session-sync.md)：report 源选择、重试阶梯与 root-sync 状态。
- [05 API 设计 §sessionSource](../../../plans/fullstack-design/05-api-design.md)：`sessionSource` 的授权由模板自带的短时签名承担，body 不接受 headers/token。
- Agent Note [`2026-12-01-payload-source-locator-store`](../../notes/implemented/feature/2026-12-01-payload-source-locator-store.md)：本轮修改其“locator 不得含签名查询串”的决策。
- 外部写入方：`Shadow-Azure/ai-eval-platform` `backend/app/services/self_evolution.py#build_session_url_template`。
- 上游 issue：[#703](https://github.com/Shadow-Azure/harness-evolution/issues/703)（locator 与 PayloadStore）、[#709](https://github.com/Shadow-Azure/harness-evolution/pull/709)（实现）。

## 实现内容

- `apps/api/app/service/acquisition/payload_store.py`：`ReportUrlLocator._require_template` 去掉 `urlsplit(rendered).query` 拒绝；保留 `http_origin`、userinfo、`{sessionId}` 恰好一次、长度 ≤2048 的约束。query 原样保留，不做解码或重写。
- `apps/api/tests/bugfix-86-payload-source-locator-store/test_source_locator.py`：把“report_url 带 query 被拒”的断言改为“评测平台形状的签名模板被接受”，断言 `parse_source_locator(locator.model_dump(...))` round-trip 保留完整 query；保留 token/headers、userinfo、非 http(s)、缺占位符等拒绝用例。
- `apps/api/tests/m9-07-report-session-source/`（或 `m6-15-bad-case-session-sync/`）：补一条 report 源快照带签名 query 的同步用例，断言 `_locator_for` 返回 `ReportUrlLocator`、payload 行 `source_locator.template` 与冻结 snapshot 一致，root 不再抛 `BAD_CASE_SYNC_FAILED`。
- Agent Note `2026-12-01-payload-source-locator-store` 中英两侧：Decision 记录“report_url 允许签名 query，token/headers 仍拒绝”；Alternatives 把“签名查询串一律拒绝”标为已被本 issue 否定的旧决策；Consequences 记录签名随 payload 行落库、7 天过期与方案 B 待评估。
- 若 `plans/fullstack-design/16` 或 `05` 中仍存在“locator 不含 query”的硬表述，同步改为“report_url 可携带模板自带的短时签名，其它 locator 仍禁查询串”。

## 实施步骤

1. 三件套入库并经 `pnpm flow:sync` 回填 GitHub 编号。
2. 改 `ReportUrlLocator` 校验与测试，先让模型/解析用例通过。
3. 补 report 源带 query 的同步用例，确认 `_locator_for` 与落库路径。
4. 更新 Agent Note 中英成对与相关设计文档，运行 `pnpm record:i18n`。
5. 跑 API / 流程 / 文档门禁；发布后复验本 case 与一条新上报。

## 依赖与交付边界

- 依赖：bugfix-86（#709 的 locator 与 PayloadStore 实现）。
- 只放宽 `report_url` 的 query 校验并补测试/文档；不改 `SessionQueryLocator`、`TrajectoryApiLocator`、`LocalFileLocator` 的约束。
- 不改平台签名格式、TTL 或 report 抓取协议；不改 root-sync 的重试阶梯与稳定码映射。
- 非目标（本 issue）：方案 B、把 locator 校验错误映射成稳定错误码、回填历史 failed 行。

## 独立验证

```sh
pnpm test:api -- tests/bugfix-86-payload-source-locator-store/test_source_locator.py tests/m9-07-report-session-source tests/m6-15-bad-case-session-sync
pnpm lint:api
pnpm typecheck:api
pnpm verify:flow
pnpm lint:docs
```

- 新增的签名模板用例通过；原“拒绝 query”用例已替换或删除；既有 locator/同步用例全绿。
- `pnpm verify:flow` 通过，Note 双语配对 hash 一致。
- 生产发布后：`GET /api/bad-cases/swe-31d26398caa9f2cc7fde` 返回 ready/sessionReady=true（或触发一次同步后 ready）；`GET /api/sessions/b6940864-5473-40af-8480-45453d34ceb4/tree` 200；新的 report 源 bad case 不再出现 `BAD_CASE_SYNC_FAILED`。

## 验收标准

- [ ] `ReportUrlLocator` 接受评测平台形状的模板，round-trip 保留 `?run=&exp=&sig=`。
- [ ] userinfo、token/headers、非 http(s)、缺少 `{sessionId}` 仍被拒绝。
- [ ] report 源带签名 query 的同步用例覆盖 `_locator_for` 与 payload 落库，不再抛 `BAD_CASE_SYNC_FAILED`。
- [ ] 生产 `swe-31d26398caa9f2cc7fde` 的 Session 可读，`badCaseSync` 不再显示该 case failed；一条新上报同样成功。
- [ ] Agent Note 与相关设计文档更新，双语配对通过；流程门禁全绿。

## 门禁与 CI

- `pnpm test:api -- ...`、`pnpm lint:api`、`pnpm typecheck:api`
- `pnpm verify:flow`、`pnpm lint:docs`、`pnpm record:i18n -- ...`
- CI 必须执行测试，覆盖率不低于 80%。

## 非目标

- 不在本 issue 实施方案 B（root snapshot 回退）或改变 locator 的存储粒度。
- 不改变签名 TTL、平台下载协议、ingest 校验或重试阶梯。
- 不为历史 failed 行做数据修复；部署后由现有重试/重新上报恢复。
- 不新增 UI 或错误码展示改动。
