# 归因 report_url 重拉按 snapshot 分发实现计划（#759）

> **For agentic workers:** this plan follows the superpowers task-by-task style; the linked issue `.agents/flow/issues/bugfix-attribution-report-locator-refetch.md` is the implementation contract. Every interactive question is answered from `plans/fullstack-design`, not by asking the user.

**Goal:** 让生产 `UpstreamPayloadStore` 的取证重拉与 `BadCaseRootSyncService` 共用同一个按 `SessionSourceSnapshot.kind` 分发的 fetcher：`report` 走上报模板，`global` 走全局同步源；global 源未配置时 report 源仍可重拉，从而恢复新上报 Session 的归因。

**Architecture:** 在 `bad_case_sync.py` 新增 `SnapshotSessionFetcher`（`report: SessionSourceFetcher | None`，`global_source: BaseBadCaseSyncSource | None`），`fetch()` 按 `snapshot.kind` 分派到既有 `ReportSessionFetcher` / `GlobalSessionFetcher`，缺 report client 或模板时保留原有错误码。`BadCaseRootSyncService` 用它替换 `_fetcher_for` 的三处分支；`main.py` 把它注入 `UpstreamPayloadStore`，report 源取始终构造的 `HttpSessionSourceClient`，global 源取可空的 `resolved_bad_case_sync_source`。测试从测试内手工 dispatcher 切到生产实现，并补 global 源缺失时的 report_url 重拉组合用例。

**Scope:** `apps/api/app/service/acquisition/bad_case_sync.py`、`apps/api/app/main.py`、`apps/api/tests/**`、`.agents/notes/implemented/feature/2026-12-01-payload-source-locator-store*`、`.agents/flow/issues/bugfix-attribution-report-locator-refetch*`、`plans/**`。不改 locator 存储格式、payload 删列/回填、report URL 签名 TTL、UI 文案。

## 交互问题的设计答案

| 问题 | 答案来源 | 决定 |
|---|---|---|
| 为什么需要按 snapshot 分发？ | issue「根因」+ 16 §6 Step 5「两种 fetcher 签名一致，统一映射」 | report 快照必须走 `ReportSessionFetcher`；global 快照才走 `GlobalSessionFetcher`。当前生产只注入了后者，`_refetch_session` 的 report 分支被误路由 |
| 分发逻辑放哪？ | issue「实现内容」+ 16 §6 Step 5 | 放 `bad_case_sync.py` 的 `SnapshotSessionFetcher`，与 root-sync 共用；不在 `payload_store.py` 再写一份 |
| report client 从哪来？ | 16 §6 Step 6 + `main.py` 现有装配 | `HttpSessionSourceClient` 始终构造，作为 `report`；`global_source` 用 factory 结果，可为 `None` |
| global 源缺失时 report 源怎么办？ | issue「目标」+ 11 §3.2 per-report source | report 源不依赖 global 配置；`report_url` 重拉成功，`session_query` 仍按原错误码失败 |
| 兼容哪些错误码？ | 16 §6 Step 4 + 现有 `_report_fetcher`/`GlobalSessionFetcher` | report client 缺失 → `SESSION_QUERY_UNAVAILABLE` / `session source client is not configured`；模板缺失 → `SESSION_SOURCE_INVALID_RESPONSE` / `root sync source snapshot has no session URL template`；global 源缺失保持原文案 |
| 是否改 `_refetch_session`？ | issue「实现内容」 | 不改；它的 report/global 分支契约已经是正确的，只需传入能分发的 fetcher |
| 是否改 UI？ | issue「非目标」 | 不改；本 PR 无用户可见界面改动，不做原型截图对比 |
| 是否改设计文档？ | issue「实现内容」+ 16 §6 Step 5 | 不改 `plans/fullstack-design` 的结论，只更新 payload locator Agent Note，记录生产装配缺口与修复 |
| 资源接入？ | issue「依赖与交付边界」 | 纯仓库内接线修复，不需要新资源、采购或部署配置 |
| flow issue 怎么流转？ | `.agents/flow/README.md` 状态机 | `status: ready → in-progress`；实现完成后保持 in-progress，合并后另提 close PR |
| 合并与闭环谁做？ | 交付规则：本节未命名 merge CLI | 人合并；不启用 auto-merge |

