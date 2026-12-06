# Route-chunk load failure shows a generic error toast and leaves the page unchanged

English | [中文](bugfix-lazy-chunk-load-failure.md)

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

## Background

### Symptom

At 23:04 (+08:00) on 2026-12-06, the evolution run list of production workspace `01M7KJ05ENF9784GPBDV544VB0` showed a top toast reading `操作失败，请稍后重试` while the page stayed on `/workspaces/01M7KJ05ENF9784GPBDV544VB0/evolution`. The screenshot also contains the full run `01M95Y2PKD0T9W8AZY9VVPTMA6` created at 23:03:10, shown as "preparing / step 4/7, object attribution, 50%".

The copy is not a business API response: `apps/api` contains no `操作失败` message; the fallback in `apps/web/src/app/apiError.ts` is `操作失败，请稍后重试。` with a full stop; only `apps/web/src/app/globalError.ts` uses the exact copy without a full stop. The toast in the screenshot has no full stop, so it comes from an uncaught Vue-side exception rather than a business error from an API request.

### Navigation did not finish, the list did not fail to render

- After a successful launch, `onLaunched` in `apps/web/src/pages/evolution/Index.vue` calls `router.push` to the new run detail; clicking a run row uses the same navigation through `openRun`.
- The screenshot URL is still the run list while the run created at 23:03 exists. A detail render error would change the URL to `/evolution/runs/<id>` first; an unchanged URL means navigation was rejected before entering the detail.
- In a fresh tab, the same list opens with both the 23:02 and 23:03 runs rendering their fields, progress and pause button correctly, and clicking the same row opens the detail page. This rules out malformed list data.

### Reproducing the dynamic-import failure

On the logged-in production page, intercept `assets/RunDetail-*.js` and let the nginx SPA fallback return `index.html` (`200 text/html`), then click any run row. The console reports, in order:

- `Failed to load module script: Expected a JavaScript-or-Wasm module script but the server responded with a MIME type of "text/html".`
- `TypeError: Failed to fetch dynamically imported module: http://8.149.232.63/assets/RunDetail-Ce2kuz3H.js`
- `[vue] TypeError: ... https://vuejs.org/error-reference/#runtime-6`

After 364 ms the toast `操作失败，请稍后重试`, identical to the screenshot, appears and the URL stays on `/evolution`. Aborting the same request produces the same result, only without the MIME line. Conclusion: when a lazy route component such as the run detail or cluster preview fails to load, Vue Router rejects the navigation, the rejection reaches the global error handler, the generic toast appears, and the page neither reloads nor retries.

### Why the load fails

Every page component in `apps/web/src/router/index.ts` is lazy-loaded with `import()`, and Vite names each chunk with a content hash. Production nginx serves `/opt/harness/current/web` (`deploy/nginx-harness.conf`); a release atomically switches the `current` symlink in `release.sh`. Chunks from the previous hash are no longer under the current root, and `try_files $uri $uri/ /index.html` falls back to `index.html` for a missing asset, so the module script receives HTML and fails MIME checking.

The screenshot was taken at 23:03-23:04. Production was released at 21:47, 22:14 and 22:43 that day; the web bundle has not changed since the 21:47 release and the current entry is `assets/index-CsyT0yW0.js` (Last-Modified 22:43). If the tab was loaded from a build older than 21:47, its old chunks were replaced by the new release and any lazy navigation fails. A transient network failure at that moment is equally possible; both triggers follow the same unhandled path and current code has no recovery.

## Goals

- When a lazy route chunk fails to load, stop showing the unactionable `操作失败，请稍后重试` and instead state that page assets are out of date or failed to load, with an actionable reload/retry.
- After reload, land on the route the user intended (post-launch detail, clicked run row, workspace switch) instead of staying on the list.
- Keep the existing generic fallback for uncaught non-chunk exceptions without widening error-detail exposure.

## Design authority

