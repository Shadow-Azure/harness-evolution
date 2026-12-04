// @vitest-environment jsdom

import type { EvolutionRunCard, EvolutionStepAttribution } from "@harness/contracts";
import { QueryClient, VueQueryPlugin } from "@tanstack/vue-query";
import { flushPromises, mount } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";

import { server } from "../../../test/server";
import StepAttribution from "./StepAttribution.vue";

const workspaceId = "ws-test";
const runId = "run-observed";
const endpoint = `/api/workspaces/${workspaceId}/evolution/runs/${runId}/attribution-jobs`;

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => server.resetHandlers());
afterAll(() => server.close());

const step = {
  key: "attribution",
  index: 3,
  title: "对象归因",
  status: "active",
  clickable: true,
  payload: {
    summary: { potential: 2, reused: 1, fresh: 1, nonTarget: 0, objectLevel: 0, objectLevelAttributed: 0, objectLevelSkipped: 0 },
    rows: [],
  },
} as EvolutionStepAttribution;

const run = {
  runId,
  controlState: "running",
  canPause: false,
  canResume: false,
  degraded: false,
  title: "归因观测",
  mode: "full",
  policy: { preset: "default" },
  cacheEnabled: true,
  target: { type: "skill", name: "Explore", version: "v1", subDir: "skills/Explore", matchByName: false },
  window: { from: null, to: null },
  models: [],
  createdBy: null,
  createdAt: "2026-11-18T10:00:00+08:00",
  status: "blocked",
  error: null,
  stats: {
    sessions: 1,
    versionUnresolvedSessions: 0,
    badCases: 2,
    potential: 2,
    attributed: 1,
    reused: 1,
    clusters: 0,
    byCategory: { flow: 0, context: 0, model: 1, prompt: 0, error: 0 },
  },
  progress: {
    unit: 3,
    total: 7,
    percent: 43,
    stageLabel: "对象归因中",
    doneRounds: 0,
    accepted: 0,
  },
  final: null,
} satisfies EvolutionRunCard;

function failedJob() {
  return {
    jobId: "job-failed",
    runId,
    source: "prepare",
    status: "failed",
    progress: 0.5,
    attempt: 1,
    maxAttempts: 3,
    cancelRequested: false,
    observation: {
      total: 2,
      completed: 2,
      created: 1,
      reused: 0,
      failed: 1,
      nonTarget: 0,
      averageLatencyMs: 320,
      p95LatencyMs: 610,
      tokenCount: 128,
      warningCount: 1,
      evidenceCoverageRate: 0.5,
      executor: "agent-skill-stub-v1",
      skillRevision: "default@r2",
      contextHash: null,
    },
    error: "rate limited",
    createdAt: "2026-11-18T10:00:00+08:00",
    startedAt: "2026-11-18T10:00:01+08:00",
    finishedAt: "2026-11-18T10:00:03+08:00",
  };
}

function skippedJob() {
  return {
    ...failedJob(),
    jobId: "job-skipped",
    status: "completed",
    error: null,
    observation: {
      ...failedJob().observation,
      total: 4,
      completed: 4,
      created: 1,
      failed: 0,
      evidenceSkipped: 3,
      evidenceSkipReasons: {
        UPSTREAM_NOT_AVAILABLE: 2,
        SESSION_TREE_UNAVAILABLE: 1,
      },
      evidenceSkips: [
        {
          badCaseId: "case-skip-1",
          reason: "UPSTREAM_NOT_AVAILABLE",
          detail: "trace expired",
        },
      ],
      evidenceSkipsTruncated: 2,
    },
  };
}

