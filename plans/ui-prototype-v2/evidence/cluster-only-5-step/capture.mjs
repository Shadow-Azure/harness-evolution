// Capture before/after V2 prototype screenshots for the cluster-only detail
// page: the full run detail keeps its seven steps, while the cluster-only run
// reuses the same page with only five steps and a compact mode note.
// Usage: node capture.mjs <before|after|waiting>
//   PROTOTYPE_HTML=<path>  optional prototype file; defaults to ../../harness-evolution.html.
//                          For the "before" pass, export the baseline revision first:
//                          git show origin/main:plans/ui-prototype-v2/harness-evolution.html > <tmp>
// Requires Chrome (CHROME_BIN or the default macOS/Linux locations).
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import { createBrowserPage } from "../../../../tests/support/runtime.mjs";

const phase = process.argv[2];
if (!["before", "after", "waiting"].includes(phase)) {
  console.error("usage: node capture.mjs <before|after|waiting>");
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
 * Capture the 1500×900 viewport so the header, stepper and first step card
 * remain comparable between revisions.
 * @param {object} session CDP session.
 * @param {string} name Output file stem.
 * @returns {Promise<void>} Resolves after the PNG is written.
 */
async function shootViewport(session, name) {
  await writeShot(session, name, { x: 0, y: 0, width: 1500, height: 900 });
}

/**
 * Capture the last step card (the cluster card) including its waiting state.
 * @param {object} session CDP session.
 * @param {string} name Output file stem.
 * @returns {Promise<void>} Resolves after the PNG is written.
 */
async function shootStepCard(session, name) {
  const rect = await evaluate(
    session,
    `(() => {
      const cards = [...document.querySelectorAll('.card.panel')];
      const el = cards[cards.length - 1];
      if (!el) return null;
      const r = el.getBoundingClientRect();
      return { x: r.left + window.scrollX, y: r.top + window.scrollY, width: r.width, height: r.height };
    })()`,
  );
  if (!rect) throw new Error("step card not found");
  await sleep(250);
  await writeShot(session, name, {
    x: Math.max(0, rect.x - 16),
    y: Math.max(0, rect.y - 16),
    width: rect.width + 32,
    height: rect.height + 32,
  });
}

const cases = {
  before: "?u=admin&page=evo&step=4#/run/EV-20261110-10",
  after: "?u=admin&page=evo&step=4#/run/EV-20261206-01",
  waiting: "?u=admin&page=evo&clusterwait=1#/run/EV-20261206-01",
};

const expect = {
  before: "七步详情",
  after: "五步详情",
  waiting: "正在聚类与严重度排序",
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
  await page.session.send("Page.navigate", { url: `${pageUrl}${cases[phase]}` });
  await waitUntil(
    page.session,
    `window.V2_READY === true && document.body.innerText.includes(${JSON.stringify(expect[phase])})`,
    `${phase} detail`,
  );
  await sleep(900);
  if (phase === "before") await shootViewport(page.session, "full-7-step");
  else if (phase === "after") await shootViewport(page.session, "cluster-5-step");
  else await shootStepCard(page.session, "cluster-waiting-card");
} finally {
  await page.close();
}
