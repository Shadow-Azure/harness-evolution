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
const pnpm = process.platform === "win32" ? "pnpm.cmd" : "pnpm";
const initialPassword = "issue-842-initial-password";
const finalPassword = "issue-842-final-password";
const secret = "issue-842-signing-secret-with-sufficient-length";
const workspaceId = "ws-default";
const runId = "run-cluster-detail";
const runApi = `/api/workspaces/${workspaceId}/evolution/runs/${runId}`;
const longTargetName = `synthetic-review-${"long-name-".repeat(10)}`;
const evidenceDir = process.env.HE_EVIDENCE_DIR ?? "";
const evidencePrefix = process.env.HE_EVIDENCE_PREFIX ?? "after";
let api;
let web;
let dataDir;
let screenshotsDir;
let baseUrl;
let apiLogs = "";
let webLogs = "";
let fixture = {};
let mockFailures = [];

const STEP_TITLES = [
  "选择范围",
  "Session 关联",
  "潜在 bad case",
  "对象归因",
  "聚类与严重度",
  "迭代优化",
  "测试集终评",
];
const STEP_KEYS = [
  "range",
  "sessions",
  "potential",
  "attribution",
  "clusters",
  "iteration",
  "final",
];

function clusterSteps(unit, status, forcedActive = []) {
  return STEP_KEYS.map((key, index) => {
    let stepStatus;
    if (unit >= index + 1) stepStatus = "done";
    else if (
      (status === "preparing" || status === "running") &&
      index === unit
    ) {
      stepStatus = "active";
    } else if (forcedActive.includes(key)) {
      stepStatus = "active";
    } else {
      stepStatus = "pending";
    }
    return {
      key,
      index,
      title: STEP_TITLES[index],
      status: stepStatus,
      clickable: stepStatus !== "pending",
      detail: null,
    };
  });
}

function runDetail(status, options = {}) {
  const unit =
    options.unit ?? (status === "completed" ? 5 : status === "preparing" ? 0 : 4);
  const stageLabel =
    status === "completed"
      ? "第 5/5 步 · 聚类完成"
      : status === "preparing"
        ? "第 1/5 步 · 选择范围中…"
        : "第 5/5 步 · 聚类与严重度排序中…";
  return {
    runId,
    title: "synthetic-review synthetic-1 自进化",
    mode: "cluster_only",
    target: {
      type: "skill",
      name: options.targetName ?? longTargetName,
      version: "synthetic-1",
    },
    window: { from: "2026-10-01", to: "2026-10-31" },
    models: ["glm-5.3"],
    policy: { preset: "default" },
    cacheEnabled: false,
    createdBy: "Administrator",
    createdAt: "2026-11-28T08:00:00+08:00",
    status,
    controlState: options.controlState ?? "running",
    canPause:
      options.canPause ?? (status === "preparing" || status === "running"),
    canResume: options.canResume ?? options.controlState === "paused",
    error: options.error ?? null,
    stats: {
      sessions: 4,
      versionUnresolvedSessions: 0,
      badCases: 7,
      potential: 7,
      attributed: 7,
      reused: 0,
      clusters: options.clusters ?? 0,
      byCategory: { flow: 0, context: 0, model: 0, prompt: 7, error: 0 },
    },
    progress: {
      unit,
      total: 5,
      percent: status === "completed" ? 100 : Math.round((unit * 100) / 5),
      stageLabel,
      doneRounds: 0,
      accepted: 0,
    },
    final: null,
    blockedStage: null,
    retryAttempts: 0,
    nextRetryAt: null,
    evalStatus: { verdict: null, bestScore: null, initScore: null },
    workspace: {
      repoUrl: "https://example.invalid/skills.git",
      pushRepoUrl: "https://example.invalid/fork/skills.git",
      subDir: "skills/synthetic-review",
      subDirs: ["skills/synthetic-review"],
      repoPath: null,
      baseRef: null,
      baseCommit: null,
      branchName: null,
      workspacePath: null,
      remote: "origin",
      pushStatus: "idle",
      pushedAt: null,
      pushError: null,
    },
    lastEventSeq: 0,
    steps: clusterSteps(unit, status, options.forcedActive ?? []),
  };
}

