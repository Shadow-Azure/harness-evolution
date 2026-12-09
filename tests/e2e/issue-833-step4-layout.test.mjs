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
const python = path.join(
  apiDir,
  ".venv",
  process.platform === "win32" ? "Scripts" : "bin",
  process.platform === "win32" ? "python.exe" : "python",
);
const pnpm = process.platform === "win32" ? "pnpm.cmd" : "pnpm";
const ws = "/workspaces/ws-default";
const runId = "run-step4-layout-smoke";
const multiCaseId = "bc-step4-multi";
const failedCaseId = "bc-step4-failure";
const skippedCaseId = "bc-step4-skipped";
const shotDir = path.join(root, "reports/2026-12-05/issue-833");
const initialPassword = "issue-833-smoke-initial";
const finalPassword = "issue-833-smoke-final";
const secret = "issue-833-smoke-signing-secret";

let api;
let web;
let dataDir;
let baseUrl;
let apiLogs = "";
let webLogs = "";

async function cleanup() {
  await stop(web);
  await stop(api);
  if (dataDir) await rm(dataDir, { recursive: true, force: true });
}

async function loginSession() {
  const login = await fetch(`${baseUrl}/api/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ username: "admin", password: initialPassword }),
  });
  assert.equal(login.status, 200);
  const body = await login.json();
  const cookie = login.headers.get("set-cookie")?.match(/refresh_token=([^;]+)/)?.[1];
  assert.ok(cookie);
  const changed = await fetch(`${baseUrl}/api/auth/change-password`, {
    method: "POST",
    headers: {
      authorization: `Bearer ${body.accessToken}`,
      "content-type": "application/json",
    },
    body: JSON.stringify({ oldPassword: initialPassword, newPassword: finalPassword }),
  });
  assert.equal(changed.status, 204);
  const refreshed = await fetch(`${baseUrl}/api/auth/refresh`, {
    method: "POST",
    headers: { cookie: `refresh_token=${cookie}` },
  });
  assert.equal(refreshed.status, 200);
  const finalCookie = refreshed.headers
    .get("set-cookie")
    ?.match(/refresh_token=([^;]+)/)?.[1];
  assert.ok(finalCookie);
  return finalCookie;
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

async function evaluate(page, expression) {
  const result = await page.session.send("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise: true,
  });
  if (result.exceptionDetails) {
    throw new Error(
      result.exceptionDetails.exception?.description ?? result.exceptionDetails.text,
    );
  }
  return result.result.value;
}

async function captureShot(page, name) {
  const result = await page.session.send("Page.captureScreenshot", {
    format: "png",
    captureBeyondViewport: false,
  });
  await mkdir(shotDir, { recursive: true });
  await writeFile(path.join(shotDir, `${name}.png`), Buffer.from(result.data, "base64"));
}

async function seedRun() {
  const child = spawn(
    python,
    [path.join(root, "tests/e2e/support/issue_833_step4_layout_seed.py")],
    {
      cwd: root,
      env: {
        ...process.env,
        HE_DATA_DIR: dataDir,
        HE_DB_DIALECT: "sqlite",
        HE_JWT_SECRET: secret,
        PYTHONPATH: `${apiDir}${path.delimiter}${root}`,
      },
      stdio: ["ignore", "pipe", "pipe"],
    },
  );
  let output = "";
  capture(child, (chunk) => {
    output += chunk;
  });
  const code = await new Promise((resolve) => child.once("exit", resolve));
  assert.equal(code, 0, output);
  assert.match(output, new RegExp(runId));
  assert.match(output, new RegExp(multiCaseId));
}

before(async () => {
  dataDir = await mkdtemp(path.join(tmpdir(), "harness-issue-833-e2e-"));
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
  const setup = spawn(pnpm, ["fixtures:seed"], {
    cwd: root,
    env,
    stdio: ["ignore", "pipe", "pipe"],
    // Windows: Node refuses to spawn .cmd shims without a shell (EINVAL).
    shell: process.platform === "win32",
  });
  let setupOutput = "";
  capture(setup, (chunk) => {
    setupOutput += chunk;
  });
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
  capture(api, (chunk) => {
    apiLogs += chunk;
  });
  await waitFor(`http://127.0.0.1:${apiPort}/api/health`, api, () => apiLogs);
  web = spawn(
    pnpm,
    [
      "--filter",
      "@harness/web",
      "exec",
      "vite",
      "--force",
      "--host",
      "127.0.0.1",
      "--port",
      String(webPort),
      "--strictPort",
    ],
    {
      cwd: root,
      env: { ...process.env, HE_API_PROXY_URL: `http://127.0.0.1:${apiPort}` },
      detached: process.platform !== "win32",
      stdio: ["ignore", "pipe", "pipe"],
      // Windows: Node refuses to spawn .cmd shims without a shell (EINVAL).
      shell: process.platform === "win32",
    },
  );
  capture(web, (chunk) => {
    webLogs += chunk;
  });
  await waitFor(baseUrl, web, () => webLogs);
});

