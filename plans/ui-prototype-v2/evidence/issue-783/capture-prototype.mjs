// Capture the updated prototype's step-4 state for issue #783 comparison.
// Usage: node plans/ui-prototype-v2/evidence/issue-783/capture-prototype.mjs
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import { createBrowserPage } from "../../../../tests/support/runtime.mjs";

const evidenceDir = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(evidenceDir, "../../../..");
const prototype = path.join(root, "plans/ui-prototype-v2/harness-evolution.html");
const outDir = path.join(root, "reports/2026-12-04/issue-783");

async function evaluate(session, expression) {
  const result = await session.send("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise: true,
  });
  if (result.exceptionDetails) throw new Error(result.exceptionDetails.text);
  return result.result.value;
}

async function waitUntil(session, expression, label) {
  const deadline = Date.now() + 60_000;
  while (Date.now() < deadline) {
    if (await evaluate(session, expression)) return;
    await new Promise((resolve) => setTimeout(resolve, 150));
  }
  throw new Error(`timed out waiting for ${label}`);
}

const page = await createBrowserPage();
try {
  await page.session.send("Emulation.setDeviceMetricsOverride", {
    width: 1440,
    height: 1000,
    deviceScaleFactor: 1,
    mobile: false,
  });
  await page.session.send("Page.navigate", {
    url: `${pathToFileURL(prototype).href}?u=admin&page=evo&demo=run`,
  });
  await waitUntil(
    page.session,
    "window.V2_READY === true && !!document.querySelector('[data-action=\"ev-sel-step\"][data-step=\"3\"]')",
    "run detail",
  );
  await new Promise((resolve) => setTimeout(resolve, 1000));
  await evaluate(
    page.session,
    `document.querySelector('[data-action="ev-sel-step"][data-step="3"]').click()`,
  );
  await waitUntil(
    page.session,
    `!![...document.querySelectorAll('.card.panel')].at(-1)?.innerText.includes("第 4 步 · 对象归因")`,
    "prototype step 4",
  );
  await new Promise((resolve) => setTimeout(resolve, 500));
  const { data } = await page.session.send("Page.captureScreenshot", {
    format: "png",
    captureBeyondViewport: false,
  });
  await mkdir(outDir, { recursive: true });
  const target = path.join(outDir, "prototype-step4-object-attribution.png");
  await writeFile(target, Buffer.from(data, "base64"));
  console.log(`wrote ${path.relative(root, target)}`);
} finally {
  await page.close?.();
}