function rangeStep() {
  return {
    key: "range",
    index: 0,
    title: "选择范围",
    status: "done",
    clickable: true,
    detail: null,
    payload: {
      condition: {
        targetType: "skill",
        targetName: longTargetName,
        targetVersion: "synthetic-1",
        targetRevision: "digest:abc",
        from: "2026-10-01",
        to: "2026-10-31",
        policy: {
          preset: "default",
          includeSelfReport: true,
          includeAfterObject: false,
          sameObjectOnly: true,
        },
        cacheEnabled: false,
        workspaceId,
      },
      stats: { sessions: 4, badCases: 7, potential: 7 },
    },
  };
}

function clustersStep(count) {
  return {
    key: "clusters",
    index: 4,
    title: "聚类与严重度",
    status: count > 0 ? "done" : "active",
    clickable: true,
    detail: null,
    payload: {
      clusters: Array.from({ length: count }, (_, index) => ({
        clusterId: `cluster-${index + 1}`,
        title: `聚类问题 ${index + 1}：长文档分块上下文丢失`,
        description:
          "长文档分块时上下文被截断，模型缺少前文；聚类按归因根因合并同类问题。",
        category: "prompt",
        caseCount: 1,
        confidence: 0.74,
        severity: 5.2 - index * 0.1,
        rank: index + 1,
        cases: [
          {
            badCaseId: `badcase-layout-${index + 1}`,
            title: `分块后缺少前文 ${index + 1}`,
            objectName: longTargetName,
            badCaseType: "prompt",
            triggerAt: "2026-10-20T10:00:00+08:00",
            createdAt: "2026-10-20T10:05:00+08:00",
          },
        ],
      })),
    },
  };
}

function attributionStep(count) {
  return {
    key: "attribution",
    index: 3,
    title: "对象归因",
    status: "done",
    clickable: true,
    detail: null,
    payload: {
      summary: {
        potential: count,
        reports: count,
        reused: 0,
        fresh: count,
        nonTarget: 0,
      },
      rows: Array.from({ length: count }, (_, index) => ({
        badCaseId: `badcase-layout-${index + 1}`,
        sessionId: `session-layout-${index + 1}`,
        attributionId: `attr-layout-${index + 1}`,
        category: "prompt",
        description: "长文档分块时上下文被截断。",
        source: "fresh",
        confidence: 0.8,
      })),
    },
  };
}

async function loginCookie() {
  let password = initialPassword;
  let response = await fetch(`${baseUrl}/api/auth/login`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ username: "admin", password }),
  });
  if (response.status === 401) {
    password = finalPassword;
    response = await fetch(`${baseUrl}/api/auth/login`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ username: "admin", password }),
    });
  }
  assert.equal(response.status, 200);
  const login = await response.json();
  const initialCookie = response.headers
    .get("set-cookie")
    ?.match(/refresh_token=([^;]+)/)?.[1];
  assert.ok(initialCookie);
  if (password === initialPassword) {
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
  }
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

function responseFor(pathname) {
  if (pathname === runApi) return fixture.detail ?? null;
  if (pathname === `${runApi}/steps/range`) return fixture.range ?? null;
  if (pathname === `${runApi}/steps/clusters`) return fixture.clusters ?? null;
  if (pathname === `${runApi}/steps/attribution`) return fixture.attribution ?? null;
  if (pathname === `${runApi}/attribution-jobs`) {
    return fixture.attributionJobs ?? { items: [] };
  }
  return null;
}

