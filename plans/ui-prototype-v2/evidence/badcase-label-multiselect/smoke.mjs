// Smoke: exercise the label search + multi-select interactions in the modified prototype.
import path from "node:path";
import { pathToFileURL } from "node:url";

import { createBrowserPage } from "../../../../tests/support/runtime.mjs";

const target = process.argv[2];
const url = pathToFileURL(path.resolve(target)).href + "?u=admin&page=admin&tab=bad-case-labels";
const page = await createBrowserPage();

async function evaluate(session, expression) {
  const result = await session.send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (result.exceptionDetails) {
    throw new Error(`${result.exceptionDetails.text} ${result.exceptionDetails.exception?.description ?? ""}`);
  }
  return result.result.value;
}
async function waitUntil(session, expression, label) {
  const deadline = Date.now() + 30_000;
  while (Date.now() < deadline) {
    if (await evaluate(session, expression)) return;
    await new Promise((r) => setTimeout(r, 100));
  }
  throw new Error(`timed out: ${label}`);
}

try {
  await page.session.send("Emulation.setDeviceMetricsOverride", { width: 1500, height: 900, deviceScaleFactor: 1, mobile: false });
  await page.session.send("Page.navigate", { url });
  await waitUntil(page.session, `!!document.querySelector('.badcase-labels-tab .label-search')`, "tab");
  // click opens the menu
  await evaluate(page.session, `document.querySelector('[data-v2-label-search]').click()`);
  await waitUntil(page.session, `!!document.querySelector('.label-menu')`, "menu");
  // check api-regression
  await evaluate(page.session, `document.querySelector('[data-v2-label-check][value="api-regression"]').click()`);
  await waitUntil(page.session, `document.querySelectorAll('.badcase-label-chips .chip').length === 3`, "chip added");
  // search filters options in place
  await evaluate(page.session, `(() => {
    const input = document.querySelector('[data-v2-label-search]');
    input.value = 'swe';
    input.dispatchEvent(new Event('input', { bubbles: true }));
  })()`);
  const visible = await evaluate(
    page.session,
    `[...document.querySelectorAll('[data-v2-label-option]')].filter(el => el.style.display !== 'none').length`,
  );
  console.log(`visible options after search 'swe': ${visible}`);
  // no-match search shows the empty hint
  await evaluate(page.session, `(() => {
    const input = document.querySelector('[data-v2-label-search]');
    input.value = 'zzz';
    input.dispatchEvent(new Event('input', { bubbles: true }));
  })()`);
  const emptyShown = await evaluate(page.session, `(() => {
    const hint = document.querySelector('.label-picker .label-empty');
    return hint && hint.style.display !== 'none';
  })()`);
  console.log(`empty hint visible on no match: ${emptyShown}`);
  // clear search
  await evaluate(page.session, `(() => {
    const input = document.querySelector('[data-v2-label-search]');
    input.value = '';
    input.dispatchEvent(new Event('input', { bubbles: true }));
  })()`);
  // select all (query empty -> all 8)
  await evaluate(page.session, `document.querySelector('[data-v2-label-all]').click()`);
  await waitUntil(page.session, `document.querySelectorAll('.badcase-label-chips .chip').length === 8`, "select all");
  // clear, then filtered select-all only adds the visible option
  await evaluate(page.session, `document.querySelector('[data-v2-label-none]').click()`);
  await waitUntil(page.session, `!!document.querySelector('.empty-chips')`, "cleared to empty");
  await evaluate(page.session, `(() => {
    const input = document.querySelector('[data-v2-label-search]');
    input.value = 'flaky';
    input.dispatchEvent(new Event('input', { bubbles: true }));
  })()`);
  await evaluate(page.session, `document.querySelector('[data-v2-label-all]').click()`);
  await waitUntil(page.session, `document.querySelectorAll('.badcase-label-chips .chip').length === 1`, "filtered select-all adds 1");
  // outside click closes the menu
  const closedAfterOutside = await evaluate(page.session, `
    document.querySelector('.admin-head h2').click();
    !document.querySelector('.label-menu');
  `);
  console.log(`menu closed on outside click: ${closedAfterOutside}`);
  // reopen, then Escape closes
  await evaluate(page.session, `document.querySelector('[data-v2-label-search]').click()`);
  await waitUntil(page.session, `!!document.querySelector('.label-menu')`, "menu reopened");
  const escapeCloses = await evaluate(page.session, `
    document.querySelector('[data-v2-label-search]').dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    !document.querySelector('.label-menu');
  `);
  console.log(`menu closed on Escape: ${escapeCloses}`);
  // restore draft via re-enter tab, pick 2, save
  await evaluate(page.session, `document.querySelector('[data-v2-admin-tab="bad-case-labels"]').click()`);
  await waitUntil(page.session, `!!document.querySelector('.badcase-labels-tab .label-search')`, "tab again");
  await evaluate(page.session, `document.querySelector('[data-v2-label-search]').click()`);
  await waitUntil(page.session, `!!document.querySelector('.label-menu')`, "menu for save");
  await evaluate(page.session, `document.querySelector('[data-v2-label-check][value="swe-bench"]').click()`);
  await evaluate(page.session, `document.querySelector('[data-v2-label-check][value="code-review"]').click()`);
  await waitUntil(page.session, `!document.querySelector('[data-v2-label-save]').disabled`, "save enabled");
  const footBeforeSave = await evaluate(page.session, `document.querySelector('.label-foot span').textContent`);
  await evaluate(page.session, `document.querySelector('[data-v2-label-save]').click()`);
  await waitUntil(page.session, `document.body.innerText.includes('Badcase 类型已保存')`, "toast");
  const finalChips = await evaluate(page.session, `document.querySelectorAll('.badcase-label-chips .chip').length`);
  const menuAfterSave = await evaluate(page.session, `!!document.querySelector('.label-menu')`);
  console.log(`foot before save="${footBeforeSave}" chips=${finalChips} menu closed after save: ${!menuAfterSave}`);
  console.log("SMOKE OK");
} finally {
  await page.close();
}
