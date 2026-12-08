// Capture before/after V2 prototype screenshots for the Badcase 绫诲瀷 tab:
// the free-text "杈撳叆 label" row becomes a multi-select dropdown whose options
// are the labels already present in the public badcase catalog.
// Usage: node capture.mjs <before|after|open>
//   PROTOTYPE_HTML=<path>  optional prototype file; defaults to ../../harness-evolution.html.
//                          For the "before" pass, export the baseline revision first:
//                          git show origin/main:plans/ui-prototype-v2/harness-evolution.html > <tmp>
// Requires Chrome (CHROME_BIN or the default platform locations).
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import { createBrowserPage } from "../../../../tests/support/runtime.mjs";

const phase = process.argv[2];
if (!["before", "after", "open", "filtered"].includes(phase)) {
  console.error("usage: node capture.mjs <before|after|open|filtered>");
  process.exit(2);
}

const evidenceDir = path.dirname(fileURLToPath(import.meta.url));
const prototypePath =
  process.env.PROTOTYPE_HTML || path.join(evidenceDir, "..", "..", "harness-evolution.html");
const pageUrl = pathToFileURL(path.resolve(prototypePath)).href;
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
  const deadline = Date.now() + 90_000;
  while (Date.now() < deadline) {
    if (await evaluate(session, expression)) return;
    await sleep(150);
  }
  throw new Error(`timed out waiting for ${label}`);
}

/**
 * Write one PNG captured from a clip rectangle.
 * @param {object} session CDP session.
 * @param {string} name Output file stem.
 * @param {{x:number,y:number,width:number,height:number}} clip Clip rectangle.
 * @returns {Promise<void>} Resolves after the PNG is written.
 */
async function writeShot(session, name, clip) {
  const { data } = await session.send("Page.captureScreenshot", {
    format: "png",
    fromSurface: true,
    captureBeyondViewport: true,
    clip: { ...clip, scale: 2 },
  });
  const target = path.join(evidenceDir, `${phase}-${name}.png`);
  await writeFile(target, Buffer.from(data, "base64"));
  console.log(`wrote ${path.relative(process.cwd(), target)}`);
}

/**
 * Capture the Badcase 绫诲瀷 tab, widening the clip to include the open menu.
 * @param {object} session CDP session.
 * @returns {Promise<void>} Resolves after the PNG is written.
 */
async function shootTab(session) {
  const rect = await evaluate(
    session,
    `(() => {
      const tab = document.querySelector('.badcase-labels-tab');
      const menu = document.querySelector('.badcase-labels-tab .label-menu');
      if (!tab) return null;
      const bounds = (el) => {
        const r = el.getBoundingClientRect();
        return { x: r.left + window.scrollX, y: r.top + window.scrollY, width: r.width, height: r.height };
      };
      const a = bounds(tab);
      if (!menu) return a;
      const b = bounds(menu);
      const x = Math.min(a.x, b.x);
      const y = Math.min(a.y, b.y);
      return { x, y, width: Math.max(a.x + a.width, b.x + b.width) - x, height: Math.max(a.y + a.height, b.y + b.height) - y };
    })()`,
  );
  if (!rect) throw new Error("badcase labels tab not found");
  await sleep(250);
  await writeShot(session, "badcase-labels-tab", {
    x: Math.max(0, rect.x - 16),
    y: Math.max(0, rect.y - 16),
    width: rect.width + 32,
    height: rect.height + 32,
  });
}

const expect = {
  before: `!!window.V2_READY && !!document.querySelector('.badcase-labels-tab .label-input')`,
  after: `!!window.V2_READY && !!document.querySelector('.badcase-labels-tab .label-search') && !document.querySelector('.badcase-labels-tab .label-menu')`,
  open: `!!window.V2_READY && !!document.querySelector('.badcase-labels-tab .label-search')`,
  filtered: `!!window.V2_READY && !!document.querySelector('.badcase-labels-tab .label-search')`,
};

await mkdir(evidenceDir, { recursive: true });
const page = await createBrowserPage();
try {
  await page.session.send("Emulation.setDeviceMetricsOverride", {
    width: 1500,
    height: 900,
    deviceScaleFactor: 1,
    mobile: false,
  });
  await page.session.send("Page.navigate", {
    url: `${pageUrl}?u=admin&page=admin&tab=bad-case-labels`,
  });
  await waitUntil(page.session, expect[phase], `${phase} tab`);
  await sleep(900);
  if (phase === "open" || phase === "filtered") {
    await evaluate(
      page.session,
      `document.querySelector('[data-v2-label-search]').click()`,
    );
    await waitUntil(
      page.session,
      `!!document.querySelector('.badcase-labels-tab .label-menu')`,
      "open menu",
    );
    if (phase === "filtered") {
      // The focus pass re-rendered the picker; set the query on the live node.
      await evaluate(
        page.session,
        `(() => {
          const search = document.querySelector('[data-v2-label-search]');
          search.value = 'a';
          search.dispatchEvent(new Event('input', { bubbles: true }));
        })()`,
      );
    }
    await sleep(400);
  }
  await shootTab(page.session);
} finally {
  await page.close();
}
