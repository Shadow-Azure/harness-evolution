import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import path from "node:path";
import { after, before, test } from "node:test";

import {
  availablePort,
  browserViolations,
  capture,
  createBrowserPage,
  stop,
} from "../support/runtime.mjs";

const root = process.cwd();
const apiDir = path.join(root, "apps/api");
const python = path.join(
  apiDir,
  ".venv",
  process.platform === "win32" ? "Scripts" : "bin",
  process.platform === "win32" ? "python.exe" : "python",
);
const seedScript = path.join(
  root,
  "tests/e2e/support/issue_722_cluster_waiting_seed.py",
);
function spawnPnpm(args, options) {
  return process.env.npm_execpath
    ? spawn(process.execPath, [process.env.npm_execpath, ...args], options)
    : spawn("pnpm", args, options);
}
const initialPassword = "issue-722-initial-password";
const finalPassword = "issue-722-final-password";
const secret = "issue-722-signing-secret-with-sufficient-length";
const ws = "/workspaces/ws-default";
const runId = "run-v2-clustering";
const runUrl = `${ws}/evolution/runs/${runId}?step=clusters`;
let api;
let web;
let dataDir;
let screenshotDir;
let tempRoot;
let baseUrl;
let apiLogs = "";
let webLogs = "";

function stage(label) {
  console.log(`[issue-722] ${label}`);
}

async function waitForExit(child, label, timeoutMs = 90_000) {
  if (child.exitCode !== null || child.signalCode !== null) return child.exitCode ?? -1;
  try {
    return await new Promise((resolve, reject) => {
      const finish = (error, code) => {
        clearTimeout(timer);
        child.removeListener("exit", exited);
        child.removeListener("error", failed);
        if (error) reject(error);
        else resolve(code);
      };
      const exited = code => finish(null, code);
      const failed = error => finish(error);
      const timer = setTimeout(() => finish(new Error(`${label} exceeded ${timeoutMs}ms`)), timeoutMs);
      child.once("exit", exited);
      child.once("error", failed);
    });
  } catch (error) {
    await stopOwnedProcess(child);
    throw error;
  }
}

async function waitForReady(url, child, logs) {
  const deadline = Date.now() + 90_000;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) throw new Error(`server exited: ${logs()}`);
    try {
      const response = await fetch(url, { signal: AbortSignal.timeout(2_000) });
      if (response.ok) return;
    } catch { /* Cold Windows imports can take longer than the shared 20s budget. */ }
    await new Promise(resolve => setTimeout(resolve, 250));
  }
  throw new Error(`server readiness deadline exceeded: ${url}\n${logs()}`);
}

async function stopOwnedProcess(child) {
  if (process.platform !== "win32" || !child?.pid || child.exitCode !== null) return stop(child);
  // Windows venv and pnpm launchers have child servers that outlive their parent.
  const killer = spawn("taskkill", ["/PID", String(child.pid), "/T", "/F"], { stdio: ["ignore", "ignore", "pipe"] });
  let errors = "";
  killer.stderr.on("data", chunk => { errors += chunk; });
  await new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(new Error(`process cleanup timed out: ${child.pid}`)), 10_000);
    killer.once("error", error => { clearTimeout(timeout); reject(error); });
    killer.once("exit", code => {
      clearTimeout(timeout);
      if (code === 0) resolve();
      else reject(new Error(`process cleanup failed (${child.pid}, exit ${code}): ${errors}`));
    });
  });
}

async function cleanup() {
  stage("cleanup: stopping servers");
  const stopped = await Promise.allSettled([stopOwnedProcess(web), stopOwnedProcess(api)]);
  const failures = stopped.filter(result => result.status === "rejected");
  if (failures.length) throw new AggregateError(failures.map(result => result.reason), "server cleanup failed");
  stage("cleanup: servers stopped");
  if (dataDir) await rm(dataDir, { recursive: true, force: true, maxRetries: 20, retryDelay: 200 });
  if (tempRoot && process.env.HE_KEEP_E2E_ARTIFACTS !== "1") {
    await rm(tempRoot, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  }
  if (screenshotDir && process.env.HE_KEEP_E2E_ARTIFACTS !== "1") {
    await rm(screenshotDir, { recursive: true, force: true });
  } else if (screenshotDir) {
    console.log(`issue-722 cluster waiting screenshots: ${screenshotDir}`);
  }
  stage("cleanup: complete");
}

async function loginCookie() {
  const response = await fetch(`${baseUrl}/api/auth/login`, {
    method: "POST",
    signal: AbortSignal.timeout(20_000),
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ username: "admin", password: initialPassword }),
  });
  assert.equal(response.status, 200);
  const login = await response.json();
  const initialCookie = response.headers
    .get("set-cookie")
    ?.match(/refresh_token=([^;]+)/)?.[1];
  assert.ok(initialCookie);
  const changed = await fetch(`${baseUrl}/api/auth/change-password`, {
    method: "POST",
    signal: AbortSignal.timeout(20_000),
    headers: {
      authorization: `Bearer ${login.accessToken}`,
      "content-type": "application/json",
    },
    body: JSON.stringify({
      oldPassword: initialPassword,
      newPassword: finalPassword,
    }),
  });
  assert.equal(changed.status, 204);
  const refreshed = await fetch(`${baseUrl}/api/auth/refresh`, {
    method: "POST",
    signal: AbortSignal.timeout(20_000),
    headers: { cookie: `refresh_token=${initialCookie}` },
  });
  assert.equal(refreshed.status, 200);
  return refreshed.headers
    .get("set-cookie")
    ?.match(/refresh_token=([^;]+)/)?.[1];
}

