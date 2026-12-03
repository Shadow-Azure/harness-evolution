import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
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
const captureDir = process.env.HE_723_CAPTURE_DIR;
const variant = process.env.HE_723_VARIANT === "before" ? "before" : "after";
const secret = "issue-723-candidate-labels-signing-secret";
const initialPassword = "issue-723-candidate-labels-initial";
const adminPassword = "issue-723-candidate-labels-password";
const targetId = "30000000-0000-4000-8000-000000000001";
const apiLogs = { value: "" };
const webLogs = { value: "" };
let api;
let web;
let dataDir;
let baseUrl;
let apiPort;

async function cleanupRuntime() {
  await stop(web);
  await stop(api);
  if (dataDir) await rm(dataDir, { recursive: true, force: true });
}

for (const [signal, exitCode] of [
  ["SIGINT", 130],
  ["SIGTERM", 143],
]) {
  process.once(signal, () => {
    void cleanupRuntime().finally(() => process.exit(exitCode));
  });
}

async function login(password = adminPassword) {
  const response = await fetch(`${baseUrl}/api/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ username: "admin", password }),
  });
  const failure = response.status === 200 ? "" : await response.text();
  assert.equal(response.status, 200, failure);
  const body = await response.json();
  const cookie = response.headers
    .get("set-cookie")
    ?.match(/refresh_token=([^;]+)/)?.[1];
  assert.ok(cookie, "login must set a refresh cookie");
  return { body, cookie };
}

async function changePassword(token, oldPassword, nextPassword) {
  const response = await fetch(`${baseUrl}/api/auth/change-password`, {
    method: "POST",
    headers: {
      authorization: `Bearer ${token}`,
      "content-type": "application/json",
    },
    body: JSON.stringify({ oldPassword, newPassword: nextPassword }),
  });
  assert.equal(response.status, 204, response.status === 204 ? "" : await response.text());
}

async function installBrowser(page, cookie, size = { width: 1408, height: 900 }) {
  await page.session.send("Network.enable");
  await page.session.send("Network.setCookie", {
    name: "refresh_token",
    value: cookie,
    url: `${baseUrl}/api/auth`,
    path: "/api/auth",
    httpOnly: true,
    sameSite: "Strict",
  });
  await page.session.send("Emulation.setDeviceMetricsOverride", {
    ...size,
    deviceScaleFactor: 2,
    mobile: false,
  });
}

async function nextFrame(page) {
  await page.session.send("Runtime.evaluate", {
    expression:
      "new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)))",
    awaitPromise: true,
  });
}

async function captureScreenshot(page, name) {
  if (!captureDir) return;
  await new Promise((resolve) => setTimeout(resolve, 600));
  await mkdir(captureDir, { recursive: true });
  const { data } = await page.session.send("Page.captureScreenshot", {
    format: "png",
    captureBeyondViewport: false,
  });
  await writeFile(path.join(captureDir, name), Buffer.from(data, "base64"));
}

async function evaluate(page, expression) {
  return await page.session
    .send("Runtime.evaluate", {
      expression,
      awaitPromise: true,
      returnByValue: true,
    })
    .then((result) => result.result.value);
}

async function openRulesDialog(page) {
  await page.session.send("Page.navigate", {
    url: `${baseUrl}/workspaces/ws-default/overview?tab=targets&range=custom&from=2026-10-01&to=2026-11-30`,
  });
  await waitForDocument(
    page.session,
    `Boolean(document.querySelector("[data-testid='ov-target-stats']"))`,
    "target overview header",
  );
  await waitForDocument(
    page.session,
    `Boolean(document.querySelector("[data-testid='ov-target-side-rules-${targetId}']"))`,
    "target rules entry",
  );
  await evaluate(
    page,
    `document.querySelector("[data-testid='ov-target-side-rules-${targetId}']").click()`,
  );
  return await waitForDocument(
    page.session,
    `Boolean(document.querySelector(".candidate-layout .label-trigger, .candidate-layout .filters"))`,
    "candidate rules dialog",
  );
}

async function clickLabel(page, label) {
  await evaluate(
    page,
    `(() => {
      const option = [...document.querySelectorAll(".label-opt")].find((element) =>
        element.textContent.trim().startsWith(${JSON.stringify(label)}));
      if (!option) return false;
      option.querySelector("input").click();
      return true;
    })()`,
  );
}

before(async () => {
  dataDir = await mkdtemp(path.join(tmpdir(), "harness-issue-723-e2e-"));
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
  const seed = spawnSync(pnpm, ["fixtures:seed"], {
    cwd: root,
    env,
    encoding: "utf8",
  });
  assert.equal(seed.status, 0, seed.stderr || seed.stdout);
  const labelSeed = spawnSync(
    python,
    [
      path.join(root, "tests/e2e/support/issue_723_candidate_labels_seed.py"),
      "--data-dir",
      dataDir,
    ],
    { cwd: root, env, encoding: "utf8" },
  );
  assert.equal(labelSeed.status, 0, labelSeed.stderr || labelSeed.stdout);

  apiPort = await availablePort();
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
    apiLogs.value += chunk;
  });
  await waitFor(`http://127.0.0.1:${apiPort}/api/health`, api, () => apiLogs.value);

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
    },
  );
  capture(web, (chunk) => {
    webLogs.value += chunk;
  });
  await waitFor(baseUrl, web, () => webLogs.value);
  const first = await login(initialPassword);
  await changePassword(first.body.accessToken, initialPassword, adminPassword);
});

