// Capture before/after prototype screenshots for the skipped-attribution display.
// Usage: node capture.mjs <before|after>
//   PROTOTYPE_HTML=<path>  optional prototype file; defaults to ../../harness-evolution.html.
//                          For the "before" pass, export the committed baseline first:
//                          git show <baseline-commit>:plans/ui-prototype-v2/harness-evolution.html > <tmp>
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import { createBrowserPage } from "../../../../tests/support/runtime.mjs";

const phase = process.argv[2];
if (!["before", "after"].includes(phase)) {
  console.error("usage: node capture.mjs <before|after>");
  process.exit(2);
}

const evidenceDir = path.dirname(fileURLToPath(import.meta.url));
const prototypePath =
  process.env.PROTOTYPE_HTML || path.join(evidenceDir, "..", "..", "harness-evolution.html");
const pageUrl = pathToFileURL(path.resolve(prototypePath)).href;
console.log(`phase: ${phase}`);
console.log(`prototype: ${pageUrl}`);

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * Evaluate one expression and return its JSON value.
 * @param {object} session CDP session.
 * @param {string} expression JavaScript expression.
 * @returns {Promise<unknown>} Serialized result.
 */
async function evaluate(session, expression) {
  const result = await session.send("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise: true,
  });
  if (result.exceptionDetails) {
    throw new Error(`evaluation failed: ${result.exceptionDetails.text} ${expression}`);
  }
  return result.result.value;
}

/**
 * Evaluate one expression until it returns true.
 * @param {object} session CDP session.
 * @param {string} expression JavaScript expression.
 * @param {string} label Wait reason for the error message.
 * @returns {Promise<void>} Resolves once the expression is truthy.
 */
async function waitUntil(session, expression, label) {
  const deadline = Date.now() + 120_000;
  while (Date.now() < deadline) {
    if (await evaluate(session, expression).catch(() => false)) return;
    await sleep(250);
  }
  throw new Error(`timed out waiting for ${label}`);
}

/**
 * Capture one element as a 2x PNG with a small margin.
 * @param {object} session CDP session.
 * @param {string} selector CSS selector of the element to crop.
 * @param {string} name Output file stem.
 * @returns {Promise<void>} Resolves after the PNG is written.
 */
async function shootElement(session, selector, name, pad = 14) {
  const rect = await evaluate(
    session,
    `(() => { const el = document.querySelector(${JSON.stringify(selector)}); if (!el) return null;
      const r = el.getBoundingClientRect();
      return { x: r.left + window.scrollX, y: r.top + window.scrollY, width: r.width, height: r.height };
    })()`,
  );
  if (!rect) throw new Error(`element not found for capture: ${selector}`);
  // Leave room for the sticky app header so it does not paint over the crop.
  await evaluate(session, `window.scrollTo(0, ${Math.max(0, Math.round(rect.y - 170))}); true`);
  await sleep(300);
  const { data } = await session.send("Page.captureScreenshot", {
    format: "png",
    fromSurface: true,
    captureBeyondViewport: true,
    clip: {
      x: Math.max(0, rect.x - pad),
      y: Math.max(0, rect.y - pad),
      width: rect.width + pad * 2,
      height: rect.height + pad * 2,
      scale: 2,
    },
  });
  const target = path.join(evidenceDir, `${phase}-${name}.png`);
  await writeFile(target, Buffer.from(data, "base64"));
  console.log(`wrote ${path.relative(process.cwd(), target)}`);
}

await mkdir(evidenceDir, { recursive: true });
const page = await createBrowserPage();
const consoleErrors = [];
page.session.on("Runtime.exceptionThrown", (event) => {
  consoleErrors.push(event.exceptionDetails?.text ?? "uncaught exception");
});
page.session.on("Runtime.consoleAPICalled", (event) => {
  if (event.type === "error") consoleErrors.push(event.args.map((arg) => arg.value ?? arg.description).join(" "));
});
try {
  await page.session.send("Runtime.enable");
  await page.session.send("Emulation.setDeviceMetricsOverride", {
    width: 1440,
    height: 1000,
    deviceScaleFactor: 1,
    mobile: false,
  });
  await page.session.send("Page.navigate", {
    url: `${pageUrl}?u=admin&page=evo&demo=run`,
  });
  await waitUntil(page.session, "window.V2_READY === true", "prototype boot");
  await waitUntil(page.session, "!!document.querySelector('[data-ev-detail-steps]')", "run detail");
  // The demo run sits at progress 4, so step 4 is already done; select it explicitly.
  await evaluate(
    page.session,
    "document.querySelector('[data-action=\"ev-sel-step\"][data-step=\"3\"]').click(); true",
  );
  await waitUntil(
    page.session,
    "!!document.querySelector('[data-ev-step=\"attr\"], [data-ev-detail-steps] .card.panel:last-of-type')",
    "attribution step",
  );
  await sleep(600);
  const selector = (await evaluate(
    page.session,
    "document.querySelector('[data-ev-step=\"attr\"]') ? '[data-ev-step=\"attr\"]' : '[data-ev-detail-steps] .card.panel:last-of-type'",
  ));
  await shootElement(page.session, selector, "attribution");
  const body = await evaluate(
    page.session,
    "document.querySelector('[data-ev-step=\"attr\"], [data-ev-detail-steps] .card.panel:last-of-type').innerText",
  );
  if (!String(body).includes("对象归因")) throw new Error("captured panel is not the attribution step");
  console.log(`console errors: ${consoleErrors.length}`);
  if (consoleErrors.length) console.log(consoleErrors.join("\n"));
} finally {
  await page.close();
}