- [03 §6 Routing and deep links](../../../plans/fullstack-design/03-frontend-architecture.md#6-路由与深链设计): History routing, `/:pathMatch(.*)*` fallback, and page three-state handling.
- [08 §13 Three states, errors and loading](../../../plans/fullstack-design/08-frontend-implementation.md#13-三态错误与加载): error states carry an actionable retry instead of an uninformative generic notice.
- [deploy/nginx-harness.conf](https://github.com/Shadow-Azure/harness-evolution/blob/main/deploy/nginx-harness.conf): SPA fallback to `index.html` and the `/opt/harness/current/web` root.
- [deploy/release.sh](https://github.com/Shadow-Azure/harness-evolution/blob/main/deploy/release.sh): releases atomically switch the `current` symlink and keep only the latest five releases.

## Implementation

1. Add a shared `isChunkLoadError(error)` predicate recognizing `Failed to fetch dynamically imported module`, `error loading dynamically imported module`, `Importing a module script failed`, and module-load failures carrying a `text/html` MIME clue. Place it under `apps/web/src/router/` or `apps/web/src/app/` and use it from both the router and the global error handler.
2. Register `router.onError((error, to) => { ... })` when creating the router. On a chunk failure, show an actionable recovery prompt (for example "页面资源已更新，请刷新后重试" with a "刷新" action); on confirm, perform one full-document load of the target route (`window.location.assign(to.fullPath)`) so the new HTML and chunks take effect. Do not keep retrying the same old hash inside the stale build.
3. In `apps/web/src/main.ts`, listen for `window`'s `vite:preloadError`: `preventDefault()` and route to the same recovery prompt; share deduplication state with `router.onError` so one failure does not prompt twice.
4. Adjust `installGlobalErrorHandler`: when a chunk failure has already been handled by the router/preload seam, keep only `console.error("[vue]", error, info)` and do not show the generic toast. Other uncaught exceptions keep their current behavior.
5. Review `await router.push` call sites such as `onLaunched`, `openRun` and `switchWorkspace`: navigation rejections are centralized in `router.onError` and must not surface as a second generic notice. If an implementation keeps a catch, it must not swallow non-navigation errors.
6. Tests and records:
   - Unit tests cover positive and negative `isChunkLoadError` samples (chunk rejection, business `ApiError`, ordinary `TypeError`).
   - E2E uses `page.route` to replace the run-detail chunk with `index.html` (simulating an old release's SPA fallback), clicks a run row, asserts that the recovery prompt appears, that the generic toast does not, and that confirming reaches the detail URL. Then abort the same request to simulate a network failure and assert the prompt remains recoverable.
   - Add an Agent Note under `.agents/notes/` per its README covering the boundary between chunk failures from stale builds and network failures.

## Implementation steps

1. Write the failing test first: E2E intercepts `RunDetail-*.js` and returns `index.html`, reliably reproducing "generic toast + stay on list".
2. Add `isChunkLoadError` plus the router/`vite:preloadError` seams and make the test pass; confirm an ordinary `ApiError` still follows the existing error state/409 notice.
3. Connect the chunk branch of the global error handler to the recovery prompt and add unit tests.
4. Run `pnpm --filter @harness/web test`, `pnpm typecheck:web`, `pnpm lint:web`, `pnpm test:e2e -- --pattern chunk`.
5. Verify manually against a production build: in a tab loaded from the previous build, clicking a run row shows the reload prompt and reloading reaches the detail page.

## Dependencies and boundary

- Dependencies: none.
- Delivery boundary: only the frontend identification, prompt and recovery path for lazy-load failures, plus the corresponding E2E/unit tests and Agent Note; no backend or new API changes.
- Do not turn every API failure or ordinary render error into a reload prompt; only route-chunk/module-load failures take this path.

## Verification

```sh
pnpm --filter @harness/web test
pnpm test:e2e -- --pattern chunk
pnpm typecheck:web
pnpm lint:web
pnpm verify:flow
```

- New unit tests: `isChunkLoadError` matches dynamic-import failures and does not match `ApiError`/ordinary exceptions.
- New E2E: after replacing the RunDetail chunk response with `index.html`, clicking a run row asserts that the generic toast is absent and a reload prompt appears; confirming moves to `/evolution/runs/<id>` and loads the detail.
- Abort scenario in the same E2E: the prompt still appears and recovers; reload succeeds.
- Regression: an ordinary API 500 still renders the page `ErrorState` or the existing notice and is not misclassified as a chunk failure.

## Acceptance

- [ ] Clicking a run row or auto-navigating after launch from a stale-build tab no longer shows only `操作失败，请稍后重试`; an actionable reload prompt appears.
- [ ] Reloading lands on the intended route (run detail/cluster preview), not the run list.
- [ ] A transient network chunk failure is equally recoverable, without endless automatic reloads.
- [ ] Ordinary business errors and ordinary Vue exceptions keep their existing notices/error states and are not rewritten.
- [ ] Unit and E2E coverage exists for both chunk-failure triggers, and CI is green.

## Gates and CI

- `pnpm --filter @harness/web test`, `pnpm typecheck:web`, `pnpm lint:web`
- `pnpm test:e2e -- --pattern chunk`
- `pnpm verify:flow`, `pnpm test:gates`
- CI must run the tests; coverage must not drop below 80%.

## Non-goals

- No requirement for nginx to retain all historical chunks, and no Service Worker or frontend caching layer.
- No automatic page reloads or automatic retries of arbitrary failed requests; the reload is user-confirmed.
- No routing-structure change and no change to the launch-wizard or run-detail data flow.
- No exposure of backend error details or stack traces to users.