after(cleanup);

test("issue #833: step-4 attribution groups every case and clamps long descriptions", async () => {
  const page = await createBrowserPage();
  const violations = browserViolations(page.session);
  try {
    const cookie = await loginSession();
    await installCookie(page, cookie);
    await page.session.send("Emulation.setDeviceMetricsOverride", {
      width: 1500,
      height: 837,
      deviceScaleFactor: 1,
      mobile: false,
    });
    await page.session.send("Page.navigate", {
      url: `${baseUrl}${ws}/evolution/runs/${runId}?step=attribution`,
    });
    await waitForDocument(
      page.session,
      `document.querySelectorAll("[data-testid='attribution-case-group']").length === 3`,
      "three case groups",
    );
    await waitForDocument(
      page.session,
      `document.querySelectorAll("[data-testid='attribution-report-row']").length === 4`,
      "four report rows (joint, historical object, failure, skipped)",
    );

    const layout = await evaluate(
      page,
      `(() => {
        const groups = [...document.querySelectorAll("[data-testid='attribution-case-group']")];
        const rows = [...document.querySelectorAll("[data-testid='attribution-report-row']")];
        const longRow = rows.find((row) => row.innerText.includes("证据链没有覆盖快照字段"));
        const longDesc = longRow?.querySelector(".af-desc");
        const toggle = longDesc?.querySelector("[data-testid='attribution-desc-toggle']");
        const text = longDesc?.querySelector(".af-desc-text");
        return {
          groups: groups.map((group) => ({
            id: group.querySelector(".idlink")?.textContent?.trim() ?? "",
            object: group.querySelector(".af-case-object")?.textContent?.trim() ?? "",
            badge: group.querySelector(".af-case-badge")?.textContent?.trim() ?? "",
            borderTop: getComputedStyle(group).borderTopStyle,
          })),
          rows: rows.map((row) => ({
            height: row.getBoundingClientRect().height,
            borderTop: getComputedStyle(row).borderTopStyle,
            hasFeedback: Boolean(row.querySelector(".feedback-tools")),
            reportLink: row.querySelector(".af-report-id a")?.getAttribute("href") ?? "",
            groupId: row.closest("[data-testid='attribution-case-group']")?.querySelector(".idlink")?.textContent?.trim() ?? "",
          })),
          multiRows: [...(groups.find((group) => group.querySelector(".idlink")?.textContent?.trim() === ${JSON.stringify(failedCaseId)})?.querySelectorAll("[data-testid='attribution-report-row']") ?? [])].map((row) => ({
            borderTop: getComputedStyle(row).borderTopStyle,
          })),
          descHeight: longDesc?.getBoundingClientRect().height ?? 0,
          textClient: text?.clientHeight ?? 0,
          textScroll: text?.scrollHeight ?? 0,
          toggleVisible: Boolean(toggle && toggle.offsetParent !== null),
          toggleText: toggle?.textContent?.trim() ?? "",
          sourceHref: groups.find((group) => group.querySelector(".idlink")?.textContent?.trim() === ${JSON.stringify(multiCaseId)})?.querySelector(".idlink")?.getAttribute("href") ?? "",
          viewportOverflow:
            document.documentElement.scrollWidth > document.documentElement.clientWidth,
        };
      })()`,
    );

    assert.deepEqual(
      layout.groups.map((group) => group.id).sort(),
      [failedCaseId, multiCaseId, skippedCaseId].sort(),
      "three case headers",
    );
    const multiGroup = layout.groups.find((group) => group.id === multiCaseId);
    const failedGroup = layout.groups.find((group) => group.id === failedCaseId);
    const skippedGroup = layout.groups.find((group) => group.id === skippedCaseId);
    assert.ok(multiGroup?.object.includes("case 对象"), "case header object");
    // Since #867 the two-member case persists one joint row whose findings
    // expand inside it, so the badge counts one attribution report per case.
    assert.match(multiGroup?.badge ?? "", /1 份归因报告/, "single joint report badge");
    // The failed case keeps its historical object report next to the fresh
    // failure annotation, so the badge names the member-set failure.
    assert.match(failedGroup?.badge ?? "", /归因失败/, "failure badge");
    assert.match(skippedGroup?.badge ?? "", /无报告/, "no-report badge");
    assert.equal(layout.groups[0].borderTop, "none", "first group has no top border");
    assert.ok(
      layout.groups.slice(1).every((group) => group.borderTop === "solid"),
      "groups are separated by a solid border",
    );
    // The failed group holds two rows (historical object report + failure
    // annotation): the first row has no top border, the next uses dashed.
    assert.equal(layout.multiRows[0]?.borderTop, "none", "first report in a group has no top border");
    assert.equal(layout.multiRows[1]?.borderTop, "dashed", "reports inside a group use a dashed border");
    assert.equal(layout.multiRows.length, 2, "the failed group holds two rows");
    assert.ok(
      layout.rows.some((row) => row.hasFeedback),
      "report row keeps feedback controls",
    );
    assert.ok(
      layout.rows.some((row) => row.reportLink.includes("tab=attr&at=")),
      "report deep link",
    );
    assert.ok(layout.sourceHref.includes("tab=desc"), "case deep link");
    assert.ok(layout.toggleVisible, "long description shows the expand control");
    assert.equal(layout.toggleText, "展开全文");
    assert.ok(
      layout.textScroll > layout.textClient,
      `clamped description must overflow: ${layout.textScroll} > ${layout.textClient}`,
    );
    assert.ok(
      layout.textClient <= 40,
      `description must stay at roughly two lines, got ${layout.textClient}px`,
    );
    assert.ok(
      layout.rows.every((row) => row.height < 150),
      `collapsed report rows must stay compact: ${JSON.stringify(layout.rows.map((row) => row.height))}`,
    );
    assert.equal(layout.viewportOverflow, false, "1500px view has no horizontal overflow");

    await evaluate(
      page,
      `document.querySelector(".af-results")?.scrollIntoView({ block: "start" })`,
    );
    await new Promise((resolve) => setTimeout(resolve, 250));
    await captureShot(page, "01-after-1500x837");

    const expanded = await evaluate(
      page,
      `(async () => {
        const rows = [...document.querySelectorAll("[data-testid='attribution-report-row']")];
        const row = rows.find((item) => item.innerText.includes("证据链没有覆盖快照字段"));
        const toggle = row.querySelector("[data-testid='attribution-desc-toggle']");
        const before = row.querySelector(".af-desc-text").clientHeight;
        toggle.click();
        await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        return {
          before,
          after: row.querySelector(".af-desc-text").clientHeight,
          label: toggle.textContent.trim(),
          expanded: row.querySelector(".af-desc").classList.contains("is-expanded"),
        };
      })()`,
    );
    assert.equal(expanded.expanded, true, "description expands in place");
    assert.equal(expanded.label, "收起", "expanded control becomes collapse");
    assert.ok(expanded.after > expanded.before, "expanded description shows more lines");
    await evaluate(
      page,
      `document.querySelector(".af-desc.is-expanded")?.scrollIntoView({ block: "center" })`,
    );
    await new Promise((resolve) => setTimeout(resolve, 250));
    await captureShot(page, "02-after-expanded");
    await evaluate(
      page,
      `document.querySelector(".af-desc.is-expanded [data-testid='attribution-desc-toggle']")?.click()`,
    );

    await page.session.send("Emulation.setDeviceMetricsOverride", {
      width: 1366,
      height: 768,
      deviceScaleFactor: 1,
      mobile: false,
    });
    const narrow = await waitForDocument(
      page.session,
      `(() => {
        const rows = [...document.querySelectorAll("[data-testid='attribution-report-row']")];
        const scroller = document.querySelector(".run-detail-page");
        if (!scroller || rows.length !== 4) return null;
        return {
          overflow: document.documentElement.scrollWidth > document.documentElement.clientWidth,
          scrollerOverflow: scroller.scrollWidth > scroller.clientWidth,
          heights: rows.map((row) => row.getBoundingClientRect().height),
          toggleCount: document.querySelectorAll("[data-testid='attribution-desc-toggle']").length,
        };
      })()`,
      "1366px layout",
    );
    assert.equal(narrow.overflow, false, "1366px view has no horizontal overflow");
    assert.equal(narrow.scrollerOverflow, false, "1366px detail page does not scroll sideways");
    assert.ok(
      narrow.heights.every((height) => height < 150),
      `1366px collapsed rows stay compact: ${JSON.stringify(narrow.heights)}`,
    );
    assert.ok(narrow.toggleCount >= 1, "1366px long description keeps its expand control");
    await evaluate(
      page,
      `document.querySelector(".af-results")?.scrollIntoView({ block: "start" })`,
    );
    await new Promise((resolve) => setTimeout(resolve, 250));
    await captureShot(page, "03-after-1366x768");

    assert.equal(violations.length, 0, violations.join("\n"));
  } finally {
    await page.close?.();
  }
});
