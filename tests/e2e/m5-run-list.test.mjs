import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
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
const python = path.join(apiDir, ".venv", "bin", "python");
const pnpm = process.platform === "win32" ? "pnpm.cmd" : "pnpm";
const initialPassword = "m5-run-list-initial-password";
const finalPassword = "m5-run-list-final-password";
const secret = "m5-run-list-signing-secret-with-sufficient-length";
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
  if (screenshotDir) await rm(screenshotDir, { recursive: true, force: true });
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
  const cookie = refreshed.headers
    .get("set-cookie")
    ?.match(/refresh_token=([^;]+)/)?.[1];
  assert.ok(cookie);
  return cookie;
}

async function currentLoginCookie() {
  const response = await fetch(`${baseUrl}/api/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ username: "admin", password: finalPassword }),
  });
  assert.equal(response.status, 200);
  const cookie = response.headers
    .get("set-cookie")
    ?.match(/refresh_token=([^;]+)/)?.[1];
  assert.ok(cookie);
  return cookie;
}

async function ensureLoginCookie() {
  const response = await fetch(`${baseUrl}/api/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ username: "admin", password: finalPassword }),
  });
  if (response.status !== 200) {
    await response.body?.cancel();
    return await loginCookie();
  }
  const cookie = response.headers
    .get("set-cookie")
    ?.match(/refresh_token=([^;]+)/)?.[1];
  assert.ok(cookie);
  return cookie;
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
    throw new Error(result.exceptionDetails.text);
  }
  return result.result.value;
}

