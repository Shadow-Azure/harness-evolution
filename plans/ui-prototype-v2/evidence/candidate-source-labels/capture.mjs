// Capture before/after prototype screenshots for the candidate-source label multi-select review.
// Usage: node capture.mjs <before|after>
// Requires Chrome (CHROME_BIN or the default macOS/Linux locations).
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
const prototypePath = process.env.PROTOTYPE_HTML || path.join(evidenceDir, "..", "..", "harness-evolution.html");
const pageUrl = pathToFileURL(path.resolve(prototypePath)).href;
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
  const deadline = Date.now() + 90_000;
  let lastLog = 0;
  while (Date.now() < deadline) {
    const value = await evaluate(session, expression);
    if (value) return;
    if (Date.now() - lastLog > 10_000) {
      lastLog = Date.now();
      console.log(`  waiting for ${label}: ${expression}`);
    }
    await sleep(200);
  }
  throw new Error(`timed out waiting for ${label}`);
}

/**
 * Click one element through the page's own click handling.
 * @param {object} session CDP session.
 * @param {string} selector CSS selector.
 * @returns {Promise<void>} Resolves after the click dispatched.
 */
async function click(session, selector) {
  const found = await evaluate(
    session,
    `(() => { const el = document.querySelector(${JSON.stringify(selector)}); if (!el) return false; el.click(); return true; })()`,
  );
  if (!found) throw new Error(`element not found: ${selector}`);
  await sleep(250);
}

/**
 * Open the prototype with one candidate-rule variant and wait for the dialog.
 * @param {object} session CDP session.
 * @param {string} variant before or after.
 * @returns {Promise<void>} Resolves after the dialog mounted.
 */
async function open(session, variant) {
  const query = `u=admin&page=overview&tab=targets&demo=candidate-labels&variant=${variant}`;
  await session.send("Page.navigate", { url: `${pageUrl}?${query}` });
  await waitUntil(session, "window.V2_READY === true", `boot ${variant}`);
  await waitUntil(session, "!!document.querySelector('#v2Modal .cl-modal')", `${variant} dialog`);
  await sleep(600);
}

/**
 * Capture one element as a crisp PNG with a small margin.
 * @param {object} session CDP session.
 * @param {string} selector CSS selector of the element to crop.
 * @param {string} name Output file stem.
 * @returns {Promise<void>} Resolves after the PNG is written.
 */
async function shoot(session, selector, name, margin = 14) {
  const rect = await evaluate(
    session,
    `(() => { const el = document.querySelector(${JSON.stringify(selector)}); if (!el) return null;
      el.scrollIntoView({ block: 'center', inline: 'nearest' });
      const r = el.getBoundingClientRect();
      return { x: r.left + window.scrollX, y: r.top + window.scrollY, width: r.width, height: r.height };
    })()`,
  );
  if (!rect) throw new Error(`element not found for capture: ${selector}`);
  await sleep(250);
  const { data } = await session.send("Page.captureScreenshot", {
    format: "png",
    fromSurface: true,
    captureBeyondViewport: true,
    clip: {
      x: Math.max(0, rect.x - margin),
      y: Math.max(0, rect.y - margin),
      width: rect.width + margin * 2,
      height: rect.height + margin * 2,
      scale: 2,
    },
  });
  const target = path.join(evidenceDir, `${phase}-${name}.png`);
  await writeFile(target, Buffer.from(data, "base64"));
  console.log(`wrote ${path.relative(process.cwd(), target)}`);
}

/**
 * Capture the union of one field wrapper and its open popover.
 * @param {object} session CDP session.
 * @param {string} fieldSelector Wrapper around the trigger.
 * @param {string} menuSelector Open popover inside the wrapper.
 * @param {string} name Output file stem.
 * @returns {Promise<void>} Resolves after the PNG is written.
 */
async function shootUnion(session, fieldSelector, menuSelector, name) {
  const rects = await evaluate(
    session,
    `(() => {
      const field = document.querySelector(${JSON.stringify(fieldSelector)});
      const menu = document.querySelector(${JSON.stringify(menuSelector)});
      if (!field) return null;
      const pick = (el) => { const r = el.getBoundingClientRect(); return { left: r.left, top: r.top, right: r.right, bottom: r.bottom }; };
      const a = pick(field);
      const b = menu ? pick(menu) : a;
      field.scrollIntoView({ block: 'center', inline: 'nearest' });
      const aa = pick(field); const bb = menu ? pick(menu) : aa;
      return { left: Math.min(aa.left, bb.left), top: Math.min(aa.top, bb.top), right: Math.max(aa.right, bb.right), bottom: Math.max(aa.bottom, bb.bottom) };
    })()`,
  );
  if (!rects) throw new Error(`element not found for capture: ${fieldSelector}`);
  await sleep(250);
  const { data } = await session.send("Page.captureScreenshot", {
    format: "png",
    fromSurface: true,
    captureBeyondViewport: true,
    clip: {
      x: Math.max(0, rects.left - 10),
      y: Math.max(0, rects.top - 10),
      width: rects.right - rects.left + 20,
      height: rects.bottom - rects.top + 20,
      scale: 2,
    },
  });
  const target = path.join(evidenceDir, `${phase}-${name}.png`);
  await writeFile(target, Buffer.from(data, "base64"));
  console.log(`wrote ${path.relative(process.cwd(), target)}`);
}

await mkdir(evidenceDir, { recursive: true });
const page = await createBrowserPage();
const errors = [];
page.session.on("Runtime.exceptionThrown", ({ exceptionDetails }) => {
  errors.push(exceptionDetails?.exception?.description || exceptionDetails?.text || "unknown exception");
});
page.session.on("Runtime.consoleAPICalled", ({ type, args }) => {
  if (type === "error") errors.push(args.map((arg) => arg.value ?? arg.description).join(" "));
});
try {
  await page.session.send("Emulation.setDeviceMetricsOverride", {
    width: 1440,
    height: 1000,
    deviceScaleFactor: 1,
    mobile: false,
  });
  await open(page.session, phase);
  await shoot(page.session, "#v2Modal .cl-modal", "candidate-rules");
  if (phase === "after") {
    await click(page.session, "#v2Modal .cl-label-trigger");
    await evaluate(
      page.session,
      "document.querySelector('#v2Modal .cl-rule-tag-field')?.scrollIntoView({ block: 'center', inline: 'nearest' })",
    );
    await sleep(300);
    await shootUnion(page.session, "#v2Modal .cl-rule-tag-field", "#v2Modal .cl-label-menu", "source-field");
  } else {
    await shoot(page.session, "#v2Modal .cl-rule", "source-field");
  }
  await shoot(page.session, phase === "after" ? "#v2Modal .cl-tag-summary" : "#v2Modal .cl-tag-filter", "tag-filter", 4);
  if (errors.length) {
    console.error(`console errors:\n${errors.join("\n")}`);
    process.exit(1);
  }
  console.log(`candidate-source-labels: ${phase} captured`);
} finally {
  await page.close();
}
