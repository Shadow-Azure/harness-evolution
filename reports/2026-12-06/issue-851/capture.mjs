#!/usr/bin/env node
// Smoke evidence capture for issue #851 (cookie-stub unified sign-in).
//
// Boots the API in cookie-stub mode plus the Vite dev server, drives a real
// headless Chrome through the whole redirect chain, and writes one screenshot
// per step plus a small JSON of the observed facts. Run from the repo root:
//
//   node reports/2026-12-06/issue-851/capture.mjs
//
// PNGs are gitignored globally on purpose; add them with `git add -f`.

import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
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
} from "../../../tests/support/runtime.mjs";

const root = process.cwd();
const here = path.dirname(new URL(import.meta.url).pathname);
const shotsDir = path.join(here, "screenshots");
const pnpm = process.platform === "win32" ? "pnpm.cmd" : "pnpm";
const windowsShell = process.platform === "win32";
const adminSubject = "A001";
const protectedPath = "/workspaces/ws-default/sessions";
const facts = { steps: [] };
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

for (const [signal, exitCode] of [
  ["SIGINT", 130],
  ["SIGTERM", 143],
]) {
  process.once(signal, () => {
    void cleanup().finally(() => process.exit(exitCode));
  });
}

async function screenshot(page, name) {
  const { data } = await page.session.send("Page.captureScreenshot", { format: "png" });
  const file = path.join(shotsDir, name);
  await writeFile(file, Buffer.from(data, "base64"));
  console.log(`captured ${path.relative(root, file)}`);
  return path.relative(root, file);
}

try {
  await mkdir(shotsDir, { recursive: true });
  const dataRoot = process.platform === "win32" ? root : tmpdir();
  dataDir = await mkdtemp(path.join(dataRoot, "harness-issue-851-smoke-"));
  const apiPort = await availablePort();
  const webPort = await availablePort();
  baseUrl = `http://127.0.0.1:${webPort}`;
  const runtimeEnv = {
    ...process.env,
    HE_AUTH_ADMIN_SUBJECT: adminSubject,
    HE_AUTH_PROVIDER: "cookie-stub",
    HE_DATA_DIR: dataDir,
    HE_DB_DIALECT: "sqlite",
    HE_JWT_SECRET: "issue-851-smoke-signing-secret-with-sufficient-length",
    HE_PHASE: "demo",
  };

  const seed = spawnSync(pnpm, ["fixtures:seed"], {
    cwd: root,
    env: { ...runtimeEnv, HE_FIXTURE_MANIFEST: "fixtures/m1-shell.json" },
    encoding: "utf8",
    shell: windowsShell,
  });
  assert.equal(seed.status, 0, seed.stderr || seed.stdout);

  api = spawn(process.execPath, ["scripts/run-api.mjs", "start"], {
    cwd: root,
    env: {
      ...runtimeEnv,
      HE_HOST: "127.0.0.1",
      HE_LOGIN_RATE_LIMIT: "100",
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
      shell: windowsShell,
    },
  );
  capture(web, (chunk) => {
    webLogs += chunk;
  });
  await waitFor(baseUrl, web, () => webLogs);

  const config = await (await fetch(`${baseUrl}/api/app-config`)).json();
  const anonymous = await fetch(`${baseUrl}/api/auth/session`);
  const localLogin = await fetch(`${baseUrl}/api/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ username: "admin", password: "any-password" }),
  });
  facts.api = {
    authMode: config.authMode,
    anonymousSession: { status: anonymous.status, code: (await anonymous.json()).error.code },
    localPasswordLogin: {
      status: localLogin.status,
      code: (await localLogin.json()).error.code,
    },
  };

  const page = await createBrowserPage();
  try {
    await page.session.send("Network.enable");
    await page.session.send("Emulation.setDeviceMetricsOverride", {
      width: 1408,
      height: 900,
      deviceScaleFactor: 1,
      mobile: false,
    });

    // Step 1: an unauthenticated visit lands on the built-in stub login page.
    await page.session.send("Page.navigate", { url: `${baseUrl}${protectedPath}` });
    const stub = await waitForDocument(
      page.session,
      `(() => {
        const form = document.querySelector("[data-testid='stub-login-form']");
        if (!form) return null;
        return { path: location.pathname + location.search };
      })()`,
      "stub login form",
    );
    facts.steps.push({
      step: 1,
      file: await screenshot(page, "01-stub-login-page.png"),
      url: stub.path,
      expected: `/api/auth/stub-login?redirect=${encodeURIComponent(protectedPath)}`,
    });

    // Step 2: entering the administrator employee number returns to the page.
    await page.session.send("Runtime.evaluate", {
      expression: `(() => {
        const input = document.querySelector("[data-testid='stub-login-subject']");
        input.value = ${JSON.stringify(adminSubject)};
        document.querySelector("[data-testid='stub-login-form']").submit();
        return true;
      })()`,
      returnByValue: true,
    });
    const shell = await waitForDocument(
      page.session,
      `(() => {
        const summary = document.querySelector(".topbar .user-menu summary");
        if (!summary) return null;
        return {
          path: location.pathname,
          user: summary.textContent.trim(),
          logout: document.querySelector("[data-testid='logout']") !== null,
        };
      })()`,
      "authenticated shell",
    );
    facts.steps.push({
      step: 2,
      file: await screenshot(page, "02-after-return-shell.png"),
      ...shell,
      expected: { path: protectedPath, user: adminSubject, logout: false },
    });

    // Step 3: the user menu shows the provisioned administrator without logout.
    await page.session.send("Runtime.evaluate", {
      expression: `(() => {
        const menu = document.querySelector(".topbar .user-menu");
        menu.open = true;
        return menu.open;
      })()`,
      returnByValue: true,
    });
    const menu = await waitForDocument(
      page.session,
      `(() => {
        const menu = document.querySelector(".topbar .user-menu");
        if (!menu?.open) return null;
        return {
          identity: menu.querySelector(".user-identity")?.textContent.trim(),
          buttons: [...menu.querySelectorAll("button")].map((b) => b.textContent.trim()),
        };
      })()`,
      "open user menu",
    );
    facts.steps.push({
      step: 3,
      file: await screenshot(page, "03-user-menu-no-logout.png"),
      ...menu,
      expected: { logoutButton: false },
    });
  } finally {
    await page.close();
  }

  await writeFile(path.join(here, "report-data.json"), `${JSON.stringify(facts, null, 2)}\n`);
  console.log(`wrote ${path.relative(root, path.join(here, "report-data.json"))}`);
} finally {
  await cleanup();
}
