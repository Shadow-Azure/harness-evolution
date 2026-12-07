const CHUNK_LOAD_ERROR_PATTERNS: readonly RegExp[] = [
  /dynamically imported module/i,
  /importing a module script failed/i,
  /chunkloaderror/i,
];

// nginx serves the SPA shell as `text/html` for a stale hashed chunk; the
// browser then rejects the module script on its MIME type. Require both halves
// so unrelated MIME errors stay out of the recovery path.
const MODULE_SCRIPT_HTML_FALLBACK = /failed to load module script[\s\S]*text\/html/i;

function errorText(value: unknown): string {
  if (typeof value === "string") {
    return value;
  }
  if (value instanceof Error) {
    return `${value.name}: ${value.message}`;
  }
  if (
    value &&
    typeof value === "object" &&
    "message" in value &&
    typeof (value as { message?: unknown }).message === "string"
  ) {
    return (value as { message: string }).message;
  }
  return "";
}

/**
 * Decide whether an error came from loading a lazily imported route chunk.
 * Only module-loading signatures are accepted so ordinary API/network failures
 * and render errors keep their existing handling.
 * @param error Unknown rejection or error value.
 * @returns Whether the value is a lazy chunk/module load failure.
 */
export function isChunkLoadError(error: unknown): boolean {
  const text = errorText(error);
  if (!text) {
    return false;
  }
  return (
    CHUNK_LOAD_ERROR_PATTERNS.some((pattern) => pattern.test(text)) ||
    MODULE_SCRIPT_HTML_FALLBACK.test(text)
  );
}
