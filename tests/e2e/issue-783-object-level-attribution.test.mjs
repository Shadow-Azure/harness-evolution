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
const shotDir = path.join(root, "reports/2026-12-04/issue-783");
const initialPassword = "issue-783-smoke-initial";
const finalPassword = "issue-783-smoke-final";
const secret = "issue-783-smoke-signing-secret";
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
  if (dataDir) await rm(dataDir, { recursive: true, force: true });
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

async function seedRun() {
  const child = spawn(python, [path.join(root, "tests/e2e/support/issue_783_object_level_seed.py")], {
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
}

before(async () => {
  dataDir = await mkdtemp(path.join(tmpdir(), "harness-issue-783-e2e-"));
  screenshotDir = await mkdtemp(path.join(tmpdir(), "harness-issue-783-shots-"));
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

test("issue #783: historical object reports stay readable while repair re-runs jointly", async () => {
  const page = await createBrowserPage();
  const violations = browserViolations(page.session);
  try {
    const cookie = await loginCookie();
    await installCookie(page, cookie);
    await page.session.send("Emulation.setDeviceMetricsOverride", {
      width: 1440,
      height: 1000,
      deviceScaleFactor: 1,
      mobile: false,
    });
    await page.session.send("Page.navigate", {
      url: `${baseUrl}${ws}/evolution/runs/run-object-level-smoke?step=attribution`,
    });
    await waitForDocument(page.session, `document.querySelectorAll("[data-step-key]").length === 7`, "run detail");
    await waitForDocument(
      page.session,
      `document.querySelector("[data-testid='evolution-run-detail']")?.innerText.includes("对象级 · 已归因")`,
      "step 4 historical object-level report",
    );
    await captureShot(page, "after-step4-object-attribution");
    const attribution = await evaluate(page, `document.querySelector("[data-testid='evolution-run-detail']").innerText`);
    // The pre-#867 run keeps its persisted object-scope reports readable: no
    // re-run happens, so the retired object-level rows render unchanged.
    assert.match(attribution, /对象级 · 已归因/);
    assert.match(attribution, /提示词问题/);
    assert.match(attribution, /2 条报告/);

    await evaluate(page, `document.querySelector("[data-step-key='clusters']").click()`);
    await waitForDocument(
      page.session,
      `document.querySelector("[data-testid='evolution-run-detail']")?.innerText.includes("对象级归因簇")`,
      "step 5 cluster with object-level case",
    );
    await captureShot(page, "after-step5-object-cluster");
    const clusters = await evaluate(page, `document.querySelector("[data-testid='evolution-run-detail']").innerText`);
    assert.match(clusters, /对象级/);

    await installCookie(page, await currentCookie());
    await page.session.send("Page.navigate", { url: `${baseUrl}${ws}/evolution` });
    await waitForDocument(
      page.session,
      `Boolean(document.querySelector("[data-run-id='run-object-level-smoke']"))`,
      "run list card",
    );
    await captureShot(page, "after-run-list-members");
    const card = await evaluate(page, `document.querySelector("[data-run-id='run-object-level-smoke']").innerText`);
    assert.match(card, /agent:code-generator@v2\.0\.0/);
    assert.match(card, /skill:codespec-subagent-driven-development@v2\.0\.0/);

    await installCookie(page, await currentCookie());
    await page.session.send("Page.navigate", {
      url: `${baseUrl}${ws}/evolution/runs/run-object-level-repair?step=attribution`,
    });
    await waitForDocument(
      page.session,
      `document.querySelector("[data-testid='evolution-run-detail']")?.innerText.includes("未归因到成员")`,
      "repaired run step 4 joint rows",
    );
    await captureShot(page, "after-repair-step4");
    const repaired = await evaluate(page, `document.querySelector("[data-testid='evolution-run-detail']").innerText`);
    // Repair detaches the legacy first-member pointer and re-runs the case
    // jointly: the rule engine emits no member finding, so the case reads as
    // one unattributed joint row instead of a first-member attribution.
    assert.match(repaired, /未归因到成员/);
    assert.doesNotMatch(repaired, /legacy first-member fallback/);
    assert.doesNotMatch(repaired, /对象级 · /);
    assert.equal(violations.length, 0, violations.join("\n"));
  } finally {
    await page.close?.();
  }
});