async function seedRuns({ running, history } = {}) {
  const child = spawn(
    python,
    [path.join(root, "tests/e2e/support/m5_run_list_fixture.py")],
    {
      cwd: root,
      env: {
        ...process.env,
        HE_DATA_DIR: dataDir,
        HE_DB_DIALECT: "sqlite",
        HE_JWT_SECRET: secret,
        PYTHONPATH: apiDir,
        ...(running === undefined ? {} : { M5_RUN_LIST_RUNNING: String(running) }),
        ...(history === undefined ? {} : { M5_RUN_LIST_HISTORY: String(history) }),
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
}

async function screenshot(page, filename) {
  const { data } = await page.session.send("Page.captureScreenshot", {
    format: "png",
    fromSurface: true,
    captureBeyondViewport: false,
  });
  await writeFile(path.join(screenshotDir, filename), data, "base64");
}

before(async () => {
  dataDir = await mkdtemp(path.join(tmpdir(), "harness-m5-run-list-e2e-"));
  screenshotDir = await mkdtemp(
    path.join(tmpdir(), "harness-m5-run-list-screenshots-"),
  );
  const env = {
    ...process.env,
    HE_ADMIN_PASSWORD: initialPassword,
    HE_ADMIN_USERNAME: "admin",
    HE_DATA_DIR: dataDir,
    HE_DB_DIALECT: "sqlite",
    HE_JWT_SECRET: secret,
    HE_PHASE: "demo",
    PYTHONPATH: apiDir,
  };
  const setup = spawn(pnpm, ["fixtures:seed"], {
    cwd: root,
    env,
    stdio: ["ignore", "pipe", "pipe"],
  });
  let setupOutput = "";
  capture(setup, (chunk) => {
    setupOutput += chunk;
  });
  const setupExit = await new Promise((resolve) => setup.once("exit", resolve));
  assert.equal(setupExit, 0, setupOutput);

  const apiPort = await availablePort();
  const webPort = await availablePort();
  baseUrl = `http://127.0.0.1:${webPort}`;
  api = spawn(process.execPath, ["scripts/run-api.mjs", "start"], {
    cwd: root,
    env: {
      ...env,
      HE_DOCS_ENABLED: "false",
      HE_HOST: "127.0.0.1",
      HE_LOGIN_RATE_LIMIT: "1000",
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
    },
  );
  capture(web, (chunk) => {
    webLogs += chunk;
  });
  await waitFor(baseUrl, web, () => webLogs);
});

after(cleanup);

const ROW_IDS = [
  "run-running",
  "run-blocked",
  "run-preparing",
  "run-completed-effective",
  "run-failed",
  "run-interrupted",
  "run-completed-no-benefit",
  "run-completed-unknown",
];

async function waitForRows(page, predicate, label, timeout = 10000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    const value = await evaluate(page, predicate);
    if (value) return value;
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  const state = await evaluate(
    page,
    `({ text: document.body.innerText.slice(0, 600), href: location.href })`,
  ).catch(() => null);
  throw new Error(`timed out waiting for ${label}\n${JSON.stringify(state)}`);
}

test("m5 run list renders one compact list with filters and row interactions", async () => {
  const page = await createBrowserPage();
  const violations = browserViolations(page.session);
  try {
    await installCookie(page, await loginCookie());
    await page.session.send("Emulation.setDeviceMetricsOverride", {
      width: 1408,
      height: 960,
      deviceScaleFactor: 1,
      mobile: false,
    });
    await page.session.send("Page.navigate", { url: `${baseUrl}/evolution` });
    await waitForDocument(
      page.session,
      `document.body.textContent.includes("没有匹配的运行") &&
        document.body.textContent.includes("共 0 条 · 第 1 / 1 页")`,
      "empty compact run list",
    );

    await seedRuns();
    await installCookie(page, await currentLoginCookie());
    await page.session.send("Page.navigate", { url: `${baseUrl}/evolution` });
    const populated = await waitForRows(
      page,
      `(() => {
        const rows = [...document.querySelectorAll(".run-row[data-run-id]")];
        if (rows.length !== 8) return null;
        return rows.map((row) => row.getAttribute("data-run-id"));
      })()`,
      "eight compact run rows",
    );
    assert.deepEqual(populated, ROW_IDS);

    const layout = await evaluate(
      page,
      `(() => {
        const card = document.querySelector(".run-list-card");
        const rows = [...document.querySelectorAll(".run-row")];
        const first = rows[0];
        const rect = first.getBoundingClientRect();
        return {
          hasGroups: Boolean(document.querySelector(".run-group")),
          hasListCard: Boolean(card),
          rowHeight: rect.height,
          pager: document.querySelector(".run-pager .info")?.textContent.trim(),
          status: first.querySelector(".badge")?.textContent.replace(/\\s+/g, " ").trim(),
          meta: first.querySelector(".run-meta")?.textContent.replace(/\\s+/g, " ").trim(),
          stats: [...first.querySelectorAll(".run-stats .st")]
            .map((node) => node.textContent.replace(/\\s+/g, " ").trim()),
          progress: first.querySelector("[role='progressbar']")?.getAttribute("aria-valuenow"),
          progressWidth: first.querySelector("[role='progressbar'] .fill")?.style.width,
          filters: {
            from: Boolean(document.querySelector("input[aria-label='创建起始日']")),
            to: Boolean(document.querySelector("input[aria-label='创建结束日']")),
            status: Boolean(document.querySelector("select[aria-label='运行状态']")),
            object: Boolean(document.querySelector("select[aria-label='进化对象']")),
            policy: Boolean(document.querySelector("select[aria-label='潜在策略']")),
            reset: Boolean(document.querySelector("button.reset")),
          },
          launch: document.querySelector("[data-testid='open-launch-wizard']")?.textContent.replace(/\\s+/g, " ").trim(),
        };
      })()`,
    );
    assert.equal(layout.hasGroups, false);
    assert.equal(layout.hasListCard, true);
    assert.ok(layout.rowHeight >= 70, `compact row is too short: ${layout.rowHeight}`);
    assert.ok(layout.rowHeight <= 100, `compact row is too tall: ${layout.rowHeight}`);
    assert.equal(layout.pager, "共 8 条 · 第 1 / 1 页");
    assert.equal(layout.status, "正在执行");
    assert.match(layout.meta, /skill:deep-research@v2\.0\.0/);
    assert.match(layout.meta, /默认空间/);
    assert.match(layout.meta, /默认潜在策略/);
    assert.match(layout.meta, /不复用缓存/);
    assert.deepEqual(layout.stats, [
      "128关联 Session",
      "46bad case",
      "2潜在 bad case",
      "2可归因",
      "0复用归因",
      "0/2已跑轮次",
    ]);
    assert.equal(layout.progress, "63");
    assert.equal(layout.progressWidth, "63%");
    assert.deepEqual(layout.filters, {
      from: true,
      to: true,
      status: true,
      object: true,
      policy: true,
      reset: true,
    });
    assert.equal(layout.launch, "＋ 启动自进化");

    const select = async (label, value) => {
      await evaluate(
        page,
        `(() => {
          const node = document.querySelector(${JSON.stringify(`select[aria-label='${label}']`)});
          node.value = ${JSON.stringify(value)};
          node.dispatchEvent(new Event("change", { bubbles: true }));
          return true;
        })()`,
      );
    };
    const rowIds = async (expected, label) => await waitForRows(
      page,
      `(() => {
        const rows = [...document.querySelectorAll(".run-row[data-run-id]")];
        return rows.length === ${expected.length}
          ? rows.map((row) => row.getAttribute("data-run-id"))
          : null;
      })()`,
      label,
    );

    await select("运行状态", "done");
    await rowIds([
      "run-completed-effective",
      "run-interrupted",
      "run-completed-no-benefit",
      "run-completed-unknown",
    ], "done filter");

    await select("潜在策略", "custom");
    await rowIds(["run-completed-effective"], "custom policy filter");

    await evaluate(page, `document.querySelector("button.reset").click()`);
    await rowIds(ROW_IDS, "reset filters");

    await evaluate(
      page,
      `(() => {
        const node = document.querySelector("input[aria-label='创建起始日']");
        node.value = "2026-10-28";
        node.dispatchEvent(new Event("change", { bubbles: true }));
        return true;
      })()`,
    );
    await evaluate(
      page,
      `(() => {
        const node = document.querySelector("input[aria-label='创建结束日']");
        node.value = "2026-10-29";
        node.dispatchEvent(new Event("change", { bubbles: true }));
        return true;
      })()`,
    );
    await waitForDocument(
      page.session,
      `document.body.textContent.includes("没有匹配的运行") &&
        document.querySelectorAll(".run-row[data-run-id]").length === 0`,
      "date filter empty state",
    );

    await evaluate(page, `document.querySelector("button.reset").click()`);
    await waitForRows(
      page,
      `document.querySelectorAll(".run-row[data-run-id]").length === 8`,
      "reset after empty date filter",
    );
    await evaluate(
      page,
      `document.querySelector("[data-run-id='run-failed'] .badge.error-trigger").click()`,
    );
    await waitForDocument(
      page.session,
      `document.querySelector("[data-run-id='run-failed'] .badge-tooltip")?.classList.contains("is-open")`,
      "failed run error tooltip",
    );
    const tooltip = await evaluate(
      page,
      `document.querySelector("[data-run-id='run-failed'] .badge-tooltip")?.textContent.trim()`,
    );
    assert.equal(tooltip, "评测执行失败：sandbox timeout");

    await page.session.send("Emulation.setDeviceMetricsOverride", {
      width: 390,
      height: 844,
      deviceScaleFactor: 1,
      mobile: true,
    });
    await installCookie(page, await currentLoginCookie());
    await page.session.send("Page.navigate", { url: `${baseUrl}/evolution` });
    const mobile = await waitForRows(
      page,
      `(() => {
        const rows = [...document.querySelectorAll(".run-row[data-run-id]")];
        if (rows.length !== 8) return null;
        return {
          rows: rows.length,
          documentScrollWidth: document.documentElement.scrollWidth,
          documentClientWidth: document.documentElement.clientWidth,
          listOverflowY: getComputedStyle(document.querySelector("[data-testid='evolution-run-list']")).overflowY,
        };
      })()`,
      "mobile compact list",
    );
    assert.equal(mobile.rows, 8);
    assert.equal(mobile.documentScrollWidth, mobile.documentClientWidth);
    assert.equal(mobile.listOverflowY, "visible");
    const mobileBottom = await evaluate(
      page,
      `(() => {
        window.scrollTo(0, document.scrollingElement.scrollHeight);
        const rows = [...document.querySelectorAll(".run-row")];
        const last = rows[rows.length - 1].getBoundingClientRect();
        return { scrollY: window.scrollY, lastBottom: last.bottom, innerHeight };
      })()`,
    );
    assert.ok(mobileBottom.scrollY > 0, JSON.stringify(mobileBottom));
    assert.ok(
      mobileBottom.lastBottom <= mobileBottom.innerHeight + 1,
      `the last compact row must be reachable on mobile: ${JSON.stringify(mobileBottom)}`,
    );
    assert.deepEqual(violations, [], `${violations.join("\n")}\n\nVite:\n${webLogs}`);
  } finally {
    await page.session.send("Emulation.clearDeviceMetricsOverride").catch(() => {});
    await page.close();
  }
});

test("m5 evolution list owns page scrolling at constrained viewports", async () => {
  const page = await createBrowserPage();
  const violations = browserViolations(page.session);
  const sendWithin = async (method, params, label, timeout = 8000) =>
    await Promise.race([
      page.session.send(method, params),
      new Promise((_, reject) =>
        setTimeout(() => reject(new Error(`timed out sending ${label}`)), timeout)),
    ]);
  const evaluateWithin = async (expression, label, timeout = 8000) =>
    await Promise.race([
      evaluate(page, expression),
      new Promise((_, reject) =>
        setTimeout(() => reject(new Error(`timed out evaluating ${label}`)), timeout)),
    ]);
  const waitForList = async (expression, label, timeout = 10000) => {
    const deadline = Date.now() + timeout;
    while (Date.now() < deadline) {
      const value = await evaluateWithin(expression, label, 5000);
      if (value) return value;
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    throw new Error(`timed out waiting for ${label}`);
  };
  const geometryExpression = `(() => {
    const list = document.querySelector("[data-testid='evolution-run-list']");
    const main = document.querySelector("main.workspace-main");
    const rows = [...document.querySelectorAll(".run-row")];
    if (!list || !main || rows.length !== 8) return null;
    const style = getComputedStyle(list);
    const rect = list.getBoundingClientRect();
    const firstRect = rows[0].getBoundingClientRect();
    const lastRect = rows[rows.length - 1].getBoundingClientRect();
    const scrollable = [...document.querySelectorAll("main.workspace-main *")]
      .filter((element) => {
        const computed = getComputedStyle(element);
        return (
          (computed.overflowY === "auto" || computed.overflowY === "scroll") &&
          element.scrollHeight > element.clientHeight + 1
        );
      })
      .map((element) => element.getAttribute("data-testid") ?? element.className);
    return {
      innerWidth,
      innerHeight,
      overflowY: style.overflowY,
      mainOverflowY: getComputedStyle(main).overflowY,
      rectLeft: rect.left,
      rectRight: rect.right,
      paddingLeft: Number.parseFloat(style.paddingLeft),
      paddingRight: Number.parseFloat(style.paddingRight),
      scrollHeight: list.scrollHeight,
      clientHeight: list.clientHeight,
      scrollTop: list.scrollTop,
      scrollWidth: list.scrollWidth,
      clientWidth: list.clientWidth,
      firstRowLeft: firstRect.left,
      contentWidth: firstRect.width,
      cardHeight: document.querySelector(".run-list-card")?.getBoundingClientRect().height ?? null,
      lastRowTop: lastRect.top,
      lastRowBottom: lastRect.bottom,
      documentScrollHeight: document.scrollingElement.scrollHeight,
      documentClientHeight: document.scrollingElement.clientHeight,
      scrollable,
    };
  })()`;
  const openList = async (viewport) => {
    await sendWithin(
      "Emulation.setDeviceMetricsOverride",
      { width: viewport.width, height: viewport.height, deviceScaleFactor: 1, mobile: false },
      `${viewport.width}x${viewport.height} metrics`,
    );
    await installCookie(page, await ensureLoginCookie());
    await sendWithin(
      "Page.navigate",
      { url: `${baseUrl}/evolution?viewport=${viewport.width}x${viewport.height}` },
      `${viewport.width}x${viewport.height} navigation`,
    );
    return await waitForList(
      geometryExpression,
      `${viewport.width}x${viewport.height} evolution list geometry`,
    );
  };
  const assertGeometry = (geometry, viewport, requireOverflow = true) => {
    assert.equal(geometry.overflowY, "auto", JSON.stringify(geometry));
    assert.equal(geometry.mainOverflowY, "hidden", JSON.stringify(geometry));
    assert.ok(Math.abs(geometry.rectLeft) <= 1, JSON.stringify(geometry));
    assert.ok(
      Math.abs(geometry.rectRight - geometry.innerWidth) <= 1,
      `${geometry.rectRight} vs ${geometry.innerWidth}`,
    );
    assert.ok(Math.abs(geometry.paddingLeft - viewport.gutter) <= 1, JSON.stringify(geometry));
    assert.ok(Math.abs(geometry.paddingRight - viewport.gutter) <= 1, JSON.stringify(geometry));
    assert.ok(
      Math.abs(geometry.firstRowLeft - viewport.gutter) <= 1,
      `content left ${geometry.firstRowLeft} must match ${viewport.gutter}`,
    );
    assert.ok(
      Math.abs(
        geometry.contentWidth - (geometry.clientWidth - 2 * viewport.gutter - 2),
      ) <= 1,
      `content width ${geometry.contentWidth} must fill the frame`,
    );
    if (requireOverflow) {
      assert.ok(
        geometry.scrollHeight > geometry.clientHeight,
        `the list must overflow: ${geometry.scrollHeight} <= ${geometry.clientHeight}`,
      );
    }
    assert.equal(geometry.scrollWidth, geometry.clientWidth);
    assert.equal(geometry.documentScrollHeight, geometry.documentClientHeight);
    assert.deepEqual(
      geometry.scrollable,
      requireOverflow ? ["evolution-run-list"] : [],
      `the list must be the only scroll container: ${geometry.scrollable.join(", ")}`,
    );
  };
  const scrollToBottomExpression = `(() => {
    const list = document.querySelector("[data-testid='evolution-run-list']");
    list.scrollTop = list.scrollHeight;
    const rows = [...document.querySelectorAll(".run-row")];
    const last = rows[rows.length - 1].getBoundingClientRect();
    return {
      scrollTop: list.scrollTop,
      maxScrollTop: list.scrollHeight - list.clientHeight,
      lastTop: last.top,
      lastBottom: last.bottom,
      innerHeight,
    };
  })()`;
  try {
    await seedRuns();
    const viewports = [
      { width: 1408, height: 788, gutter: 188 },
      { width: 1366, height: 768, gutter: 167 },
      { width: 1920, height: 1080, gutter: 444 },
    ];
    for (const viewport of viewports) {
      const geometry = await openList(viewport);
      const requireOverflow = viewport.width !== 1920;
      assertGeometry(geometry, viewport, requireOverflow);
      const bottom = await evaluateWithin(
        scrollToBottomExpression,
        `${viewport.width}x${viewport.height} programmatic bottom`,
      );
      if (requireOverflow) {
        assert.ok(bottom.scrollTop > 0, JSON.stringify(bottom));
      }
      assert.ok(
        bottom.lastTop >= 0 && bottom.lastBottom <= bottom.innerHeight,
        `the last row must be visible: ${JSON.stringify(bottom)}`,
      );
    }

    const mainViewport = viewports[0];
    const mainGeometry = await openList(mainViewport);
    assertGeometry(mainGeometry, mainViewport);
    await sendWithin(
      "Input.dispatchMouseEvent",
      { type: "mouseMoved", x: Math.round(mainViewport.width / 2), y: Math.round(mainViewport.height / 2), button: "none" },
      "mouse move",
    );
    for (let index = 0; index < 3; index += 1) {
      await sendWithin(
        "Input.dispatchMouseEvent",
        {
          type: "mouseWheel",
          x: Math.round(mainViewport.width / 2),
          y: Math.round(mainViewport.height / 2),
          deltaX: 0,
          deltaY: 480,
          button: "none",
        },
        `wheel ${index + 1}`,
      );
      await new Promise((resolve) => setTimeout(resolve, 120));
    }
    const wheeled = await waitForList(
      `(() => {
        const list = document.querySelector("[data-testid='evolution-run-list']");
        return list.scrollTop > 0 ? list.scrollTop : null;
      })()`,
      "wheel scroll",
    );
    assert.ok(wheeled > 0);
    await evaluateWithin(
      `(() => {
        const list = document.querySelector("[data-testid='evolution-run-list']");
        list.scrollTop = 0;
        document.querySelector("[data-run-id='run-failed']")?.focus();
        list.scrollTop = 0;
        return true;
      })()`,
      "reset scroll and focus an in-list button",
    );
    const press = async (key, code, vk) => {
      await sendWithin(
        "Input.dispatchKeyEvent",
        { type: "rawKeyDown", key, code, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk },
        `${key} down`,
      );
      await sendWithin(
        "Input.dispatchKeyEvent",
        { type: "keyUp", key, code, windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk },
        `${key} up`,
      );
    };
    await press("PageDown", "PageDown", 34);
    const pageDown = await waitForList(
      `(() => {
        const list = document.querySelector("[data-testid='evolution-run-list']");
        return list.scrollTop > 0 ? list.scrollTop : null;
      })()`,
      "PageDown scroll",
    );
    assert.ok(pageDown > 0);
    const bottom = await evaluateWithin(
      `(() => {
        const list = document.querySelector("[data-testid='evolution-run-list']");
        list.scrollTop = list.scrollHeight;
        const rows = [...document.querySelectorAll(".run-row")];
        const last = rows[rows.length - 1].getBoundingClientRect();
        return { scrollTop: list.scrollTop, lastTop: last.top, lastBottom: last.bottom, innerHeight };
      })()`,
      "programmatic bottom after PageDown",
    );
    assert.ok(bottom.scrollTop > 0);
    assert.ok(bottom.lastTop >= 0 && bottom.lastBottom <= bottom.innerHeight);

    await sendWithin(
      "Emulation.setDeviceMetricsOverride",
      { width: 390, height: 844, deviceScaleFactor: 1, mobile: true },
      "mobile metrics",
    );
    await installCookie(page, await ensureLoginCookie());
    await sendWithin(
      "Page.navigate",
      { url: `${baseUrl}/evolution?viewport=mobile` },
      "mobile navigation",
    );
    const mobile = await waitForList(
      `(() => {
        const list = document.querySelector("[data-testid='evolution-run-list']");
        const main = document.querySelector("main.workspace-main");
        if (!list || !main || document.querySelectorAll(".run-row").length !== 8) return null;
        return {
          listOverflowY: getComputedStyle(list).overflowY,
          mainOverflowY: getComputedStyle(main).overflowY,
          listScrollHeight: list.scrollHeight,
          listClientHeight: list.clientHeight,
          documentScrollHeight: document.scrollingElement.scrollHeight,
          documentClientHeight: document.scrollingElement.clientHeight,
        };
      })()`,
      "mobile evolution list geometry",
    );
    assert.equal(mobile.listOverflowY, "visible", JSON.stringify(mobile));
    assert.equal(mobile.mainOverflowY, "visible", JSON.stringify(mobile));
    assert.equal(mobile.listScrollHeight, mobile.listClientHeight);
    assert.ok(mobile.documentScrollHeight > mobile.documentClientHeight);
    assert.deepEqual(violations, [], `${violations.join("\n")}\n\nVite:\n${webLogs}`);
  } finally {
    await page.session.send("Emulation.clearDeviceMetricsOverride").catch(() => {});
    await page.close();
  }
});

test("m5 evolution run list keeps empty and sparse layouts compact", async () => {
  const page = await createBrowserPage();
  const violations = browserViolations(page.session);
  const snapshotExpression = (token, expected) => `(() => {
    if (!location.search.includes(${JSON.stringify(token)})) return null;
    const list = document.querySelector("[data-testid='evolution-run-list']");
    if (!list) return null;
    const rows = [...list.querySelectorAll(".run-row[data-run-id]")];
    if (rows.length !== ${expected}) return null;
    const box = (node) => {
      if (!node) return null;
      const rect = node.getBoundingClientRect();
      return { top: rect.top, bottom: rect.bottom, height: rect.height, left: rect.left, width: rect.width };
    };
    const intro = list.querySelector(".page-intro");
    const note = intro?.querySelector(".page-note");
    const noteBottom = note ? note.getBoundingClientRect().bottom : intro?.getBoundingClientRect().bottom;
    const card = list.querySelector(".run-list-card");
    const empty = list.querySelector(".run-empty");
    if (!card) return null;
    const style = getComputedStyle(list);
    return {
      viewport: { width: innerWidth, height: innerHeight },
      list: {
        ...box(list),
        scrollHeight: list.scrollHeight,
        clientHeight: list.clientHeight,
        scrollWidth: list.scrollWidth,
        clientWidth: list.clientWidth,
        overflowY: style.overflowY,
        paddingTop: Number.parseFloat(style.paddingTop),
        alignContent: style.alignContent,
      },
      document: {
        scrollHeight: document.scrollingElement.scrollHeight,
        clientHeight: document.scrollingElement.clientHeight,
        scrollWidth: document.scrollingElement.scrollWidth,
        clientWidth: document.scrollingElement.clientWidth,
      },
      intro: box(intro),
      introContentHeight: noteBottom - intro.getBoundingClientRect().top,
      gapAfterIntro: card ? card.getBoundingClientRect().top - noteBottom : null,
      card: box(card),
      rows: rows.map(box),
      empty: box(empty),
    };
  })()`;
  const open = async (combo, viewport) => {
    const count = combo.running + combo.history;
    const token = `${combo.running}-${combo.history}-${viewport.width}x${viewport.height}`;
    await installCookie(page, await ensureLoginCookie());
    await page.session.send("Emulation.setDeviceMetricsOverride", {
      width: viewport.width,
      height: viewport.height,
      deviceScaleFactor: 1,
      mobile: Boolean(viewport.mobile),
    });
    await page.session.send("Page.navigate", {
      url: `${baseUrl}/evolution?layout=${token}`,
    });
    try {
      return await waitForDocument(
        page.session,
        snapshotExpression(token, count),
        `${token} compact layout`,
      );
    } catch (error) {
      const state = await evaluate(
        page,
        `({ href: location.href, text: document.body.innerText.slice(0, 240) })`,
      ).catch(() => null);
      throw new Error(`${error.message}\n${JSON.stringify(state)}`);
    }
  };
  const assertTopAligned = (snapshot, label, overflowY = "auto") => {
    assert.equal(snapshot.list.overflowY, overflowY, label);
    assert.ok(
      Math.abs(snapshot.intro.top - snapshot.list.top - snapshot.list.paddingTop) <= 1,
      `${label}: intro must start at list padding top`,
    );
    assert.ok(
      snapshot.gapAfterIntro >= 14 && snapshot.gapAfterIntro <= 30,
      `${label}: intro-to-card gap must stay fixed, got ${snapshot.gapAfterIntro}`,
    );
    assert.equal(
      snapshot.document.scrollWidth,
      snapshot.document.clientWidth,
      `${label}: the document must not overflow horizontally`,
    );
  };
  const assertCompact = (short, tall, label) => {
    const detail = JSON.stringify({ short, tall });
    assert.ok(
      Math.abs(short.introContentHeight - tall.introContentHeight) <= 2,
      `${label}: intro content height must not follow the viewport: ${detail}`,
    );
    assert.ok(
      Math.abs(short.gapAfterIntro - tall.gapAfterIntro) <= 2,
      `${label}: intro-to-card gap must not follow the viewport: ${detail}`,
    );
    assert.ok(
      Math.abs(short.card.height - tall.card.height) <= 2,
      `${label}: list card height must not stretch: ${detail}`,
    );
    for (const [index, row] of short.rows.entries()) {
      const other = tall.rows[index];
      assert.ok(
        Math.abs(row.height - other.height) <= 2,
        `${label}: row ${index} height must not stretch: ${detail}`,
      );
    }
    if (short.empty) {
      assert.ok(short.empty.height <= 120, `${label}: empty state must stay compact: ${detail}`);
      assert.ok(
        Math.abs(short.empty.height - tall.empty.height) <= 2,
        `${label}: empty state must not stretch: ${detail}`,
      );
    }
  };
  try {
    const combos = [
      { running: 0, history: 0 },
      { running: 0, history: 1 },
      { running: 1, history: 0 },
      { running: 1, history: 1 },
      { running: 3, history: 5 },
    ];
    for (const combo of combos) {
      await seedRuns(combo);
      const label = `${combo.running}/${combo.history}`;
      const short = await open(combo, { width: 1366, height: 768 });
      assertTopAligned(short, `${label} 1366x768`);
      const tall = await open(combo, { width: 1366, height: 1080 });
      assertTopAligned(tall, `${label} 1366x1080`);
      assertCompact(short, tall, `${label} 1366x768 vs 1366x1080`);
      const wide = await open(combo, { width: 1920, height: 1080 });
      assertTopAligned(wide, `${label} 1920x1080`);
      assertCompact(tall, wide, `${label} 1366x1080 vs 1920x1080`);
      if (combo.running === 3 && combo.history === 5) {
        const bottom = await evaluate(
          page,
          `(() => {
            const list = document.querySelector("[data-testid='evolution-run-list']");
            list.scrollTop = list.scrollHeight;
            const rows = [...document.querySelectorAll(".run-row")];
            const last = rows[rows.length - 1].getBoundingClientRect();
            return {
              scrollTop: list.scrollTop,
              maxScrollTop: list.scrollHeight - list.clientHeight,
              lastTop: last.top,
              lastBottom: last.bottom,
              innerHeight,
            };
          })()`,
        );
        if (bottom.maxScrollTop > 0) {
          assert.ok(bottom.scrollTop > 0, JSON.stringify(bottom));
        }
        assert.ok(bottom.lastTop >= 0 && bottom.lastBottom <= bottom.innerHeight + 1);
      }
    }
    await seedRuns({ running: 0, history: 0 });
    const emptyMobile = await open(
      { running: 0, history: 0 },
      { width: 390, height: 844, mobile: true },
    );
    assert.equal(emptyMobile.list.overflowY, "visible");
    assert.equal(emptyMobile.list.scrollHeight, emptyMobile.list.clientHeight);
    assertTopAligned(emptyMobile, "0/0 390x844", "visible");
    await seedRuns({ running: 3, history: 5 });
    const fullMobile = await open(
      { running: 3, history: 5 },
      { width: 390, height: 844, mobile: true },
    );
    assert.equal(fullMobile.list.overflowY, "visible");
    assert.equal(fullMobile.list.scrollHeight, fullMobile.list.clientHeight);
    assert.ok(
      fullMobile.document.scrollHeight > fullMobile.document.clientHeight,
      "the document must own scrolling on mobile",
    );
    const mobileBottom = await evaluate(
      page,
      `(() => {
        window.scrollTo(0, document.scrollingElement.scrollHeight);
        const rows = [...document.querySelectorAll(".run-row")];
        const last = rows[rows.length - 1].getBoundingClientRect();
        return { scrollY: window.scrollY, lastBottom: last.bottom, innerHeight };
      })()`,
    );
    assert.ok(mobileBottom.scrollY > 0, JSON.stringify(mobileBottom));
    assert.ok(mobileBottom.lastBottom <= mobileBottom.innerHeight + 1);
    assert.deepEqual(violations, [], `${violations.join("\n")}\n\nVite:\n${webLogs}`);
  } finally {
    await page.session.send("Emulation.clearDeviceMetricsOverride").catch(() => {});
    await page.close();
  }
});
