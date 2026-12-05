
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtemp, rm } from "node:fs/promises";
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
const pnpm = process.platform === "win32" ? "pnpm.cmd" : "pnpm";
const initialPassword = "issue-700-initial-password";
const replacementPassword = "issue-700-replacement-password";
const secret = "issue-700-bounded-replay-signing-secret";
const workspaceBase = "/workspaces/ws-default";
const parserVersion = 9;
let api;
let web;
let dataDir;
let baseUrl;
let apiUrl;
let apiLogs = "";
let webLogs = "";

async function cleanup() {
  await stop(web);
  await stop(api);
  if (dataDir) await rm(dataDir, { recursive: true, force: true });
}

async function loginSession() {
  const response = await fetch(`${baseUrl}/api/auth/login`, {
    method: "POST",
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
    headers: {
      authorization: `Bearer ${login.accessToken}`,
      "content-type": "application/json",
    },
    body: JSON.stringify({
      oldPassword: initialPassword,
      newPassword: replacementPassword,
    }),
  });
  assert.equal(changed.status, 204);

  const refreshed = await fetch(`${baseUrl}/api/auth/refresh`, {
    method: "POST",
    headers: { cookie: `refresh_token=${initialCookie}` },
  });
  assert.equal(refreshed.status, 200);
  const access = await refreshed.json();
  const cookie = refreshed.headers
    .get("set-cookie")
    ?.match(/refresh_token=([^;]+)/)?.[1];
  assert.ok(cookie);
  return { accessToken: access.accessToken, cookie };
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

async function staleSessionId() {
  const seeded = spawn(
    path.join(root, "apps/api/.venv/bin/python"),
    [
      "tests/e2e/support/issue_700_seed.py",
      "--data-dir",
      dataDir,
      "--parser-version",
      String(parserVersion),
    ],
    { cwd: root, stdio: ["ignore", "pipe", "pipe"] },
  );
  let output = "";
  capture(seeded, (chunk) => {
    output += chunk;
  });
  const exitCode = await new Promise((resolve) => {
    seeded.once("exit", (code) => resolve(code));
  });
  assert.equal(exitCode, 0, output);
  return output.trim();
}

before(async () => {
  dataDir = await mkdtemp(path.join(tmpdir(), "harness-issue-700-e2e-"));
  const seedEnv = {
    ...process.env,
    HE_ADMIN_PASSWORD: initialPassword,
    HE_ADMIN_USERNAME: "admin",
    HE_DATA_DIR: dataDir,
    HE_DB_DIALECT: "sqlite",
    HE_JWT_SECRET: secret,
    HE_PHASE: "demo",
  };
  const seed = spawn(pnpm, ["fixtures:seed"], {
    cwd: root,
    env: seedEnv,
    stdio: ["ignore", "pipe", "pipe"],
  });
  let seedLogs = "";
  capture(seed, (chunk) => {
    seedLogs += chunk;
  });
  const seedExit = await new Promise((resolve) => {
    seed.once("exit", (code) => resolve(code));
  });
  assert.equal(seedExit, 0, seedLogs);

  const apiPort = await availablePort();
  const webPort = await availablePort();
  apiUrl = `http://127.0.0.1:${apiPort}`;
  baseUrl = `http://127.0.0.1:${webPort}`;
  api = spawn(process.execPath, ["scripts/run-api.mjs", "start"], {
    cwd: root,
    env: {
      ...seedEnv,
      HE_DOCS_ENABLED: "false",
      HE_HOST: "127.0.0.1",
      HE_PORT: String(apiPort),
      HE_SYNC_INTERVAL_SECONDS: "0",
      HE_BAD_CASE_SYNC_INTERVAL_SECONDS: "0",
      PYTHONUNBUFFERED: "1",
    },
    detached: process.platform !== "win32",
    stdio: ["ignore", "pipe", "pipe"],
  });
  capture(api, (chunk) => {
    apiLogs += chunk;
  });
  await waitFor(`${apiUrl}/api/health`, api, () => apiLogs);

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
      env: { ...process.env, HE_API_PROXY_URL: apiUrl },
      detached: process.platform !== "win32",
      stdio: ["ignore", "pipe", "pipe"],
    },
  );
  capture(web, (chunk) => {
    webLogs += chunk;
  });
  await waitFor(baseUrl, web, () => webLogs);
});

after(cleanup);

test("issue 700 marks an old-parser Session and reports waived rows", async () => {
  const auth = await loginSession();
  const sessionId = await staleSessionId();

  const status = await fetch(`${apiUrl}/api/acquisition/status`, {
    headers: { authorization: `Bearer ${auth.accessToken}` },
  });
  const statusBody = await status.json();
  assert.equal(status.status, 200);
  assert.equal(statusBody.parserVersions["claude-code"], parserVersion);
  assert.ok(statusBody.waived >= 1, `waived=${statusBody.waived}`);

  const page = await createBrowserPage();
  try {
    const violations = browserViolations(page.session, {
      isExpectedLogEntry: () => false,
    });
    await installCookie(page, auth.cookie);
    await page.session.send("Emulation.setDeviceMetricsOverride", {
      width: 1440,
      height: 960,
      deviceScaleFactor: 1,
      mobile: false,
    });
    await page.session.send("Page.navigate", {
      url: `${baseUrl}${workspaceBase}/sessions/${encodeURIComponent(sessionId)}`,
    });
    const marker = await waitForDocument(
      page.session,
      `(() => {
        const tag = document.querySelector("[data-testid='parser-version-tag']");
        return tag ? tag.textContent.trim() : null;
      })()`,
      "old parser version marker",
    );
    assert.equal(marker, `派生口径 v${parserVersion - 1}`);

    const popover = await waitForDocument(
      page.session,
      `(() => {
        const status = document.querySelector("[data-testid='sync-status']");
        if (!status) return null;
        status.classList.add("sync-pinned");
        const row = document.querySelector("[data-testid='sync-normalization']");
        return row ? row.textContent : null;
      })()`,
      "waived counter in the sync popover",
    );
    assert.match(popover, /已豁免 [1-9][0-9]*/);
    assert.deepEqual(violations, []);
  } finally {
    await page.close();
  }
});
