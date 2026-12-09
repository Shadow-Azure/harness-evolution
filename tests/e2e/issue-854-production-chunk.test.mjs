import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createServer, request as httpRequest } from "node:http";
import { existsSync, readFileSync, statSync } from "node:fs";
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

// The production failure path differs from the Vite dev E2E: hashed chunks go
// through Vite's `__vitePreload`, which dispatches `vite:preloadError`. This
// test builds `apps/web/dist`, serves it like nginx (`try_files` fallback), and
// intercepts the real `assets/RunDetail-<hash>.js` request.
//
// The seeded run comes from `tests/e2e/support/issue_828_attribution_failure_seed.py`
// (run-attribution-partial-smoke); it is reused here only as a real run identity
// for the lazy route chunk. If that seed renames the run, update `runId`.
const root = process.cwd();
const apiDir = path.join(root, "apps/api");
const distDir = path.join(root, "apps/web/dist");
const python = path.join(
  apiDir,
  ".venv",
  process.platform === "win32" ? "Scripts" : "bin",
  process.platform === "win32" ? "python.exe" : "python",
);
const pnpm = process.platform === "win32" ? "pnpm.cmd" : "pnpm";
const ws = "/workspaces/ws-default";
const runId = "run-attribution-partial-smoke";
const initialPassword = "issue-854-production-initial";
const finalPassword = "issue-854-production-final";
const secret = "issue-854-production-signing-secret";
const staleShell =
  "<!doctype html><html><body>stale release shell</body></html>";
const chunkPattern = "*RunDetail-*.js*";
const mimeTypes = {
  ".css": "text/css",
  ".html": "text/html",
  ".js": "text/javascript",
  ".json": "application/json",
  ".png": "image/png",
  ".svg": "image/svg+xml",
  ".woff2": "font/woff2",
};

let api;
let server;
let dataDir;
let baseUrl;
let cookie;
let apiLogs = "";

async function cleanup() {
  if (server) {
    server.closeAllConnections?.();
    await new Promise((resolve) => server.close(resolve));
  }
  await stop(api);
  if (dataDir) {
    await rm(dataDir, {
      recursive: true,
      force: true,
      maxRetries: 10,
      retryDelay: 100,
    });
  }
}