### Task 1: 抽出按 snapshot 分发的 fetcher（RED → GREEN）

**Files:** Modify `apps/api/app/service/acquisition/bad_case_sync.py`.

- [ ] 新增 `SnapshotSessionFetcher(report, global_source)`，`fetch()` 按 `snapshot.kind` 分派；`report` 分支保留缺 client / 缺模板的错误码，`global` 分支委托 `GlobalSessionFetcher`。
- [ ] `BadCaseRootSyncService` 构造并使用该 fetcher，删除 `_fetcher_for` / `_report_fetcher` / `_global_fetcher` 三处重复分支。
- [ ] 先补失败用例：`report` 快照 + `global_source=None` 时当前实现抛 `bad-case sync source is not configured`，修复后返回 report client 的投影。

### Task 2: 生产装配注入

**Files:** Modify `apps/api/app/main.py`.

- [ ] `UpstreamPayloadStore` 的 `session_fetcher` 改为 `SnapshotSessionFetcher(report=session_source_fetcher, global_source=resolved_bad_case_sync_source)`。
- [ ] 更新 import，删除不再使用的 `GlobalSessionFetcher` 引用。
- [ ] 补组合测试：`create_app` 后 `app.state.payload_store` 的 fetcher 能对 `report_url` locator 走 report client，且 global 源为 `None`。

### Task 3: 测试收口

**Files:** Modify `apps/api/tests/bugfix-86-payload-source-locator-store/test_upstream_payload_store.py`; modify/add `apps/api/tests/m9-07-report-session-source/test_bad_case_sync_source_selection.py`.

- [ ] 用生产 `SnapshotSessionFetcher` 替换测试内 `_FallbackRecordingFetcher`，保留 report 失败→global 回退断言。
- [ ] 新增 `SnapshotSessionFetcher` 单测：report 成功、report client 缺失错误码、模板缺失错误码、global 缺失错误码。
- [ ] 新增 root-sync 用例：report 源 + `source=None` 时同步成功，且 `_payload_from_info` 落 `report_url` locator。

### Task 4: Agent Note 与流程

**Files:** Modify `.agents/notes/implemented/feature/2026-12-01-payload-source-locator-store.{md,en.md,i18n.yaml}`; modify flow issue 三件套.

- [ ] Note 的 Decision/Consequences 补「report_url 重拉按 snapshot 分发；global 源缺失不影响 report 源」。
- [ ] flow issue `status: in-progress`，`pnpm record:i18n` 重录两组双语。
- [ ] 不新增设计文档结论；`plans/fullstack-design` 的 report/global 路由已由 11/16 定义。

### Task 5: 验证与交付

- [ ] `pnpm test:api -- tests/bugfix-86-payload-source-locator-store tests/m9-07-report-session-source tests/m6-15-bad-case-session-sync tests/bugfix-87-root-streaming-replay`
- [ ] `pnpm lint:api`、`pnpm typecheck:api`、`pnpm verify:flow`、`pnpm lint:docs`。
- [ ] 提交到 PR #760；等 CI；失败即修复重跑。
- [ ] 按 `.agents/skills/pr-review/SKILL.md` 产出 `plans/2026-12-03-pr760-review.md`；有明显问题按 `pr-review-fix` 用 subagent 分析/修复/验证。
- [ ] 集成冒烟：本变更无 UI，以 API 组合用例 + 归因证据重拉端到端用例作为集成证据；`computer-use-smoke-reporting` 报告记录“无 GUI 变更、以 API/浏览器证据替代”的原因。
