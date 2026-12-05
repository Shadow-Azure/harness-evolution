// Capture before/after V2 prototype screenshots for member-scoped attribution,
// clustering and edit patches.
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
 * Click one element through the page's own click delegation.
 * @param {object} session CDP session.
 * @param {string} selector CSS selector.
 * @returns {Promise<void>} Resolves after the click dispatched.
 */
async function click(session, selector) {
  const ok = await evaluate(
    session,
    `(() => { const el = document.querySelector(${JSON.stringify(selector)}); if (!el) return false; el.click(); return true; })()`,
  );
  if (!ok) throw new Error(`element not found: ${selector}`);
  await sleep(350);
}

/**
 * Capture the visible step card as a crisp PNG.
 * @param {object} session CDP session.
 * @param {string} name Output file stem.
 * @returns {Promise<void>} Resolves after the PNG is written.
 */
async function shootStep(session, name) {
  const rect = await evaluate(
    session,
    `(() => {
      const cards = [...document.querySelectorAll('.card.panel')];
      const el = cards[cards.length - 1];
      if (!el) return null;
      const r = el.getBoundingClientRect();
      const y = r.top + window.scrollY;
      window.scrollTo(0, Math.max(0, y - 170));
      return { x: r.left + window.scrollX, y, width: r.width, height: r.height };
    })()`,
  );
  if (!rect) throw new Error("step card not found");
  await sleep(250);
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

const buildClusters = phase === "after" ? "run.model.attributedReports" : "run.model.attributed";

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
    "window.V2_READY === true && !!document.querySelector('[data-action=\"ev-sel-step\"][data-step=\"3\"]')",
    "run detail",
  );
  await sleep(1000);

  // Freeze the same demo inputs for both revisions: the attribution review is
  // treated as completed, all potential cases have a fresh report, and the
  // non-member self case stays object-level (not a member cluster).
  await evaluate(
    page.session,
    `(() => {
      const run = EV_RUNS.find(r => r.id === 'EV-20261109-01');
      run.reviewRequired = false;
      for (const row of run.model.potentialRows) {
        row.skipped = false; row.hasReport = true; row.cached = false;
        if (row.c.type === 'self' && !evIsMember(run, row.c.objectName)) row.conclusion = 'not-object';
      }
      run.model.reused = 0; run.model.fresh = run.model.potentialRows.length; run.model.missing = 0;
      evAttachReports(run);
      evBuildClusters(run, ${buildClusters});
      run.progress = evTotal(run);
      evRenderDetail(run.id);
      return run.clusters.length;
    })()`,
  );
  await sleep(500);

  const steps = [
    { index: 3, slug: "step4-attribution", title: "第 4 步 · 对象归因" },
    { index: 4, slug: "step5-clusters", title: "第 5 步 · 归因聚类与严重度排序" },
    { index: 5, slug: "step6-iteration", title: "第 6 步 · 迭代优化" },
  ];
  for (const step of steps) {
    await evaluate(
      page.session,
      `(() => { window.__evState.selStep = ${step.index}; evRenderDetail('EV-20261109-01'); return true; })()`,
    );
    await waitUntil(
      page.session,
      `!![...document.querySelectorAll('.card.panel')].at(-1)?.innerText.includes(${JSON.stringify(step.title)})`,
      step.slug,
    );
    await sleep(500);
    if (step.index === 5) {
      const first = await evaluate(page.session, "!!document.querySelector('.cluster-head')");
      if (first) await click(page.session, ".cluster-head");
    }
    await shootStep(page.session, step.slug);
  }
} finally {
  await page.close();
}
