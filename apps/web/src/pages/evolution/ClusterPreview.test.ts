// @vitest-environment jsdom

import { flushPromises, mount } from "@vue/test-utils";
import { QueryClient, VueQueryPlugin } from "@tanstack/vue-query";
import { http, HttpResponse } from "msw";
import { createPinia, setActivePinia } from "pinia";
import {
  afterAll,
  afterEach,
  beforeAll,
  beforeEach,
  describe,
  expect,
  it,
} from "vitest";

import { queryKeys } from "../../api/queryKeys";
import { createAppRouter } from "../../router";
import { signInWithWorkspace, testWorkspace } from "../../test/auth";
import { server } from "../../test/server";
import ClusterPreview from "./ClusterPreview.vue";

const workspaceId = "ws-test";
const runId = "run-cluster";
const runPath = `/workspaces/${workspaceId}/evolution/cluster/${runId}`;
const detailPath = `/api/workspaces/${workspaceId}/evolution/runs/${runId}`;
const rangePath = `${detailPath}/steps/range`;
const clustersPath = `${detailPath}/steps/clusters`;
const attributionPath = `${detailPath}/steps/attribution`;
const launchPath = `/api/workspaces/${workspaceId}/evolution/runs`;
const targetsPath = `/api/workspaces/${workspaceId}/evolution/targets`;

type RunStatus =
  | "preparing"
  | "running"
  | "completed"
  | "blocked"
  | "failed"
  | "interrupted";

const STEP_TITLES = [
  "选择范围",
  "Session 关联",
  "潜在 bad case",
  "对象归因",
  "聚类与严重度",
  "迭代优化",
  "测试集终评",
] as const;
const STEP_KEYS = [
  "range",
  "sessions",
  "potential",
  "attribution",
  "clusters",
  "iteration",
  "final",
] as const;

interface RunDetailOptions {
  controlState?: "running" | "paused" | "pause_requested";
  canPause?: boolean;
  canResume?: boolean;
  clusters?: number;
  errorMessage?: string;
  targetName?: string;
  unit?: number;
  forcedActive?: string[];
}