async function installRunMocks(page) {
  await page.session.send("Fetch.enable", {
    patterns: [
      {
        urlPattern: `*api/workspaces/${workspaceId}/evolution/runs/${runId}*`,
        requestStage: "Request",
      },
    ],
  });
  page.session.on("Fetch.requestPaused", async ({ requestId, request }) => {
    try {
      const pathname = new URL(request.url).pathname;
      const body = responseFor(pathname);
      if (body === null) {
        await page.session.send("Fetch.continueRequest", { requestId });
        return;
      }
      await page.session.send("Fetch.fulfillRequest", {
        requestId,
        responseCode: 200,
        responseHeaders: [{ name: "Content-Type", value: "application/json" }],
        body: Buffer.from(JSON.stringify(body)).toString("base64"),
      });
    } catch (error) {
      mockFailures.push(String(error));
      await page.session
        .send("Fetch.continueRequest", { requestId })
        .catch(() => {});
    }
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

async function screenshot(page, filename) {
  const { data } = await page.session.send("Page.captureScreenshot", {
    format: "png",
    fromSurface: true,
    captureBeyondViewport: false,
  });
  await writeFile(path.join(screenshotsDir, filename), data, "base64");
}

const snapshotExpression = (token, expectedClusters) => `(() => {
  if (!location.search.includes(${JSON.stringify(token)})) return null;
  const root = document.querySelector("[data-testid='evolution-cluster-preview']");
  const head = document.querySelector(".detail-head");
  const badge = document.querySelector("[data-testid='cluster-status']");
  const mode = document.querySelector(".mode-note");
  const tabs = document.querySelector(".detail-tabs");
  const info = document.querySelector("[data-testid='run-info-panel']");
  const stepper = document.querySelector(".stepper");
  const back = document.querySelector(".back");
  const launch = document.querySelector("[data-testid='cluster-launch-full']");
  if (!root || !head || !badge || !mode || !tabs || !info || !stepper || !back) return null;
  const clusters = [...document.querySelectorAll(".cluster")];
  if (clusters.length !== ${expectedClusters}) return null;
  const waiting = document.querySelector("[data-testid='cluster-waiting']");
  const box = (node) => {
    if (!node) return null;
    const rect = node.getBoundingClientRect();
    return {
      top: rect.top,
      bottom: rect.bottom,
      left: rect.left,
      right: rect.right,
      width: rect.width,
      height: rect.height,
    };
  };
  const style = getComputedStyle(root);
  const rootBox = box(root);
  const children = [...root.children].map(box).filter(Boolean);
  const contentBottom = Math.max(...children.map((item) => item.bottom));
  const stepKeys = [...stepper.querySelectorAll("[data-step-key]")].map((node) => node.getAttribute("data-step-key"));
  return {
    viewport: { width: innerWidth, height: innerHeight },
    root: {
      ...rootBox,
      scrollTop: root.scrollTop,
      scrollHeight: root.scrollHeight,
      clientHeight: root.clientHeight,
      scrollWidth: root.scrollWidth,
      clientWidth: root.clientWidth,
      alignContent: style.alignContent,
      overflowY: style.overflowY,
      paddingTop: Number.parseFloat(style.paddingTop),
      paddingLeft: Number.parseFloat(style.paddingLeft),
    },
    back: box(back),
    head: box(head),
    tabs: box(tabs),
    mode: box(mode),
    modeHeight: box(mode)?.height ?? 0,
    info: box(info),
    stepper: box(stepper),
    headToTabs: box(tabs).top - box(head).bottom,
    tabsToMode: box(mode).top - box(tabs).bottom,
    modeToInfo: box(info).top - box(mode).bottom,
    bottomGap: rootBox.bottom - contentBottom,
    document: {
      scrollWidth: document.scrollingElement.scrollWidth,
      clientWidth: document.scrollingElement.clientWidth,
    },
    badge: badge.textContent.trim(),
    modeText: mode.textContent.replace(/\\s+/g, " ").trim(),
    launchDisabled: launch ? launch.disabled : null,
    stepKeys,
    selectedKey: stepper.querySelector(".xstep.selected")?.getAttribute("data-step-key") ?? null,
    hasWorkspace: Boolean(document.querySelector("[data-testid='run-workspace']")),
    waiting: waiting
      ? {
          text: waiting.textContent.replace(/\\s+/g, " ").trim(),
          paused: waiting.classList.contains("is-paused"),
          pulseCount: waiting.querySelectorAll(".pulse").length,
          skeleton: Boolean(waiting.querySelector(".cw-skeleton")),
          steps: waiting.querySelectorAll(".cw-step").length,
          progress: [...waiting.querySelectorAll(".cw-pct")].map((node) => node.textContent.trim()).join(" "),
        }
      : null,
    duplicatePreparing: document.body.textContent.includes("正在准备聚类结果"),
    text: document.body.innerText.slice(0, 2000),
  };
})()`;

async function open(
  page,
  viewport,
  token,
  expectedClusters,
  mobile = false,
  extraQuery = "",
) {
  await page.session.send("Emulation.setDeviceMetricsOverride", {
    width: viewport.width,
    height: viewport.height,
    deviceScaleFactor: 1,
    mobile,
  });
  // Each navigation starts a fresh document; refresh the rotating cookie so a
  // prior page's refresh token cannot send the next load to /login.
  await installCookie(page, await loginCookie());
  await page.session.send("Page.navigate", { url: "about:blank" });
  await waitForDocument(
    page.session,
    `document.readyState === "complete"`,
    "blank document",
  );
  await page.session.send("Page.navigate", {
    url: `${baseUrl}/evolution/cluster/${runId}?geometry=${token}${extraQuery}`,
  });
  try {
    return await waitForDocument(
      page.session,
      snapshotExpression(token, expectedClusters),
      `${token} ${viewport.width}x${viewport.height} cluster preview`,
    );
  } catch (error) {
    const state = await evaluate(
      page,
      `({ href: location.href, text: document.body.innerText.slice(0, 400) })`,
    ).catch(() => null);
    throw new Error(`${error.message}\n${JSON.stringify(state)}`);
  }
}

async function waitForWaiting(page, token) {
  await waitForDocument(
    page.session,
    `Boolean(document.querySelector("[data-testid='cluster-waiting']"))`,
    "cluster waiting panel",
  );
  return await evaluate(page, snapshotExpression(token, 0));
}

function check(condition, message, failures) {
  if (!condition) failures.push(message);
}

function expectFiveStepDetail(snapshot, label, failures) {
  check(
    snapshot.root.overflowY === "auto",
    `${label}: page must own page-level scrolling, got ${snapshot.root.overflowY}`,
    failures,
  );
  check(
    snapshot.root.alignContent === "start",
    `${label}: grid tracks must keep content height, got align-content=${snapshot.root.alignContent}`,
    failures,
  );
  check(
    Math.abs(snapshot.back.top - snapshot.root.top - snapshot.root.paddingTop) <= 1,
    `${label}: back entry must start at the content box top`,
    failures,
  );
  for (const [name, gap] of [
    ["header-to-tabs", snapshot.headToTabs],
    ["tabs-to-mode", snapshot.tabsToMode],
    ["mode-to-info", snapshot.modeToInfo],
  ]) {
    check(
      gap >= 10 && gap <= 20,
      `${label}: ${name} gap must stay on the 14px detail rhythm, got ${gap}`,
      failures,
    );
  }
  check(
    snapshot.document.scrollWidth === snapshot.document.clientWidth,
    `${label}: the document must not overflow horizontally`,
    failures,
  );
  check(
    !snapshot.hasWorkspace,
    `${label}: cluster-only runs must not show the workspace disclosure`,
    failures,
  );
  check(
    !snapshot.duplicatePreparing,
    `${label}: preparing state must not render the duplicate preparation card`,
    failures,
  );
  check(
    snapshot.stepKeys.length === 5 &&
      snapshot.stepKeys.join(",") === "range,sessions,potential,attribution,clusters",
    `${label}: the stepper must show exactly the first five steps, got ${snapshot.stepKeys.join(",")}`,
    failures,
  );
}

function expectStable(short, tall, label, failures) {
  const pairs = [
    ["mode height", short.modeHeight, tall.modeHeight],
    ["mode-to-info gap", short.modeToInfo, tall.modeToInfo],
  ];
  for (const [name, first, second] of pairs) {
    check(
      Math.abs(first - second) <= 2,
      `${label}: ${name} must not follow viewport height (${first} vs ${second})`,
      failures,
    );
  }
}

before(async () => {
  dataDir = await mkdtemp(path.join(tmpdir(), "harness-issue-842-data-"));
  screenshotsDir = evidenceDir
    ? path.join(evidenceDir)
    : await mkdtemp(path.join(tmpdir(), "harness-issue-842-screenshots-"));
  await mkdir(screenshotsDir, { recursive: true });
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

after(async () => {
  await stop(web);
  await stop(api);
  if (dataDir) await rm(dataDir, { recursive: true, force: true });
  if (!evidenceDir && screenshotsDir) {
    await rm(screenshotsDir, { recursive: true, force: true });
  }
});

test("issue-842 cluster preview reuses the five-step run detail and keeps the waiting state compact", async () => {
  const page = await createBrowserPage();
  const violations = browserViolations(page.session);
  const failures = [];
  mockFailures = [];
  try {
    await installCookie(page, await loginCookie());
    await installRunMocks(page);

    fixture = {
      detail: runDetail("preparing"),
      range: rangeStep(),
    };
    const short = await open(page, { width: 1366, height: 768 }, "preparing", 0);
    expectFiveStepDetail(short, "preparing 1366x768", failures);
    check(short.badge === "准备中", `preparing badge: ${short.badge}`, failures);
    check(
      short.selectedKey === "range",
      `preparing must open step 1, got ${short.selectedKey}`,
      failures,
    );
    check(
      short.text.includes("目标与输入") &&
        short.text.includes("第 1 步 · 选择范围"),
      "preparing must render the input panel and the current step content",
      failures,
    );
    check(
      short.text.includes("时间段内当前空间上报的 bad case 是本次聚类分析的候选集"),
      "cluster-only input panel must use the cluster-analysis subtitle",
      failures,
    );
    check(
      short.launchDisabled === true,
      "the full-run launch must stay disabled until clustering completes",
      failures,
    );
    check(
      short.modeText.includes("聚类完成后可启动完整自进化"),
      "the mode note must explain why the launch is disabled",
      failures,
    );
    await screenshot(page, `${evidencePrefix}-preparing-1366x768.png`);

    const tall = await open(page, { width: 1366, height: 1080 }, "preparing-tall", 0);
    expectFiveStepDetail(tall, "preparing 1366x1080", failures);
    expectStable(short, tall, "preparing 1366x768 vs 1366x1080", failures);
    await screenshot(page, `${evidencePrefix}-preparing-1366x1080.png`);

    const wide = await open(page, { width: 1920, height: 1080 }, "preparing-wide", 0);
    expectFiveStepDetail(wide, "preparing 1920x1080", failures);
    expectStable(tall, wide, "preparing 1366x1080 vs 1920x1080", failures);
    await screenshot(page, `${evidencePrefix}-preparing-1920x1080.png`);

    const mobile = await open(
      page,
      { width: 390, height: 844 },
      "preparing-mobile",
      0,
      true,
    );
    check(
      mobile.root.overflowY === "visible",
      `preparing 390x844: the document must scroll, got ${mobile.root.overflowY}`,
      failures,
    );
    check(
      mobile.root.scrollHeight === mobile.root.clientHeight,
      "preparing 390x844: the page must not nest a second scroll container",
      failures,
    );
    check(
      mobile.document.scrollWidth === mobile.document.clientWidth,
      "preparing 390x844: the document must not overflow horizontally",
      failures,
    );
    await screenshot(page, `${evidencePrefix}-preparing-390x844.png`);

    fixture = {
      detail: runDetail("running"),
      range: rangeStep(),
      attribution: attributionStep(4),
      clusters: clustersStep(0),
    };
    await open(page, { width: 1366, height: 768 }, "waiting", 0);
    const waitingShort = await waitForWaiting(page, "waiting");
    expectFiveStepDetail(waitingShort, "waiting 1366x768", failures);
    check(
      waitingShort.badge === "正在执行 · 第 5/5 步",
      `waiting badge: ${waitingShort.badge}`,
      failures,
    );
    check(
      waitingShort.selectedKey === "clusters",
      `waiting must open step 5, got ${waitingShort.selectedKey}`,
      failures,
    );
    check(
      waitingShort.waiting !== null,
      "waiting must render the shared cluster-waiting panel",
      failures,
    );
    check(
      waitingShort.waiting?.text.includes("正在聚类与严重度排序") === true,
      `waiting headline: ${waitingShort.waiting?.text}`,
      failures,
    );
    check(
      waitingShort.waiting?.text.includes("归因结论已就绪") === true &&
        waitingShort.waiting?.text.includes("4 条") === true,
      `waiting checklist must use the real attribution count: ${waitingShort.waiting?.text}`,
      failures,
    );
    check(
      waitingShort.waiting?.steps === 3,
      `waiting must render the three-stage checklist, got ${waitingShort.waiting?.steps}`,
      failures,
    );
    check(
      waitingShort.waiting?.progress === "运行进度 80%",
      `waiting progress must come from run.progress: ${waitingShort.waiting?.progress}`,
      failures,
    );
    check(
      waitingShort.waiting?.skeleton === true,
      "waiting must render the cluster skeletons",
      failures,
    );
    check(
      waitingShort.launchDisabled === true,
      "the full-run launch must stay disabled while clustering",
      failures,
    );
    await screenshot(page, `${evidencePrefix}-waiting-1366x768.png`);

    await open(page, { width: 1500, height: 900 }, "waiting-hero", 0);
    const waitingHero = await waitForWaiting(page, "waiting-hero");
    expectFiveStepDetail(waitingHero, "waiting 1500x900", failures);
    await screenshot(page, `${evidencePrefix}-waiting-1500x900.png`);
    await evaluate(
      page,
      `document.querySelector("[data-testid='cluster-waiting']").scrollIntoView({ block: "start" })`,
    );
    await new Promise((resolve) => setTimeout(resolve, 300));
    await screenshot(page, `${evidencePrefix}-waiting-card-1500x900.png`);

    fixture = {
      detail: runDetail("running", {
        controlState: "paused",
        canPause: false,
        canResume: true,
      }),
      range: rangeStep(),
      attribution: attributionStep(4),
      clusters: clustersStep(0),
    };
    await open(page, { width: 1366, height: 768 }, "paused", 0);
    const paused = await waitForWaiting(page, "paused");
    expectFiveStepDetail(paused, "paused 1366x768", failures);
    check(
      paused.badge === "已暂停",
      `paused badge: ${paused.badge}`,
      failures,
    );
    check(
      paused.waiting?.paused === true,
      "paused waiting must freeze the panel",
      failures,
    );
    check(
      paused.waiting?.pulseCount === 0,
      "paused waiting must stop the pulse animations",
      failures,
    );
    check(
      paused.waiting?.text.includes("聚类已暂停") === true,
      `paused waiting copy: ${paused.waiting?.text}`,
      failures,
    );
    await screenshot(page, `${evidencePrefix}-paused-waiting-1366x768.png`);

    const clusterCount = 10;
    fixture = {
      detail: runDetail("completed", { clusters: clusterCount }),
      range: rangeStep(),
      clusters: clustersStep(clusterCount),
      attribution: attributionStep(clusterCount),
    };
    const completed = await open(
      page,
      { width: 1366, height: 768 },
      "completed",
      clusterCount,
    );
    expectFiveStepDetail(completed, "completed 1366x768", failures);
    check(
      completed.badge === "✓ 已完成 · 仅聚类",
      `completed badge: ${completed.badge}`,
      failures,
    );
    check(
      completed.selectedKey === "clusters",
      `completed must open step 5, got ${completed.selectedKey}`,
      failures,
    );
    check(
      completed.launchDisabled === false,
      "the full-run launch must be enabled after clustering",
      failures,
    );
    check(
      completed.root.scrollHeight > completed.root.clientHeight,
      "completed 1366x768: multiple clusters must overflow the page scroller",
      failures,
    );
    check(
      completed.modeHeight <= 64,
      `mode note must stay a compact strip, got ${completed.modeHeight}`,
      failures,
    );
    await screenshot(page, `${evidencePrefix}-completed-1366x768.png`);
    const bottom = await evaluate(
      page,
      `(() => {
        const root = document.querySelector("[data-testid='evolution-cluster-preview']");
        root.scrollTop = root.scrollHeight;
        const clusters = [...document.querySelectorAll(".cluster")];
        const last = clusters[clusters.length - 1]?.getBoundingClientRect();
        return last
          ? { lastTop: last.top, lastBottom: last.bottom, innerHeight, scrollTop: root.scrollTop }
          : null;
      })()`,
    );
    check(
      bottom && bottom.scrollTop > 0,
      "completed multi-cluster page must scroll",
      failures,
    );
    check(
      bottom &&
        bottom.lastTop >= 0 &&
        bottom.lastBottom <= bottom.innerHeight + 1,
      `the last cluster must be reachable: ${JSON.stringify(bottom)}`,
      failures,
    );
    await screenshot(page, `${evidencePrefix}-completed-1366x768-scrolled.png`);

    const completedHero = await open(
      page,
      { width: 1500, height: 900 },
      "completed-hero",
      clusterCount,
    );
    expectFiveStepDetail(completedHero, "completed 1500x900", failures);
    await screenshot(page, `${evidencePrefix}-completed-1500x900.png`);

    const completedTall = await open(
      page,
      { width: 1366, height: 1080 },
      "completed-tall",
      clusterCount,
    );
    expectFiveStepDetail(completedTall, "completed 1366x1080", failures);
    expectStable(
      completed,
      completedTall,
      "completed 1366x768 vs 1366x1080",
      failures,
    );
    await screenshot(page, `${evidencePrefix}-completed-1366x1080.png`);

    // The stale-cache path the progress-unit invalidation exists for: open step
    // 5 while waiting (caching an empty payload), switch to step 4, let the run
    // complete through the 15s poll, then open step 5 again. Without the
    // invalidation the cached empty payload is still within staleTime and the
    // page would keep showing the waiting card.
    fixture = {
      detail: runDetail("running"),
      range: rangeStep(),
      attribution: attributionStep(4),
      clusters: clustersStep(0),
    };
    await open(page, { width: 1366, height: 768 }, "stale-cache", 0);
    await waitForWaiting(page, "stale-cache");
    await evaluate(
      page,
      `document.querySelector(".stepper [data-step-key='attribution']").click()`,
    );
    const step4 = await waitForDocument(
      page.session,
      `document.querySelector(".stepper [data-step-key='attribution']")?.classList.contains("selected") &&
        document.body.innerText.includes("第 4 步 · 对象归因")`,
      "step 4 attribution content",
    );
    check(step4 === true, "the user must be able to sit on step 4", failures);
    fixture = {
      detail: runDetail("completed", { clusters: clusterCount }),
      range: rangeStep(),
      clusters: clustersStep(clusterCount),
      attribution: attributionStep(clusterCount),
    };
    const completedWhileAway = await waitForDocument(
      page.session,
      `document.querySelector("[data-testid='cluster-status']")?.textContent?.includes("已完成")`,
      "completed run shell while step 4 is open",
      40_000,
    );
    check(
      completedWhileAway === true,
      "the run shell must advance while step 4 is open",
      failures,
    );
    await evaluate(
      page,
      `document.querySelector(".stepper [data-step-key='clusters']").click()`,
    );
    const advanced = await waitForDocument(
      page.session,
      `[...document.querySelectorAll(".cluster")].length === ${clusterCount}`,
      "clusters after returning to step 5",
      10_000,
    );
    check(
      advanced === true,
      "returning to step 5 must refetch the completed clusters instead of the cached empty payload",
      failures,
    );
    await screenshot(page, `${evidencePrefix}-completed-auto-refresh-1366x768.png`);

    check(
      mockFailures.length === 0,
      `mock handler failures: ${mockFailures.join(" | ")}`,
      failures,
    );
    assert.deepEqual(
      failures,
      [],
      `${failures.join("\n")}\n\nVite:\n${webLogs}\n\nAPI:\n${apiLogs}`,
    );
    assert.deepEqual(violations, [], `${violations.join("\n")}\n\nVite:\n${webLogs}`);
  } finally {
    await page.session.send("Emulation.clearDeviceMetricsOverride").catch(() => {});
    await page.close();
  }
});
