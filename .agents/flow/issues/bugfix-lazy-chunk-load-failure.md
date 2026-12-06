# 运行页按需加载 chunk 失败时只提示「操作失败，请稍后重试」且停留原页

[English](bugfix-lazy-chunk-load-failure.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-123
milestone: bugfix
depends: []
priority: P2
status: backlog
scope:
  - apps/web/**
  - tests/e2e/**
  - .agents/**
  - plans/**
adr: []
github:
  number: 854
  url: https://github.com/Shadow-Azure/harness-evolution/issues/854
```

## 背景

### 现象

2026-12-06 23:04（+08），生产 workspace `01M7KJ05ENF9784GPBDV544VB0` 的自进化运行列表页出现顶部 toast「操作失败，请稍后重试」，页面仍停留在 `/workspaces/01M7KJ05ENF9784GPBDV544VB0/evolution`；截图中同时存在 23:03:10 创建的全量 run `01M95Y2PKD0T9W8AZY9VVPTMA6`，列表显示「准备中 / 第 4/7 步 · 对象归因中… · 50%」。

这条文案不是业务接口返回：`apps/api` 没有「操作失败」文案；`apps/web/src/app/apiError.ts` 的兜底是带句号的「操作失败，请稍后重试。」；只有 `apps/web/src/app/globalError.ts` 使用不带句号的固定文案。截图中的 toast 没有句号，说明它来自 Vue 侧一个未捕获异常，而不是某次 API 请求的业务错误。

### 导航没有完成，而不是列表渲染失败

- 启动向导成功启动后，`apps/web/src/pages/evolution/Index.vue` 的 `onLaunched` 会 `router.push` 到新 run 的详情；点击运行行也走 `openRun` 的同一跳转。
- 截图 URL 仍是运行列表，而 23:03 的 run 已经创建成功；如果详情页渲染出错，URL 会先变成 `/evolution/runs/<id>`。URL 未变化说明导航在进入详情前就被拒绝。
- 用新标签页重新登录后打开同一列表，23:02 与 23:03 两条 run 的字段、进度与暂停按钮都正常，点击同一行也能正常进入详情；排除列表数据本身导致的渲染异常。

### 动态导入失败的复现

在已登录的生产页面拦截 `assets/RunDetail-*.js`，让 nginx 的 SPA 回退返回 `index.html`（`200 text/html`），再点击任意运行行，控制台依次出现：

- `Failed to load module script: Expected a JavaScript-or-Wasm module script but the server responded with a MIME type of "text/html".`
- `TypeError: Failed to fetch dynamically imported module: http://8.149.232.63/assets/RunDetail-Ce2kuz3H.js`
- `[vue] TypeError: ... https://vuejs.org/error-reference/#runtime-6`

364 ms 后出现与截图完全一致的 toast「操作失败，请稍后重试」，URL 仍停在 `/evolution`。把该请求直接 abort，结果相同，只是控制台没有 MIME 行。结论：运行详情/聚类预览等路由组件按需加载失败时，Vue Router 的导航被拒绝，rejection 进入全局错误处理器，显示通用 toast，页面既不刷新也不重试。

### 为什么会加载失败

`apps/web/src/router/index.ts` 的页面组件全部是 `import()` 懒加载，Vite 为 chunk 生成内容哈希文件名。生产 nginx 的 root 是 `/opt/harness/current/web`（`deploy/nginx-harness.conf`），发布时 `release.sh` 原子切换 `current` 软链；旧 hash 的 chunk 不再位于当前 root，`try_files $uri $uri/ /index.html` 会把缺失的 asset 回退成 `index.html`，模块脚本因 MIME 校验失败。

本次截图发生在 23:03–23:04。当天 21:47、22:14、22:43 各发布过一次；web bundle 自 21:47 的发布后未再变化，当前入口是 `assets/index-CsyT0yW0.js`（Last-Modified 22:43）。如果标签页停留在 21:47 之前加载的构建，旧 chunk 已被新 release 替代，任意一次懒加载导航都会失败。另一种同样成立的触发是当时的瞬时网络失败；两种触发都落到同一条未处理路径，当前代码都没有恢复手段。

## 目标

- 懒加载路由 chunk 加载失败时不再只显示无法定位问题的「操作失败，请稍后重试」，而是明确说明页面资源已更新或加载失败，并给出可执行的刷新/重试动作。
- 刷新后能进入用户原本要去的目标路由（启动后跳详情、点击运行行、切换空间等），而不是停在列表。
- 非 chunk 失败的未捕获异常仍保留现有通用兜底，不扩大错误详情暴露面。

## 设计依据

- [03 §6 路由与深链设计](../../../plans/fullstack-design/03-frontend-architecture.md#6-路由与深链设计)：History 路由、`/:pathMatch(.*)*` 兜底与页面三态。
- [08 §13 三态、错误与加载](../../../plans/fullstack-design/08-frontend-implementation.md#13-三态错误与加载)：错误态用可执行的重试，不用无信息的通用提示。
- [deploy/nginx-harness.conf](https://github.com/Shadow-Azure/harness-evolution/blob/main/deploy/nginx-harness.conf)：SPA 回退到 `index.html` 与 `/opt/harness/current/web` root。
- [deploy/release.sh](https://github.com/Shadow-Azure/harness-evolution/blob/main/deploy/release.sh)：发布原子切换 `current` 软链，只保留最近 5 个 release。

## 实现内容

1. 新增共享判定 `isChunkLoadError(error)`：识别 `Failed to fetch dynamically imported module`、`error loading dynamically imported module`、`Importing a module script failed`，以及带 `text/html` MIME 线索的模块加载失败；放在 `apps/web/src/router/` 或 `apps/web/src/app/`，同时供 router 与全局错误处理器使用。
2. 在创建 router 时注册 `router.onError((error, to) => { ... })`：命中 chunk 失败时弹出可执行的恢复提示（例如「页面资源已更新，请刷新后重试」+「刷新」），确认后对目标路由做一次整页加载（`window.location.assign(to.fullPath)`），让新构建的 HTML 与 chunk 一并生效；不要在当前旧构建里继续重试同一个 hash。
3. 在 `apps/web/src/main.ts` 监听 `window` 的 `vite:preloadError`：`preventDefault()` 后走同一个恢复提示；与 `router.onError` 共用去重状态，避免一次失败弹两次。
4. 调整 `installGlobalErrorHandler`：chunk 失败已被 router/预加载错误接缝处理时，只保留 `console.error("[vue]", error, info)`，不再弹通用 toast；其他未捕获异常保持现状。
5. 复核 `onLaunched`、`openRun`、`switchWorkspace` 等 `await router.push` 的调用点：导航 rejection 由 `router.onError` 统一处理，不把 rejection 上升成第二次通用提示；若实现保留 catch，必须避免吞掉非导航错误。
6. 测试与记录：
   - 单测覆盖 `isChunkLoadError` 的命中与不命中样例（chunk 拒载、普通业务 `ApiError`、普通 `TypeError`）。
   - E2E 用 `page.route` 把运行详情 chunk 替换成 `index.html`（模拟旧 release 的 SPA 回退），点击运行行后断言恢复提示出现、通用 toast 不出现、确认后进入详情 URL；再用 abort 模拟网络失败，断言提示仍可恢复。
   - 按 `.agents/notes/README.md` 新增 Agent Note，说明 chunk 失败与旧构建/网络失败的边界。

## 实施步骤

1. 先写失败用例：E2E 拦截 `RunDetail-*.js` 返回 `index.html`，稳定复现「通用 toast + 停留列表」。
2. 加 `isChunkLoadError` 与 router/`vite:preloadError` 接缝，跑通用例；确认普通 `ApiError` 仍走原有错误态/409 提示。
3. 把全局错误处理器的 chunk 分支接到恢复提示，并补单测。
4. 跑 `pnpm --filter @harness/web test`、`pnpm typecheck:web`、`pnpm lint:web`、`pnpm test:e2e -- --pattern chunk`。
5. 用生产构建做一次人工验证：在旧构建标签页点击运行行，出现刷新提示，刷新后进入详情。

## 依赖与交付边界

- 依赖：无。
- 交付边界：只改前端懒加载错误的识别、提示与恢复路径，以及对应 E2E/单测和 Agent Note；不改后端、不新增接口。
- 不把任何 API 失败或普通渲染异常都改成刷新提示；只有路由 chunk/模块加载失败进入该路径。

## 独立验证

```sh
pnpm --filter @harness/web test
pnpm test:e2e -- --pattern chunk
pnpm typecheck:web
pnpm lint:web
pnpm verify:flow
```

- 新单测：`isChunkLoadError` 对动态导入失败命中，对 `ApiError`/普通异常不命中。
- 新 E2E：把 RunDetail chunk 响应替换为 `index.html` 后点击运行行，断言不出现通用 toast，出现「刷新」提示；确认后 URL 进入 `/evolution/runs/<id>`，且详情内容加载成功。
- 同一 E2E 的 abort 场景：提示仍出现且可恢复；刷新后正常。
- 回归：普通 API 500 仍由页面 `ErrorState` 或既有提示承载，不被误判为 chunk 失败。

## 验收标准

- [ ] 旧构建标签页点击运行行或启动后自动跳转时，不再只出现「操作失败，请稍后重试」，而是出现可执行的刷新提示。
- [ ] 刷新后进入原本的目标路由（运行详情/聚类预览），不停在运行列表。
- [ ] 瞬时网络导致的 chunk 失败同样可恢复，不无限自动刷新。
- [ ] 普通业务错误与普通 Vue 异常仍走现有提示/错误态，不被改写。
- [ ] 单测与 E2E 覆盖上述两种 chunk 失败触发，CI 全绿。

## 门禁与 CI

- `pnpm --filter @harness/web test`、`pnpm typecheck:web`、`pnpm lint:web`
- `pnpm test:e2e -- --pattern chunk`
- `pnpm verify:flow`、`pnpm test:gates`
- CI 必须执行测试，覆盖率不得低于 80%。

## 非目标

- 不要求 nginx 长期保留所有历史 chunk，也不引入 Service Worker 或前端缓存层。
- 不自动刷新页面或自动重试任意失败请求；刷新动作由用户确认。
- 不改路由结构、不改启动向导与运行详情的数据流。
- 不把后端错误详情或堆栈直接展示给用户。
