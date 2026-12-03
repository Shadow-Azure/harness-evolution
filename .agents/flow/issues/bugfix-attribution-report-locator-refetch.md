This is by an automated agent, not a human.

# 归因取证重拉把 report_url 路由到未配置的 global 源，新上报 Session 全部跳过

[English](bugfix-attribution-report-locator-refetch.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-98
milestone: bugfix
depends:
  - bugfix-86
priority: P2
status: in-progress
scope:
  - apps/api/app/main.py
  - apps/api/app/service/acquisition/**
  - apps/api/tests/**
  - .agents/flow/**
  - .agents/notes/**
  - docs/**
  - plans/**
  - reports/**
adr:
  - ../../notes/implemented/feature/2026-12-01-payload-source-locator-store.md
github:
  number: 759
  url: https://github.com/Shadow-Azure/harness-evolution/issues/759
```

## 背景

2026-12-03 10:22（+08:00）启动的 run `01M8WVAZ2NQ08FX77S6W0Q4VVM`（workspace `01M7KJ05ENF9784GPBDV544VB0`）在第 4 步对象归因显示「取证不可用（Session 查询不可用 2）」：2 个潜在 bad case 全部跳过，未生成归因报告，也未进入聚类。归因任务 `01M8WVAZC0CADAGF4B15VZ8R2T`（source=prepare，status=completed，progress=1.0）的 observation 为：

```json
{
  "total": 2,
  "completed": 2,
  "failed": 0,
  "evidenceSkipped": 2,
  "evidenceSkipReasons": {"SESSION_QUERY_UNAVAILABLE": 2},
  "evidenceSkips": [
    {
      "badCaseId": "swe-ba7af8b8c52626e231f9",
      "reason": "SESSION_QUERY_UNAVAILABLE",
      "detail": "bad-case sync source is not configured"
    },
    {
      "badCaseId": "swe-31d26398caa9f2cc7fde",
      "reason": "SESSION_QUERY_UNAVAILABLE",
      "detail": "bad-case sync source is not configured"
    }
  ]
}
```

两个 Session（`bd909e9a-80d3-4a69-bf60-c7563cfdd38f`、`b6940864-5473-40af-8480-45453d34ceb4`）都是 #749 修复后新上报的：root 同步已成功，`GET /api/sessions/{id}/tree` 可读，失败只发生在归因阶段的 payload 重拉。生产未配置 `HE_BAD_CASE_SYNC_PROVIDER`；这两个 root 仍能同步成功，说明它们走的是上报自带的 report 源（带签名的 `sessionUrlTemplate`），而不是 global 源。

## 分析过程与根因

1. 从生产 admin 读取 run、`/attribution-jobs`、`/steps/sessions`、`/steps/potential`：两条 skip 的 `reason` 均为 `SESSION_QUERY_UNAVAILABLE`，`detail` 固定为 `bad-case sync source is not configured`；两条 Session 的树已存在且状态 `partial`，排除「同步未完成」与「归一化树缺失」。
2. 追错误文案：`GlobalSessionFetcher.fetch`（`apps/api/app/service/acquisition/bad_case_sync.py:103`）在 `source is None` 时抛 `SESSION_QUERY_UNAVAILABLE` + `bad-case sync source is not configured`；该码在 `local_attribution.EVIDENCE_UNAVAILABLE_CODES`（`apps/api/app/service/evolution/local_attribution.py:65`）内，于是被记为 skip，并经 `StepAttribution.vue:64` 显示为「Session 查询不可用」。
3. 追重拉路径：归因 `_session_evidence` 调 `PayloadStore.get_root`（`local_attribution.py:367`）→ `UpstreamPayloadStore._refetch_session`（`apps/api/app/service/acquisition/payload_store.py:457`）。`ReportUrlLocator` 分支会带 `snapshot.kind="report"` 与模板调用 `self._session_fetcher.fetch`；生产装配给它的却是 `GlobalSessionFetcher(resolved_bad_case_sync_source)`（`apps/api/app/main.py:295`）。`GlobalSessionFetcher` 不区分 `snapshot.kind`，只依赖 global 源；global 源为 `None` 时立即失败，report 模板从未被使用。
4. 为什么行级 locator 是 `report_url`：global 源未配置时，`BadCaseRootSyncService._select_source` 只能为有 report 源的 root 选择 `report`，`_locator_for` 因而写 `ReportUrlLocator`（`bad_case_sync.py:387`）。这两个 Session 能完成同步、树可读，反证它们来自 report 源，行级 locator 正是带签名的 report URL。
5. 为什么测试没拦住：`apps/api/tests/bugfix-86-payload-source-locator-store/test_upstream_payload_store.py:246` 用测试内 `_FallbackRecordingFetcher` 按 `snapshot.kind` 手工分发，覆盖了 store 的 report 分支；生产 `create_app` 没有对应 dispatcher，也没有组合级用例断言「global 源缺失时生产 store 仍能按 report 模板重拉」。PR #709 引入 `_refetch_session` 的 report/global 分发契约，PR #711 装配生产 store 时只注入了 `GlobalSessionFetcher`，问题由 #711 引入。

根因：生产 `UpstreamPayloadStore` 只注入了 global 版 `SessionFetcher`，而 `_refetch_session` 的 report 分支要求一个按 `snapshot.kind` 分发的 fetcher；`report_url` locator 因此被错误路由到未配置的 global 源，归因取证在第一跳就失败，两个新上报 Session 的 bad case 全部被跳过。

本地用真实类复现（`UpstreamPayloadStore(session_fetcher=GlobalSessionFetcher(None))` + `ReportUrlLocator`）：

```text
PROD_WIRING_ERROR: SESSION_QUERY_UNAVAILABLE | bad-case sync source is not configured
FIXED_REPORT_PATH: {"ok":true} | report_calls: [('.../{sessionId}?run=r&exp=e&sig=s', 'bd909e9a-...', 'claude-code')]
GLOBAL_PATH_UNCHANGED: SESSION_QUERY_UNAVAILABLE | bad-case sync source is not configured
```

## 目标

- report 源新上报的 Session 在归因阶段能按 `ReportUrlLocator.template` 重拉原文并产出归因报告，不再因 global 源未配置被整批跳过。
- global 源仍未配置时，`SessionQueryLocator` 的既有错误语义不变（`SESSION_QUERY_UNAVAILABLE`），且不影响 report 源。
- 生产装配与 root-sync 共用同一套按 snapshot 分发逻辑，避免测试替身与生产接线再次漂移。

## 设计依据

- [11 bad-case session 同步](../../../plans/fullstack-design/11-bad-case-session-sync.md)：report 源按 root 选择、冻结 snapshot 与重试阶梯。
- [16 bad-case 同步源工厂](../../../plans/fullstack-design/16-bad-case-sync-source-factory.md)：`_select_source` / `_locator_for` 与 global 线开关。
- [05 API 设计](../../../plans/fullstack-design/05-api-design.md)：`sessionSource.sessionUrlTemplate` 的授权由模板自带短时签名承担。
- [payload locator 与 PayloadStore Agent Note](../../notes/implemented/feature/2026-12-01-payload-source-locator-store.md)：locator 种类、按 locator 重拉与 #749 的签名 query 放宽。
- 上游：#703/#709（locator 与 PayloadStore）、#704/#711（归因证据经 PayloadStore）、#749/#750（report 签名模板）。

## 实现内容

- `bad_case_sync.py` 新增一个 `SessionFetcher` 实现（例如 `FrozenSnapshotSessionFetcher`），按 `snapshot.kind` 分发：`report` → `ReportSessionFetcher(report_source, snapshot.session_url_template)`（缺 client 或模板时保留现有错误码）；其它 → `GlobalSessionFetcher(global_source)`。
- `BadCaseRootSyncService._fetcher_for` 改用该 dispatcher；root-sync 行为不变。
- `main.py` 构造 `UpstreamPayloadStore` 时注入同一 dispatcher：`report_source=session_source_fetcher`（始终构造的 report 客户端）、`global_source=resolved_bad_case_sync_source`（可为 `None`）。
- 测试：把 `test_upstream_payload_store.py` 的 `_FallbackRecordingFetcher` 换成生产 dispatcher，并新增组合级用例：`bad_case_sync_source=None` + report 源 + `report_url` locator 时重拉成功；同组合下 `session_query` locator 仍返回 `SESSION_QUERY_UNAVAILABLE`。
- Agent Note 更新 payload locator 一篇：记录「report_url 重拉按 snapshot 分发，global 源缺失不影响 report 源」，中英成对。

建议实现形状：

```python
@dataclass(frozen=True, slots=True)
class FrozenSnapshotSessionFetcher:
    report_source: SessionSourceFetcher | None
    global_source: BaseBadCaseSyncSource | None

    async def fetch(self, *, session_id, expected_parent_id, snapshot):
        if snapshot.kind == "report":
            if self.report_source is None:
                raise AppError(503, ErrorCode.SESSION_QUERY_UNAVAILABLE,
                               "session source client is not configured")
            if snapshot.session_url_template is None:
                raise AppError(502, ErrorCode.SESSION_SOURCE_INVALID_RESPONSE,
                               "root sync source snapshot has no session URL template")
            return await ReportSessionFetcher(
                self.report_source, snapshot.session_url_template
            ).fetch(session_id=session_id, expected_parent_id=expected_parent_id,
                    snapshot=snapshot)
        return await GlobalSessionFetcher(self.global_source).fetch(
            session_id=session_id, expected_parent_id=expected_parent_id, snapshot=snapshot)
```

## 实施步骤

1. 在 `bad_case_sync.py` 抽出按 snapshot 分发的 fetcher，并让 `BadCaseRootSyncService` 复用。
2. 改 `main.py` 的 `UpstreamPayloadStore` 装配，注入 report client 与 global 源。
3. 更新/新增测试：生产 dispatcher 取代测试内 dispatcher；补 global 源缺失时的 report_url 重拉用例。
4. 更新 Agent Note 与相关设计文档表述，运行 `pnpm record:i18n`。
5. 跑门禁；部署后对 `01M8WVAZ2NQ08FX77S6W0Q4VVM` 重试归因或触发一次新 run，确认两条 case 产出报告。

## 依赖与交付边界

- 依赖：bugfix-86（locator 与 PayloadStore）。
- 只修 report/global 的分发接线与对应测试；不改 locator 存储格式、payload 删列/回填、report URL 签名 TTL。
- 非目标：不为生产临时配置 global provider 当作长期方案（它会让 report 源也走 global 查询服务，绕过上报模板）；不处理历史 `PAYLOAD_LOCATOR_UNRESOLVED` 行；不改 UI 文案。

## 独立验证

```sh
pnpm test:api -- tests/bugfix-86-payload-source-locator-store/test_upstream_payload_store.py tests/m9-07-report-session-source tests/m6-15-bad-case-session-sync
pnpm lint:api
pnpm typecheck:api
pnpm verify:flow
```

- 新增组合用例在修复前抛 `SESSION_QUERY_UNAVAILABLE` / `bad-case sync source is not configured`，修复后按 report 模板返回原文。
- 既有 report/global locator 用例全绿；`session_query` 在 global 缺失时仍保持原错误码。
- 生产复验：`GET /api/workspaces/{wid}/evolution/runs/{runId}/attribution-jobs` 中不再出现该 skip；两个 bad case 各生成一条归因报告。

## 验收标准

- [ ] global 源为 `None` 时，`report_url` locator 的归因取证重拉使用 `ReportUrlLocator.template` 成功返回原文。
- [ ] 生产 `create_app` 注入的就是该 dispatcher，root-sync 与 PayloadStore 使用同一分发逻辑。
- [ ] 测试内的手工 dispatcher 被生产实现取代，或组合测试直接覆盖生产装配。
- [ ] `session_query` locator 在 global 源缺失时的错误码与文案不变。
- [ ] 部署后 run `01M8WVAZ2NQ08FX77S6W0Q4VVM` 的两条 case 能产出归因报告，不再出现「Session 查询不可用 2」。

## 门禁与 CI

- `pnpm test:api -- ...`、`pnpm lint:api`、`pnpm typecheck:api`
- `pnpm verify:flow`、`pnpm lint:docs`
- CI 必须执行测试，覆盖率不低于 80%。

## 非目标

- 不改 `trajectory_payloads` 分层存储、删列与 backfill 方案（#701/#713）。
- 不改评测平台 `sessionUrlTemplate` 的签名格式、TTL 与 ingest 校验。
- 不修复历史 `PAYLOAD_LOCATOR_UNRESOLVED` 的存量行（另案处理）。
- 不新增或调整 UI 文案、错误码展示。
