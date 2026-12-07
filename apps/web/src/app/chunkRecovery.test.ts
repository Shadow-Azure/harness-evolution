// @vitest-environment jsdom

import type { Router } from "vue-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { installChunkLoadRecovery } from "./chunkRecovery";

type ErrorHandler = (error: unknown, to: { fullPath: string }) => void;

function fakeRouter() {
  let handler: ErrorHandler | undefined;
  let before: ((to: { fullPath: string }) => unknown) | undefined;
  let after: (() => void) | undefined;
  let removed = false;
  return {
    router: {
      onError(callback: ErrorHandler) {
        handler = callback;
        return () => {
          removed = true;
          handler = undefined;
        };
      },
      beforeEach(callback: (to: { fullPath: string }) => unknown) {
        before = callback;
        return () => {
          before = undefined;
        };
      },
      afterEach(callback: () => void) {
        after = callback;
        return () => {
          after = undefined;
        };
      },
    } as unknown as Router,
    navigate(to: { fullPath: string }) {
      before?.(to);
    },
    emit(error: unknown, to = { fullPath: "/workspaces/ws-default/evolution" }) {
      handler?.(error, to);
    },
    finishNavigation() {
      after?.();
    },
    get removed() {
      return removed;
    },
  };
}

const chunkError = () =>
  new TypeError(
    "Failed to fetch dynamically imported module: http://127.0.0.1:5173/src/pages/evolution/RunDetail.vue",
  );

function preloadEvent(payload?: unknown): Event {
  const event = new Event("vite:preloadError", { cancelable: true });
  (event as Event & { payload?: unknown }).payload = payload;
  return event;
}

