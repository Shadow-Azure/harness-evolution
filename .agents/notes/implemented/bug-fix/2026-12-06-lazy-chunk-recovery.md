# Agent Note: 懒加载路由 chunk 失败的可恢复提示

Status: implemented

[English](2026-12-06-lazy-chunk-recovery.en.md) | 中文

## Problem

前端页面组件全部按路由懒加载，Vite 为每个 chunk 生成内容哈希文件名；生产 nginx 只服务 `/opt/harness/current/web`，发布时原子切换 `current` 软链，旧 hash 的 chunk 不再存在。一个停留在旧构建的标签页在启动自进化后跳运行详情、或点击运行行时，会请求已经不存在的 chunk；`try_files` 回退把 `index.html` 当模块脚本返回，浏览器以 MIME 类型错误拒绝导入，`router.push` 被拒绝。

该 rejection 进入 `installGlobalErrorHandler` 的通用兜底，用户只看到「操作失败，请稍后重试」，页面停在运行列表，既不知道是版本过期，也没有刷新入口。瞬时网络失败会让同一条路径以 `Failed to fetch dynamically imported module` 触发，表现完全一致。

## Decision

- 新增纯判定 `isChunkLoadError`，只识别动态导入/模块脚本加载失败的封闭特征（Chrome、Firefox、Safari、webpack `ChunkLoadError`、`text/html` MIME 回退），不匹配泛化的 `Failed to fetch`，避免把普通 API/网络错误误判为 chunk 失败。
- 新增 `installChunkLoadRecovery(router)`：同时监听 `router.onError` 与 `window` 的 `vite:preloadError`；用模块级单飞状态合并一次导航的双触发，延后一个宏任务让 `router.onError` 的目标路由覆盖当前 URL 兜底。
- 命中时用 `ElMessageBox.confirm` 弹一次「页面资源加载失败」，确认后 `window.location.assign(to.fullPath)` 整页加载目标路由，取消则留在当前页；不自动刷新、不无限重试。
- `installGlobalErrorHandler` 对 chunk 失败只保留 `console.error`，不再弹通用 toast；其他未捕获异常保持原行为。

## Alternatives considered

- **自动刷新页面**：网络瞬断时会形成刷新循环，且丢失用户当前操作上下文；改为用户确认。
- **nginx 长期保留所有历史 chunk**：需要部署/存储策略改动，仍不能覆盖瞬时网络失败，且只延后旧标签页失效时间。
- **Service Worker / 前端缓存层**：引入新的生命周期和版本控制复杂度，超出本 issue 的前端修复边界。
- **页面级 `ErrorState`**：导航在组件挂载前就失败，目标页面没有机会渲染错误态；必须在路由层处理。
- **把通用 toast 换成更详细的错误文案**：用户仍无法继续操作，也没有刷新入口。

## Consequences

- 旧构建标签页和瞬时网络失败都会得到同一提示；确认后整页加载能拿到新 HTML 与新 chunk。
- 取消提示后再次点击仍会提示，这是有意的安全行为；不做永久静默。
- 普通业务错误、普通渲染异常和 409 冲突的处理不变，不扩大错误详情暴露面。
- 没有自动重试和离线恢复；网络持续不可用时用户会反复看到提示，需要自行检查网络。
