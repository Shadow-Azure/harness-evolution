import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { after, before, test } from "node:test";

import {
  availablePort,
  browserViolations,
  capture,
  createBrowserPage,
  stop,
  waitFor,
  waitForDocument,
} from "../support/runtime.mjs";

const root = process.cwd();
const apiDir = path.join(root, "apps/api");
const python = path.join(apiDir, ".venv", process.platform === "win32" ? "Scripts" : "bin", process.platform === "win32" ? "python.exe" : "python");
const pnpm = process.platform === "win32" ? "pnpm.cmd" : "pnpm";
const ws = "/workspaces/ws-default";
const shotDir = path.join(root, "reports/2026-12-05/issue-828");
const initialPassword = "issue-828-smoke-initial";
const finalPassword = "issue-828-smoke-final";
const secret = "issue-828-smoke-signing-secret";
const runId = "run-attribution-partial-smoke";
const successCaseId = "bc-attribution-partial-success";
const failedCaseId = "bc-attribution-partial-failure";
const sessionId = "96000000-0000-4000-8000-000000000001";
const failedMemberIds = ["member-code-generator", "member-codespec"];
const failedCaseObject = "codespec-subagent-driven-development";
const successCaseObject = "code-generator";
const jobId = "job-attribution-partial-smoke";
const timeoutDetail = "TimeoutError: attribution timed out after 1200 seconds";

let api;
let web;
let dataDir;
let screenshotDir;
let baseUrl;
let apiLogs = "";
let webLogs = "";

async function cleanup() {
  await stop(web);
  await stop(api);
  if (dataDir) {
    await rm(dataDir, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
  }
  if (screenshotDir && process.env.HE_KEEP_E2E_ARTIFACTS !== "1") {
    await rm(screenshotDir, { recursive: true, force: true });
  }
}

async function loginCookie() {
  const response = await fetch(`${baseUrl}/api/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ username: "admin", password: initialPassword }),
  });
  assert.equal(response.status, 200);
  const login = await response.json();
  const initialCookie = response.headers.get("set-cookie")?.match(/refresh_token=([^;]+)/)?.[1];
  assert.ok(initialCookie);
  const changed = await fetch(`${baseUrl}/api/auth/change-password`, {
    method: "POST",
    headers: { authorization: `Bearer ${login.accessToken}`, "content-type": "application/json" },
    body: JSON.stringify({ oldPassword: initialPassword, newPassword: finalPassword }),
  });
  assert.equal(changed.status, 204);
  const refreshed = await fetch(`${baseUrl}/api/auth/refresh`, {
    method: "POST",
    headers: { cookie: `refresh_token=${initialCookie}` },
  });
  assert.equal(refreshed.status, 200);
  return refreshed.headers.get("set-cookie")?.match(/refresh_token=([^;]+)/)?.[1];
}

async function currentCookie() {
  const response = await fetch(`${baseUrl}/api/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ username: "admin", password: finalPassword }),
  });
  assert.equal(response.status, 200);
  return response.headers.get("set-cookie")?.match(/refresh_token=([^;]+)/)?.[1];
}

async function installCookie(page, cookie) {
  await page.session.send("Network.enable");
  await page.session.send("Network.setCookie", {
    name: "refresh_token",
    value: cookie,
    url: `${baseUrl}/api/auth`,
    httpOnly: true,
    sameSite: "Strict",
  });
}

async function captureShot(page, name) {
  const result = await page.session.send("Page.captureScreenshot", {
    format: "png",
    captureBeyondViewport: false,
  });
  await mkdir(shotDir, { recursive: true });
  await writeFile(path.join(shotDir, `${name}.png`), Buffer.from(result.data, "base64"));
}

async function evaluate(page, expression) {
  const result = await page.session.send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description ?? result.exceptionDetails.text);
  return result.result.value;
}

async function textOf(page, selector) {
  return await evaluate(page, `document.querySelector(${JSON.stringify(selector)})?.innerText ?? ""`);
}

