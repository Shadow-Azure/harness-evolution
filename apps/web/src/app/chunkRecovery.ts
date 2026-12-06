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
let scheduled = false;
let promptOpen = false;
let scheduledTimer: ReturnType<typeof setTimeout> | undefined;

function resetState(): void {
  if (scheduledTimer !== undefined) {
    clearTimeout(scheduledTimer);
    scheduledTimer = undefined;
  }
  pendingTarget = "";
  scheduled = false;
  promptOpen = false;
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
 * Install recovery for lazily imported route chunks that fail to load.
 * One failed navigation opens at most one confirm prompt; confirming performs a
 * full-page load of the route the user wanted, so the new build replaces the
 * stale hashed chunk. Other errors are left untouched.
 *
 * Production builds wrap dynamic imports in Vite's `__vitePreload`, which
 * dispatches `vite:preloadError` and then rethrows the original import failure
 * unless the event is cancelled. Chunk payloads are therefore classified, not
 * cancelled: the current URL is scheduled only as a fallback, Vite rethrows the
 * chunk `TypeError`, and `router.onError` replaces the fallback with the real
 * `to.fullPath`. Non-chunk preload failures (for example `Unable to preload
 * CSS`) keep Vite's default handling and the previous global error path.
 * @param router Application router whose navigation errors are observed.
 * @param options Injectable prompt/assign/current-URL seams for tests.
 * @returns Cleanup that removes both listeners and resets single-flight state.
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
      return;
    }
    promptOpen = true;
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
        if (confirmed && !disposed) {
          assign(destination);
        }
      })
      .catch(() => {
        promptOpen = false;
        pendingTarget = "";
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
    if (!isChunkLoadError(payload)) {
      // CSS and other non-chunk preload failures are not this recovery path;
      // leave Vite's default handling and the previous global error behavior.
      return;
    }
    // Do not preventDefault: Vite must rethrow the original chunk error so
    // router.onError observes the failed navigation and supplies to.fullPath.
    // The current-URL fallback only applies when no navigation error follows.
    schedule(currentUrl(), false);
  }

  const removeRouterError = router.onError(handleRouterError);
  window.addEventListener("vite:preloadError", handlePreloadError);

  return () => {
    disposed = true;
    removeRouterError?.();
    window.removeEventListener("vite:preloadError", handlePreloadError);
    resetState();
  };
}
