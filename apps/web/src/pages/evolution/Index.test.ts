// @vitest-environment jsdom

import type {
  EvolutionRunCard,
  EvolutionRunPage,
} from "@harness/contracts";
import { QueryClient, VueQueryPlugin } from "@tanstack/vue-query";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { delay, http, HttpResponse } from "msw";
import { createPinia, setActivePinia } from "pinia";
import {
  afterAll,
  afterEach,
  beforeAll,
  describe,
  expect,
  it,
  vi,
} from "vitest";

import { createAppRouter } from "../../router";
import { signInWithWorkspace } from "../../test/auth";
import { server } from "../../test/server";
import RunList from "./components/RunList.vue";
import EvolutionPage from "./Index.vue";

const workspaceId = "ws-test";
const ws = `/workspaces/${workspaceId}`;
const runsBase = `/api/workspaces/${workspaceId}/evolution/runs`;

const wrappers: VueWrapper[] = [];
let activeRouter: ReturnType<typeof createAppRouter>;

const run = (
  runId: string,
  status: EvolutionRunCard["status"],
  createdAt: string,
  overrides: Partial<EvolutionRunCard> = {},
): EvolutionRunCard => ({
  runId,
  controlState: "running",
  canPause: false,
  canResume: false,
  title: `${runId} title`,
  mode: "full",
  target: {
    type: "skill",
    name: "deep-research",
    version: "v2.0.0",
    subDir: "skills/deep-research",
    matchByName: false,
  },
  window: { from: "2026-08-20", to: "2026-09-10" },
  models: ["glm-5.3"],
  policy: { preset: "default" },
  cacheEnabled: false,
  createdBy: "Administrator",
  createdAt,
  status,
  degraded: false,
  error: null,
  stats: {
    sessions: 4,
    versionUnresolvedSessions: 1,
    badCases: 3,
    potential: 2,
    attributed: 2,
    reused: 1,
    clusters: 1,
    failed: 0,
    byCategory: { flow: 0, context: 0, model: 1, prompt: 1, error: 0 },
  },
  progress: {
    unit: 5,
    total: 7,
    percent: 71,
    stageLabel: "第 6/7 步 · 迭代优化 · 第 1/1 轮",
    doneRounds: 0,
    accepted: 0,
  },
  final: status === "completed"
    ? {
        bestVersion: "v2.0.1-best",
        branchName: "evo/run",
        pushStatus: "succeeded",
        verdict: true,
        bestScore: 88.9,
        initScore: 84.3,
      }
    : null,
  ...overrides,
});

function pageOf(
  items: EvolutionRunCard[],
  overrides: Partial<EvolutionRunPage> = {},
): EvolutionRunPage {
  return {
    items,
    total: items.length,
    page: 1,
    pageSize: 10,
    objects: [...new Set(items.flatMap(item =>
      (item.targets?.length ? item.targets : [item.target]).map(target => target.name)))].sort(),
    ...overrides,
  };
}

async function mountPage(path = `${ws}/evolution`) {
  const pinia = createPinia();
  setActivePinia(pinia);
  signInWithWorkspace({
    id: "user-1",
    username: "admin",
    displayName: "Administrator",
    role: "admin",
    mustChangePassword: false,
  });
  const router = createAppRouter();
  activeRouter = router;
  await router.push(path);
  await router.isReady();
  const wrapper = mount(EvolutionPage, {
    global: {
      plugins: [
        [
          VueQueryPlugin,
          {
            queryClient: new QueryClient({
              defaultOptions: { queries: { gcTime: 0, retry: false } },
            }),
          },
        ],
        pinia,
        router,
      ],
    },
  });
  wrappers.push(wrapper);
  await flushPromises();
  return wrapper;
}

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount();
  server.resetHandlers();
});
afterAll(() => server.close());