async function scrollIntoView(page, selector) {
  await evaluate(
    page,
    `document.querySelector(${JSON.stringify(selector)})?.scrollIntoView({ block: "center", inline: "nearest" })`,
  );
}

async function scrollDetailPageTo(page, selector) {
  await evaluate(
    page,
    `(() => {
      const target = document.querySelector(${JSON.stringify(selector)});
      const scroller = document.querySelector(".run-detail-page");
      if (!target || !scroller) return;
      window.scrollTo(0, 0);
      const table = scroller.querySelector(".table-scroll");
      if (table) table.scrollLeft = 0;
      const offset = target.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop;
      scroller.scrollTop = Math.max(0, offset - 90);
      if (table) table.scrollLeft = 0;
    })()`,
  );
}

async function goto(page, route) {
  await installCookie(page, await currentCookie());
  await page.session.send("Page.navigate", { url: `${baseUrl}${route}` });
}

function includes(haystack, needle, label) {
  assert.ok(
    haystack.includes(needle),
    `${label}: expected ${JSON.stringify(needle)} in:\n${haystack}`,
  );
}

function excludes(haystack, needle, label) {
  assert.ok(
    !haystack.includes(needle),
    `${label}: did not expect ${JSON.stringify(needle)} in:\n${haystack}`,
  );
}

async function seedRun() {
  const child = spawn(python, [path.join(root, "tests/e2e/support/issue_828_attribution_failure_seed.py")], {
    cwd: root,
    env: {
      ...process.env,
      HE_DATA_DIR: dataDir,
      HE_DB_DIALECT: "sqlite",
      HE_JWT_SECRET: secret,
      PYTHONPATH: `${apiDir}${path.delimiter}${root}`,
    },
    stdio: ["ignore", "pipe", "pipe"],
  });
  let output = "";
  capture(child, (chunk) => { output += chunk; });
  const code = await new Promise((resolve) => child.once("exit", resolve));
  assert.equal(code, 0, output);
  assert.match(output, new RegExp(runId));
  assert.match(output, new RegExp(failedCaseId));
}

before(async () => {
  dataDir = await mkdtemp(path.join(tmpdir(), "harness-issue-828-e2e-"));
  screenshotDir = await mkdtemp(path.join(tmpdir(), "harness-issue-828-shots-"));
  const env = {
    ...process.env,
    HE_ADMIN_USERNAME: "admin",
    HE_ADMIN_PASSWORD: initialPassword,
    HE_DATA_DIR: dataDir,
    HE_DB_DIALECT: "sqlite",
    HE_JWT_SECRET: secret,
    HE_LOGIN_RATE_LIMIT: "100",
    HE_PHASE: "demo",
    PYTHONPATH: apiDir,
  };
  const setup = spawn(pnpm, ["fixtures:seed"], { cwd: root, env, stdio: ["ignore", "pipe", "pipe"], shell: process.platform === "win32" });
  let setupOutput = "";
  capture(setup, (chunk) => { setupOutput += chunk; });
  const setupExit = await new Promise((resolve) => setup.once("exit", resolve));
  assert.equal(setupExit, 0, setupOutput);
  await seedRun();
  const apiPort = await availablePort();
  const webPort = await availablePort();
  baseUrl = `http://127.0.0.1:${webPort}`;
  api = spawn(process.execPath, ["scripts/run-api.mjs", "start"], {
    cwd: root,
    env: {
      ...env,
      HE_DOCS_ENABLED: "false",
      HE_HOST: "127.0.0.1",
      HE_PORT: String(apiPort),
      HE_SYNC_INTERVAL_SECONDS: "0",
      PYTHONUNBUFFERED: "1",
    },
    detached: process.platform !== "win32",
    stdio: ["ignore", "pipe", "pipe"],
  });
  capture(api, (chunk) => { apiLogs += chunk; });
  await waitFor(`http://127.0.0.1:${apiPort}/api/health`, api, () => apiLogs);
  web = spawn(pnpm, ["--filter", "@harness/web", "exec", "vite", "--force", "--host", "127.0.0.1", "--port", String(webPort), "--strictPort"], {
    cwd: root,
    env: { ...process.env, HE_API_PROXY_URL: `http://127.0.0.1:${apiPort}` },
    detached: process.platform !== "win32",
    stdio: ["ignore", "pipe", "pipe"],
    // Windows: Node refuses to spawn .cmd shims without a shell (EINVAL).
    shell: process.platform === "win32",
  });
  capture(web, (chunk) => { webLogs += chunk; });
  await waitFor(baseUrl, web, () => webLogs);
});

