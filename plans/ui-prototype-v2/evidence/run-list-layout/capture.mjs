// Capture before/after prototype screenshots for the evolution run compact-list review.
// Screenshots are written next to this script and stay untracked via .gitignore; upload
// them as GitHub issue/PR attachments instead of committing them.
// Usage: node capture.mjs <before|after>
//   BASELINE_REF   git ref used as the "before" baseline; defaults to origin/main.
//   PROTOTYPE_HTML override the prototype file for either pass.
// Requires Chrome (CHROME_BIN or the default macOS/Linux locations).
import { execFileSync } from "node:child_process";
import { mkdir, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

import { createBrowserPage } from "../../../../tests/support/runtime.mjs";

const phase = process.argv[2];
if (!["before", "after"].includes(phase)) {
  console.error("usage: node capture.mjs <before|after>");
  process.exit(2);
}

const evidenceDir = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(evidenceDir, "..", "..", "..", "..");
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * Resolve the prototype file for one pass. The "before" pass reads the
 * committed baseline so the current working-tree redesign cannot leak into the
 * comparison; the "after" pass reads the working tree.
 * @param {"before" | "after"} pass Screenshot pass.
 * @returns {Promise<string>} Absolute prototype path.
 */
async function prototypeFor(pass) {
  if (process.env.PROTOTYPE_HTML) return path.resolve(process.env.PROTOTYPE_HTML);
  if (pass === "after") return path.join(evidenceDir, "..", "..", "harness-evolution.html");
  const ref = process.env.BASELINE_REF || "origin/main";
  const relative = "plans/ui-prototype-v2/harness-evolution.html";
  const html = execFileSync("git", ["show", `${ref}:${relative}`], {
    cwd: repoRoot,
    encoding: "utf8",
    maxBuffer: 32 * 1024 * 1024,
  });
  const target = path.join(tmpdir(), `run-list-layout-before-${process.pid}.html`);
  await writeFile(target, html);
  console.log(`before baseline: ${ref}:${relative}`);
  return target;
}

const prototypePath = await prototypeFor(phase);
const pageUrl = pathToFileURL(prototypePath).href;
// The before baseline predates the extra sample runs; read the fixture set from
// the redesigned working-tree prototype so both passes share one data set.
const referencePath = path.resolve(
  process.env.PROTOTYPE_REFERENCE || path.join(evidenceDir, "..", "..", "harness-evolution.html"),
);
const referenceUrl = pathToFileURL(referencePath).href;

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
      const state = await evaluate(
        session,
        "[document.readyState, location.search, performance.now() | 0].join(' ')",
      ).catch(() => "unavailable");
      console.log(`  waiting for ${label}: ${expression} => ${JSON.stringify(value)} (${state})`);
    }
    await sleep(200);
  }
  throw new Error(`timed out waiting for ${label}`);
}

/**
 * Open the evolution list and wait for the booted page plus rendered runs.
 * @param {object} session CDP session.
 * @param {string} url Page URL to open.
 * @returns {Promise<void>} Resolves after the run list mounted.
 */
async function open(session, url = pageUrl) {
  await session.send("Page.navigate", { url: `${url}?u=admin&page=evo` });
  await waitUntil(session, "window.V2_READY === true", "boot");
  await waitUntil(
    session,
    "!!document.querySelector('#view-evo') && !document.querySelector('#view-evo').hidden",
    "evolution view",
  );
  await waitUntil(session, "!!document.querySelector('[data-action=\"ev-open-run\"]')", "run rows");
  await evaluate(session, "window.scrollTo(0, 0)");
  await sleep(600);
}

/**
 * Read the run fixtures from the redesigned prototype. The before baseline
 * predates the extra sample runs, so seeding it with the same fixture keeps the
 * before/after comparison on one data set.
 * @param {object} session CDP session.
 * @returns {Promise<string>} JSON of the prototype's EV_RUNS.
 */
async function readRunFixtures(session) {
  await open(session, referenceUrl);
  return await evaluate(session, "JSON.stringify(window.EV_RUNS)");
}

/**
 * Replace the baseline page's run fixtures and re-render the list.
 * @param {object} session CDP session.
 * @param {string} fixtures JSON of EV_RUNS.
 * @returns {Promise<void>} Resolves after the cards re-rendered.
 */
async function seedRunFixtures(session, fixtures) {
  const seeded = await evaluate(
    session,
    `(() => { if (!window.EV_RUNS) return false;
      const parsed = JSON.parse(${JSON.stringify(fixtures)});
      window.EV_RUNS.length = 0;
      parsed.forEach(run => window.EV_RUNS.push(run));
      location.hash = '#/targets';
      return true; })()`,
  );
  if (!seeded) throw new Error("baseline page does not expose EV_RUNS");
  await sleep(300);
  await evaluate(session, "location.hash = '#/runs'");
  await waitUntil(
    session,
    "document.querySelectorAll('[data-action=\"ev-open-run\"]').length >= 10",
    "seeded run cards",
  );
  await evaluate(session, "window.scrollTo(0, 0)");
  await sleep(500);
}

/**
 * Write one PNG to the evidence directory.
 * @param {string} name Output file name.
 * @param {string} base64 PNG payload.
 * @returns {Promise<void>} Resolves after the file is written.
 */
async function writeShot(name, base64) {
  const target = path.join(evidenceDir, `${phase}-${name}.png`);
  await writeFile(target, Buffer.from(base64, "base64"));
  console.log(`wrote ${path.relative(process.cwd(), target)}`);
}

/**
 * Capture the fixed viewport so before and after share one frame.
 * @param {object} session CDP session.
 * @param {string} name Output file stem.
 * @returns {Promise<void>} Resolves after the PNG is written.
 */
async function shootViewport(session, name) {
  const { data } = await session.send("Page.captureScreenshot", {
    format: "png",
    fromSurface: true,
  });
  await writeShot(name, data);
}

/**
 * Capture one run row/card as a crisp PNG with a small margin.
 * @param {object} session CDP session.
 * @param {string} selector CSS selector of the element to crop.
 * @param {string} name Output file stem.
 * @param {number} margin Margin in CSS pixels.
 * @returns {Promise<void>} Resolves after the PNG is written.
 */
async function shootElement(session, selector, name, margin = 12) {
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
  await writeShot(name, data);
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
    height: 1100,
    deviceScaleFactor: 1,
    mobile: false,
  });
  if (phase === "before") {
    const fixtures = await readRunFixtures(page.session);
    await open(page.session);
    await seedRunFixtures(page.session, fixtures);
  } else {
    await open(page.session);
  }
  await shootViewport(page.session, "list");
  await shootElement(page.session, '[data-action="ev-open-run"][data-id="EV-20261109-01"]', "running-row");
  await shootElement(page.session, '[data-action="ev-open-run"][data-id="EV-20261106-02"]', "done-row");
  if (errors.length) {
    console.error(`console errors:\n${errors.join("\n")}`);
    process.exit(1);
  }
  console.log(`run-list-layout: ${phase} captured`);
} finally {
  await page.close();
}