async function run(command, args, env) {
  const child = spawn(command, args, {
    cwd: root,
    env,
    stdio: ["ignore", "pipe", "pipe"],
    // Windows: Node refuses to spawn .cmd shims without a shell (EINVAL).
    shell: process.platform === "win32",
  });
  let output = "";
  capture(child, (chunk) => {
    output += chunk;
  });
  const code = await new Promise((resolve) => child.once("exit", resolve));
  assert.equal(code, 0, `${command} ${args.join(" ")} failed:\n${output}`);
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

async function seedRun(env) {
  const child = spawn(
    python,
    [path.join(root, "tests/e2e/support/issue_828_attribution_failure_seed.py")],
    {
      cwd: root,
      env: {
        ...env,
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

function startStaticServer(apiPort) {
  return createServer((request, response) => {
    const url = request.url ?? "/";
    if (url.startsWith("/api/")) {
      const proxy = httpRequest(
        {
          hostname: "127.0.0.1",
          port: apiPort,
          path: url,
          method: request.method,
          headers: request.headers,
        },
        (upstream) => {
          try {
            response.writeHead(upstream.statusCode || 502, upstream.headers);
          } catch {
            // Teardown race: the browser or the API vanished mid-request.
            upstream.destroy();
            proxy.destroy();
            return;
          }
          upstream.pipe(response);
        },
      );
      proxy.on("error", () => {
        // The upstream or the client can vanish mid-flight during teardown
        // (page closed, API tree killed); headers may already be on the wire.
        if (response.headersSent) response.destroy();
        else {
          response.writeHead(502);
          response.end("proxy error");
        }
      });
      response.on("error", () => proxy.destroy());
      request.pipe(proxy);
      return;
    }
    const clean = url.split("?")[0];
    let file = path.join(distDir, clean === "/" ? "index.html" : clean);
    // Mirror nginx's `try_files $uri $uri/ /index.html`: an old hashed chunk is
    // served the current shell with `text/html`, which the browser rejects as a
    // module script.
    if (!existsSync(file) || !statSync(file).isFile()) {
      file = path.join(distDir, "index.html");
    }
    response.writeHead(200, {
      "content-type":
        mimeTypes[path.extname(file)] ?? "application/octet-stream",
    });
    response.end(readFileSync(file));
  });
}

async function installCookie(page) {
  await page.session.send("Network.enable");
  await page.session.send("Network.setCookie", {
    name: "refresh_token",
    value: cookie,
    url: `${baseUrl}/api/auth`,
    // Match the API's Set-Cookie path so rotation overwrites this cookie
    // instead of leaving a stale path=/ copy that replays a consumed token.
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
  await evaluate(
    page,
    `(() => { const node = ${expression}; if (!node) throw new Error("click target missing"); node.click(); })()`,
  );
}

/**
 * Only the module/MIME failure this test injects may reach the console. Keep
 * the generic import patterns tied to the intercepted hashed chunk so another
 * lazy chunk failing during the run still fails the test.
 * @param {string} text Console text, optionally suffixed with its source URL.
 * @returns {boolean} Whether the entry is this test's expected failure.
 */
function isExpectedChunkFailure(text) {
  if (
    /Failed to load module script:[\s\S]*MIME type of "text\/html"/i.test(text)
  ) {
    return true;
  }
  return (
    /RunDetail-[\w-]+\.js/.test(text) &&
    (/net::ERR_(FAILED|ABORTED)/i.test(text) ||
      /Failed to fetch dynamically imported module/i.test(text) ||
      /error loading dynamically imported module/i.test(text) ||
      /Importing a module script failed/i.test(text))
  );
}

function assertNoUnexpectedViolations(violations) {
  const unexpected = violations.filter(
    (violation) => !isExpectedChunkFailure(violation),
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
  dataDir = await mkdtemp(path.join(tmpdir(), "harness-issue-854-production-"));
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
  await run(pnpm, ["fixtures:seed"], env);
  await seedRun(env);
  await run(
    pnpm,
    ["--filter", "@harness/web", "build"],
    process.env,
  );
  assert.ok(existsSync(path.join(distDir, "index.html")), "web build output");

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
  server = startStaticServer(apiPort);
  await new Promise((resolve) =>
    server.listen(webPort, "127.0.0.1", resolve),
  );
  await waitFor(baseUrl, api, () => apiLogs);
  cookie = await loginCookie();
  assert.ok(cookie);
});

after(cleanup);

test("production-chunk: stale hashed chunk offers a reload into the run detail", async () => {
  const page = await createBrowserPage();
  const violations = browserViolations(page.session, {
    isExpectedLogEntry: (entry) =>
      isExpectedChunkFailure(`${entry.text} ${entry.url ?? ""}`),
  });
  const fetchFailures = [];
  const pausedRequests = [];
  let failChunkRequests = true;
  try {
    await installCookie(page);
    await page.session.send("Page.navigate", {
      url: `${baseUrl}${ws}/evolution`,
    });
    await waitForDocument(
      page.session,
      `Boolean(document.querySelector("[data-run-id='${runId}'] .run-main"))`,
      "run list row",
    );
    assert.equal(await evaluate(page, "location.pathname"), `${ws}/evolution`);

    await page.session.send("Fetch.enable", {
      patterns: [{ urlPattern: chunkPattern, requestStage: "Request" }],
    });
    page.session.on("Fetch.requestPaused", async ({ requestId, request }) => {
      pausedRequests.push(`${request?.url ?? "?"} ${request?.method ?? "?"}`);
      try {
        if (failChunkRequests) {
          await page.session.send("Fetch.fulfillRequest", {
            requestId,
            responseCode: 200,
            responseHeaders: [{ name: "Content-Type", value: "text/html" }],
            body: Buffer.from(staleShell).toString("base64"),
          });
          return;
        }
        // Keep the interception enabled after the first failure: the full-page
        // reload requests the same chunk, and it must load normally.
        await page.session.send("Fetch.continueRequest", { requestId });
      } catch (error) {
        fetchFailures.push(String(error));
        await page.session
          .send("Fetch.continueRequest", { requestId })
          .catch(() => {});
      }
    });

    await click(
      page,
      `document.querySelector(${JSON.stringify(`[data-run-id='${runId}'] .run-main`)})`,
    );
    try {
      await waitForExpression(
        page,
        `Boolean(document.querySelector(".chunk-reload-prompt"))`,
        "chunk recovery prompt",
      );
    } catch (error) {
      const diag = await evaluate(page, `JSON.stringify({ href: location.href, body: document.body.innerText.slice(0, 800), messages: [...document.querySelectorAll('.el-message')].map((n) => n.innerText), prompt: Boolean(document.querySelector('.chunk-reload-prompt')), scripts: [...document.scripts].map((s) => s.src), links: [...document.querySelectorAll('link[rel=modulepreload]')].map((l) => l.href) })`);
      console.error('PROD_DIAG', diag, JSON.stringify({ pausedRequests, violations, fetchFailures }));
      throw error;
    }

    const prompt = await textOf(page, ".chunk-reload-prompt");
    assert.match(prompt, /页面资源加载失败/);
    // The browser may retry the failed module; keep failing every request
    // until the prompt is shown, then allow the confirmed reload to load.
    failChunkRequests = false;
    assert.match(prompt, /可能是页面版本已更新或网络中断/);
    assert.match(prompt, /刷新页面/);

    await assertNoGenericToast(page, "for a production chunk failure");
    assert.equal(await evaluate(page, "location.pathname"), `${ws}/evolution`);

    await click(
      page,
      `Array.from(document.querySelectorAll(".chunk-reload-prompt .el-message-box__btns button")).find((button) => button.innerText.includes("刷新页面"))`,
    );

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