after(cleanup);

test("issue #828: partial attribution failure is visible and never blocks the run", async () => {
  const page = await createBrowserPage();
  const violations = browserViolations(page.session);
  try {
    await loginCookie();
    await page.session.send("Emulation.setDeviceMetricsOverride", {
      width: 1440,
      height: 900,
      deviceScaleFactor: 1,
      mobile: false,
    });

    await goto(page, `${ws}/evolution/runs/${runId}?step=attribution`);
    await waitForDocument(
      page.session,
      `document.querySelectorAll("[data-step-key]").length === 7`,
      "run detail steps",
    );
    await waitForDocument(
      page.session,
      `Boolean(document.querySelector("[data-testid='attribution-failure-banner']"))`,
      "step 4 partial-failure banner",
    );
    await waitForDocument(
      page.session,
      `document.querySelectorAll("[data-testid='attribution-report-row'].is-failed").length === 1`,
      "step 4 failure row",
    );

    const detailPanel = await textOf(page, "[data-testid='evolution-run-detail']");
    includes(detailPanel, "第 4 步 · 对象归因", "step 4 heading");
    excludes(detailPanel, "运行在", "blocked banner copy");
    assert.equal(
      await evaluate(page, `Boolean(document.querySelector("[data-testid='blocked-banner']"))`),
      false,
      "step 4 must not show a blocked banner",
    );

    const failedStat = await evaluate(
      page,
      `(() => {
        const node = document.querySelector("[data-testid='attribution-failed-count']");
        return node ? { value: node.querySelector("b")?.textContent?.trim(), text: node.innerText } : null;
      })()`,
    );
    assert.ok(failedStat, "attribution failed stat is missing");
    assert.equal(failedStat.value, "1", "归因失败 stat must count the single failed case");
    includes(failedStat.text, "归因失败", "归因失败 stat label");

    const banner = await textOf(page, "[data-testid='attribution-failure-banner']");
    includes(banner, "归因部分失败", "partial-failure banner title");
    includes(banner, "本次有 1 个 bad case 归因失败", "partial-failure banner count");
    includes(banner, "已保留其余 1 份报告并继续聚类，运行不会阻塞。", "partial-failure banner keeps reports");

    const failureRow = await evaluate(
      page,
      `(() => {
        const row = document.querySelector("[data-testid='attribution-report-row'].is-failed");
        const group = row?.closest("[data-testid='attribution-case-group']");
        return row ? {
          text: row.innerText,
          groupText: group?.innerText ?? "",
          badge: row.querySelector("[data-testid='attribution-failure-badge']")?.innerText ?? "",
          memberChips: Array.from(row.querySelectorAll(".member-chip")).map((chip) => chip.innerText.trim()),
        } : null;
      })()`,
    );
    assert.ok(failureRow, "the failed case must have its own 归因失败 row");
    assert.deepEqual(
      failureRow.memberChips,
      failedMemberIds,
      "joint failure row must name the full frozen member set",
    );
    includes(failureRow.groupText, failedCaseId, "failure row case id");
    includes(failureRow.groupText, failedCaseObject, "failure row declared case object");
    includes(failureRow.text, "归因失败", "failure row badge label");
    includes(failureRow.text, "归因执行超时（上限 1200 秒）", "failure row reason");
    includes(failureRow.text, "不进入聚类", "failure row membership");
    includes(failureRow.badge, "归因失败", "failure badge");

    const successRow = await evaluate(
      page,
      `(() => {
        const row = Array.from(document.querySelectorAll("[data-testid='attribution-report-row']")).find((item) => !item.classList.contains("is-failed"));
        const group = row?.closest("[data-testid='attribution-case-group']");
        return row ? {
          text: row.innerText,
          groupText: group?.innerText ?? "",
          reportId: row.querySelector(".af-report-id a")?.textContent?.trim() ?? "",
        } : null;
      })()`,
    );
    assert.ok(successRow, "the successful report row must still exist");
    includes(successRow.groupText, successCaseId, "success row case id");
    includes(successRow.groupText, successCaseObject, "success row declared case object");
    includes(successRow.text, "联合归因 · 2 个对象", "success row joint shape");
    includes(successRow.text, "成员簇 2 个", "success row clusters both member findings");
    includes(successRow.text, "逐对象结论（2）", "success row per-object conclusions");
    assert.ok(successRow.reportId, "success row keeps its attribution report id");

    await evaluate(
      page,
      `Array.from(document.querySelectorAll("[data-testid='attribution-report-row']"))
        .find((item) => !item.classList.contains("is-failed"))
        ?.querySelector("[data-testid='attribution-joint-findings'] summary")
        ?.click()`,
    );
    const jointFindings = await evaluate(
      page,
      `(() => {
        const row = Array.from(document.querySelectorAll("[data-testid='attribution-report-row']")).find((item) => !item.classList.contains("is-failed"));
        return row ? { text: row.innerText, open: row.querySelector("[data-testid='attribution-joint-findings']")?.open === true } : null;
      })()`,
    );
    assert.equal(jointFindings?.open, true, "joint findings details expand");
    includes(jointFindings.text, successCaseObject, "joint findings name the first member");
    includes(jointFindings.text, failedCaseObject, "joint findings name the second member");
    includes(jointFindings.text, "主因", "joint findings mark the primary role");
    includes(jointFindings.text, "次因", "joint findings mark the contributing role");

    await scrollIntoView(page, "[data-testid='attribution-failure-banner']");
    await captureShot(page, "01-step4-partial-failure");

    await evaluate(page, `document.querySelector("[data-testid='attribution-failure-details'] summary")?.click()`);
    await waitForDocument(
      page.session,
      `document.querySelector("[data-testid='attribution-failure-details']")?.open === true`,
      "expanded failure details",
    );
    const failureDetails = await textOf(page, "[data-testid='attribution-failure-details'] .attr-failure-detail");
    includes(failureDetails, "成员", "details member label");
    for (const memberId of failedMemberIds) {
      includes(failureDetails, memberId, "details member value names every frozen member");
    }
    includes(failureDetails, "错误类型", "details error type label");
    includes(failureDetails, "TimeoutError", "details error type value");
    includes(failureDetails, "脱敏 detail", "details detail label");
    includes(failureDetails, timeoutDetail, "details sanitized detail");
    includes(failureDetails, "尝试次数", "details attempt label");
    includes(failureDetails, "第 1 次", "details attempt value");
    includes(failureDetails, "起止时间", "details time label");
    includes(failureDetails, "2026-11-17 09:00:06", "details start time");
    includes(failureDetails, "2026-11-17 09:00:08", "details finish time");
    includes(failureDetails, "Job", "details job label");
    includes(failureDetails, jobId, "details job value");
    includes(failureDetails, "只展示脱敏摘要，不含异常堆栈 / Prompt / Session 正文。", "details sanitization note");

    const detailsLayout = await evaluate(
      page,
      `(() => {
        const cell = document.querySelector("[data-testid='attribution-report-row'].is-failed");
        const detail = document.querySelector("[data-testid='attribution-failure-details'] .attr-failure-detail");
        if (!cell || !detail) return null;
        const cellRect = cell.getBoundingClientRect();
        const detailRect = detail.getBoundingClientRect();
        return {
          cellWidth: cellRect.width,
          detailWidth: detailRect.width,
          detailHeight: detailRect.height,
        };
      })()`,
    );
    assert.ok(detailsLayout, "failure details layout is missing");
    assert.ok(
      detailsLayout.cellWidth >= 240,
      `failure details cell is too narrow at 1440: ${detailsLayout.cellWidth}px`,
    );
    assert.ok(
      detailsLayout.detailWidth >= 220,
      `failure details panel is too narrow at 1440: ${detailsLayout.detailWidth}px`,
    );
    assert.ok(
      detailsLayout.detailHeight < 900,
      `failure details collapse into vertical text at 1440: ${detailsLayout.detailHeight}px tall`,
    );

    await scrollDetailPageTo(page, "[data-testid='attribution-report-row'].is-failed");
    await captureShot(page, "02-step4-failure-details");

    await evaluate(page, `document.querySelector("[data-testid='logs-tab']").click()`);
    await waitForDocument(
      page.session,
      `document.querySelector("[data-testid='run-log-panel']")?.innerText.includes("attribution_partial") === true`,
      "run log attribution_partial event",
    );
    const warnRow = await evaluate(
      page,
      `(() => {
        const row = Array.from(document.querySelectorAll("[data-testid='run-log-panel'] .event-row.warn"))
          .find((item) => item.innerText.includes("attribution_partial"));
        return row ? row.innerText : null;
      })()`,
    );
    assert.ok(warnRow, "attribution_partial must render as a warn event");
    includes(warnRow, "attribution_partial", "warn event type");
    includes(warnRow, "归因失败 1 个，保留其他报告并继续", "warn event message");
    await scrollIntoView(page, "[data-testid='run-log-panel']");
    await captureShot(page, "03-run-log-attribution-partial");

    await goto(page, `${ws}/sessions/${sessionId}/errors?case=${failedCaseId}&tab=desc`);
    await waitForDocument(
      page.session,
      `Boolean(document.querySelector("[data-testid='case-attribution-failure']"))`,
      "bad case latest attribution failure note",
    );
    const failureNote = await textOf(page, "[data-testid='case-attribution-failure']");
    includes(failureNote, "最近一次归因失败", "latest failure note title");
    includes(failureNote, "归因执行超时（上限 1200 秒）", "latest failure reason");
    for (const memberId of failedMemberIds) {
      includes(failureNote, memberId, "latest failure names every frozen member");
    }
    includes(failureNote, "TimeoutError", "latest failure error type");
    includes(failureNote, "第 1 次", "latest failure attempt");
    includes(failureNote, jobId, "latest failure job id");
    includes(failureNote, timeoutDetail, "latest failure sanitized detail");
    includes(failureNote, "只展示脱敏摘要，不含异常堆栈 / Prompt / Session 正文。", "latest failure sanitization note");
    await scrollIntoView(page, "[data-testid='case-attribution-failure']");
    await captureShot(page, "04-bad-case-latest-failure");

    await goto(page, `${ws}/evolution`);
    await waitForDocument(
      page.session,
      `Boolean(document.querySelector("[data-run-id='${runId}']"))`,
      "run list card",
    );
    const runCard = await evaluate(
      page,
      `(() => {
        const card = document.querySelector("[data-run-id='${runId}']");
        const chip = card?.querySelector("[data-testid='run-attribution-failed']");
        return card ? { text: card.innerText, chip: chip?.innerText ?? "", chipTitle: chip?.getAttribute("title") ?? "" } : null;
      })()`,
    );
    assert.ok(runCard, "the seeded run must appear in the run list");
    includes(runCard.chip, "归因失败 1", "run list failure chip");
    includes(runCard.chipTitle, "运行不会因单个 case 失败而阻塞", "run list failure chip title");
    includes(runCard.text, "正在执行", "run list status");
    excludes(runCard.text, "已阻塞", "run list blocked status");
    await captureShot(page, "05-run-list-attribution-failed");

    assert.equal(violations.length, 0, violations.join("\n"));
  } finally {
    await page.close?.();
  }
});
