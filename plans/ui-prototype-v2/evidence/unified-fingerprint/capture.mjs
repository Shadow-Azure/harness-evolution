// Capture before/after V2 prototype screenshots for the unified
// prefix-fingerprint matching issue (#820): target analysis card with
// occurrence collapse + launch wizard separator hint.
// Usage: node capture.mjs <before|after>
//   PROTOTYPE_HTML=<path>  optional prototype file; defaults to the working
//                          tree harness-evolution.html. For the "before" pass,
//                          export the base revision first:
//                          git show HEAD:plans/ui-prototype-v2/harness-evolution.html > <tmp>
// Requires Chrome (CHROME_BIN or the default locations in runtime.mjs).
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

async function evaluate(session, expression) {
  const result = await session.send("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise: true,
  });
  if (result.exceptionDetails) {
    const d = result.exceptionDetails;
    throw new Error(`eval threw: ${d.text} ${d.exception?.description || ""} :: ${expression}`);
  }
  return result.result.value;
}

async function waitUntil(session, expression, label) {
  const deadline = Date.now() + 90_000;
  while (Date.now() < deadline) {
    const value = await evaluate(session, expression);
    if (value) return;
    await sleep(150);
  }
  throw new Error(`timed out waiting for ${label}: ${expression}`);
}

async function click(session, selector) {
  const ok = await evaluate(
    session,
    `(() => { const el = document.querySelector(${JSON.stringify(selector)}); if (!el) return false; el.click(); return true; })()`,
  );
  if (!ok) throw new Error(`element not found: ${selector}`);
  await sleep(400);
}

async function shoot(session, selectorExpr, name) {
  const size = await evaluate(session, `(() => {
      const el = (${selectorExpr});
      if (!el) return null;
      el.scrollIntoView({ block: 'start' });
      return { w: el.offsetWidth, h: el.offsetHeight };
    })()`);
  if (!size) throw new Error(`element not found: ${selectorExpr}`);
  await sleep(400);
  const { data } = await session.send("Page.captureScreenshot", { format: "png", fromSurface: true });
  const target = path.join(evidenceDir, `${phase}-${name}.png`);
  await writeFile(target, Buffer.from(data, "base64"));
  console.log(`wrote ${path.relative(process.cwd(), target)} (${size.w}x${size.h})`);
}

const injectDemoGroup = `(() => {
  if (!(EV_TARGETS['ws-harness'].some(t => t.id === 'g-report-writer'))) {
    EV_TARGETS['ws-harness'].unshift({
      id: 'g-report-writer', name: 'report-writer', kind: 'group', objectName: 'report-writer',
      repoUrl: 'https://github.com/acme/skills.git', defaultRef: 'main', tags: ['main'],
      separator: '$ARGUMENTS',
      versions: [
        { ref: 'digest:6d40e21a', commit: 'c9f7a1b', date: '2026-11-26', occ: 14, template: true },
        { ref: 'digest:3ab17c04', commit: 'd2b8e90', date: '2026-11-25', occ: 2 },
        { ref: 'digest:77c009d2', commit: 'e4f8a3c', date: '2026-11-24', occ: 1 },
        { ref: 'digest:e0d941bb', commit: 'a5c2f08', date: '2026-11-23', occ: 1 },
        { ref: 'digest:19f488ae', commit: 'b3d0c66', date: '2026-11-22', occ: 1 },
      ],
      validationProjectId: 'val-rw-2026q4', testProjectId: 'test-rw-2026q4',
      primaryMetricKey: 'resolved_rate', attributionSkill: 'attribute-badcases', enabled: true,
      members: [{ kind: 'skill', objectName: 'report-writer', subDir: 'skills/report-writer' }],
    });
  }
  V2.overview.tab = 'targets';
  V2.targetDetail.targetId = 'g-report-writer';
  V2.targetDetail.limit = 'all';
  if (V2.targetDetail.versions && V2.targetDetail.versions.clear) V2.targetDetail.versions.clear();
  v2RenderOverview();
  return V2.overview.tab;
})()`;

await mkdir(evidenceDir, { recursive: true });
const page = await createBrowserPage();
try {
  await page.session.send("Emulation.setDeviceMetricsOverride", {
    width: 1440,
    height: 900,
    deviceScaleFactor: 1,
    mobile: false,
  });

  // ── 目标分析卡（总览 · 进化对象） ──
  await page.session.send("Page.navigate", {
    url: `${pageUrl}?u=admin&ws=ws-harness&page=overview`,
  });
  await waitUntil(page.session, "window.V2_READY === true && !!document.querySelector('[data-v2-ov-tab=\"targets\"]')", "overview page");
  await sleep(600);
  await click(page.session, '[data-v2-ov-tab="targets"]');
  const injectedTab = await evaluate(page.session, injectDemoGroup);
  console.log(`  inject: tab=${injectedTab}`);
  await waitUntil(
    page.session,
    "(() => { const card = [...document.querySelectorAll('.card.td-card')].at(-1); return !!card && card.innerText.includes('digest:6d40e21a'); })()",
    "report-writer card with digest versions",
  );
  await sleep(500);
  await shoot(page.session, "[...document.querySelectorAll('.card.td-card')].at(-1) || null", "card");

  // ── 启动向导（第 1 步 · 分隔符提示） ──
  await page.session.send("Page.navigate", { url: `${pageUrl}?u=admin&ws=ws-harness&page=evo` });
  await waitUntil(
    page.session,
    "window.V2_READY === true && !!document.querySelector('[data-action=\"ev-launch\"]')",
    "evo page",
  );
  await sleep(600);
  await evaluate(page.session, injectDemoGroup.split("v2RenderOverview();")[0] + "return true; })()");
  await click(page.session, '[data-action="ev-launch"]');
  await waitUntil(page.session, "!!document.querySelector('.modal .wz-note')", "wizard step1");
  await evaluate(
    page.session,
    `(() => { EV_STATE.wz.groupId = 'g-report-writer'; if (window.__evRenderWizard) window.__evRenderWizard(); else evRenderWizard(); return true; })()`,
  );
  await sleep(400);
  if (phase === "after") {
    await waitUntil(page.session, "!!document.querySelector('.wz-hint-sep')", "wizard separator hint");
  }
  await shoot(page.session, "[...document.querySelectorAll('.modal')].at(-1) || null", "wizard");
} finally {
  await page.close();
}
