# 运行页懒加载 chunk 失败恢复实现计划（#854）

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 懒加载路由 chunk 加载失败时不再只弹「操作失败，请稍后重试」，而是明确提示并让用户刷新到原本要去的目标路由；普通异常保持现有兜底。

**Architecture:** 新增纯函数 `isChunkLoadError` 识别动态导入失败；`installChunkLoadRecovery` 统一接管 `router.onError` 与 `window` 的 `vite:preloadError`，用单飞状态去重后弹出一次带「刷新页面」的确认框，确认时对目标路径做整页加载。Vue 全局错误处理器只跳过 chunk 分支的通用 toast，仍保留 `console.error`；其他异常不变。

**Tech Stack:** Vue 3 + vue-router 4 + Element Plus（`ElMessageBox`）+ Vitest/jsdom + 真实浏览器 E2E（CDP `Fetch.enable`）+ Vite dev + 生产构建静态服务（hashed chunk）。

**Spec:** `.agents/flow/issues/bugfix-lazy-chunk-load-failure.md`（GitHub #854）。

## Global Constraints

- 不改后端、不改 API 契约、不新增依赖。
- 只有路由 chunk / 模块加载失败进入恢复提示；普通 `ApiError`、普通渲染异常继续走现有错误态/通用 toast。
- 刷新动作必须由用户确认，不自动刷新、不无限重试；取消后停留当前页。
- 不把后端错误详情或堆栈展示给用户。
- 前端 UI 视觉以 `plans/ui-prototype-v2/harness-evolution.html` 的 `.modal` / `.btn` 体系为准（14px 圆角、卡片底、15px 标题、右侧 footer 按钮）。
- 人工合并；不启用 auto-merge。资源：仅本地 Vite + SQLite + 浏览器，无采购。

## Review Focus

- 旧构建 chunk 请求返回 `200 text/html`（nginx SPA 回退）时必须命中；`abort`/网络失败同样命中。
- 普通业务 500 不能被误判成 chunk 失败；普通 Vue 异常仍显示原通用 toast。
- 一次失败只弹一次提示（`vite:preloadError` 与 `router.onError` 共同观察同一次失败），不能双重弹窗。
- 生产构建里 `vite:preloadError` 的 chunk payload 不得被 `preventDefault()` 吞掉：Vite 必须继续抛原始错误，`router.onError` 才能拿到 `to.fullPath`。
- 确认后必须整页加载到 `to.fullPath`，不能留在旧构建里重试旧 hash。
- 取消/关闭不改变当前页，不产生未处理 Promise rejection。

## 交互问题的设计答案

| 问题 | 答案来源 | 决定 |
|---|---|---|
| 哪些错误算 chunk 失败？ | 浏览器/ Vite 实测（#854 复现） | `Failed to fetch dynamically imported module`、`error loading dynamically imported module`、`Importing a module script failed`、包含 `dynamically imported module` 或 `ChunkLoadError` 的错误 |
| 用什么提示？ | 08 §13 + 原型 modal | `ElMessageBox.confirm`，`customClass: "chunk-reload-prompt"`；标题「页面资源加载失败」，正文「可能是页面版本已更新或网络中断，刷新后将继续访问目标页面。」；确认「刷新页面」，取消「取消」 |
| 刷新到哪？ | 03 §6 深链 + router.onError | `router.onError(error, to)` 用 `to.fullPath`；只有 `vite:preloadError` 时用当前 `pathname+search+hash`。生产构建的 chunk payload 不 `preventDefault`，让 Vite rethrow 后由 router 提供 `to.fullPath`；非 chunk payload（CSS）不接管 |
| 怎么刷新？ | 旧 hash 已不存在 | 确认后 `window.location.assign(target)` 整页加载，让新 HTML/新 chunk 生效；不在旧构建内重试 |
| 去重？ | 两个接缝观察同一次失败 | 模块级 `scheduled` + `promptOpen` 单飞；`vite:preloadError` 只对 chunk payload 排当前 URL 兜底并延后一个宏任务，`router.onError` 的 `to.fullPath` 会覆盖兜底目标；提示打开期间晚到的目标在确认时优先（`pendingTarget \|\| target`） |
| 全局 toast 怎么改？ | #854 目标 3 | `installGlobalErrorHandler` 导入 `isChunkLoadError`；命中时只 `console.error` 不 `notify`；其他异常保持原文案 |
| 调用点要 catch 吗？ | 现有 `onLaunched`/`openRun` | 不在业务调用点加 catch；导航 rejection 由 `router.onError` 接管，全局处理器只跳过 toast，避免吞掉非导航错误 |
| E2E 怎么模拟旧构建？ | `tests/support/runtime.mjs` + 828 先例 | dev 用例：路由模块 URL 是 `/src/pages/evolution/RunDetail.vue`，用 CDP `Fetch.enable` 首次返回 `index.html`（text/html），确认后放行；再覆盖 abort 场景。生产用例：构建 `apps/web/dist` 用静态服务 + `/api` 代理，拦截 hashed `*RunDetail-*.js*` 返回 `text/html`，确认后放行以复现真实 `__vitePreload` 路径 |
| Agent Note？ | `.agents/notes/README.md` | `implemented/bug-fix/2026-12-06-lazy-chunk-recovery.md` + 英文侧 + `record:i18n` |
| 资源采购？ | 无外部依赖 | 不需要；本地 Vite + SQLite + fake 数据即可 |
| 合并方式？ | 交付规则 | 人合并；agent 不 merge、不启用 auto-merge |

