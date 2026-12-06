import { describe, expect, it } from "vitest";

import { isChunkLoadError } from "./chunkLoadError";

describe("isChunkLoadError", () => {
  it("detects the Chrome dynamic-import rejection", () => {
    const error = new TypeError(
      "Failed to fetch dynamically imported module: http://127.0.0.1:5173/src/pages/evolution/RunDetail.vue",
    );
    expect(isChunkLoadError(error)).toBe(true);
  });

  it("detects the Firefox dynamic-import rejection", () => {
    const error = new TypeError(
      "error loading dynamically imported module: http://127.0.0.1:5173/src/pages/evolution/RunDetail.vue",
    );
    expect(isChunkLoadError(error)).toBe(true);
  });

  it("detects the Safari module-script rejection", () => {
    expect(
      isChunkLoadError(
        new TypeError(
          "Importing a module script failed: http://127.0.0.1:5173/src/pages/evolution/RunDetail.vue",
        ),
      ),
    ).toBe(true);
  });

  it("detects a webpack-style ChunkLoadError by name", () => {
    const error = new Error("Loading chunk 42 failed.");
    error.name = "ChunkLoadError";
    expect(isChunkLoadError(error)).toBe(true);
  });

  it("detects a module script blocked by the SPA text/html fallback", () => {
    expect(
      isChunkLoadError(
        new TypeError(
          "Failed to load module script: Expected a JavaScript-or-Wasm module script but the server responded with a MIME type of \"text/html\".",
        ),
      ),
    ).toBe(true);
  });

  it("accepts a raw message string and message-bearing objects", () => {
    expect(
      isChunkLoadError(
        "Failed to fetch dynamically imported module: /assets/RunDetail-Ce2kuz3H.js",
      ),
    ).toBe(true);
    expect(
      isChunkLoadError({
        message:
          "error loading dynamically imported module: /assets/RunDetail-Ce2kuz3H.js",
      }),
    ).toBe(true);
  });

  it("does not flag a plain business error", () => {
    expect(isChunkLoadError(new Error("request failed"))).toBe(false);
  });

  it("does not flag an ApiError-shaped 500", () => {
    const error = Object.assign(new Error("internal server error"), {
      name: "ApiError",
      status: 500,
      code: "INTERNAL",
    });
    expect(isChunkLoadError(error)).toBe(false);
  });

  it("does not flag a generic TypeError", () => {
    expect(isChunkLoadError(new TypeError("x is undefined"))).toBe(false);
  });

  it("does not flag generic network failures", () => {
    expect(isChunkLoadError(new TypeError("Failed to fetch"))).toBe(false);
    expect(isChunkLoadError("NetworkError when attempting to fetch resource.")).toBe(
      false,
    );
  });

  it("does not flag unrelated MIME errors outside module loading", () => {
    expect(
      isChunkLoadError(
        new TypeError(
          'Failed to load module script: Expected a JavaScript module script but the server responded with a MIME type of "application/json".',
        ),
      ),
    ).toBe(false);
  });

  it("handles non-error values safely", () => {
    expect(isChunkLoadError(null)).toBe(false);
    expect(isChunkLoadError(undefined)).toBe(false);
    expect(isChunkLoadError(42)).toBe(false);
    expect(isChunkLoadError({})).toBe(false);
  });
});
