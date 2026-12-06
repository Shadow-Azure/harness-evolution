// @vitest-environment jsdom

import type { Router } from "vue-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { installChunkLoadRecovery } from "./chunkRecovery";

type ErrorHandler = (error: unknown, to: { fullPath: string }) => void;

function fakeRouter() {
  let handler: ErrorHandler | undefined;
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
    } as unknown as Router,
    emit(error: unknown, to = { fullPath: "/workspaces/ws-default/evolution" }) {
      handler?.(error, to);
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
    window.dispatchEvent(new Event("vite:preloadError", { cancelable: true }));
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
    window.dispatchEvent(new Event("vite:preloadError", { cancelable: true }));
    fake.emit(chunkError(), {
      fullPath: "/workspaces/ws-default/evolution/runs/run-1",
    });
    await vi.runAllTimersAsync();

    expect(prompt).toHaveBeenCalledTimes(1);
    expect(assign).toHaveBeenCalledWith(
      "/workspaces/ws-default/evolution/runs/run-1",
    );
  });

  it("falls back to the current URL for a standalone preload failure", async () => {
    const fake = fakeRouter();
    const prompt = vi.fn().mockResolvedValue(true);
    const assign = vi.fn();
    const currentUrl = vi.fn(
      () => "/workspaces/ws-default/evolution?tab=all#top",
    );

    install(fake.router, { prompt, assign, currentUrl });
    const event = new Event("vite:preloadError", { cancelable: true });
    window.dispatchEvent(event);
    await vi.runAllTimersAsync();

    expect(event.defaultPrevented).toBe(true);
    expect(prompt).toHaveBeenCalledWith(
      "/workspaces/ws-default/evolution?tab=all#top",
    );
    expect(assign).toHaveBeenCalledWith(
      "/workspaces/ws-default/evolution?tab=all#top",
    );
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

  it("removes listeners and resets single-flight state on cleanup", async () => {
    const fake = fakeRouter();
    const prompt = vi.fn().mockResolvedValue(true);
    const assign = vi.fn();

    const cleanup = installChunkLoadRecovery(fake.router, { prompt, assign });
    cleanup();

    expect(fake.removed).toBe(true);
    window.dispatchEvent(new Event("vite:preloadError", { cancelable: true }));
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
});