## File Structure

- 新增 `apps/web/src/app/chunkLoadError.ts`：纯判定，无 Vue/Element 依赖。
- 新增 `apps/web/src/app/chunkRecovery.ts`：单飞状态、提示框、`router.onError` 与 `vite:preloadError` 接线。
- 改 `apps/web/src/app/globalError.ts`：chunk 分支不弹通用 toast。
- 改 `apps/web/src/main.ts`：创建 router 后安装恢复接缝。
- 改 `apps/web/src/styles/element-overrides.css`：`.chunk-reload-prompt` 对齐原型 modal。
- 新增单测：`chunkLoadError.test.ts`、`chunkRecovery.test.ts`；改 `globalError.test.ts`。
- 新增 `tests/e2e/issue-854-chunk-load-failure.test.mjs`：真实浏览器（Vite dev）拦截路由模块 + 828 seed 的 run。
- 新增 `tests/e2e/issue-854-production-chunk.test.mjs`：生产构建 + 静态服务，拦截 hashed `RunDetail-*.js`，覆盖 `__vitePreload` 路径。
- 新增 Agent Note 三件套与 `plans/superpowers/plans/2026-12-06-issue-854-lazy-chunk-load-failure.md`。

### Task 1: 纯判定 `isChunkLoadError`

**Files:**
- Create: `apps/web/src/app/chunkLoadError.ts`
- Test: `apps/web/src/app/chunkLoadError.test.ts`

**Interfaces:**
- Produces: `export function isChunkLoadError(error: unknown): boolean`

- [x] **Step 1: 写失败测试**：覆盖 Chrome `TypeError: Failed to fetch dynamically imported module: ...`、Firefox `error loading dynamically imported module`、Safari `Importing a module script failed`、`ChunkLoadError`；反例覆盖 `ApiError`（`new Error("request failed")` 但 name/status 非 chunk）与普通 `TypeError("x is undefined")`。
- [x] **Step 2: 跑测试确认失败**：`pnpm --filter @harness/web test -- src/app/chunkLoadError.test.ts`。
- [x] **Step 3: 实现**：从 `error instanceof Error ? error.message : String(error)` 取文本，按上述封闭片段匹配；不要匹配泛化的 `Failed to fetch`（避免把普通网络 API 错误当成 chunk 失败）。
- [x] **Step 4: 跑测试通过。**
- [x] **Step 5: Commit**：`feat(web): detect lazy chunk load failures (#854)`。

### Task 2: 恢复提示与接线

**Files:**
- Create: `apps/web/src/app/chunkRecovery.ts`
- Modify: `apps/web/src/app/globalError.ts`
- Modify: `apps/web/src/main.ts`
- Modify: `apps/web/src/styles/element-overrides.css`
- Test: `apps/web/src/app/chunkRecovery.test.ts`、`apps/web/src/app/globalError.test.ts`

**Interfaces:**
- `export interface ChunkRecoveryOptions { prompt?: (target: string) => Promise<boolean>; assign?: (url: string) => void; currentUrl?: () => string; }`
- `export function installChunkLoadRecovery(router: Router, options?: ChunkRecoveryOptions): () => void`
- `installGlobalErrorHandler(app, notify)` 内部使用 `isChunkLoadError`。

