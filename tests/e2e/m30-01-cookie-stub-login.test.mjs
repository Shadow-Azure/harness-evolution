import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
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

/**
 * m30-01: a cookie-stub deployment signs in through a redirect.
 *
 * Without a session cookie the SPA is sent to the built-in stub login page;
 * entering the configured administrator employee number issues the cookie,
 * returns to the requested page, provisions the user on first sight, and the
 * shell renders without the local logout entry.
 */

const root = process.cwd();
const pnpm = process.platform === "win32" ? "pnpm.cmd" : "pnpm";
const windowsShell = process.platform === "win32";
const secret = "m30-01-cookie-stub-login-signing-secret-with-sufficient-length";
const adminSubject = "A001";
const protectedPath = "/workspaces/ws-default/sessions";
const expectedLogEntry = (entry) =>
  entry.source === "network" &&
  /status of 401/.test(entry.text) &&
  entry.url?.endsWith("/api/auth/session");
let api;
let web;
let dataDir;
let baseUrl;
let apiLogs = "";
let webLogs = "";
let cleanupPromise;

async function cleanupRuntime() {
  cleanupPromise ??= (async () => {
    await stop(web);
    await stop(api);
    if (dataDir) await rm(dataDir, { recursive: true, force: true });
  })();
  await cleanupPromise;
}

for (const [signal, exitCode] of [
  ["SIGINT", 130],
  ["SIGTERM", 143],
]) {
  process.once(signal, () => {
    void cleanupRuntime().finally(() => process.exit(exitCode));
  });
}

before(async () => {
  try {
    const dataRoot = process.platform === "win32" ? root : tmpdir();
    dataDir = await mkdtemp(path.join(dataRoot, "harness-m30-01-e2e-"));
    const apiPort = await availablePort();
    const webPort = await availablePort();
    baseUrl = `http://127.0.0.1:${webPort}`;
    const runtimeEnv = {
      ...process.env,
      HE_AUTH_ADMIN_SUBJECT: adminSubject,
      HE_AUTH_PROVIDER: "cookie-stub",
      HE_DATA_DIR: dataDir,
      HE_DB_DIALECT: "sqlite",
      HE_JWT_SECRET: secret,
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
        HE_DOCS_ENABLED: "false",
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
  } catch (error) {
    await cleanupRuntime();
    throw error;
  }
});

after(cleanupRuntime);

test("m30-01 cookie-stub advertises cookie mode and rejects a missing session cookie", async () => {
  const config = await fetch(`${baseUrl}/api/app-config`);
  assert.equal(config.status, 200);
  assert.equal((await config.json()).authMode, "cookie");

  const session = await fetch(`${baseUrl}/api/auth/session`);
  assert.equal(session.status, 401);
  assert.equal((await session.json()).error.code, "AUTH_REQUIRED");
});

test("m30-01 cookie-stub closes local password login on a cookie deployment", async () => {
  const login = await fetch(`${baseUrl}/api/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ username: "admin", password: "any-password" }),
  });
  assert.equal(login.status, 403);
  assert.equal((await login.json()).error.code, "AUTH_LOCAL_LOGIN_DISABLED");
});

test("m30-01 cookie-stub redirects an unauthenticated visit to the stub login and back", async () => {
  const page = await createBrowserPage();
  try {
    const violations = browserViolations(page.session, {
      isExpectedLogEntry: expectedLogEntry,
    });
    await page.session.send("Network.enable");
    await page.session.send("Emulation.setDeviceMetricsOverride", {
      width: 1408,
      height: 900,
      deviceScaleFactor: 1,
      mobile: false,
    });
    await page.session.send("Page.navigate", {
      url: `${baseUrl}${protectedPath}`,
    });

    // The SPA sends the browser to the API login entry, which redirects to the stub page.
    await waitForDocument(
      page.session,
      `(() => {
        const form = document.querySelector("[data-testid='stub-login-form']");
        if (!form) return null;
        return {
          path: location.pathname + location.search,
          redirect: form.querySelector("[name='redirect']")?.value,
        };
      })()`,
      "stub login form",
    ).then((stub) => {
      assert.equal(stub.path, `/api/auth/stub-login?redirect=${encodeURIComponent(protectedPath)}`);
      assert.equal(stub.redirect, protectedPath);
    });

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
        const topbar = document.querySelector(".topbar");
        const summary = topbar?.querySelector(".user-menu summary");
        if (!summary) return null;
        return {
          path: location.pathname,
          user: summary.textContent.trim(),
          logout: document.querySelector("[data-testid='logout']") !== null,
          cookieName: "he_session",
        };
      })()`,
      "authenticated shell after stub login",
    );

    assert.equal(shell.path, protectedPath);
    assert.equal(shell.user, adminSubject);
    assert.equal(shell.logout, false);

    // The issued cookie authenticates API requests from the page's origin.
    const session = await fetch(`${baseUrl}/api/auth/session`, {
      headers: {
        cookie: await page.session
          .send("Network.getCookies", { urls: [`${baseUrl}/api/auth/session`] })
          .then((result) => result.cookies.map((cookie) => `${cookie.name}=${cookie.value}`).join("; ")),
      },
    });
    assert.equal(session.status, 200);
    const payload = await session.json();
    assert.equal(payload.user.username, adminSubject);
    assert.equal(payload.user.role, "admin");
    assert.deepEqual(violations, []);
  } finally {
    await page.close();
  }
});
