// @vitest-environment jsdom

import type { EvolutionRunCard, EvolutionStepAttribution } from "@harness/contracts";
import { QueryClient, VueQueryPlugin } from "@tanstack/vue-query";
import { flushPromises, mount } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { queryKeys } from "../../../api/queryKeys";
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
    summary: {
      potential: 2,
      reused: 1,
      fresh: 1,
      nonTarget: 0,
      objectLevel: 0,
      objectLevelAttributed: 0,
      objectLevelSkipped: 0,
      reports: 0,
      memberReports: 0,
      multiMemberCases: 0,
      failed: 0,
      jointCases: 0,
      multiObjectCases: 0,
      unattributedCases: 0,
    },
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
    failed: 0,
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

function caseFailure() {
  return {
    badCaseId: "case-timeout",
    memberId: "member-code-review",
    objectName: "code-review",
    reason: "timeout" as const,
    errorType: "TimeoutError",
    detail: "归因 Skill 运行超过 1200 秒上限后被中止。",
    attempt: 1,
    durationMs: 1_222_000,
    startedAt: "2026-12-05T23:03:20+08:00",
    finishedAt: "2026-12-05T23:23:42+08:00",
    jobId: "job-partial",
  };
}

function partialJob() {
  return {
    ...failedJob(),
    jobId: "job-partial",
    status: "completed",
    error: null,
    observation: {
      ...failedJob().observation,
      failed: 1,
      failedCases: [caseFailure()],
      failureReasons: { timeout: 1 },
      failedCasesTruncated: 0,
    },
  };
}