async function installCookie(page, cookie) {
  await page.session.send("Network.enable");
  await page.session.send("Network.setCookie", {
    name: "refresh_token",
    value: cookie,
    url: `${baseUrl}/api/auth`,
    path: "/api/auth",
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

async function screenshot(page, filename, { force = false } = {}) {
  if (!force && process.env.HE_KEEP_E2E_ARTIFACTS !== "1") return;
  stage(`artifact: capturing ${filename}`);
  // Screenshots are evidence, not assertions. Capture failures are reported
  // separately; callers must verify image files before claiming visual evidence.
  try {
    const { data } = await page.session.send("Page.captureScreenshot", {
      format: "png",
      fromSurface: true,
      captureBeyondViewport: false,
    });
    await writeFile(path.join(screenshotDir, filename), data, "base64");
  } catch (error) {
    console.warn(`issue-722 screenshot ${filename} skipped: ${error.message}`);
  }
}

async function runSeed(mode) {
  const child = spawn(
    python,
    mode === "advance" ? [seedScript, "--advance"] : [seedScript],
    {
      cwd: root,
      env: {
        ...process.env,
        HE_DATA_DIR: dataDir,
        HE_DB_DIALECT: "sqlite",
        HE_JWT_SECRET: secret,
        PYTHONPATH: apiDir,
      },
      detached: process.platform !== "win32",
      stdio: ["ignore", "pipe", "pipe"],
    },
  );
  let output = "";
  capture(child, (chunk) => {
    output += chunk;
  });
  const code = await waitForExit(child, `issue-722 seed (${mode})`);
  assert.equal(code, 0, output);
}

async function waitForUI(session, expression, timeoutMs = 90_000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const result = await session.send("Runtime.evaluate", { expression, returnByValue: true });
    if (result.result.value) return result.result.value;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  throw new Error(`UI readiness deadline exceeded: ${expression}`);
}

const waitingPanelState = `(() => {
  const panel = document.querySelector("[data-testid='cluster-waiting']");
  if (!panel) return null;
  const firstStep = panel.querySelector("ol[aria-label='聚类进度'] li.cw-step.done");
  const hint = panel.querySelector(".cw-foot .hint");
  const percent = panel.querySelector(".cw-pct");
  const headline = panel.querySelector(".cw-head h4");
  if (!firstStep || !hint || !percent || !headline) return null;
  if (!headline.textContent.includes("正在聚类与严重度排序")) return null;
  if (!percent.textContent.includes("运行进度")) return null;
  if (!firstStep.textContent.includes("归因结论已就绪")) return null;
  if (!firstStep.textContent.includes("3 条")) return null;
  if (!hint.textContent.includes("聚类在后台继续")) return null;
  return {
    headline: headline.textContent.trim(),
    percent: percent.textContent.trim(),
    firstStep: firstStep.textContent.trim(),
    hint: hint.textContent.trim(),
    logs: !!panel.querySelector("[data-testid='cluster-waiting-logs']"),
    refresh: !!panel.querySelector("[data-testid='cluster-waiting-refresh']"),
  };
})()`;

before(async () => {
  stage("setup: creating synthetic data");
  // The seeded sqlite file must live inside the checkout: sandboxed child
  // python processes cannot write the user temp directory on this machine.
  tempRoot = path.join(root, ".tmp-issue-722");
  await mkdir(tempRoot, { recursive: true });
  dataDir = await mkdtemp(path.join(tempRoot, "e2e-"));
  screenshotDir = await mkdtemp(path.join(tempRoot, "screenshots-"));
  const env = {
    ...process.env,
    HE_ADMIN_PASSWORD: initialPassword,
    HE_ADMIN_USERNAME: "admin",
    HE_DATA_DIR: dataDir,
    HE_DB_DIALECT: "sqlite",
    HE_JWT_SECRET: secret,
    HE_LOGIN_RATE_LIMIT: "100",
    HE_PHASE: "demo",
    PYTHONPATH: apiDir,
  };
  const setup = spawnPnpm(["fixtures:seed"], {
    cwd: root,
    env,
    detached: process.platform !== "win32",
    stdio: ["ignore", "pipe", "pipe"],
  });
  let setupOutput = "";
  capture(setup, (chunk) => {
    setupOutput += chunk;
  });
  const setupExit = await waitForExit(setup, "fixture seed");
  assert.equal(setupExit, 0, setupOutput);
  stage("setup: fixtures seeded");

  const apiPort = await availablePort();
  const webPort = await availablePort();
  baseUrl = `http://127.0.0.1:${webPort}`;
  api = spawn(python, ["tests/e2e/support/issue_436_pause_server.py"], {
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
  stage("setup: waiting for API");
  await waitForReady(`http://127.0.0.1:${apiPort}/api/health`, api, () => apiLogs);
  stage("setup: API ready; seeding clustering waiting run");
  await runSeed("waiting");
  stage("setup: clustering waiting run seeded");

  web = spawnPnpm(
    [
      "--filter",
      "@harness/web",
      "exec",
      "vite",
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
    },
  );
  capture(web, (chunk) => {
    webLogs += chunk;
  });
  stage("setup: waiting for web");
  await waitForReady(baseUrl, web, () => webLogs);
  stage("setup: web ready");
});

after(cleanup);

test("issue-722 shows the clustering waiting state and auto-refreshes into cluster cards", async () => {
  stage("browser: starting");
  const page = await createBrowserPage();
  stage("browser: connected");
  const violations = browserViolations(page.session);
  const pendingRequests = new Map();
  try {
    await page.session.send("Network.enable");
    page.session.on("Network.requestWillBeSent", ({ requestId, request }) => pendingRequests.set(requestId, new URL(request.url).pathname));
    page.session.on("Network.loadingFinished", ({ requestId }) => pendingRequests.delete(requestId));
    page.session.on("Network.loadingFailed", ({ requestId }) => pendingRequests.delete(requestId));
    stage("browser: authenticating synthetic admin");
    await installCookie(page, await loginCookie());
    stage("browser: authenticated");
    await page.session.send("Emulation.setDeviceMetricsOverride", { width: 1408, height: 960, deviceScaleFactor: 1, mobile: false });
    stage("browser: opening run detail at the clusters step");
    await page.session.send("Page.navigate", { url: `${baseUrl}${runUrl}` });
    const waiting = await waitForUI(page.session, waitingPanelState);
    assert.equal(waiting.headline, "正在聚类与严重度排序");
    assert.match(waiting.percent, /^运行进度 \d+%$/);
    assert.ok(waiting.firstStep.includes("归因结论已就绪"), waiting.firstStep);
    assert.ok(waiting.firstStep.includes("3 条"), waiting.firstStep);
    assert.ok(waiting.hint.includes("聚类在后台继续"), waiting.hint);
    assert.equal(waiting.logs, true);
    assert.equal(waiting.refresh, true);
    stage("waiting: clustering waiting panel rendered");
    await screenshot(page, "01-cluster-waiting.png");

    // The flag proves the later swap happens through refetch, not a full reload.
    await evaluate(page, `window.__issue722Alive = "seeded"; window.__issue722Alive`);
    stage("waiting: clustering stage finished in the background");
    await runSeed("advance");
    const refreshed = await waitForUI(
      page.session,
      `(() => {
        const alive = window.__issue722Alive === "seeded";
        const heads = document.querySelectorAll(".cluster-head").length;
        const waiting = !!document.querySelector("[data-testid='cluster-waiting']");
        return alive && heads > 0 && !waiting ? { heads } : null;
      })()`,
      75_000,
    );
    assert.equal(refreshed.heads, 3);
    stage("refresh: cluster cards replaced the waiting panel without a reload");
    await screenshot(page, "02-cluster-cards.png");
    assert.deepEqual(violations, [], `${violations.join("\n")}\n\nVite:\n${webLogs}`);
    stage("refresh: no console or log violations");
  } catch (error) {
    const diagnostics = await Promise.allSettled([
      screenshot(page, "failure.png", { force: true }),
      evaluate(page, "location.href"),
      evaluate(page, "document.body.innerText.slice(0, 6000)"),
    ]);
    console.error(JSON.stringify({
      url: diagnostics[1].status === "fulfilled" ? diagnostics[1].value : null,
      body: diagnostics[2].status === "fulfilled" ? diagnostics[2].value : null,
      pendingRequests: [...pendingRequests.values()], violations, apiLogs, webLogs,
    }));
    throw error;
  } finally {
    stage("browser: closing");
    await page.close();
    stage("browser: closed");
  }
});
