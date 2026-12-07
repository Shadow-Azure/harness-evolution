import { ElMessageBox } from "element-plus/es/components/message-box/index";
import type { Router } from "vue-router";

import { isChunkLoadError } from "./chunkLoadError";

/** Injectable seams for the lazy-chunk recovery prompt. */
export interface ChunkRecoveryOptions {
  prompt?: (target: string) => Promise<boolean>;
  assign?: (url: string) => void;
  currentUrl?: () => string;
}

const PROMPT_TITLE = "页面资源加载失败";
const PROMPT_MESSAGE =
  "可能是页面版本已更新或网络中断，刷新后将继续访问目标页面。";

// Module-level single flight shared by the router hook and the preload hook so
// one failed navigation cannot stack two prompts.
let pendingTarget = "";
let navigationTarget = "";
let scheduled = false;
let promptOpen = false;
let recoveryPending = false;
let scheduledTimer: ReturnType<typeof setTimeout> | undefined;

function resetState(): void {
  if (scheduledTimer !== undefined) {
    clearTimeout(scheduledTimer);
    scheduledTimer = undefined;
  }
  pendingTarget = "";
  navigationTarget = "";
  scheduled = false;
  promptOpen = false;
  recoveryPending = false;
}

async function defaultPrompt(): Promise<boolean> {
  try {
    await ElMessageBox.confirm(PROMPT_MESSAGE, PROMPT_TITLE, {
      customClass: "chunk-reload-prompt",
      confirmButtonText: "刷新页面",
      cancelButtonText: "取消",
      distinguishCancelAndClose: false,
    });
    return true;
  } catch {
    return false;
  }
}

function defaultAssign(url: string): void {
  window.location.assign(url);
}

function defaultCurrentUrl(): string {
  const { pathname, search, hash } = window.location;
  return `${pathname}${search}${hash}`;
}

/**
 * A failed `<link rel="modulepreload">` can arrive as the browser's error
 * event, not an `Error`; the link's href still identifies a missing JS chunk.
 * @param payload `vite:preloadError` payload.
 * @returns Whether the payload points at a JS asset preload.
 */
function isChunkScriptPreload(payload: unknown): boolean {
  if (!payload || typeof payload !== "object") {
    return false;
  }
  const target = (payload as { target?: { href?: unknown } }).target;
  const href = typeof target?.href === "string" ? target.href : "";
  return /\/assets\/[^/]+\.js(?:\?|$)/.test(href);
}

/**
 * Whether the lazy-chunk recovery prompt is scheduled or open. Global error
 * handling uses this to avoid the generic toast for derived navigation errors
 * (for example Vue Router's `Couldn't resolve component`) while a recovery is
 * already owned by this seam.
 * @returns Whether a recovery prompt is pending or visible.
 */
export function isChunkRecoveryPending(): boolean {
  return recoveryPending;
}

/**
 * Install recovery for lazily imported route chunks that fail to load.
 * One failed navigation opens at most one confirm prompt; confirming performs a
 * full-page load of the route the user wanted, so the new build replaces the
 * stale hashed chunk. Other errors are left untouched.
 *
 * Production builds wrap dynamic imports in Vite's `__vitePreload`, which
 * dispatches `vite:preloadError` and then rethrows the original failure unless
 * the event is cancelled. Both the original chunk `TypeError` and the failed
 * modulepreload link event are classified; the current navigation target is
 * captured through the router so the prompt reloads the intended route even
 * when the preload helper replaces the error with `undefined`. Non-chunk
 * preload failures (for example `Unable to preload CSS`) keep Vite's default
 * handling and the previous global error path.
 * @param router Application router whose navigation errors are observed.
 * @param options Injectable prompt/assign/current-URL seams for tests.
 * @returns Cleanup that removes listeners and resets single-flight state.
 */
export function installChunkLoadRecovery(
  router: Router,
  options: ChunkRecoveryOptions = {},
): () => void {
  resetState();
  let disposed = false;
  const prompt = options.prompt ?? defaultPrompt;
  const assign = options.assign ?? defaultAssign;
  const currentUrl = options.currentUrl ?? defaultCurrentUrl;

  function openPrompt(): void {
    if (disposed || promptOpen || !pendingTarget) {
      recoveryPending = false;
      return;
    }
    promptOpen = true;
    recoveryPending = true;
    const target = pendingTarget;
    pendingTarget = "";
    void prompt(target)
      .then((confirmed) => {
        promptOpen = false;
        // A newer target may arrive while the prompt is open; it is more
        // specific than the one captured above, so prefer it when the user
        // confirms. Clearing either way keeps a cancelled target from leaking
        // into the next failure.
        const destination = pendingTarget || target;
        pendingTarget = "";
        recoveryPending = false;
        if (confirmed && !disposed) {
          assign(destination);
        }
      })
      .catch(() => {
        promptOpen = false;
        pendingTarget = "";
        recoveryPending = false;
      });
  }

  function schedule(target: string, authoritative: boolean): void {
    if (disposed) {
      return;
    }
    // A route target is always better than the current URL fallback; the
    // fallback only fills in when no navigation error supplied one.
    if (authoritative) {
      pendingTarget = target;
    } else if (!pendingTarget) {
      pendingTarget = target;
    }
    recoveryPending = true;
    if (scheduled || promptOpen) {
      return;
    }
    scheduled = true;
    scheduledTimer = setTimeout(() => {
      scheduledTimer = undefined;
      scheduled = false;
      openPrompt();
    }, 0);
  }

  function handleRouterError(
    error: unknown,
    to: { fullPath: string } | undefined,
  ): void {
    if (!isChunkLoadError(error)) {
      return;
    }
    schedule(to?.fullPath || currentUrl(), true);
  }

  function handlePreloadError(event: Event): void {
    const payload = (event as Event & { payload?: unknown }).payload;
    if (!isChunkLoadError(payload) && !isChunkScriptPreload(payload)) {
      // CSS and other non-chunk preload failures are not this recovery path;
      // leave Vite's default handling and the previous global error behavior.
      return;
    }
    // Do not preventDefault: Vite must rethrow the original chunk failure so
    // the router can report it. The navigation target captured before the
    // lazy import is authoritative; the current URL is only a fallback.
    schedule(navigationTarget || currentUrl(), Boolean(navigationTarget));
  }

  const removeRouterError = router.onError(handleRouterError);
  const removeBeforeEach = router.beforeEach((to) => {
    navigationTarget = to.fullPath;
    return true;
  });
  const removeAfterEach = router.afterEach(() => {
    const target = navigationTarget;
    if (!target) {
      return;
    }
    setTimeout(() => {
      if (navigationTarget === target) {
        navigationTarget = "";
      }
    }, 0);
  });
  window.addEventListener("vite:preloadError", handlePreloadError);

  return () => {
    disposed = true;
    removeRouterError?.();
    removeBeforeEach?.();
    removeAfterEach?.();
    window.removeEventListener("vite:preloadError", handlePreloadError);
    resetState();
  };
}
