// Capture the baseline (origin/main frontend) against the issue #783 seed.
// Usage: node plans/ui-prototype-v2/evidence/issue-783/capture.mjs
// Requires a worktree at /tmp/he-before-783 (git worktree add --detach ... origin/main).
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";

import {
  availablePort,
  capture,
  createBrowserPage,
  stop,
  waitFor,
  waitForDocument,
} from "../../../../tests/support/runtime.mjs";

const root = process.cwd();
const apiDir = path.join(root, "apps/api");
const beforeRoot = process.env.HE_BEFORE_ROOT ?? "/tmp/he-before-783";
const python = path.join(apiDir, ".venv", "bin", "python");
const pnpm = "pnpm";
const ws = "/workspaces/ws-default";
const initialPassword = "issue-783-before-initial";
const password = "issue-783-before";
const secret = "issue-783-before-secret";
const shotDir = path.join(root, "reports/2026-12-04/issue-783");
let api;
let web;
let dataDir;
let apiLogs = "";
let webLogs = "";

async function cleanup() {
  await stop(web);
  await stop(api);
  if (dataDir) await rm(dataDir, { recursive: true, force: true });
}

async function currentCookie(base) {
  const response = await fetch(`${base}/api/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ username: "admin", password }),
  });
  assert.equal(response.status, 200);
  return response.headers.get("set-cookie")?.match(/refresh_token=([^;]+)/)?.[1];
}

async function bootstrapLogin(base) {
  const response = await fetch(`${base}/api/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ username: "admin", password: initialPassword }),
  });
  assert.equal(response.status, 200);
  const login = await response.json();
  const initialCookie = response.headers.get("set-cookie")?.match(/refresh_token=([^;]+)/)?.[1];
  assert.ok(initialCookie);
  const changed = await fetch(`${base}/api/auth/change-password`, {
    method: "POST",
    headers: {
      authorization: `Bearer ${login.accessToken}`,
      "content-type": "application/json",
    },
    body: JSON.stringify({ oldPassword: initialPassword, newPassword: password }),
  });
  assert.equal(changed.status, 204);
}

async function installCookie(page, cookie, base) {
  await page.session.send("Network.enable");
  await page.session.send("Network.setCookie", {
    name: "refresh_token",
    value: cookie,
    url: `${base}/api/auth`,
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

async function shot(page, name) {
  const result = await page.session.send("Page.captureScreenshot", {
    format: "png",
    captureBeyondViewport: false,
  });
  await mkdir(shotDir, { recursive: true });
  await writeFile(path.join(shotDir, `${name}.png`), Buffer.from(result.data, "base64"));
}

async function run(command, args, env) {
  const child = spawn(command, args, { cwd: root, env, stdio: ["ignore", "pipe", "pipe"] });
  let output = "";
  capture(child, (chunk) => { output += chunk; });
  const code = await new Promise((resolve) => child.once("exit", resolve));
  assert.equal(code, 0, output);
}

async function seed() {
  await run(pnpm, ["fixtures:seed"], {
    ...process.env,
    HE_ADMIN_USERNAME: "admin",
    HE_ADMIN_PASSWORD: initialPassword,
    HE_DATA_DIR: dataDir,
    HE_DB_DIALECT: "sqlite",
    HE_JWT_SECRET: secret,
    HE_PHASE: "demo",
    PYTHONPATH: apiDir,
  });
  await run(
    python,
    [path.join(root, "tests/e2e/support/issue_783_object_level_seed.py")],
    {
      ...process.env,
      HE_DATA_DIR: dataDir,
      HE_DB_DIALECT: "sqlite",
      HE_JWT_SECRET: secret,
      PYTHONPATH: `${apiDir}${path.delimiter}${root}`,
    },
  );
}

async function main() {
  dataDir = await mkdtemp(path.join(tmpdir(), "harness-issue-783-before-"));
  await seed();
  const apiPort = await availablePort();
  const webPort = await availablePort();
  const apiBase = `http://127.0.0.1:${apiPort}`;
  const beforeBase = `http://127.0.0.1:${webPort}`;
  api = spawn(process.execPath, ["scripts/run-api.mjs", "start"], {
    cwd: root,
    env: {
      ...process.env,
      HE_ADMIN_USERNAME: "admin",
      HE_ADMIN_PASSWORD: initialPassword,
      HE_DATA_DIR: dataDir,
      HE_DB_DIALECT: "sqlite",
      HE_JWT_SECRET: secret,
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
  await waitFor(`${apiBase}/api/health`, api, () => apiLogs);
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
      cwd: beforeRoot,
      env: { ...process.env, HE_API_PROXY_URL: apiBase },
      detached: process.platform !== "win32",
      stdio: ["ignore", "pipe", "pipe"],
    },
  );
  capture(web, (chunk) => { webLogs += chunk; });
  await waitFor(beforeBase, web, () => webLogs);

  const page = await createBrowserPage();
  try {
    await page.session.send("Emulation.setDeviceMetricsOverride", {
      width: 1440,
      height: 1000,
      deviceScaleFactor: 1,
      mobile: false,
    });
    await bootstrapLogin(apiBase);
    await installCookie(page, await currentCookie(apiBase), beforeBase);
    await page.session.send("Page.navigate", {
      url: `${beforeBase}${ws}/evolution/runs/run-object-level-smoke?step=attribution`,
    });
    await waitForDocument(
      page.session,
      `document.querySelectorAll("[data-step-key]").length === 7`,
      "before run detail",
    );
    await waitForDocument(
      page.session,
      `document.querySelector("[data-testid='evolution-run-detail']")?.innerText.includes("对象级 · 未归因")`,
      "before step 4",
    );
    await evaluate(
      page,
      `document.querySelector("[data-testid='evolution-run-detail']").scrollIntoView()`,
    );
    await shot(page, "before-step4-object-attribution");

    await installCookie(page, await currentCookie(apiBase), beforeBase);
    await page.session.send("Page.navigate", { url: `${beforeBase}${ws}/evolution` });
    await waitForDocument(
      page.session,
      `Boolean(document.querySelector("[data-run-id='run-object-level-smoke']"))`,
      "before run list",
    );
    await shot(page, "before-run-list-members");

    await installCookie(page, await currentCookie(apiBase), beforeBase);
    await page.session.send("Page.navigate", {
      url: `${beforeBase}${ws}/evolution/runs/run-object-level-smoke?step=clusters`,
    });
    await waitForDocument(
      page.session,
      `document.querySelector("[data-testid='evolution-run-detail']")?.innerText.includes("对象级归因簇")`,
      "before cluster",
    );
    await shot(page, "before-step5-object-cluster");
    console.log(`captured baseline screenshots in ${shotDir}`);
  } finally {
    await page.close?.();
  }
}

main()
  .catch(async (error) => {
    console.error(error);
    await cleanup();
    process.exitCode = 1;
  })
  .finally(cleanup);