describe("installChunkLoadRecovery", () => {
  const cleanups: Array<() => void> = [];

  function install(
    router: Router,
    options: Parameters<typeof installChunkLoadRecovery>[1],
  ): void {
    cleanups.push(installChunkLoadRecovery(router, options));
  }

  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    while (cleanups.length > 0) {
      cleanups.pop()?.();
    }
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("prompts once with the target route and reloads it after confirmation", async () => {
    const fake = fakeRouter();
    const prompt = vi.fn().mockResolvedValue(true);
    const assign = vi.fn();

    install(fake.router, { prompt, assign });
    fake.emit(chunkError(), {
      fullPath: "/workspaces/ws-default/evolution/runs/run-1?step=attribution",
    });
    await vi.runAllTimersAsync();

    expect(prompt).toHaveBeenCalledTimes(1);
    expect(prompt).toHaveBeenCalledWith(
      "/workspaces/ws-default/evolution/runs/run-1?step=attribution",
    );
    expect(assign).toHaveBeenCalledTimes(1);
    expect(assign).toHaveBeenCalledWith(
      "/workspaces/ws-default/evolution/runs/run-1?step=attribution",
    );
  });

  it("does not prompt for non-chunk errors", async () => {
    const fake = fakeRouter();
    const prompt = vi.fn().mockResolvedValue(true);
    const assign = vi.fn();

    install(fake.router, { prompt, assign });
    fake.emit(new Error("request failed"));
    await vi.runAllTimersAsync();

    expect(prompt).not.toHaveBeenCalled();
    expect(assign).not.toHaveBeenCalled();
  });

  it("deduplicates one failure triggered by router and vite:preloadError", async () => {
    const fake = fakeRouter();
    const prompt = vi.fn().mockResolvedValue(true);
    const assign = vi.fn();

    install(fake.router, { prompt, assign });
    fake.emit(chunkError(), { fullPath: "/workspaces/ws-default/evolution/runs/run-1" });
    window.dispatchEvent(preloadEvent(chunkError()));
    await vi.runAllTimersAsync();

    expect(prompt).toHaveBeenCalledTimes(1);
    expect(prompt).toHaveBeenCalledWith(
      "/workspaces/ws-default/evolution/runs/run-1",
    );
    expect(assign).toHaveBeenCalledTimes(1);
  });

  it("keeps the router target when vite:preloadError arrives first", async () => {
    const fake = fakeRouter();
    const prompt = vi.fn().mockResolvedValue(true);
    const assign = vi.fn();
    const currentUrl = vi.fn(() => "/workspaces/ws-default/evolution");

    install(fake.router, { prompt, assign, currentUrl });
    window.dispatchEvent(preloadEvent(chunkError()));
    fake.emit(chunkError(), {
      fullPath: "/workspaces/ws-default/evolution/runs/run-1",
    });
    await vi.runAllTimersAsync();

    expect(prompt).toHaveBeenCalledTimes(1);
    expect(assign).toHaveBeenCalledWith(
      "/workspaces/ws-default/evolution/runs/run-1",
    );
  });

  it("lets Vite rethrow a preload-only chunk failure and falls back to the current URL", async () => {
    const fake = fakeRouter();
    const prompt = vi.fn().mockResolvedValue(true);
    const assign = vi.fn();
    const currentUrl = vi.fn(
      () => "/workspaces/ws-default/evolution?tab=all#top",
    );

    install(fake.router, { prompt, assign, currentUrl });
    const event = preloadEvent(chunkError());
    window.dispatchEvent(event);
    await vi.runAllTimersAsync();

    // Not cancelled so Vite rethrows the chunk error to the router; the
    // current URL only backs a preload that never reaches a navigation error.
    expect(event.defaultPrevented).toBe(false);
    expect(prompt).toHaveBeenCalledWith(
      "/workspaces/ws-default/evolution?tab=all#top",
    );
    expect(assign).toHaveBeenCalledWith(
      "/workspaces/ws-default/evolution?tab=all#top",
    );
  });

  it("ignores non-chunk preload failures such as a CSS preload error", async () => {
    const fake = fakeRouter();
    const prompt = vi.fn().mockResolvedValue(true);
    const assign = vi.fn();

    install(fake.router, { prompt, assign });
    const event = preloadEvent(
      new Error("Unable to preload CSS for /assets/RunDetail-abc123.css"),
    );
    window.dispatchEvent(event);
    await vi.runAllTimersAsync();

    expect(event.defaultPrevented).toBe(false);
    expect(prompt).not.toHaveBeenCalled();
    expect(assign).not.toHaveBeenCalled();
  });

  it("stays on the page when the user cancels", async () => {
    const fake = fakeRouter();
    const prompt = vi.fn().mockResolvedValue(false);
    const assign = vi.fn();

    install(fake.router, { prompt, assign });
    fake.emit(chunkError(), { fullPath: "/workspaces/ws-default/evolution/runs/run-1" });
    await vi.runAllTimersAsync();

    expect(prompt).toHaveBeenCalledTimes(1);
    expect(assign).not.toHaveBeenCalled();
  });

  it("treats a dismissed prompt rejection as a cancel without unhandled rejection", async () => {
    const fake = fakeRouter();
    const prompt = vi.fn().mockRejectedValue("cancel");
    const assign = vi.fn();

    install(fake.router, { prompt, assign });
    fake.emit(chunkError(), { fullPath: "/workspaces/ws-default/evolution/runs/run-1" });
    await vi.runAllTimersAsync();

    expect(prompt).toHaveBeenCalledTimes(1);
    expect(assign).not.toHaveBeenCalled();
  });

  it("does not double-prompt while the prompt is open, then allows a new failure", async () => {
    const fake = fakeRouter();
    let resolvePrompt: ((confirmed: boolean) => void) | undefined;
    const prompt = vi.fn().mockImplementation(
      () =>
        new Promise<boolean>((resolve) => {
          resolvePrompt = resolve;
        }),
    );
    const assign = vi.fn();

    install(fake.router, { prompt, assign });
    fake.emit(chunkError(), { fullPath: "/workspaces/ws-default/evolution/runs/run-1" });
    await vi.runAllTimersAsync();
    expect(prompt).toHaveBeenCalledTimes(1);

    fake.emit(chunkError(), { fullPath: "/workspaces/ws-default/evolution/runs/run-2" });
    await vi.runAllTimersAsync();
    expect(prompt).toHaveBeenCalledTimes(1);

    resolvePrompt?.(false);
    await vi.runAllTimersAsync();
    expect(assign).not.toHaveBeenCalled();

    fake.emit(chunkError(), { fullPath: "/workspaces/ws-default/evolution/runs/run-2" });
    await vi.runAllTimersAsync();
    expect(prompt).toHaveBeenCalledTimes(2);
  });

  it("prefers a newer target that arrives while the prompt is open", async () => {
    const fake = fakeRouter();
    let resolvePrompt: ((confirmed: boolean) => void) | undefined;
    const prompt = vi.fn().mockImplementation(
      () =>
        new Promise<boolean>((resolve) => {
          resolvePrompt = resolve;
        }),
    );
    const assign = vi.fn();

    install(fake.router, { prompt, assign });
    fake.emit(chunkError(), {
      fullPath: "/workspaces/ws-default/evolution/runs/run-1",
    });
    await vi.runAllTimersAsync();
    expect(prompt).toHaveBeenCalledTimes(1);
    expect(prompt).toHaveBeenCalledWith(
      "/workspaces/ws-default/evolution/runs/run-1",
    );

    // The authoritative navigation target arrives after the prompt opened.
    fake.emit(chunkError(), {
      fullPath: "/workspaces/ws-default/evolution/runs/run-2",
    });
    await vi.runAllTimersAsync();
    expect(prompt).toHaveBeenCalledTimes(1);

    resolvePrompt?.(true);
    await vi.runAllTimersAsync();
    expect(assign).toHaveBeenCalledTimes(1);
    expect(assign).toHaveBeenCalledWith(
      "/workspaces/ws-default/evolution/runs/run-2",
    );
  });

  it("drops a late target when the prompt is cancelled", async () => {
    const fake = fakeRouter();
    const resolvers: Array<(confirmed: boolean) => void> = [];
    const prompt = vi.fn().mockImplementation(
      () =>
        new Promise<boolean>((resolve) => {
          resolvers.push(resolve);
        }),
    );
    const assign = vi.fn();
    const currentUrl = vi.fn(() => "/workspaces/ws-default/evolution");

    install(fake.router, { prompt, assign, currentUrl });
    fake.emit(chunkError(), {
      fullPath: "/workspaces/ws-default/evolution/runs/run-1",
    });
    await vi.runAllTimersAsync();
    fake.emit(chunkError(), {
      fullPath: "/workspaces/ws-default/evolution/runs/run-2",
    });
    await vi.runAllTimersAsync();

    resolvers[0]?.(false);
    await vi.runAllTimersAsync();
    expect(assign).not.toHaveBeenCalled();

    // The discarded late target must not leak into a later fallback.
    window.dispatchEvent(preloadEvent(chunkError()));
    await vi.runAllTimersAsync();
    expect(prompt).toHaveBeenCalledTimes(2);
    expect(prompt).toHaveBeenLastCalledWith(
      "/workspaces/ws-default/evolution",
    );
  });

  it("removes listeners and resets single-flight state on cleanup", async () => {
    const fake = fakeRouter();
    const prompt = vi.fn().mockResolvedValue(true);
    const assign = vi.fn();

    const cleanup = installChunkLoadRecovery(fake.router, { prompt, assign });
    cleanup();

    expect(fake.removed).toBe(true);
    window.dispatchEvent(preloadEvent(chunkError()));
    fake.emit(chunkError());
    await vi.runAllTimersAsync();
    expect(prompt).not.toHaveBeenCalled();

    const secondPrompt = vi.fn().mockResolvedValue(true);
    const second = fakeRouter();
    install(second.router, { prompt: secondPrompt, assign });
    second.emit(chunkError(), { fullPath: "/workspaces/ws-default/evolution/runs/run-3" });
    await vi.runAllTimersAsync();
    expect(secondPrompt).toHaveBeenCalledTimes(1);
  });
  it("handles a failed modulepreload link event with the navigation target", async () => {
    const fake = fakeRouter();
    const prompt = vi.fn().mockResolvedValue(true);
    const assign = vi.fn();

    install(fake.router, { prompt, assign });
    fake.navigate({ fullPath: "/workspaces/ws-default/evolution/runs/run-1" });
    const event = preloadEvent({
      target: {
        href: "http://127.0.0.1:5173/assets/RunDetail-abc123.js",
      },
    });
    window.dispatchEvent(event);
    await vi.runAllTimersAsync();

    expect(event.defaultPrevented).toBe(false);
    expect(prompt).toHaveBeenCalledTimes(1);
    expect(prompt).toHaveBeenCalledWith(
      "/workspaces/ws-default/evolution/runs/run-1",
    );
    expect(assign).toHaveBeenCalledWith(
      "/workspaces/ws-default/evolution/runs/run-1",
    );
  });

  it("does not treat a CSS preload failure as a chunk failure", async () => {
    const fake = fakeRouter();
    const prompt = vi.fn().mockResolvedValue(true);

    install(fake.router, { prompt });
    const event = preloadEvent(
      new Error("Unable to preload CSS for /assets/RunDetail-abc123.css"),
    );
    window.dispatchEvent(event);
    await vi.runAllTimersAsync();

    expect(event.defaultPrevented).toBe(false);
    expect(prompt).not.toHaveBeenCalled();
  });


});