- [x] **Step 1: 写失败测试**：假 router（`onError` 捕获回调）触发一次 chunk 错误 → 注入 prompt 被调用一次且 target 正确；紧接着触发 `vite:preloadError` → 仍只调用一次；普通错误 → prompt 不调用。确认 `assign` 收到 `to.fullPath`。`globalError.test.ts` 加「chunk 错误只 console 不 notify」。
- [x] **Step 2: 跑测试确认失败。**
- [x] **Step 3: 实现 `chunkRecovery.ts`**：`installChunkLoadRecovery(router, options)` 注册 `router.onError` 与 `window.addEventListener("vite:preloadError", ...)`；`handlePreloadError` 读取 `event.payload`，只有 `isChunkLoadError(payload)` 才 `schedule(currentUrl(), false)` 且**不** `preventDefault()`（让 Vite rethrow 原始错误给 router），非 chunk payload 直接忽略；默认 prompt 用 `ElMessageBox.confirm(..., { customClass: "chunk-reload-prompt", confirmButtonText: "刷新页面", cancelButtonText: "取消" })`（无 warning 图标，对齐原型 modal）；确认时用 `pendingTarget || target` 并清理残留目标，取消吞掉 rejection。返回 cleanup 供测试卸载监听。
- [x] **Step 3b（#857 D1/D3/D4 修正）**：生产构建复现确认无条件 `preventDefault()` 会让 router 收到 `Couldn't resolve component`、目标退化为当前页并弹回通用 toast；改为上述 payload 分类，并补生产构建 E2E 与晚到目标单测。
- [x] **Step 4: 实现 `globalError.ts`**：chunk 错误只 `console.error("[vue]", error, info)`；其余保持 `notify("操作失败，请稍后重试")`。
- [x] **Step 5: `main.ts`**：`const router = createAppRouter(); installChunkLoadRecovery(router);` 并把 router 传给 `bootstrapApp`。
- [x] **Step 6: CSS**：`.chunk-reload-prompt` 对齐原型 modal（圆角 14px、标题 15px/700、footer 背景 `--bg-panel`、按钮使用现有 token）。
- [x] **Step 7: 跑** `pnpm --filter @harness/web test`、`pnpm typecheck:web`、`pnpm lint:web`。
- [x] **Step 8: Commit**：`feat(web): recover from lazy chunk load failures (#854)`。

### Task 3: 真实浏览器 E2E

**Files:**
- Create: `tests/e2e/issue-854-chunk-load-failure.test.mjs`
- Reuse: `tests/e2e/support/issue_828_attribution_failure_seed.py`（已 seed 出 `run-attribution-partial-smoke` 与列表页数据；首次使用时加注释说明依赖）。

- [x] **Step 1: 写失败测试**：`before` 仿 `issue-828` 启动 SQLite + `fixtures:seed` + 828 seed + API + Vite；登录后进 `/workspaces/ws-default/evolution`；`Fetch.enable` 匹配 `*RunDetail.vue*`，首次 `fulfillRequest` 返回 `text/html`；点击 `[data-run-id="run-attribution-partial-smoke"] .run-main`。
- [ ] **Step 2: 断言现状失败**：出现 `.el-message` 的「操作失败，请稍后重试」且 URL 仍为 `/evolution`。（跳过：Task 1/2 先落地，E2E 直接验证修复后行为；无修复时该断言会失败。）
- [x] **Step 3: 断言修复行为**：`.chunk-reload-prompt` 可见、包含「页面资源加载失败」；通用 toast 不存在；点击「刷新页面」后 URL 为 `/evolution/runs/run-attribution-partial-smoke`，且详情页头/步骤渲染。
- [x] **Step 4: 第二个场景**：重新进列表，`Fetch` 改为 `failRequest`（abort），点击行后提示仍出现；点「取消」后 URL 仍为 `/evolution`；再次点击行仍能弹提示（单飞状态已复位）。
- [x] **Step 5: 过滤预期控制台错误**：`browserViolations` 的 `isExpectedLogEntry` 只放行本次拦截的 `RunDetail.vue` 模块失败或注入的 `text/html` MIME 文本；其余 warning/error 仍视为违规（#857 D6）。两个场景都在首次提示出现后立即断言无通用 toast。
- [x] **Step 6: 跑** `pnpm test:e2e -- --pattern 854`，确认 2/2 通过；若本地缺 venv，先 `pnpm setup:api`。
- [x] **Step 7: Commit**：`test(e2e): cover lazy chunk recovery (#854)`。

### Task 5: 生产构建路径 E2E（#857 D2）

**Files:**
- Create: `tests/e2e/issue-854-production-chunk.test.mjs`
- Reuse: `tests/support/runtime.mjs`、`tests/e2e/support/issue_828_attribution_failure_seed.py`。

