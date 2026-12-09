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

// The seeded run comes from `tests/e2e/support/issue_828_attribution_failure_seed.py`
// (run-attribution-partial-smoke); it is reused here only as a real run identity
// for the lazy route chunk. If that seed renames the run, update `runId`.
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
const runId = "run-attribution-partial-smoke";
const initialPassword = "issue-854-smoke-initial";
const finalPassword = "issue-854-smoke-final";
const secret = "issue-854-smoke-signing-secret";
const staleShell = "<!doctype html><html><body>stale release shell</body></html>";

let api;
let web;
let dataDir;
let baseUrl;
let apiLogs = "";
let webLogs = "";

async function cleanup() {
  await stop(web);
  await stop(api);
  if (dataDir) {
    await rm(dataDir, { recursive: true, force: true, maxRetries: 10, retryDelay: 100 });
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
      newPassword: finalPassword,
    }),
  });
  assert.equal(changed.status, 204);
  const refreshed = await fetch(`${baseUrl}/api/auth/refresh`, {
    method: "POST",
    headers: { cookie: `refresh_token=${initialCookie}` },
  });
  assert.equal(refreshed.status, 200);
  return refreshed.headers
    .get("set-cookie")
    ?.match(/refresh_token=([^;]+)/)?.[1];
}

async function currentCookie() {
  const response = await fetch(`${baseUrl}/api/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ username: "admin", password: finalPassword }),
  });
  assert.equal(response.status, 200);
  return response.headers
    .get("set-cookie")
    ?.match(/refresh_token=([^;]+)/)?.[1];
}

async function installCookie(page, cookie) {
  await page.session.send("Network.enable");
  await page.session.send("Network.setCookie", {
    name: "refresh_token",
    value: cookie,
    url: `${baseUrl}/api/auth`,
    // Match the API's Set-Cookie path so rotation overwrites this cookie instead
    // of leaving a stale path=/ copy that replays a consumed token after reload.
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
      result.exceptionDetails.exception?.description ??
        result.exceptionDetails.text,
    );
  }
  return result.result.value;
}

async function textOf(page, selector) {
  return await evaluate(
    page,
    `document.querySelector(${JSON.stringify(selector)})?.innerText ?? ""`,
  );
}

async function waitForExpression(page, expression, label, timeout = 20_000) {
  const deadline = Date.now() + timeout;
  let lastError;
  while (Date.now() < deadline) {
    try {
      const value = await evaluate(page, expression);
      if (value) return value;
    } catch (error) {
      // A full-page reload destroys the execution context mid-poll.
      lastError = error;
    }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  throw new Error(
    `timed out waiting for ${label}${lastError ? `: ${lastError}` : ""}`,
  );
}

async function click(page, expression) {
  await evaluate(page, `(() => { const node = ${expression}; if (!node) throw new Error("click target missing"); node.click(); })()`);
}

async function openRunRow(page) {
  await click(
    page,
    `document.querySelector(${JSON.stringify(`[data-run-id='${runId}'] .run-main`)})`,
  );
}

async function clickPromptButton(page, label) {
  await click(
    page,
    `Array.from(document.querySelectorAll(".chunk-reload-prompt .el-message-box__btns button")).find((button) => button.innerText.includes(${JSON.stringify(label)}))`,
  );
}

async function goto(page, route) {
  await installCookie(page, await currentCookie());
  await page.session.send("Page.navigate", { url: `${baseUrl}${route}` });
}

async function seedRun() {
  const child = spawn(
    python,
    [path.join(root, "tests/e2e/support/issue_828_attribution_failure_seed.py")],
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
}

function isExpectedModuleLoadFailure(text) {
  // The MIME rejection is the failure this test injects; Chrome may report it
  // without the module URL attached, so match its stable text directly.
  if (/Failed to load module script:[\s\S]*MIME type of "text\/html"/i.test(text)) {
    return true;
  }
  // Everything else must point at the RunDetail module this test intercepts, so
  // an unrelated lazy chunk failure still counts as an unexpected violation.
  return (
    /RunDetail\.vue/.test(text) &&
    (/net::ERR_(FAILED|ABORTED)/i.test(text) ||
      /Failed to fetch dynamically imported module/i.test(text) ||
      /error loading dynamically imported module/i.test(text) ||
      /Importing a module script failed/i.test(text))
  );
}

function assertNoUnexpectedViolations(violations) {
  const unexpected = violations.filter(
    (violation) => !isExpectedModuleLoadFailure(violation),
  );
  assert.equal(unexpected.length, 0, unexpected.join("\n"));
}

async function assertNoGenericToast(page, context) {
  const toasts = await evaluate(
    page,
    `Array.from(document.querySelectorAll(".el-message")).map((node) => node.innerText).join("\\n")`,
  );
  assert.ok(
    !toasts.includes("操作失败，请稍后重试"),
    `generic toast must not appear ${context}: ${toasts}`,
  );
}

before(async () => {
  dataDir = await mkdtemp(path.join(tmpdir(), "harness-issue-854-e2e-"));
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
  await loginCookie();
});

after(cleanup);

test("issue #854: stale chunk html fallback offers a reload into the run detail", async () => {
  const page = await createBrowserPage();
  const violations = browserViolations(page.session, {
    isExpectedLogEntry: (entry) =>
      isExpectedModuleLoadFailure(`${entry.text} ${entry.url ?? ""}`),
  });
  const fetchFailures = [];
  let mode = "html";
  try {
    await goto(page, `${ws}/evolution`);
    await waitForDocument(
      page.session,
      `Boolean(document.querySelector("[data-run-id='${runId}'] .run-main"))`,
      "run list row",
    );
    assert.equal(await evaluate(page, "location.pathname"), `${ws}/evolution`);

    await page.session.send("Fetch.enable", {
      patterns: [
        { urlPattern: "*RunDetail.vue*", requestStage: "Request" },
      ],
    });
    page.session.on("Fetch.requestPaused", async ({ requestId }) => {
      try {
        if (mode === "html") {
          await page.session.send("Fetch.fulfillRequest", {
            requestId,
            responseCode: 200,
            responseHeaders: [{ name: "Content-Type", value: "text/html" }],
            body: Buffer.from(staleShell).toString("base64"),
          });
          return;
        }
        await page.session.send("Fetch.continueRequest", { requestId });
      } catch (error) {
        fetchFailures.push(String(error));
        await page.session
          .send("Fetch.continueRequest", { requestId })
          .catch(() => {});
      }
    });

    await openRunRow(page);
    await waitForExpression(
      page,
      `Boolean(document.querySelector(".chunk-reload-prompt"))`,
      "chunk recovery prompt",
    );

    const prompt = await textOf(page, ".chunk-reload-prompt");
    assert.match(prompt, /页面资源加载失败/);
    assert.match(prompt, /可能是页面版本已更新或网络中断/);
    assert.match(prompt, /刷新后将继续访问目标页面/);
    assert.match(prompt, /取消/);
    assert.match(prompt, /刷新页面/);

    await assertNoGenericToast(page, "for a chunk failure");
    assert.equal(await evaluate(page, "location.pathname"), `${ws}/evolution`);
    mode = "continue";
    await clickPromptButton(page, "刷新页面");

    const targetPath = `${ws}/evolution/runs/${runId}`;
    await waitForExpression(
      page,
      `location.pathname === ${JSON.stringify(targetPath)}`,
      "run detail URL after reload",
    );
    await waitForExpression(
      page,
      `Boolean(document.querySelector("[data-testid='evolution-run-detail'] h1"))`,
      "run detail heading after reload",
    );
    const detail = await textOf(page, "[data-testid='evolution-run-detail']");
    assert.match(detail, new RegExp(runId));
    assert.match(detail, /2 个对象/);
    await waitForDocument(
      page.session,
      `document.querySelectorAll("[data-step-key]").length === 7`,
      "run detail steps after reload",
    );

    assert.equal(fetchFailures.length, 0, fetchFailures.join("\n"));
    assertNoUnexpectedViolations(violations);
  } finally {
    await page.close?.();
  }
});

test("issue #854: aborted chunk load prompts again after cancel without leaving the list", async () => {
  const page = await createBrowserPage();
  const violations = browserViolations(page.session, {
    isExpectedLogEntry: (entry) =>
      isExpectedModuleLoadFailure(`${entry.text} ${entry.url ?? ""}`),
  });
  const fetchFailures = [];
  try {
    await goto(page, `${ws}/evolution`);
    await waitForDocument(
      page.session,
      `Boolean(document.querySelector("[data-run-id='${runId}'] .run-main"))`,
      "run list row",
    );

    await page.session.send("Fetch.enable", {
      patterns: [
        { urlPattern: "*RunDetail.vue*", requestStage: "Request" },
      ],
    });
    page.session.on("Fetch.requestPaused", async ({ requestId }) => {
      try {
        await page.session.send("Fetch.failRequest", {
          requestId,
          errorReason: "Aborted",
        });
      } catch (error) {
        fetchFailures.push(String(error));
        await page.session
          .send("Fetch.continueRequest", { requestId })
          .catch(() => {});
      }
    });

    await openRunRow(page);
    await waitForExpression(
      page,
      `Boolean(document.querySelector(".chunk-reload-prompt"))`,
      "first chunk recovery prompt",
    );
    assert.equal(await evaluate(page, "location.pathname"), `${ws}/evolution`);

    const firstPrompt = await textOf(page, ".chunk-reload-prompt");
    assert.match(firstPrompt, /页面资源加载失败/);
    // Check immediately while the first failure is fresh, not only after the
    // second click, so a generic toast that auto-dismisses is still caught.
    await assertNoGenericToast(page, "after the first chunk prompt");

    await clickPromptButton(page, "取消");
    await waitForExpression(
      page,
      `!document.querySelector(".chunk-reload-prompt")`,
      "prompt dismissed after cancel",
    );
    assert.equal(await evaluate(page, "location.pathname"), `${ws}/evolution`);

    await openRunRow(page);
    await waitForExpression(
      page,
      `Boolean(document.querySelector(".chunk-reload-prompt"))`,
      "second chunk recovery prompt after cancel",
    );
    assert.equal(await evaluate(page, "location.pathname"), `${ws}/evolution`);
    const secondPrompt = await textOf(page, ".chunk-reload-prompt");
    assert.match(secondPrompt, /页面资源加载失败/);

    await assertNoGenericToast(page, "after the second chunk prompt");

    assert.equal(fetchFailures.length, 0, fetchFailures.join("\n"));
    assertNoUnexpectedViolations(violations);
  } finally {
    await page.close?.();
  }
});