function clusterSteps(
  unit: number,
  status: RunStatus,
  forcedActive: string[] = [],
) {
  return STEP_KEYS.map((key, index) => {
    let stepStatus: "done" | "active" | "pending";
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

function runDetail(status: RunStatus, options: RunDetailOptions = {}) {
  const unit =
    options.unit ?? (status === "completed" ? 5 : status === "preparing" ? 0 : 4);
  const failed = status === "failed";
  const blocked = status === "blocked";
  const interrupted = status === "interrupted";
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
      name: options.targetName ?? "synthetic-review",
      version: "synthetic-1",
    },
    window: { from: "2026-10-01", to: "2026-10-31" },
    models: ["glm-5.3"],
    policy: { preset: "default" },
    cacheEnabled: false,
    createdBy: "Administrator",
    createdAt: "2026-11-17T08:00:00+08:00",
    status,
    controlState: options.controlState ?? "running",
    canPause:
      options.canPause ?? (status === "preparing" || status === "running"),
    canResume: options.canResume ?? options.controlState === "paused",
    error:
      failed || blocked || interrupted
        ? {
            stage: "clusters",
            message:
              options.errorMessage ??
              (blocked ? "归因引擎暂时不可用" : "聚类阶段连接中断"),
            at: "2026-11-17T09:00:00+08:00",
          }
        : null,
    stats: {
      sessions: 1,
      versionUnresolvedSessions: 0,
      badCases: 2,
      potential: 2,
      attributed: 2,
      reused: 0,
      clusters: options.clusters ?? 1,
      byCategory: { flow: 0, context: 0, model: 0, prompt: 2, error: 0 },
    },
    progress: {
      unit,
      total: 5,
      percent: status === "completed" ? 100 : Math.round((unit * 100) / 5),
      stageLabel,
      doneRounds: 0,
      accepted: 0,
    },
    blockedStage: blocked ? "attribution" : null,
    retryAttempts: blocked ? 1 : 0,
    nextRetryAt: null,
    final: null,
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
    steps: options.forcedActive
      ? clusterSteps(unit, status, options.forcedActive)
      : clusterSteps(unit, status),
  };
}

function rangeStep(cacheEnabled = true, attributionPackageId?: string) {
  return {
    key: "range",
    index: 0,
    title: "选择范围",
    status: "done",
    clickable: true,
    detail: null,
    payload: {
      condition: {
        evolutionObjectId: "tgt-range",
        targetType: "skill",
        targetName: "synthetic-review",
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
        cacheEnabled,
        attributionPackageId,
        workspaceId,
      },
      stats: { sessions: 1, badCases: 2, potential: 2 },
    },
  };
}

function clustersStep(count = 1) {
  return {
    key: "clusters",
    index: 4,
    title: "聚类与严重度",
    status: "done",
    clickable: true,
    detail: null,
    payload: {
      clusters: Array.from({ length: count }, (_, index) => ({
        clusterId: `cluster-${index + 1}`,
        title: `长文档分块上下文丢失 ${index + 1}`,
        description: "长文档分块时上下文被截断，模型缺少前文。",
        category: "prompt",
        caseCount: 1,
        confidence: 0.74,
        severity: 5.2 - index,
        rank: index + 1,
        cases: [
          {
            badCaseId: `badcase-123456789${index}`,
            title: "分块后缺少前文",
            objectName: "synthetic-review",
            badCaseType: "prompt",
            triggerAt: "2026-10-20T10:00:00+08:00",
            createdAt: "2026-10-20T10:05:00+08:00",
            attributionId: `attr-${index + 1}`,
            reportRevision: `rev-${index + 1}`,
            sessionId: "session-1",
            reportCategory: "prompt" as const,
            reportConclusion: "attributed" as const,
            reportDescription: "分块后缺少前文",
            reportConfidence: 0.74,
            reportAt: "2026-10-20T10:05:00+08:00",
          },
        ],
      })),
    },
  };
}

function waitingClustersStep() {
  return {
    ...clustersStep(0),
    status: "active",
  };
}

function attributionStep() {
  return {
    key: "attribution",
    index: 3,
    title: "对象归因",
    status: "done",
    clickable: true,
    detail: null,
    payload: {
      summary: {
        potential: 2,
        reports: 8,
        reused: 0,
        fresh: 2,
        nonTarget: 0,
      },
      rows: [
        {
          badCaseId: "badcase-1234567890",
          sessionId: "session-1",
          attributionId: "attr-1",
          category: "prompt",
          description: "长文档分块时上下文被截断。",
          source: "fresh",
          confidence: 0.8,
        },
      ],
    },
  };
}

async function mountPage(
  workspaceRole: "global_admin" | "space_admin" | "member" = "global_admin",
  path = runPath,
  options: {
    preloadedRun?: Record<string, unknown>;
    staleTime?: number;
  } = {},
) {
  const pinia = createPinia();
  setActivePinia(pinia);
  signInWithWorkspace(
    {
      id: "user-1",
      username: "admin",
      displayName: "Administrator",
      role: "admin",
      mustChangePassword: false,
    },
    [testWorkspace({ role: workspaceRole })],
  );
  const router = createAppRouter();
  await router.push(path);
  await router.isReady();
  const queryClient = new QueryClient({
    defaultOptions: {
      queries: {
        gcTime: 0,
        retry: false,
        staleTime: options.staleTime ?? 0,
      },
    },
  });
  if (options.preloadedRun) {
    queryClient.setQueryData(
      queryKeys.evolutionRun(workspaceId, runId),
      options.preloadedRun,
    );
  }
  const wrapper = mount(ClusterPreview, {
    global: {
      plugins: [
        [VueQueryPlugin, { queryClient }],
        pinia,
        router,
      ],
    },
  });
  await flushPromises();
  await flushPromises();
  return { wrapper, router };
}

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
beforeEach(() => {
  server.use(http.get(targetsPath, () => HttpResponse.json({ items: [] })));
});
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

describe("cluster preview page", () => {
  it("renders the five-step detail and input panel while preparing", async () => {
    const requests: string[] = [];
    server.use(
      http.get(detailPath, () => {
        requests.push("detail");
        return HttpResponse.json(runDetail("preparing"));
      }),
      http.get(rangePath, () => {
        requests.push("range");
        return HttpResponse.json(rangeStep());
      }),
      http.get(clustersPath, () => {
        requests.push("clusters");
        return HttpResponse.json(clustersStep());
      }),
      http.get(attributionPath, () => {
        requests.push("attribution");
        return HttpResponse.json(attributionStep());
      }),
    );

    const { wrapper } = await mountPage();

    expect(requests).toContain("detail");
    expect(requests).toContain("range");
    expect(requests).not.toContain("clusters");
    expect(requests).not.toContain("attribution");
    expect(wrapper.get("[data-testid='cluster-status']").text()).toBe("准备中");
    expect(wrapper.text()).toContain("synthetic-review synthetic-1 自进化");
    expect(wrapper.text()).toContain("目标与输入");
    expect(wrapper.text()).toContain("时间段内当前空间上报的 bad case 是本次聚类分析的候选集");
    expect(wrapper.text()).toContain("关联 Session");
    expect(wrapper.text()).toContain("潜在 bad case");
    expect(wrapper.find("[data-testid='run-workspace']").exists()).toBe(false);
    expect(wrapper.findAll(".stepper [data-step-key]")).toHaveLength(5);
    expect(wrapper.get(".xstep.selected").attributes("data-step-key")).toBe("range");
    expect(wrapper.text()).toContain("第 1 步 · 选择范围");
    expect(wrapper.text()).toContain("五步详情");
    expect(wrapper.text()).toContain("执行日志");
    expect(wrapper.text()).toContain("仅聚类分析");
    expect(wrapper.get(".mode-hint").text()).toContain("聚类完成后");
    expect(
      wrapper.get("[data-testid='cluster-launch-full']").attributes("disabled"),
    ).toBeDefined();
    expect(wrapper.text()).not.toContain("正在准备聚类结果");
    expect(wrapper.findAll(".cluster")).toHaveLength(0);
    wrapper.unmount();
  });

  it("renders the cluster waiting panel with real run progress while clustering", async () => {
    const requests: string[] = [];
    server.use(
      http.get(detailPath, () => {
        requests.push("detail");
        return HttpResponse.json(runDetail("running"));
      }),
      http.get(rangePath, () => {
        requests.push("range");
        return HttpResponse.json(rangeStep());
      }),
      http.get(attributionPath, () => {
        requests.push("attribution");
        return HttpResponse.json(attributionStep());
      }),
      http.get(clustersPath, () => {
        requests.push("clusters");
        return HttpResponse.json(waitingClustersStep());
      }),
    );

    const { wrapper } = await mountPage();

    expect(requests).toContain("clusters");
    expect(requests).toContain("attribution");
    expect(wrapper.get("[data-testid='cluster-status']").text()).toBe(
      "正在执行 · 第 5/5 步",
    );
    const stepper = wrapper.findAll(".stepper [data-step-key]");
    expect(stepper).toHaveLength(5);
    expect(stepper.filter((step) => step.classes("done"))).toHaveLength(4);
    expect(stepper[4]?.classes()).toContain("active");
    expect(wrapper.text()).toContain("目标与输入");
    const waiting = wrapper.get("[data-testid='cluster-waiting']");
    expect(waiting.text()).toContain("正在聚类与严重度排序");
    expect(waiting.text()).toContain("归因结论已就绪");
    expect(waiting.text()).toContain("8 条");
    expect(waiting.findAll(".cw-step")).toHaveLength(3);
    expect(waiting.text()).toContain("运行进度 80%");
    expect(waiting.find(".cw-skeleton").exists()).toBe(true);
    expect(waiting.text()).toContain("聚类在后台继续");
    expect(
      wrapper.get("[data-testid='cluster-launch-full']").attributes("disabled"),
    ).toBeDefined();
    expect(wrapper.text()).not.toContain("第 6/7");
    const detailRequestsBeforeRefresh = requests.filter(
      (request) => request === "detail",
    ).length;
    await wrapper.get("[data-testid='cluster-waiting-refresh']").trigger("click");
    await flushPromises();
    expect(
      requests.filter((request) => request === "detail").length,
    ).toBeGreaterThan(detailRequestsBeforeRefresh);
    wrapper.unmount();
  });

  it("freezes the waiting copy and skeleton for a paused run", async () => {
    server.use(
      http.get(detailPath, () =>
        HttpResponse.json(
          runDetail("running", {
            controlState: "paused",
            canPause: false,
            canResume: true,
          }),
        ),
      ),
      http.get(rangePath, () => HttpResponse.json(rangeStep())),
      http.get(attributionPath, () => HttpResponse.json(attributionStep())),
      http.get(clustersPath, () => HttpResponse.json(waitingClustersStep())),
    );

    const { wrapper } = await mountPage();

    expect(wrapper.get("[data-testid='cluster-status']").text()).toBe("已暂停");
    const waiting = wrapper.get("[data-testid='cluster-waiting']");
    expect(waiting.classes()).toContain("is-paused");
    expect(waiting.text()).toContain("聚类已暂停");
    expect(waiting.find(".pulse").exists()).toBe(false);
    expect(waiting.text()).toContain("当前进度已保留");
    expect(wrapper.get(".control-note").text()).toContain("已暂停");
    expect(wrapper.get(".control-button").text()).toContain("继续执行");
    wrapper.unmount();
  });

  it("renders the completed five-step result and enables the full-run launch", async () => {
    const requests: string[] = [];
    server.use(
      http.get(detailPath, () => {
        requests.push("detail");
        return HttpResponse.json(runDetail("completed"));
      }),
      http.get(rangePath, () => {
        requests.push("range");
        return HttpResponse.json(rangeStep(false));
      }),
      http.get(clustersPath, () => {
        requests.push("clusters");
        return HttpResponse.json(clustersStep());
      }),
      http.get(attributionPath, () => {
        requests.push("attribution");
        return HttpResponse.json(attributionStep());
      }),
    );

    const { wrapper } = await mountPage();

    expect(requests).toContain("range");
    expect(requests).toContain("clusters");
    expect(requests).toContain("attribution");
    expect(wrapper.get("[data-testid='cluster-status']").text()).toBe(
      "✓ 已完成 · 仅聚类",
    );
    expect(wrapper.text()).toContain("目标与输入");
    expect(wrapper.find("[data-testid='cluster-workspace']").exists()).toBe(true);
    const stepper = wrapper.findAll(".stepper [data-step-key]");
    expect(stepper).toHaveLength(5);
    expect(stepper.every((step) => step.classes("done"))).toBe(true);
    expect(wrapper.text()).toContain("2026-10-01 ~ 2026-10-31");
    expect(wrapper.text()).toContain("默认策略");
    expect(wrapper.text()).toContain("不复用缓存");

    const clusters = wrapper.findAll(".cluster");
    expect(clusters).toHaveLength(1);
    expect(clusters[0]?.text()).toContain("长文档分块上下文丢失");
    expect(clusters[0]?.text()).toContain("报告 ×1");
    expect(wrapper.text()).toContain("来源归因报告");
    expect(clusters[0]?.text()).toContain("置信度 74%");
    expect(clusters[0]?.text()).toContain("严重程度 5.2");
    expect(wrapper.text()).toContain("聚类问题描述");
    expect(wrapper.text()).toContain("分块后缺少前文");
    const caseLink = wrapper.get("td.source-case a");
    expect(caseLink.attributes("href")).toBe(
      `/workspaces/${workspaceId}/sessions/session-1/errors?case=badcase-1234567890&tab=desc`,
    );
    expect(caseLink.attributes("target")).toBe("_blank");
    const reportLink = wrapper.get("td.attr-report a");
    expect(reportLink.attributes("href")).toBe(
      `/workspaces/${workspaceId}/sessions/session-1/errors?case=badcase-1234567890&tab=attr&at=attr-1&revision=rev-1`,
    );
    expect(reportLink.text()).toBe("attr-1");
    expect(
      wrapper.get("[data-testid='cluster-launch-full']").attributes("disabled"),
    ).toBeUndefined();
    expect(wrapper.find(".mode-hint").exists()).toBe(false);
    wrapper.unmount();
  });

  it.each([
    { cacheEnabled: true, packageId: undefined },
    { cacheEnabled: false, packageId: "uploaded-skill-2" },
    { cacheEnabled: false, packageId: undefined },
  ])("launches a full run preserving cache=$cacheEnabled and package=$packageId", async ({ cacheEnabled, packageId }) => {
    const bodies: Record<string, unknown>[] = [];
    server.use(
      http.get(detailPath, () => HttpResponse.json(runDetail("completed"))),
      http.get(rangePath, () => HttpResponse.json(rangeStep(cacheEnabled, packageId))),
      http.get(clustersPath, () => HttpResponse.json(clustersStep())),
      http.get(attributionPath, () => HttpResponse.json(attributionStep())),
      http.get(
        `/api/workspaces/${workspaceId}/evolution/runs/run-full`,
        () => new HttpResponse(null, { status: 404 }),
      ),
      http.post(launchPath, async ({ request }) => {
        bodies.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json(
          { runId: "run-full", jobId: "job-full", status: "preparing" },
          { status: 202 },
        );
      }),
    );

    const { wrapper, router } = await mountPage();
    const navigated = new Promise<string>((resolve) => {
      router.afterEach((to) => resolve(to.path));
    });
    await wrapper.get("[data-testid='cluster-launch-full']").trigger("click");
    await flushPromises();
    await flushPromises();

    expect(bodies).toHaveLength(1);
    expect(bodies[0]).toMatchObject({
      evolutionObjectId: "tgt-range",
      targetType: "skill",
      targetName: "synthetic-review",
      targetVersion: "synthetic-1",
      from: "2026-10-01",
      to: "2026-10-31",
      mode: "full",
      cacheEnabled,
      policy: { preset: "default" },
    });
    if (packageId) expect(bodies[0]?.attributionPackageId).toBe(packageId);
    else expect(bodies[0]).not.toHaveProperty("attributionPackageId");
    expect(await navigated).toBe(`/workspaces/${workspaceId}/evolution/runs/run-full`);
    wrapper.unmount();
  });

  it.each([
    {
      status: "blocked" as const,
      badge: "已阻塞",
      headline: "聚类等待恢复",
      banner: ".blocked-banner",
      control: null,
      frozen: true,
    },
    {
      status: "interrupted" as const,
      badge: "已中断",
      headline: "聚类等待恢复",
      banner: ".interrupted-banner",
      control: null,
      frozen: true,
    },
    {
      status: "running" as const,
      badge: "暂停中",
      headline: "聚类已暂停",
      banner: null,
      control: "暂停中…",
      frozen: true,
    },
  ])("renders the $status recovery state in the header and waiting card", async ({ status, badge, headline, banner, control, frozen }) => {
    server.use(
      http.get(detailPath, () =>
        HttpResponse.json(
          runDetail(status, {
            controlState: status === "running" ? "pause_requested" : "running",
            canPause: status === "running",
            forcedActive: ["clusters"],
          }),
        ),
      ),
      http.get(rangePath, () => HttpResponse.json(rangeStep())),
      http.get(attributionPath, () => HttpResponse.json(attributionStep())),
      http.get(clustersPath, () => HttpResponse.json(waitingClustersStep())),
    );

    const { wrapper } = await mountPage();

    expect(wrapper.get("[data-testid='cluster-status']").text()).toBe(badge);
    if (banner) {
      expect(wrapper.find(banner).exists()).toBe(true);
    }
    const waiting = wrapper.get("[data-testid='cluster-waiting']");
    expect(waiting.text()).toContain(headline);
    if (frozen) {
      expect(waiting.classes()).toContain("is-paused");
    }
    if (control) {
      expect(wrapper.text()).toContain(control);
    }
    wrapper.unmount();
  });

  it("surfaces the attribution review badge for cluster runs", async () => {
    server.use(
      http.get(detailPath, () =>
        HttpResponse.json({
          ...runDetail("running", { unit: 3 }),
          attributionReview: { phase: "review", version: 1 },
        }),
      ),
      http.get(rangePath, () => HttpResponse.json(rangeStep())),
      http.get(attributionPath, () => HttpResponse.json(attributionStep())),
      http.get(`${detailPath}/attribution-jobs`, () =>
        HttpResponse.json({ items: [] }),
      ),
    );

    const { wrapper } = await mountPage();

    expect(wrapper.get("[data-testid='cluster-status']").text()).toBe(
      "待人工复核 · 对象归因",
    );
    expect(wrapper.get(".stepper .xstep.active").attributes("data-step-key")).toBe(
      "attribution",
    );
    wrapper.unmount();
  });

  it("marks an empty attribution review as completed", async () => {
    server.use(
      http.get(detailPath, () =>
        HttpResponse.json({
          ...runDetail("completed", { clusters: 0 }),
          attributionReview: { phase: "empty", version: 1 },
        }),
      ),
      http.get(rangePath, () => HttpResponse.json(rangeStep())),
      http.get(attributionPath, () => HttpResponse.json(attributionStep())),
      http.get(clustersPath, () => HttpResponse.json(clustersStep(0))),
    );

    const { wrapper } = await mountPage();

    const badge = wrapper.get("[data-testid='cluster-status']");
    expect(badge.text()).toBe("已完成 · 复核名单为空");
    expect(badge.classes()).toContain("accepted");
    wrapper.unmount();
  });

  it("redirects a full run opened through the cluster route", async () => {
    server.use(
      http.get(detailPath, () =>
        HttpResponse.json({ ...runDetail("running"), mode: "full" }),
      ),
      http.get(`${detailPath}/steps/:step`, () =>
        new HttpResponse(null, { status: 404 }),
      ),
      http.get(`${detailPath}/*`, () => new HttpResponse(null, { status: 404 })),
    );

    const { wrapper, router } = await mountPage();

    expect(router.currentRoute.value.path).toBe(
      `/workspaces/${workspaceId}/evolution/runs/${runId}`,
    );
    wrapper.unmount();
  });

  it("redirects a full run already cached as full", async () => {
    server.use(
      http.get(`${detailPath}/*`, () => new HttpResponse(null, { status: 404 })),
    );
    const fullRun = { ...runDetail("completed"), mode: "full" };
    const { wrapper, router } = await mountPage(
      "global_admin",
      runPath,
      { preloadedRun: fullRun, staleTime: 60_000 },
    );

    expect(router.currentRoute.value.path).toBe(
      `/workspaces/${workspaceId}/evolution/runs/${runId}`,
    );
    wrapper.unmount();
  });

  it("renders the run failure banner and the failed cluster state", async () => {
    server.use(
      http.get(detailPath, () =>
        HttpResponse.json(
          runDetail("failed", { forcedActive: ["clusters"] }),
        ),
      ),
      http.get(rangePath, () => HttpResponse.json(rangeStep())),
      http.get(attributionPath, () => HttpResponse.json(attributionStep())),
      http.get(clustersPath, () => HttpResponse.json(waitingClustersStep())),
    );

    const { wrapper } = await mountPage();

    expect(wrapper.get("[data-testid='cluster-status']").text()).toBe("失败");
    expect(wrapper.get(".error-banner").text()).toContain("聚类阶段连接中断");
    expect(wrapper.get("[data-testid='cluster-failed']").text()).toContain(
      "聚类中断，运行已停止",
    );
    expect(wrapper.findAll(".cluster")).toHaveLength(0);
    wrapper.unmount();
  });

  it("renders an empty cluster result without fabricating clusters", async () => {
    server.use(
      http.get(detailPath, () =>
        HttpResponse.json(runDetail("completed", { clusters: 0 })),
      ),
      http.get(rangePath, () => HttpResponse.json(rangeStep())),
      http.get(clustersPath, () => HttpResponse.json(clustersStep(0))),
      http.get(attributionPath, () => HttpResponse.json(attributionStep())),
    );

    const { wrapper } = await mountPage();

    expect(wrapper.get("[data-testid='cluster-status']").text()).toContain(
      "已完成",
    );
    expect(wrapper.get("[data-testid='cluster-empty']").text()).toContain(
      "聚类完成，没有生成问题簇",
    );
    expect(wrapper.findAll(".cluster")).toHaveLength(0);
    wrapper.unmount();
  });

  it("hides the pause control for a read-only member", async () => {
    server.use(
      http.get(detailPath, () => HttpResponse.json(runDetail("running"))),
      http.get(rangePath, () => HttpResponse.json(rangeStep())),
      http.get(attributionPath, () => HttpResponse.json(attributionStep())),
      http.get(clustersPath, () => HttpResponse.json(waitingClustersStep())),
    );

    const { wrapper } = await mountPage("member");

    expect(wrapper.findAll(".control-button")).toHaveLength(0);
    wrapper.unmount();
  });

  it("hides the blocked retry from a read-only member", async () => {
    server.use(
      http.get(detailPath, () =>
        HttpResponse.json(
          runDetail("blocked", { forcedActive: ["clusters"] }),
        ),
      ),
      http.get(rangePath, () => HttpResponse.json(rangeStep())),
      http.get(attributionPath, () => HttpResponse.json(attributionStep())),
      http.get(clustersPath, () => HttpResponse.json(waitingClustersStep())),
    );

    const { wrapper } = await mountPage("member");

    expect(wrapper.find(".blocked-banner").exists()).toBe(true);
    expect(wrapper.find("[data-testid='run-retry']").exists()).toBe(false);
    wrapper.unmount();
  });

  it("opens the execution log tab without requesting steps or showing hidden jumps", async () => {
    const stepRequests: string[] = [];
    server.use(
      http.get(detailPath, () => HttpResponse.json(runDetail("completed"))),
      http.get(rangePath, () => {
        stepRequests.push("range");
        return HttpResponse.json(rangeStep());
      }),
      http.get(clustersPath, () => {
        stepRequests.push("clusters");
        return HttpResponse.json(clustersStep());
      }),
      http.get(attributionPath, () => {
        stepRequests.push("attribution");
        return HttpResponse.json(attributionStep());
      }),
      http.get(`${detailPath}/events`, () =>
        HttpResponse.json({
          items: [
            {
              seq: 1,
              runId,
              createdAt: "2026-11-17T08:00:00+08:00",
              level: "info",
              stage: "prepare",
              eventType: "step_advanced",
              message: "运行已受理",
              stepIndex: 0,
              payload: {},
            },
            {
              seq: 2,
              runId,
              createdAt: "2026-11-17T08:01:00+08:00",
              level: "info",
              stage: "iteration",
              eventType: "patch_generated",
              message: "隐藏步骤事件",
              stepIndex: 5,
              payload: {},
            },
          ],
          nextSeq: 2,
          hasMore: false,
        }),
      ),
    );

    const { wrapper } = await mountPage("global_admin", `${runPath}?tab=logs`);

    expect(wrapper.find("[data-testid='run-log-panel']").exists()).toBe(true);
    expect(wrapper.text()).toContain("运行已受理");
    expect(wrapper.text()).toContain("隐藏步骤事件");
    expect(wrapper.findAll(".jump")).toHaveLength(1);
    expect(wrapper.text()).not.toContain("step 6");
    expect(wrapper.findAll(".stepper")).toHaveLength(0);
    expect(stepRequests).toEqual([]);
    wrapper.unmount();
  });
});
