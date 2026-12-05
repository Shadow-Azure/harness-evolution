// Capture before/after V2 prototype screenshots for attributing bad cases that
// fail during member-level attribution (#828).
// Usage: node capture.mjs <before|after>
//   PROTOTYPE_HTML=<path>  optional prototype file; defaults to ../../harness-evolution.html.
//                          For the "before" pass, export the base revision first:
//                          git show HEAD:plans/ui-prototype-v2/harness-evolution.html > <tmp>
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
  let lastLog = 0;
  while (Date.now() < deadline) {
    const value = await evaluate(session, expression);
    if (value) return;
    if (Date.now() - lastLog > 10_000) {
      lastLog = Date.now();
      console.log(`  waiting for ${label}: ${expression} => ${JSON.stringify(value)}`);
    }
    await sleep(150);
  }
  throw new Error(`timed out waiting for ${label}`);
}

/**
 * Capture the element produced by one find expression as a crisp PNG.
 * @param {object} session CDP session.
 * @param {string} name Output file stem.
 * @param {string} findExpression JavaScript expression that returns an element.
 * @returns {Promise<void>} Resolves after the PNG is written.
 */
async function shoot(session, name, findExpression) {
  const rect = await evaluate(
    session,
    `(() => {
      const el = ${findExpression};
      if (!el) return null;
      const r = el.getBoundingClientRect();
      const y = r.top + window.scrollY;
      window.scrollTo(0, Math.max(0, y - 170));
      return { x: r.left + window.scrollX, y, width: r.width, height: r.height };
    })()`,
  );
  if (!rect) throw new Error(`element not found: ${findExpression}`);
  await sleep(300);
  const { data } = await session.send("Page.captureScreenshot", {
    format: "png",
    fromSurface: true,
    captureBeyondViewport: true,
    clip: {
      x: Math.max(0, rect.x - 16),
      y: Math.max(0, rect.y - 16),
      width: rect.width + 32,
      height: rect.height + 32,
      scale: 2,
    },
  });
  const target = path.join(evidenceDir, `${phase}-${name}.png`);
  await writeFile(target, Buffer.from(data, "base64"));
  console.log(`wrote ${path.relative(process.cwd(), target)}`);
}

/**
 * Freeze the demo run into the same attribution-complete state for both revisions:
 * clustering is next, so a partial failure must not block the run.
 * @param {object} session CDP session.
 * @returns {Promise<void>} Resolves after the step-4 card is rendered.
 */
async function renderStep4(session) {
  await evaluate(
    session,
    `(() => {
      const run = window.EV_RUNS.find(r => r.id === 'EV-20261109-01');
      run.reviewRequired = false;
      run.progress = 4;
      window.__evState.lastDetailId = run.id;
      window.__evState.detailTab = 'steps';
      window.__evState.selStep = 3;
      window.evRenderDetail(run.id);
      return true;
    })()`,
  );
  await waitUntil(
    session,
    `!![...document.querySelectorAll('.card.panel')].at(-1)?.innerText.includes('第 4 步 · 对象归因')`,
    "step 4 attribution",
  );
  await sleep(500);
}

const lastCard = "[...document.querySelectorAll('.card.panel')].at(-1)";
const failedCase = "[...document.querySelectorAll('.err-case')].find(el => el.innerText.includes('BC-HC-025'))";

await mkdir(evidenceDir, { recursive: true });
const page = await createBrowserPage();
try {
  await page.session.send("Emulation.setDeviceMetricsOverride", {
    width: 1440,
    height: 900,
    deviceScaleFactor: 1,
    mobile: false,
  });
  await page.session.send("Page.navigate", { url: `${pageUrl}?u=admin&page=evo&demo=run` });
  await waitUntil(
    page.session,
    "window.V2_READY === true && !!document.querySelector('[data-ev-detail-steps]')",
    "run detail",
  );
  await sleep(1000);

  // 1. Step 4: failed case row, reason/details, partial banner and stats.
  await renderStep4(page.session);
  await shoot(page.session, "step4-attribution", lastCard);

  // 2. Run log: attribution_partial is a warn event, not a run_blocked error.
  await evaluate(
    page.session,
    `(() => {
      const run = window.EV_RUNS.find(r => r.id === 'EV-20261109-01');
      window.__evState.lastDetailId = run.id;
      window.__evState.detailTab = 'logs';
      window.evRenderDetail(run.id);
      return true;
    })()`,
  );
  await waitUntil(page.session, `!!document.querySelector('[data-ev-log-panel]')`, "run log");
  await sleep(400);
  await shoot(page.session, "run-log", "document.querySelector('[data-ev-log-panel]')");

  // 3. Bad case detail: the latest failure reason sits in the attribution area.
  await evaluate(
    page.session,
    `(() => {
      window.location.href = window.caseDeepLink('BC-HC-025', 'attr');
      return true;
    })()`,
  );
  await waitUntil(
    page.session,
    `!!${failedCase}`,
    "failed bad case",
  );
  await evaluate(
    page.session,
    `(() => {
      const el = ${failedCase};
      if (!el) return false;
      const toggle = el.querySelector('.err-case-toggle');
      if (toggle && toggle.getAttribute('aria-label') === '展开归因') toggle.click();
      el.scrollIntoView({ block: 'center' });
      return true;
    })()`,
  );
  await sleep(500);
  await shoot(page.session, "case-detail", failedCase);
} finally {
  await page.close();
}
