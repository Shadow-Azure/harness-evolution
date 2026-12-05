// Debug: click targets tab, inject demo target, dump card visibility/rect,
// and take a viewport screenshot for visual inspection.
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createBrowserPage } from "../../../../tests/support/runtime.mjs";

const evidenceDir = path.dirname(fileURLToPath(import.meta.url));
const prototypePath = path.join(evidenceDir, "..", "..", "harness-evolution.html");
const pageUrl = pathToFileURL(path.resolve(prototypePath)).href;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function evaluate(session, expression) {
  const result = await session.send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (result.exceptionDetails) {
    const d = result.exceptionDetails;
    throw new Error(`eval threw: ${d.text} ${d.exception?.description || ""} :: ${expression}`);
  }
  return result.result.value;
}

const page = await createBrowserPage();
try {
  await page.session.send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  await page.session.send("Page.navigate", { url: `${pageUrl}?u=admin&ws=ws-harness&page=overview` });
  const deadline = Date.now() + 90_000;
  while (Date.now() < deadline) {
    const ready = await evaluate(page.session, "window.V2_READY === true && !!document.querySelector('[data-v2-ov-tab=\"targets\"]')");
    if (ready) break;
    await sleep(200);
  }
  await sleep(800);
  await evaluate(page.session, `(() => { const t = document.querySelector('[data-v2-ov-tab="targets"]'); if (t) t.click(); return V2.overview.tab; })()`);
  await sleep(600);
  const after = await evaluate(
    page.session,
    `(() => {
      EV_TARGETS['ws-harness'].unshift({ id: 'g-report-writer', name: 'report-writer', kind: 'group', objectName: 'report-writer',
        repoUrl: 'https://github.com/acme/skills.git', defaultRef: 'main', tags: ['main'], separator: '$ARGUMENTS',
        versions: [
          { ref: 'digest:6d40e21a', commit: 'c9f7a1b', date: '2026-11-26', occ: 14, template: true },
          { ref: 'digest:3ab17c04', commit: 'd2b8e90', date: '2026-11-25', occ: 2 },
          { ref: 'digest:77c009d2', commit: 'e4f8a3c', date: '2026-11-24', occ: 1 },
          { ref: 'digest:e0d941bb', commit: 'a5c2f08', date: '2026-11-23', occ: 1 },
          { ref: 'digest:19f488ae', commit: 'b3d0c66', date: '2026-11-22', occ: 1 },
        ],
        validationProjectId: 'val-rw', testProjectId: 'test-rw', primaryMetricKey: 'resolved_rate',
        attributionSkill: 'attribute-badcases', enabled: true,
        members: [{ kind: 'skill', objectName: 'report-writer', subDir: 'skills/report-writer' }] });
      V2.targetDetail.targetId = 'g-report-writer';
      V2.targetDetail.limit = 'all';
      v2RenderOverview();
      const cards = [...document.querySelectorAll('.card.td-card')];
      const card = cards.at(-1);
      const rect = card ? card.getBoundingClientRect() : null;
      return {
        tab: V2.overview.tab,
        tdCards: cards.length,
        visible: card ? !!card.offsetParent : false,
        rect: rect ? { x: Math.round(rect.x), y: Math.round(rect.y + window.scrollY), w: Math.round(rect.width), h: Math.round(rect.height) } : null,
        head: card ? card.innerText.slice(0, 150) : null,
        hasDigest: card ? card.innerText.includes('digest:6d40e21a') : false,
      };
    })()`,
  );
  console.log(JSON.stringify(after, null, 1));
  if (after.hasDigest) {
    await evaluate(page.session, `(() => { const c = [...document.querySelectorAll('.card.td-card')].at(-1); c.scrollIntoView({ block: 'start' }); return true; })()`);
    await sleep(400);
    const { data } = await page.session.send("Page.captureScreenshot", { format: "png", fromSurface: true });
    await mkdir(evidenceDir, { recursive: true });
    await writeFile(path.join(evidenceDir, "debug-viewport.png"), Buffer.from(data, "base64"));
    console.log("wrote debug-viewport.png");
  }
} finally {
  await page.close();
}