- [x] **Step 1: 构建与静态服务**：`before` 里 seed SQLite + 828 数据，跑 `pnpm --filter @harness/web build`，用 Node 静态服务托管 `apps/web/dist`，把 `/api` 代理到真实 API，并对未知路径回退 `index.html`（模拟 nginx `try_files`）。
- [x] **Step 2: 拦截 hashed chunk**：登录后进 `/workspaces/ws-default/evolution`，CDP `Fetch.enable` 匹配 `*RunDetail-*.js*`，首次 fulfill `text/html`；确认后同一拦截继续 `continueRequest`，让整页刷新正常加载同一 chunk。
- [x] **Step 3: 断言恢复**：提示出现、无「操作失败，请稍后重试」、URL 仍在列表；点「刷新页面」后 URL 为目标详情、详情标题/`2 个对象`/7 个步骤渲染。
- [x] **Step 4: 控制台过滤**：只放行本次注入的 MIME 失败与包含 `RunDetail-<hash>.js` 的动态导入失败；其他 warning/error 一律失败。
- [x] **Step 5: 跑** `pnpm test:e2e -- --pattern production-chunk`（或直接 `node --test --test-concurrency=1 --test-timeout=180000 tests/e2e/issue-854-production-chunk.test.mjs`），实测通过。
- [x] **Step 6: Commit**：`test(e2e): cover production chunk recovery (#854)`。

### Task 4: 记录、计划与完整验证

**Files:**
- Create: `.agents/notes/implemented/bug-fix/2026-12-06-lazy-chunk-recovery.md` + `.en.md` + `.i18n.yaml`
- Create: `plans/superpowers/plans/2026-12-06-issue-854-lazy-chunk-load-failure.md`（本文件）

- [x] **Step 1: Agent Note**：Problem（部署后旧 tab 的 hash chunk 被替换，导航只显示通用 toast）、Decision（检测 + 单飞提示 + 整页加载目标路由；全局处理器跳过 chunk toast）、Alternatives（自动刷新、保留历史 assets、Service Worker）、Consequences（网络失败也提示；取消可继续留在列表；旧 hash 不重试）。
- [x] **Step 2: `pnpm record:i18n -- .agents/notes/implemented/bug-fix/2026-12-06-lazy-chunk-recovery.md`。**
- [ ] **Step 3: 手动冒烟**：本地 Vite + SQLite + 828 seed，拦截 `RunDetail.vue` 返回 HTML；截图 before（通用 toast）与 after（提示框 + 刷新到详情）；再截 `plans/ui-prototype-v2/harness-evolution.html` 的 modal 对照；截图放 PR 描述（release assets），不入库。
- [x] **Step 4: 全量验证**：`pnpm --filter @harness/web test`、`pnpm typecheck`、`pnpm lint:web`、`pnpm test:gates`、`pnpm verify:flow`、`pnpm verify:docs`、`pnpm test:e2e -- --pattern 854`。
- [x] **Step 5: Commit**：`docs(notes): record lazy chunk recovery (#854)`。

## Risks

- `ElMessageBox` 的 `customClass` 在 teleport 到 body 后仍生效；CSS 必须用全局选择器而不是 scoped。
- `vite:preloadError` 与 `router.onError` 观察的是同一次失败，但生产构建里前者先派发；chunk payload 不能 `preventDefault()`，否则 router 收到的是 `Couldn't resolve component` 而不是原始 chunk 错误。用 payload 分类 + `setTimeout(0)` 合并，目标以后到的 `to.fullPath` 为准，且只弹一次。
- 普通网络请求失败（非模块加载）不能被误判；判定只看模块加载错误文本，不看 `Failed to fetch` 泛化。
- E2E 依赖 828 seed 的 run id；若 seed 改名，测试同步改注释与常量。
- 取消后再次点击会再次提示，这是预期；不做永久静默或自动刷新。
- 生产旧 tab 若一直不刷新，提示会重复出现；这是安全的行为，用户可选择取消继续。

## 验证基线

```sh
pnpm --filter @harness/web test
pnpm typecheck:web
pnpm lint:web
pnpm test:e2e -- --pattern 854
pnpm test:e2e -- --pattern production-chunk
pnpm test:gates
pnpm verify:flow
pnpm verify:docs
```

- 期望：单测覆盖 chunk 正反例、payload 分类与单飞去重；dev E2E 两个场景通过；生产构建 E2E 覆盖 hashed chunk 恢复；文档/流程门禁全绿。
- 真实浏览器截图：before = 通用 toast + 停留列表；after = 提示框 + 确认后进入详情；原型截图 = `.modal` 样式对照；三者写入 PR 描述。
