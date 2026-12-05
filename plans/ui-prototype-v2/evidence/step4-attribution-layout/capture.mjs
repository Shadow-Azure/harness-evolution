// Capture before/after V2 prototype screenshots for the step-4 attribution
// list layout change (metadata line + full-width description, grouped reports).
// Usage: node capture.mjs <before|after>
//   PROTOTYPE_HTML=<path>  optional prototype file; defaults to ../../harness-evolution.html.
//                          For the "before" pass, export the base revision first:
//                          git show 3ba4899a:plans/ui-prototype-v2/harness-evolution.html > <tmp>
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

// Synthetic, production-like description long enough to exercise the 2-line
// clamp and the inline expand control. The same text is injected in both
// passes so the before/after comparison uses identical data.
const LONG_DESCRIPTION =
  "问题定位：失败发生在参数校验阶段，模型把上游返回的可选字段当成必填字段，导致后续调用全部提前退出。复核轨迹可见，模型先读取了接口说明，但没有把「可选」与「缺省」的差别写进中间结论，随后连续三次用同一个错误假设重试；每次重试都只补充了日志，没有重新核对契约。改进方向：在工具返回结构变化时先做字段级对比，把差异写进任务上下文；重试前必须记录上一次假设与失败证据，避免重复同一路径。此外，审查节点只校验「实现与自撰说明一致」，没有把上游标准作为强制输入；当说明本身写错时，后续实现、评审与测试会一起沿着错误前提推进，直到外部评测补丁才暴露。建议把契约核对、差异记录和失败证据加入门禁清单，并要求每一轮重试引用上一轮的证据位置。";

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
 * Capture a page region as a crisp PNG.
 * @param {object} session CDP session.
 * @param {string} name Output file stem.
 * @param {string} findExpression JavaScript expression returning the element.
 * @param {number} pad Extra pixels around the element.
 * @returns {Promise<void>} Resolves after the PNG is written.
 */
async function shoot(session, name, findExpression, pad = 16) {
  const rect = await evaluate(
    session,
    `(() => {
      const el = ${findExpression};
      if (!el) return null;
      const r = el.getBoundingClientRect();
      return { x: r.left + window.scrollX, y: r.top + window.scrollY, width: r.width, height: r.height };
    })()`,
  );
  if (!rect) throw new Error(`element not found: ${findExpression}`);
  await sleep(350);
  const { data } = await session.send("Page.captureScreenshot", {
    format: "png",
    fromSurface: true,
    captureBeyondViewport: true,
    clip: {
      x: Math.max(0, rect.x - pad),
      y: Math.max(0, rect.y - pad),
      width: Math.min(1500, rect.width + pad * 2),
      height: rect.height + pad * 2,
      scale: 1,
    },
  });
  const target = path.join(evidenceDir, `${phase}-${name}.png`);
  await writeFile(target, Buffer.from(data, "base64"));
  console.log(`wrote ${path.relative(process.cwd(), target)} (${Math.round(rect.width)}x${Math.round(rect.height)})`);
}

/**
 * Freeze the demo run at step 4 and inject the shared long description.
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
      const long = ${JSON.stringify(LONG_DESCRIPTION)};
      for (const row of run.model.potentialRows) {
        for (const report of (row.reports || (row.report ? [row.report] : []))) report.reason = long;
        if (row.c.detail) row.c.detail = long;
      }
      window.evRenderDetail(run.id);
      return true;
    })()`,
  );
  await waitUntil(
    session,
    `!![...document.querySelectorAll('.card.panel')].at(-1)?.innerText.includes('第 4 步 · 对象归因')`,
    "step 4 attribution",
  );
  await sleep(700);
}

await mkdir(evidenceDir, { recursive: true });
const page = await createBrowserPage();
try {
  await page.session.send("Emulation.setDeviceMetricsOverride", {
    width: 1500,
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
  await sleep(900);

  await renderStep4(page.session);
  const card = "[...document.querySelectorAll('.card.panel')].at(-1)";
  const list = "document.querySelector('.af-results, .af-table')";
  await shoot(page.session, "step4-card", card, 12);
  await shoot(page.session, "step4-list", list, 12);

  // The expand control is part of the redesigned description treatment: prove
  // that a clamped description can be read in place.
  if (phase === "after") {
    const expanded = await evaluate(
      page.session,
      `(() => {
        const button = [...document.querySelectorAll('.af-desc-toggle')].find(el => !el.hidden);
        if (!button) return false;
        button.click();
        return button.closest('.af-desc')?.classList.contains('is-expanded') === true;
      })()`,
    );
    if (!expanded) throw new Error("no clamped description with an expand control found");
    await sleep(350);
    await shoot(page.session, "step4-expanded", list, 12);
  }
} finally {
  await page.close();
}