after(cleanupRuntime);

test("候选规则来源标签下拉多选与预览跟随", async () => {
  const page = await createBrowserPage();
  try {
    const violations = browserViolations(page.session, {
      isExpectedLogEntry: (entry) =>
        entry.text.includes("Download the Vue Devtools extension") ||
        entry.text.includes("Failed to load resource"),
    });
    const admin = await login();
    await installBrowser(page, admin.cookie);
    await openRulesDialog(page);
    await waitForDocument(
      page.session,
      `(() => {
        const dialog = document.querySelector(".candidate-layout");
        if (!dialog) return null;
        return { text: dialog.textContent };
      })()`,
      "candidate rules content",
    );
    if (variant === "before") {
      await waitForDocument(page.session, `document.body.textContent.includes("显示 10 / 10 条上报")`, "original preview");
      await captureScreenshot(page, "before-01-dialog-all.png");
      return;
    }
    const list = ".candidate-layout [data-testid='ov-case-list']";
    const total = `document.querySelector("${list} [data-testid='ov-pager'] .info")?.textContent.trim().split(" · ")[0]`;
    const clickFilter = async (group, label) => {
      const clicked = await evaluate(page, `(() => {
        const buttons = [...document.querySelectorAll('.candidate-reports [aria-label="${group}"] button')];
        const button = buttons.find(el => el.firstChild.textContent.trim() === ${JSON.stringify(label)});
        button?.click();
        return !!button;
      })()`);
      assert.equal(clicked, true, `missing ${group} option ${label}`);
    };
    const overview = await fetch(`${baseUrl}/api/workspaces/ws-default/bad-cases?allTime=true`, {
      headers: { authorization: `Bearer ${admin.body.accessToken}` },
    });
    assert.equal(overview.status, 200);
    const workspace = await overview.json();
    assert.ok(workspace.total > 10);
    await waitForDocument(page.session, `${total} === "共 ${workspace.total} 条"`, "all workspace reports");
    assert.deepEqual(await evaluate(page, `[...document.querySelectorAll("${list} tbody :is(.idlink,.id-plain)")].map(el => el.textContent.trim())`),
      workspace.items.map(item => item.badCaseId));
    assert.equal(await evaluate(page, `document.querySelectorAll("${list} th").length`), 9);
    assert.equal(await evaluate(page, `!!document.querySelector("${list} .list-head")`), false);
    await nextFrame(page);
    await captureScreenshot(page, `${variant}-01-dialog-all.png`);
    await evaluate(page, `document.querySelector(".candidate-layout .types button").click()`);
    await waitForDocument(page.session, `${total} === "共 10 条"`, "reports from this rule");
    await evaluate(page, `document.querySelector("${list} [data-testid='ov-page-next']").click()`);
    await waitForDocument(page.session, `document.querySelectorAll("${list} tbody tr").length === 2`, "second source page");

    await clickFilter("类型", "self");
    await waitForDocument(page.session, `${total} === "共 5 条"`, "self across all pages");
    await clickFilter("标签", "review");
    await waitForDocument(page.session, `${total} === "共 1 条" && !!document.querySelector("${list} [data-testid='ov-case-link-badcase-issue-723-00']")`, "self and review");
    await clickFilter("标签", "tool-use");
    await waitForDocument(page.session, `${total} === "共 2 条" && !!document.querySelector("${list} [data-testid='ov-case-link-badcase-issue-723-02']")`, "union of two preview labels");
    await clickFilter("类型", "discovery");
    await waitForDocument(page.session, `${total} === "共 2 条" && !!document.querySelector("${list} [data-testid='ov-case-link-badcase-issue-723-03']")`, "type intersects the two labels");
    await clickFilter("标签", "全部");
    await waitForDocument(page.session, `${total} === "共 5 条"`, "all discovery labels");
    await clickFilter("标签", "无标签");
    await waitForDocument(page.session, `${total} === "共 1 条" && !!document.querySelector("${list} [data-testid='ov-case-link-badcase-issue-723-09']")`, "unlabelled discovery");
    await clickFilter("类型", "self");
    await waitForDocument(page.session, `!!document.querySelector("${list} [data-testid='ov-case-empty']")`, "no unlabelled self report");
    await clickFilter("标签", "全部");
    await clickFilter("类型", "全部");
    await waitForDocument(page.session, `${total} === "共 10 条"`, "entire source restored");

    assert.equal(
      await evaluate(
        page,
        `document.querySelector(".label-trigger").textContent.includes("全部标签")`,
      ),
      true,
    );
    await evaluate(page, `document.querySelector(".label-trigger").click()`);
    await waitForDocument(
      page.session,
      `document.querySelectorAll(".label-opt").length === 8`,
      "eight label options",
    );
    assert.deepEqual(
      await evaluate(
        page,
        `[...document.querySelectorAll(".label-count")].map((element) => element.textContent.trim())`,
      ),
      ["1 条", "1 条", "2 条", "1 条", "1 条", "2 条", "1 条", "1 条"],
    );
    await captureScreenshot(page, `${variant}-02-dialog-labels-open.png`);

    await clickLabel(page, "review");
    await waitForDocument(
      page.session,
      `document.querySelector(".label-trigger").textContent.includes("已选 7 个标签")`,
      "seven selected labels",
    );
    await waitForDocument(
      page.session,
      `${total} === "共 8 条" && document.querySelectorAll("${list} tbody tr").length === 8`,
      "filtered report count",
    );
    await nextFrame(page);
    await captureScreenshot(page, `${variant}-03-dialog-subset.png`);

    await evaluate(
      page,
      `[...document.querySelectorAll(".label-actions .link")].at(-1).click()`,
    );
    await waitForDocument(
      page.session,
      `document.querySelector(".label-trigger").textContent.includes("未选择标签")`,
      "cleared label selection",
    );
    await waitForDocument(
      page.session,
      `Boolean(document.querySelector(".candidate-layout .label-error")) &&
        document.body.textContent.includes("至少选择一个标签")`,
      "at-least-one validation",
    );
    await evaluate(page, `document.querySelector(".label-trigger").click()`);
    await waitForDocument(
      page.session,
      `!document.querySelector(".label-menu")`,
      "label menu closes",
    );
    await nextFrame(page);
    await captureScreenshot(page, `${variant}-04-dialog-empty.png`);
    assert.equal(
      await evaluate(
        page,
        `[...document.querySelectorAll("button")].some((button) =>
          button.textContent.includes("保存候选规则") && button.disabled)`,
      ),
      true,
    );

    await evaluate(page, `document.querySelector(".label-trigger").click()`);
    await waitForDocument(
      page.session,
      `Boolean(document.querySelector(".label-menu .search"))`,
      "reopen label menu",
    );
    await evaluate(page, `document.querySelector(".label-menu .search").value = "re"`);
    await evaluate(
      page,
      `document.querySelector(".label-menu .search").dispatchEvent(new Event("input", { bubbles: true }))`,
    );
    await waitForDocument(
      page.session,
      `document.querySelectorAll(".label-opt").length === 1`,
      "search filters labels",
    );
    await evaluate(page, `document.querySelector(".label-menu .search").value = ""`);
    await evaluate(
      page,
      `document.querySelector(".label-menu .search").dispatchEvent(new Event("input", { bubbles: true }))`,
    );
    await evaluate(
      page,
      `[...document.querySelectorAll(".label-actions .link")].at(0).click()`,
    );
    await waitForDocument(
      page.session,
      `document.querySelector(".label-trigger").textContent.includes("全部标签")`,
      "select all restores labels",
    );
    await evaluate(page, `document.querySelector(".label-trigger").click()`);
    await evaluate(page, `document.querySelector(".candidate-layout .editor header .btn").click()`);
    const newCard = ".candidate-layout fieldset:last-of-type";
    await evaluate(page, `(() => {
      const kind = document.querySelector("${newCard} .fields select");
      kind.value = "agent"; kind.dispatchEvent(new Event("change", { bubbles: true }));
      document.querySelector("${newCard} .el-select__wrapper").click();
    })()`);
    const exploreOption = `[...document.querySelectorAll(".candidate-source-menu .el-select-dropdown__item")].find(el => el.getClientRects().length && el.querySelector(".source-option span")?.textContent.trim() === "Explore")`;
    await waitForDocument(page.session, `!!(${exploreOption})`, "reported agent options in new card");
    await evaluate(page, `(${exploreOption}).click()`);
    await evaluate(page, `document.querySelector("${newCard} .types button").click()`);
    await waitForDocument(page.session, `${total} === "共 2 条" && document.querySelector(".source-scope").textContent.includes("Explore")`, "newly added agent source");
    assert.equal(await evaluate(page, `document.querySelectorAll('.candidate-reports [aria-label="标签"] button').length`), 2);
    await clickFilter("类型", "discovery");
    await waitForDocument(page.session, `${total} === "共 1 条"`, "new source discovery");
    await evaluate(page, `document.querySelector(".candidate-layout fieldset .types button").click()`);
    await waitForDocument(page.session, `${total} === "共 10 条"`, "back to first card");
    await evaluate(page, `document.querySelector(".candidate-reports .scope-link").click()`);
    await waitForDocument(page.session, `${total} === "共 ${workspace.total} 条"`, "reset to workspace");
    assert.equal(await evaluate(page, `document.querySelector(".candidate-reports .source-scope").textContent.trim()`), "全部来源");
    assert.equal(await evaluate(page, `document.querySelector(".candidate-layout .label-trigger").textContent.includes("全部标签")`), true);
    for (const width of [390, 1280, 1440]) {
      await page.session.send("Emulation.setDeviceMetricsOverride", {
        width,
        height: 900,
        deviceScaleFactor: 2,
        mobile: false,
      });
      await nextFrame(page);
      assert.equal(
        await evaluate(
          page,
          `document.documentElement.scrollWidth > window.innerWidth ||
            document.querySelector(".case-overview").getBoundingClientRect().right > window.innerWidth`,
        ),
        false,
      );
    }
    assert.deepEqual(violations, []);
  } finally {
    await page.close();
  }
});