function partialFailureStep(): EvolutionStepAttribution {
  return {
    ...step,
    payload: {
      summary: {
        ...step.payload.summary,
        reports: 1,
        fresh: 1,
        failed: 1,
        failedCases: [caseFailure()],
      },
      rows: [
        {
          badCaseId: "case-timeout",
          sessionId: "session-1",
          attributionId: null,
          excluded: false,
          category: null,
          conclusion: "failed",
          memberId: "member-code-review",
          memberName: "code-review",
          objectLevel: false,
          joint: false,
          description: "",
          source: "failed",
          confidence: null,
          failure: caseFailure(),
        },
        {
          badCaseId: "case-ok",
          sessionId: "session-1",
          attributionId: "report-ok",
          excluded: false,
          category: "error",
          conclusion: "attributed",
          memberId: "member-deep-research",
          memberName: "deep-research",
          objectLevel: false,
          joint: false,
          description: "成功保留的报告",
          source: "fresh",
          confidence: 0.8,
        },
      ],
    },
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

const timeoutDetail = "TimeoutError: Claude Skill execution timed out";
const objectLevelReasons = new Set([
  "OBJECT_LEVEL_UNATTRIBUTED",
  "OBJECT_LEVEL_ATTRIBUTION_FAILED",
]);

function objectLevelFailureJob(input: {
  evidenceSkipped: number;
  reasons: Record<string, number>;
  skips: Array<{ badCaseId: string; reason: string; detail: string }>;
  objectLevelAttributed?: number;
}) {
  const objectLevelSkipped = Object.entries(input.reasons)
    .filter(([reason]) => objectLevelReasons.has(reason))
    .reduce((total, [, count]) => total + count, 0);
  return {
    ...skippedJob(),
    jobId: "job-object-level-failure",
    status: "completed",
    error: null,
    observation: {
      ...skippedJob().observation,
      total: input.evidenceSkipped,
      completed: input.evidenceSkipped,
      created: 0,
      reused: 0,
      failed: 0,
      evidenceSkipped: input.evidenceSkipped,
      evidenceSkipReasons: input.reasons,
      evidenceSkips: input.skips,
      evidenceSkipsTruncated: 0,
      objectLevelAttributed: input.objectLevelAttributed ?? 0,
      objectLevelSkipped,
    },
  };
}

function objectLevelSkipStep(
  objectLevel: number,
  attributed: number,
  skipped: number,
): EvolutionStepAttribution {
  return {
    ...step,
    payload: {
      summary: {
        potential: objectLevel,
        reused: 0,
        fresh: 0,
        nonTarget: 0,
        objectLevel,
        objectLevelAttributed: attributed,
        objectLevelSkipped: skipped,
        reports: 0,
        memberReports: 0,
        multiMemberCases: 0,
        failed: 0,
        jointCases: 0,
        multiObjectCases: 0,
        unattributedCases: 0,
      },
      rows: [],
    },
  } as EvolutionStepAttribution;
}

function mountObjectLevelJob(job: unknown, stepOverride: EvolutionStepAttribution) {
  server.use(http.get(endpoint, () => HttpResponse.json({ items: [job] })));
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const wrapper = mount(StepAttribution, {
    props: { wid: workspaceId, canWrite: true, step: stepOverride, run },
    global: { plugins: [[VueQueryPlugin, { queryClient }]] },
  });
  return { wrapper, queryClient };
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
      joint: false,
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
    expect(
      wrapper
        .findAll("[data-testid='attribution-report-row'] .type-chip")
        .map((chip) => chip.text()),
    ).toEqual(cases.map(([, , label]) => label));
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

  it("shows the partial-failure banner and retries failed cases with run invalidation", async () => {
    let retries = 0;
    server.use(
      http.get(endpoint, () => HttpResponse.json({ items: [partialJob()] })),
      http.post(`${endpoint}/job-partial/retry`, () => {
        retries += 1;
        return HttpResponse.json(
          { ...partialJob(), status: "queued", attempt: 2 },
          { status: 202 },
        );
      }),
    );
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const invalidate = vi.spyOn(queryClient, "invalidateQueries");
    const wrapper = mount(StepAttribution, {
      props: { wid: workspaceId, canWrite: true, step: partialFailureStep(), run },
      global: { plugins: [[VueQueryPlugin, { queryClient }]] },
    });
    await flushPromises();

    const banner = wrapper.get("[data-testid='attribution-failure-banner']");
    expect(banner.text()).toContain("本次有 1 个 bad case 归因失败");
    expect(banner.text()).toContain(
      "已保留其余 1 份报告并继续聚类，运行不会阻塞",
    );
    expect(banner.text()).toContain("重试只补失败 case");
    expect(wrapper.find("[data-testid='attribution-skip-banner']").exists()).toBe(
      false,
    );

    const retry = banner
      .findAll("button")
      .find((button) => button.text() === "重试失败 case");
    expect(retry).toBeTruthy();
    await retry!.trigger("click");
    await flushPromises();

    expect(retries).toBe(1);
    const invalidatedKeys = invalidate.mock.calls.map((call) => {
      const filters = call[0];
      return typeof filters === "function" ? undefined : filters?.queryKey;
    });
    expect(invalidatedKeys).toContainEqual(
      queryKeys.evolutionRun(workspaceId, runId),
    );
    expect(invalidatedKeys).toContainEqual(
      queryKeys.evolutionRunStep(workspaceId, runId, "attribution"),
    );
    invalidate.mockRestore();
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
        summary: {
          potential: 1,
          reused: 0,
          fresh: 0,
          nonTarget: 0,
          objectLevel: 1,
          objectLevelAttributed: 0,
          objectLevelSkipped: 1,
          reports: 1,
          memberReports: 0,
          multiMemberCases: 0,
          failed: 0,
          jointCases: 0,
          multiObjectCases: 0,
          unattributedCases: 0,
        },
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
            joint: false,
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
    expect(banner).not.toContain("对象级报告失败");
    expect(wrapper.find("details.skip-details").exists()).toBe(false);
    expect(
      wrapper.get("[data-testid='attribution-object-level-note']").text(),
    ).toContain("对象级 case 按进化对象关联");
    expect(
      wrapper.get("[data-testid='attribution-report-membership']").text(),
    ).toContain("未归因");
    expect(wrapper.get(".af-report-id").text()).toBe("—");

    queryClient.clear();
    wrapper.unmount();
  });

  it("renders object-level report failures with timeout details apart from unattributed skips", async () => {
    const job = objectLevelFailureJob({
      evidenceSkipped: 2,
      reasons: { OBJECT_LEVEL_ATTRIBUTION_FAILED: 2 },
      skips: [
        {
          badCaseId: "case-timeout-1",
          reason: "OBJECT_LEVEL_ATTRIBUTION_FAILED",
          detail: timeoutDetail,
        },
        {
          badCaseId: "case-timeout-2",
          reason: "OBJECT_LEVEL_ATTRIBUTION_FAILED",
          detail: timeoutDetail,
        },
      ],
      objectLevelAttributed: 2,
    });
    const { wrapper, queryClient } = mountObjectLevelJob(
      job,
      objectLevelSkipStep(2, 0, 2),
    );
    await flushPromises();

    const banner = wrapper.get("[data-testid='attribution-skip-banner']").text();
    expect(banner).toContain("本次跳过 2 个 bad case 的归因");
    expect(banner).toContain("对象级报告失败 2 个");
    expect(banner).toContain("归因执行未完成（含超时）");
    expect(banner).not.toContain("未定位到单一成员");
    expect(banner).not.toContain("对象级未归因");
    expect(banner).not.toContain("取证不可用");

    const details = wrapper.get(
      "[data-testid='attribution-object-level-failure-details']",
    );
    expect((details.element as HTMLDetailsElement).open).toBe(false);
    const rows = details.findAll("li");
    expect(rows).toHaveLength(2);
    expect(rows[0]!.text()).toContain("case-timeout-1");
    expect(rows[0]!.text()).toContain("TimeoutError: Claude Skill execution timed out");
    expect(rows[1]!.text()).toContain("case-timeout-2");

    const metric = wrapper.get("[data-testid='attribution-object-level-input']");
    expect(metric.text()).toContain("对象级输入 2");
    expect(metric.attributes("title")).toContain("产出报告");

    const attributedStat = wrapper
      .findAll(".wz-stats .st")
      .find((stat) => stat.text().includes("对象级已归因"));
    expect(attributedStat?.get("b").text()).toBe("0");

    queryClient.clear();
    wrapper.unmount();
  });

  it("shows unattributed and failed object-level reasons as separate lines", async () => {
    const job = objectLevelFailureJob({
      evidenceSkipped: 3,
      reasons: {
        OBJECT_LEVEL_UNATTRIBUTED: 1,
        OBJECT_LEVEL_ATTRIBUTION_FAILED: 2,
      },
      skips: [
        {
          badCaseId: "case-unattributed",
          reason: "OBJECT_LEVEL_UNATTRIBUTED",
          detail: "agent:claude-code does not identify one member",
        },
        {
          badCaseId: "case-timeout-1",
          reason: "OBJECT_LEVEL_ATTRIBUTION_FAILED",
          detail: timeoutDetail,
        },
        {
          badCaseId: "case-timeout-2",
          reason: "OBJECT_LEVEL_ATTRIBUTION_FAILED",
          detail: timeoutDetail,
        },
      ],
      objectLevelAttributed: 2,
    });
    const { wrapper, queryClient } = mountObjectLevelJob(
      job,
      objectLevelSkipStep(3, 0, 3),
    );
    await flushPromises();

    const banner = wrapper.get("[data-testid='attribution-skip-banner']").text();
    expect(banner).toContain("对象级未归因 1 个");
    expect(banner).toContain("对象级报告失败 2 个");
    expect(banner).not.toContain("对象级未归因 3 个");
    expect(banner).not.toContain("取证不可用");

    const details = wrapper.get(
      "[data-testid='attribution-object-level-failure-details']",
    );
    const rows = details.findAll("li");
    expect(rows).toHaveLength(2);
    expect(details.text()).not.toContain("case-unattributed");
    expect(rows[0]!.text()).toContain("TimeoutError");

    queryClient.clear();
    wrapper.unmount();
  });

  it("keeps unavailable evidence separate from object-level report failures", async () => {
    const job = objectLevelFailureJob({
      evidenceSkipped: 3,
      reasons: {
        UPSTREAM_NOT_AVAILABLE: 1,
        OBJECT_LEVEL_ATTRIBUTION_FAILED: 2,
      },
      skips: [
        {
          badCaseId: "case-upstream",
          reason: "UPSTREAM_NOT_AVAILABLE",
          detail: "trace expired",
        },
        {
          badCaseId: "case-timeout-1",
          reason: "OBJECT_LEVEL_ATTRIBUTION_FAILED",
          detail: timeoutDetail,
        },
        {
          badCaseId: "case-timeout-2",
          reason: "OBJECT_LEVEL_ATTRIBUTION_FAILED",
          detail: timeoutDetail,
        },
      ],
      objectLevelAttributed: 2,
    });
    const { wrapper, queryClient } = mountObjectLevelJob(
      job,
      objectLevelSkipStep(3, 0, 2),
    );
    await flushPromises();

    const banner = wrapper.get("[data-testid='attribution-skip-banner']").text();
    expect(banner).toContain("取证不可用 1 个（上游不可用 1）");
    expect(banner).toContain("对象级报告失败 2 个");
    expect(banner).not.toContain("（对象级报告失败");
    expect(wrapper.get("[data-testid='attribution-skipped-count']").text()).toContain("1");

    queryClient.clear();
    wrapper.unmount();
  });

  it("caps failure details at five rows and reports the omitted count", async () => {
    const skips = Array.from({ length: 7 }, (_, index) => ({
      badCaseId: `case-timeout-${index + 1}`,
      reason: "OBJECT_LEVEL_ATTRIBUTION_FAILED",
      detail: timeoutDetail,
    }));
    const job = objectLevelFailureJob({
      evidenceSkipped: 9,
      reasons: { OBJECT_LEVEL_ATTRIBUTION_FAILED: 9 },
      skips,
      objectLevelAttributed: 2,
    });
    const { wrapper, queryClient } = mountObjectLevelJob(
      job,
      objectLevelSkipStep(9, 0, 9),
    );
    await flushPromises();

    const details = wrapper.get("details.skip-details");
    expect(details.findAll("li")).toHaveLength(5);
    expect(details.text()).toContain("仅显示前 5 条，另有 4 条未显示明细。");
    expect(details.text()).not.toContain("case-timeout-6");
    expect(wrapper.get("[data-testid='attribution-object-level-input']").text()).toContain(
      "对象级输入 2",
    );

    queryClient.clear();
    wrapper.unmount();
  });

  it("keeps the failure line without details for old jobs that omit evidenceSkips", async () => {
    const job = objectLevelFailureJob({
      evidenceSkipped: 2,
      reasons: { OBJECT_LEVEL_ATTRIBUTION_FAILED: 2 },
      skips: [],
    });
    const { wrapper, queryClient } = mountObjectLevelJob(
      job,
      objectLevelSkipStep(2, 0, 2),
    );
    await flushPromises();

    const banner = wrapper.get("[data-testid='attribution-skip-banner']").text();
    expect(banner).toContain("对象级报告失败 2 个");
    expect(wrapper.find("details.skip-details").exists()).toBe(false);
    expect(
      wrapper.get("[data-testid='attribution-failure-details-unavailable']").text(),
    ).toContain("失败明细不可用");
    expect(wrapper.text()).not.toContain("未显示明细");

    queryClient.clear();
    wrapper.unmount();
  });

  it("counts self cases in the joint stats and job observation metrics", async () => {
    const job = {
      ...failedJob(),
      jobId: "job-joint-self",
      status: "completed",
      error: null,
      observation: {
        ...failedJob().observation,
        total: 3,
        completed: 3,
        created: 2,
        reused: 1,
        failed: 0,
        jointCases: 2,
        multiObjectCases: 1,
        unattributedCases: 1,
      },
    };
    server.use(http.get(endpoint, () => HttpResponse.json({ items: [job] })));
    const jointStep: EvolutionStepAttribution = {
      ...step,
      payload: {
        summary: {
          ...step.payload.summary,
          potential: 3,
          reports: 3,
          memberReports: 1,
          multiMemberCases: 2,
          jointCases: 2,
          multiObjectCases: 1,
          unattributedCases: 1,
        },
        rows: [
          {
            badCaseId: "case-self-joint",
            sessionId: "session-self",
            attributionId: "attr-self-joint",
            excluded: false,
            category: null,
            conclusion: "attributed",
            memberId: null,
            memberName: null,
            objectLevel: false,
            joint: true,
            targetScope: "joint",
            outcome: "attributed",
            caseObjectName: "deep-research",
            caseSummary: "self case 联合归因到两个成员",
            description: "self 联合归因结论",
            source: "fresh",
            confidence: 0.8,
            findings: [
              {
                memberId: "member-deep-research",
                memberName: "deep-research",
                objectType: "agent",
                objectName: "deep-research",
                objectVersion: "v1",
                role: "primary",
                conclusion: "attributed",
                category: "prompt",
                problem: "检索越界",
                analysis: "索引未校验",
                evidence: [],
                confidence: 0.8,
                suggestionClues: [],
                warnings: [],
              },
              {
                memberId: "member-code-review",
                memberName: "code-review",
                objectType: "skill",
                objectName: "code-review",
                objectVersion: "v1",
                role: "contributing",
                conclusion: "attributed",
                category: "error",
                problem: "未拦截越界",
                analysis: "缺少校验",
                evidence: [],
                confidence: 0.7,
                suggestionClues: [],
                warnings: [],
              },
            ],
          },
          {
            badCaseId: "case-self-unattributed",
            sessionId: "session-self-2",
            attributionId: "attr-self-unattributed",
            excluded: false,
            category: null,
            conclusion: "non_target",
            memberId: null,
            memberName: null,
            objectLevel: false,
            joint: true,
            targetScope: "joint",
            outcome: "unattributed",
            caseObjectName: "deep-research",
            caseSummary: "证据不足以定位到单一成员",
            description: "self 联合分析未归因",
            source: "fresh",
            confidence: null,
            findings: [],
          },
          {
            badCaseId: "case-discovery-member",
            sessionId: "session-discovery",
            attributionId: "attr-discovery",
            excluded: false,
            category: "error",
            conclusion: "attributed",
            memberId: "member-code-review",
            memberName: "code-review",
            objectLevel: false,
            joint: false,
            description: "discovery 单成员报告",
            source: "cached",
            confidence: 0.75,
          },
        ],
      },
    };
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    const wrapper = mount(StepAttribution, {
      props: { wid: workspaceId, canWrite: true, step: jointStep, run },
      global: { plugins: [[VueQueryPlugin, { queryClient }]] },
    });
    await flushPromises();

    const stats = wrapper.get(".wz-stats").text();
    expect(stats).toContain("2联合归因");
    expect(stats).toContain("1多对象 case");
    expect(stats).toContain("1未归因到成员");

    expect(wrapper.get("[data-testid='attribution-joint-input']").text()).toBe(
      "联合归因 2",
    );
    expect(wrapper.get("[data-testid='attribution-unattributed-input']").text()).toBe(
      "未归因 1",
    );

    const rows = wrapper.findAll("[data-testid='attribution-report-row']");
    expect(rows).toHaveLength(3);
    expect(
      rows[0]!.get("[data-testid='attribution-joint-chip']").text(),
    ).toContain("联合归因 · 2 个对象");
    expect(wrapper.get("[data-testid='attribution-joint-findings']").text()).toContain(
      "主因",
    );
    expect(
      wrapper.get("[data-testid='attribution-case-group']").text(),
    ).toContain("case 对象：deep-research");
    expect(
      rows[1]!.get("[data-testid='attribution-joint-chip']").text(),
    ).toBe("未归因到成员");
    expect(rows[1]!.get(".joint-unattributed").text()).toContain(
      "证据不足以定位到单一成员",
    );
    expect(rows[2]!.get(".af-member .member-chip").text()).toBe("code-review");

    queryClient.clear();
    wrapper.unmount();
  });

  it("hides the joint caliber metrics for a historical job without the keys", async () => {
    const historicalJob = {
      ...failedJob(),
      jobId: "job-historical",
      status: "completed",
      error: null,
      observation: {
        ...failedJob().observation,
        total: 2,
        completed: 2,
        created: 2,
        // #829 之前落盘的 result：没有 reports/memberReports/jointCases 等键。
      },
    };
    // 历史 result 经 API 还原后的形态：键在、值全 0。
    const normalizedJob = {
      ...historicalJob,
      jobId: "job-historical-normalized",
      observation: {
        ...historicalJob.observation,
        reports: 0,
        memberReports: 0,
        jointCases: 0,
        multiObjectCases: 0,
        unattributedCases: 0,
      },
    };
    for (const job of [historicalJob, normalizedJob]) {
      server.use(http.get(endpoint, () => HttpResponse.json({ items: [job] })));
      const queryClient = new QueryClient({
        defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
      });
      const wrapper = mount(StepAttribution, {
        props: { wid: workspaceId, canWrite: true, step, run },
        global: { plugins: [[VueQueryPlugin, { queryClient }]] },
      });
      await flushPromises();
      expect(wrapper.find("[data-testid='attribution-joint-input']").exists()).toBe(false);
      expect(wrapper.find("[data-testid='attribution-unattributed-input']").exists()).toBe(
        false,
      );
      queryClient.clear();
      wrapper.unmount();
    }
  });
});
