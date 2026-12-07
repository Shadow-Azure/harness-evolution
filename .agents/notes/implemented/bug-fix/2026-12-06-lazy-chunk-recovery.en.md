# Agent Note: Recoverable prompt for lazy route-chunk load failures

Status: implemented

English | [中文](2026-12-06-lazy-chunk-recovery.md)

## Problem

Every frontend page component is lazy-loaded per route, and Vite names each chunk with a content hash. Production nginx serves only `/opt/harness/current/web`; a release atomically switches the `current` symlink, so chunks with the old hash no longer exist. A tab still on the previous build fails when it navigates from launching an evolution run to the run detail, or when it clicks a run row: the old chunk is gone, `try_files` falls back to `index.html` for the module script, the browser rejects the import on its MIME type, and `router.push` is rejected.

That rejection reaches the generic fallback in `installGlobalErrorHandler`. The user sees only `操作失败，请稍后重试`, stays on the run list, and has no indication that the page is out of date or how to reload. A transient network failure triggers the same path with `Failed to fetch dynamically imported module` and behaves identically.

## Decision

- Add the pure `isChunkLoadError` predicate. It recognizes only the closed set of dynamic-import/module-script failures (Chrome, Firefox, Safari, webpack `ChunkLoadError`, and the `text/html` MIME fallback), not a generic `Failed to fetch`, so ordinary API/network errors are not misclassified.
- Add `installChunkLoadRecovery(router)`: it listens to both `router.onError` and `window`'s `vite:preloadError`, using module-level single-flight state so one navigation prompts at most once. Production `__vitePreload` may deliver the original `TypeError` or a modulepreload `<link>` error event; both are recognised as chunk failures, and the target captured by `router.beforeEach` (not the current list URL) is used so the prompt reloads the intended route. The payload is never cancelled, so Vite still rethrows the original failure; CSS and other non-chunk payloads keep Vite's default handling and the existing global fallback.
- If a more authoritative route target arrives while the prompt is open, confirming prefers it (`pendingTarget || target`); cancel, close, and prompt rejection clear the leftover target so it cannot leak into the next failure.
- While a recovery is scheduled or the prompt is open, `isChunkRecoveryPending()` is true; the global error handler uses it to skip the generic toast for derived navigation errors such as Vue Router's `Couldn't resolve component`, avoiding a prompt plus toast at the same time.
- On a match, show one `ElMessageBox.confirm` prompt titled `页面资源加载失败`; confirming runs `window.location.assign(to.fullPath)` for a full-document load of the intended route, while cancel stays on the current page. No automatic reload and no unbounded retry.
- `installGlobalErrorHandler` keeps `console.error` for chunk failures but no longer shows the generic toast; all other uncaught exceptions keep their previous behavior.

## Alternatives considered

- **Automatic page reload**: a transient network failure would create a reload loop and lose the user's current context; require explicit confirmation instead.
- **Keep every historical chunk in nginx**: requires deployment/storage policy changes, still does not cover transient network failures, and only delays stale-tab breakage.
- **Service Worker / frontend cache layer**: adds a new lifecycle and versioning complexity beyond the frontend boundary of this issue.
- **Page-level `ErrorState`**: navigation fails before the component mounts, so the target page never gets a chance to render an error state; this must be handled at the routing layer.
- **More detailed generic toast**: the user still cannot continue and still has no reload entry point.

## Consequences

- Stale-build tabs and transient network failures get the same prompt; confirming a full load picks up the new HTML and new chunks.
- The production path (a hashed `RunDetail-*.js` served as `text/html` by the SPA fallback) has automated E2E coverage: the prompt appears, the generic toast does not, and confirming reaches the run detail; recovery is not only proven under Vite dev.
- Non-chunk preload failures such as CSS stay out of the recovery prompt and keep the existing global error handling; this boundary is intentional.
- After cancel, a later click prompts again. This is intentional safe behavior; there is no permanent silence.
- Ordinary business errors, ordinary render exceptions and 409 conflicts keep their existing handling and expose no extra error detail.
- There is no automatic retry or offline recovery; a persistently unavailable network shows the prompt repeatedly and the user must check their connection.