describe("evolution run list page", () => {
  it("shows the shared loading state while the run page is pending", async () => {
    server.use(
      http.get(runsBase, async () => {
        await delay(100);
        return HttpResponse.json(pageOf([]));
      }),
    );
    const wrapper = await mountPage();

    expect(wrapper.get("[role='status']").attributes("aria-label")).toBe(
      "正在读取自进化运行",
    );
    expect(wrapper.find("[data-testid='evolution-run-list']").exists()).toBe(
      true,
    );
  });

  it("renders one empty list with the reset hint and launch entry", async () => {
    server.use(
      http.get(runsBase, () => HttpResponse.json(pageOf([]))),
    );
    const wrapper = await mountPage();

    expect(wrapper.get("h1").text()).toBe("自进化");
    expect(wrapper.get(".page-note").text()).toContain(
      "基于问题报告对 skill / agent",
    );
    expect(wrapper.text()).toContain("没有匹配的运行");
    expect(wrapper.text()).toContain("共 0 条 · 第 1 / 1 页");
    expect(wrapper.find(".run-group").exists()).toBe(false);
    expect(wrapper.find(".target-config-entry").exists()).toBe(true);
    expect(wrapper.find(".canvas").exists()).toBe(false);
  });

  it("opens the launch wizard from the header action", async () => {
    server.use(
      http.get(runsBase, () => HttpResponse.json(pageOf([]))),
      http.get(`/api${ws}/catalogs/targets`, () =>
        HttpResponse.json({ skill: [], agent: [] })),
      http.get(`/api${ws}/evolution/targets`, () =>
        HttpResponse.json({ items: [] })),
      http.get(`/api${ws}/attribution-skill-packages`, () =>
        HttpResponse.json({ items: [], runtimeEnabled: false })),
    );
    const wrapper = await mountPage();

    expect(wrapper.find("[data-testid='launch-wizard']").exists()).toBe(false);
    await wrapper.get("[data-testid='open-launch-wizard']").trigger("click");
    await flushPromises();

    expect(wrapper.find("[data-testid='launch-wizard']").exists()).toBe(true);
    expect(wrapper.get("[data-testid='wizard-config-empty']").text()).toContain(
      "当前空间还没有启用的进化对象",
    );
  });

  it("opens the wizard with a focus case from the query and clears it on close", async () => {
    server.use(
      http.get(runsBase, () => HttpResponse.json(pageOf([]))),
      http.get(`/api${ws}/evolution/targets`, () =>
        HttpResponse.json({ items: [] })),
      http.get(`/api${ws}/attribution-skill-packages`, () =>
        HttpResponse.json({ items: [], runtimeEnabled: false })),
      http.get(`/api${ws}/catalogs/targets`, () =>
        HttpResponse.json({
          skill: [
            {
              id: "tgt-1",
              name: "deep-research",
              repoUrl: "https://git.example.com/skills.git",
              subDir: "skills/deep-research",
              defaultRef: "v2.0.0",
              versions: ["v2.0.0"],
            },
          ],
          agent: [],
        })),
      http.get(`/api${ws}/evolution/targets/tgt-1/versions`, () =>
        HttpResponse.json({
          versions: ["v2.0.0"],
          defaultRef: "v2.0.0",
        })),
      http.get(`/api${ws}/bad-cases/case-focus`, () =>
        HttpResponse.json({
          badCaseId: "case-focus",
          badCaseType: "self",
          sessionId: "session-1",
          sessionTitle: "session",
          objectName: "deep-research",
          objectType: "skill",
          objectVersion: "v2.0.0",
          title: "focus",
          reason: "focus reason",
          anchor: { agentId: "agent-1", eventIndex: 0, kind: "event" },
          badCaseAgent: { agentId: "agent-1", sessionId: "session-1" },
          analysis: { status: "unanalyzed" },
          degraded: false,
          diagnosticCode: null,
          metaData: null,
        })),
    );
    const wrapper = await mountPage(`${ws}/evolution?case=case-focus`);
    await flushPromises();

    expect(wrapper.find("[data-testid='launch-wizard']").exists()).toBe(true);
    expect(wrapper.get("[data-testid='wizard-focus-case']").text()).toContain(
      "已锁定为关注对象",
    );

    await wrapper.get("[aria-label='关闭向导']").trigger("click");
    await flushPromises();
    expect(activeRouter.currentRoute.value.query.case).toBeUndefined();
  });

  it("renders the backend page order and every compact row field", async () => {
    const response = pageOf([
      run("running-new", "running", "2026-10-27T10:00:00+08:00"),
      run("blocked-old", "blocked", "2026-10-26T10:00:00+08:00"),
      run("failed-new", "failed", "2026-10-25T10:00:00+08:00", {
        error: { stage: "eval", message: "sandbox timeout", at: "2026-10-25T10:00:00+08:00" },
      }),
      run("completed-old", "completed", "2026-10-24T10:00:00+08:00", {
        policy: { preset: "custom" },
        cacheEnabled: true,
      }),
    ]);
    server.use(
      http.get(runsBase, () => HttpResponse.json(response)),
    );
    const wrapper = await mountPage();

    expect(
      wrapper.findAll("[data-run-id]")
        .map((node) => node.attributes("data-run-id")),
    ).toEqual(["running-new", "blocked-old", "failed-new", "completed-old"]);
    expect(wrapper.text()).not.toContain("正在执行（2）");
    expect(wrapper.text()).toContain("共 4 条 · 第 1 / 1 页");
    expect(wrapper.findComponent(RunList).props("workspaceName")).toBe(
      "测试空间",
    );
    const history = wrapper.get("[data-run-id='completed-old']");
    expect(history.get("[data-testid='run-workspace']").text()).toBe("测试空间");
    expect(history.get("[data-testid='run-policy']").text()).toBe(
      "自定义潜在策略",
    );
    expect(history.get("[data-testid='run-cache']").text()).toBe("复用缓存");
    expect(history.get(".time").text()).toBe("2026-10-24 10:00");
    expect(history.get(".final-line").text()).toContain("best 88.9");
    expect(wrapper.get("[data-run-id='failed-new']").get(".badge").text()).toBe(
      "失败",
    );
  });

  it("sends filters, reset, and page changes to the run page endpoint", async () => {
    const requests: URL[] = [];
    const items = [
      run("run-done", "completed", "2026-11-20T10:00:00+08:00", {
        policy: { preset: "custom" },
      }),
      run("run-running", "running", "2026-11-19T10:00:00+08:00", {
        target: {
          type: "agent",
          name: "Explore",
          version: "v1.5.0",
          subDir: "agents/explore",
          matchByName: false,
        },
      }),
    ];
    server.use(
      http.get(runsBase, ({ request }) => {
        const url = new URL(request.url);
        requests.push(url);
        const page = Number(url.searchParams.get("page") ?? "1");
        return HttpResponse.json({
          ...pageOf(items, { total: 12, objects: ["Explore", "deep-research"] }),
          page,
        });
      }),
    );
    const wrapper = await mountPage();

    await wrapper.get("select[aria-label='运行状态']").setValue("done");
    await vi.waitFor(() => {
      expect(requests.at(-1)?.searchParams.get("status")).toBe("done");
    });
    expect(requests.at(-1)?.searchParams.get("page")).toBe("1");

    await wrapper.get("input[aria-label='创建起始日']").setValue("2026-11-01");
    await vi.waitFor(() => {
      expect(requests.at(-1)?.searchParams.get("from")).toBe("2026-11-01");
    });

    await wrapper.get("select[aria-label='进化对象']").setValue("Explore");
    await vi.waitFor(() => {
      expect(requests.at(-1)?.searchParams.get("object")).toBe("Explore");
    });

    await wrapper.get("select[aria-label='潜在策略']").setValue("custom");
    await vi.waitFor(() => {
      expect(requests.at(-1)?.searchParams.get("policy")).toBe("custom");
    });

    await wrapper.get("button.reset").trigger("click");
    await vi.waitFor(() => {
      const last = requests.at(-1);
      expect(last?.searchParams.get("status")).toBeNull();
      expect(last?.searchParams.get("from")).toBeNull();
      expect(last?.searchParams.get("object")).toBeNull();
      expect(last?.searchParams.get("policy")).toBeNull();
      expect(last?.searchParams.get("page")).toBe("1");
    });

    await wrapper.get("button.reset").trigger("click");
    await flushPromises();
    const nextButton = wrapper.findAll(".run-pager button")[1];
    if (!nextButton) throw new Error("next page button is missing");
    await nextButton.trigger("click");
    await vi.waitFor(() => {
      expect(requests.at(-1)?.searchParams.get("page")).toBe("2");
    });
  });

  it("opens the row detail route and preserves the run identity", async () => {
    server.use(
      http.get(runsBase, () =>
        HttpResponse.json(pageOf([
          run("running-new", "running", "2026-10-27T10:00:00+08:00"),
        ]))),
    );
    const wrapper = await mountPage();
    const push = vi.spyOn(activeRouter, "push").mockResolvedValue(undefined);

    await wrapper.get("[data-run-id='running-new']").trigger("click");
    await flushPromises();

    expect(push).toHaveBeenCalledWith(
      `${ws}/evolution/runs/running-new`,
    );
  });

  it("retries a failed read without replacing the header", async () => {
    let attempts = 0;
    server.use(
      http.get(runsBase, () => {
        attempts += 1;
        return attempts === 1
          ? HttpResponse.json(
              { error: { code: "INTERNAL", message: "failed" } },
              { status: 500 },
            )
          : HttpResponse.json(pageOf([]));
      }),
    );
    const wrapper = await mountPage();

    expect(wrapper.get("h1").text()).toBe("自进化");
    expect(wrapper.text()).toContain("自进化运行读取失败，请重试");
    await wrapper.get(".error-state button").trigger("click");
    await flushPromises();
    expect(wrapper.text()).toContain("没有匹配的运行");
  });
});
