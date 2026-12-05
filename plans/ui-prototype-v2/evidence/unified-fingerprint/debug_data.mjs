// Debug: dump live data source state for the report-writer target card.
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
  await page.session.send("Page.navigate", { url: `${pageUrl}?u=admin&ws=ws-harness&page=overview&tab=targets` });
  const deadline = Date.now() + 90_000;
  while (Date.now() < deadline) {
    const ready = await evaluate(page.session, "window.V2_READY === true && V2.overview.tab === 'targets' && !!document.querySelector('[data-testid=\"target-detail-card\"]')");
    if (ready) break;
    await sleep(200);
  }
  await sleep(800);
  const dump = await evaluate(
    page.session,
    `(() => {
      const t = v2Targets().find(x => x.id === 'g-report-writer');
      const occs = t ? t.versions.map(v => v.occ) : null;
      V2.targetDetail.targetId = 'g-report-writer';
      V2.targetDetail.limit = 'all';
      const set = v2TargetSet(t, '', '');
      const d = v2TargetDetailData();
      return {
        versions: t.versions.length,
        occs,
        setRows: set.rows.length,
        setAssoc: set.assoc,
        setPerVersion: d.list.map(b => ({ ref: b.v.ref, occ: b.v.occ || null, rows: b.rows.length })),
        stats: d.stats,
        occMode: d.occMode,
        limit: d.td.limit,
        scopeLen: d.scope.length,
        scopeRows: d.scopeRows.length,
        cardText: ([...document.querySelectorAll('.card.td-card')].at(-1) || { innerText: '' }).innerText.slice(0, 400),
      };
    })()`,
  );
  console.log(JSON.stringify(dump, null, 1));
} finally {
  await page.close();
}