describe("attribution job observability", () => {
  it("renders all category labels and keeps verdicts with no category distinct", async () => {
    server.use(http.get(endpoint, () => HttpResponse.json({ items: [] })));
    const cases = [
      ["attributed", "model", "模型问题"],
      ["attributed", "prompt", "提示词问题"],
      ["attributed", "error", "错误"],
      ["attributed", "flow", "流程"],
      ["attributed", "context", "上下文"],
      ["non_target", null, "非该对象问题"],
      ["inconclusive", null, "证据不足"],
      [null, null, "非该对象问题"],
    ] as const;
    const rows = cases.map(([conclusion, category], index) => ({
      conclusion,
      category,
      attributionId: `report-${index}`,
      excluded: false,
      objectLevel: false,
      badCaseId: `case-${index}`,
      sessionId: "session-1",
      description: "合成报告",
      confidence: null,
      source: "fresh" as const,
    }));
    const wrapper = mount(StepAttribution, {
      props: { wid: workspaceId, run, step: { ...step, payload: { ...step.payload, rows } } },
      global: { plugins: [[VueQueryPlugin, { queryClient: new QueryClient() }]] },
    });
    await flushPromises();
    expect(wrapper.findAll("tbody .type-chip").map((chip) => chip.text()))
      .toEqual(cases.map(([, , label]) => label));
    wrapper.unmount();
  });

  it("renders sanitized metrics and retries only the failed durable job", async () => {
    let retries = 0;
    server.use(
      http.get(endpoint, () => HttpResponse.json({ items: [failedJob()] })),
      http.post(`${endpoint}/job-failed/retry`, () => {
        retries += 1;
        return HttpResponse.json(
          { ...failedJob(), status: "queued", error: null },
          { status: 202 },
        );
      }),
    );
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = mount(StepAttribution, {
      props: { wid: workspaceId, canWrite: true, step, run },
      global: { plugins: [[VueQueryPlugin, { queryClient }]] },
    });
    await flushPromises();

    expect(wrapper.get("[data-testid='attribution-job-runtime']").text()).toContain("P95 610ms");
    expect(wrapper.text()).toContain("证据覆盖 50%");
    expect(wrapper.find("[data-testid='attribution-skip-banner']").exists()).toBe(false);
    for (const controlState of ["pause_requested", "paused"] as const) {
      await wrapper.setProps({ run: { ...run, controlState } });
      expect(wrapper.find("button.primary").exists()).toBe(false);
      expect(wrapper.get("[data-testid='attribution-job-runtime']").text()).toContain("失败");
    }
    await wrapper.setProps({ run });
    await wrapper.get("button.primary").trigger("click");
    await flushPromises();
    expect(retries).toBe(1);
    queryClient.clear();
    wrapper.unmount();
  });

  it("shows skipped evidence counts and bounded reasons without faking a report", async () => {
    server.use(http.get(endpoint, () => HttpResponse.json({ items: [skippedJob()] })));
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = mount(StepAttribution, {
      props: { wid: workspaceId, canWrite: true, step, run },
      global: { plugins: [[VueQueryPlugin, { queryClient }]] },
    });
    await flushPromises();

    expect(wrapper.get("[data-testid='attribution-skipped-count']").text()).toContain("3");
    const banner = wrapper.get("[data-testid='attribution-skip-banner']").text();
    expect(banner).toContain("本次跳过 3 个 bad case 的归因");
    expect(banner).toContain("上游不可用 2");
    expect(banner).toContain("Session 树缺失 1");
    expect(banner).toContain("不会进入聚类");
    expect(banner).not.toContain("attributed");

    queryClient.clear();
    wrapper.unmount();
  });

  it("starts a missing attribution batch", async () => {
    let started = 0;
    server.use(
      http.get(endpoint, () => HttpResponse.json({ items: [] })),
      http.post(endpoint, () => {
        started += 1;
        return HttpResponse.json({ ...failedJob(), status: "queued", error: null }, { status: 202 });
      }),
    );
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = mount(StepAttribution, {
      props: { wid: workspaceId, canWrite: true, step, run },
      global: { plugins: [[VueQueryPlugin, { queryClient }]] },
    });
    await flushPromises();
    await wrapper.get("button.primary").trigger("click");
    await flushPromises();
    expect(started).toBe(1);
    queryClient.clear();
    wrapper.unmount();
  });

  it("cancels a running batch and confirms the review", async () => {
    let cancelled = 0;
    let reviewed = 0;
    const runningJob = { ...failedJob(), status: "running", error: null };
    server.use(
      http.get(endpoint, () => HttpResponse.json({ items: [runningJob] })),
      http.post(`${endpoint}/job-failed/cancel`, () => {
        cancelled += 1;
        return HttpResponse.json({ ...runningJob, status: "cancelled" });
      }),
      http.post(`/api/workspaces/${workspaceId}/evolution/runs/${runId}/attribution-review`, () => {
        reviewed += 1;
        return HttpResponse.json({ phase: "review", included: 1, excluded: 0, version: 2 });
      }),
    );
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = mount(StepAttribution, {
      props: { wid: workspaceId, canWrite: true, step, run },
      global: { plugins: [[VueQueryPlugin, { queryClient }]] },
    });
    await flushPromises();
    const cancel = wrapper.findAll("button").find((button) => button.text() === "取消");
    expect(cancel).toBeTruthy();
    await cancel!.trigger("click");
    await flushPromises();
    expect(cancelled).toBe(1);

    await wrapper.setProps({
      step: {
        ...step,
        payload: {
          ...step.payload,
          review: { phase: "review", included: 1, excluded: 0, version: 1 },
        },
      },
    });
    await flushPromises();
    const confirm = wrapper.findAll("button").find((button) => button.text() === "确认并开始聚类");
    expect(confirm).toBeTruthy();
    await confirm!.trigger("click");
    await flushPromises();
    expect(reviewed).toBe(1);
    queryClient.clear();
    wrapper.unmount();
  });

  it("describes object-level skips without claiming unavailable evidence", async () => {
    const job = {
      ...skippedJob(),
      jobId: "job-object-level",
      observation: {
        ...skippedJob().observation,
        total: 1,
        completed: 1,
        created: 0,
        reused: 0,
        failed: 0,
        nonTarget: 0,
        evidenceSkipped: 1,
        evidenceSkipReasons: { OBJECT_LEVEL_UNATTRIBUTED: 1 },
        evidenceSkips: [
          {
            badCaseId: "case-object-level",
            reason: "OBJECT_LEVEL_UNATTRIBUTED",
            detail: "agent:claude-code does not identify one member",
          },
        ],
        evidenceSkipsTruncated: 0,
      },
    };
    server.use(http.get(endpoint, () => HttpResponse.json({ items: [job] })));
    const objectLevelStep = {
      ...step,
      payload: {
        summary: { potential: 1, reused: 0, fresh: 0, nonTarget: 0, objectLevel: 1, objectLevelAttributed: 0, objectLevelSkipped: 1 },
        rows: [
          {
            badCaseId: "case-object-level",
            sessionId: "session-1",
            attributionId: "",
            excluded: false,
            category: null,
            memberId: null,
            memberName: null,
            objectLevel: true,
            description: "外部对象发现型",
            source: "skipped" as const,
            confidence: null,
          },
        ],
      },
    } satisfies EvolutionStepAttribution;
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = mount(StepAttribution, {
      props: { wid: workspaceId, canWrite: true, step: objectLevelStep, run },
      global: { plugins: [[VueQueryPlugin, { queryClient }]] },
    });
    await flushPromises();

    expect(wrapper.find("[data-testid='attribution-skipped-count']").exists()).toBe(false);
    const banner = wrapper.get("[data-testid='attribution-skip-banner']").text();
    expect(banner).toContain("本次跳过 1 个 bad case 的归因");
    expect(banner).toContain("对象级未归因 1 个");
    expect(banner).not.toContain("取证不可用");
    expect(banner).not.toContain("重试");
    expect(
      wrapper.get("[data-testid='attribution-object-level-note']").text(),
    ).toContain("对象级 case 按进化对象关联");
    expect(wrapper.get("td.membership").text()).toBe("未归因");
    expect(wrapper.get("td.report-id").text()).toBe("—");

    queryClient.clear();
    wrapper.unmount();
  });
});
