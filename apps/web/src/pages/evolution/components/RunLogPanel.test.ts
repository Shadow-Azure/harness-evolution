// @vitest-environment jsdom

import type { EvolutionRunEvent } from "@harness/contracts";
import {
  flushPromises,
  mount,
  type VueWrapper,
} from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";

import { server } from "../../../test/server";
import RunLogPanel from "./RunLogPanel.vue";

const workspaceId = "ws-test";
const eventsBase = `/api/workspaces/${workspaceId}/evolution/runs`;

const wrappers: VueWrapper[] = [];

const steps = [
  ["range", "选择范围"],
  ["sessions", "Session 关联"],
  ["potential", "潜在 bad case"],
  ["attribution", "对象归因"],
  ["clusters", "聚类与严重度"],
  ["iteration", "迭代优化"],
  ["final", "测试集终评"],
] as const;

const availableSteps = steps.map(([key, title], index) => ({
  index,
  key,
  title,
  status:
    index === 5
      ? ("active" as const)
      : index < 5
        ? ("done" as const)
        : ("pending" as const),
  clickable: index < 6,
  detail: null,
}));

function event(
  seq: number,
  overrides: Partial<EvolutionRunEvent> = {},
): EvolutionRunEvent {
  return {
    seq,
    eventType: "candidate_committed",
    level: "info",
    stage: "candidate",
    stepIndex: 5,
    clusterId: "cluster-abc123456",
    roundId: "round-1",
    jobId: "job-1",
    message: `event ${seq}`,
    createdAt: `2026-10-28T08:00:0${seq}+08:00`,
    payload: { durationMs: 812 },
    error: null,
    ...overrides,
  };
}

function page(
  items: EvolutionRunEvent[],
  nextSeq = items.at(-1)?.seq ?? 0,
  hasMore = false,
) {
  return { items, nextSeq, hasMore };
}

async function mountPanel(runId = "run-events") {
  const wrapper = mount(RunLogPanel, {
    props: {
      wid: workspaceId,
      runId,
      steps: availableSteps,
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

describe("RunLogPanel", () => {
  it("renders REST events and jumps to valid step and cluster targets", async () => {
    server.use(
      http.get(`${eventsBase}/run-events/events`, () =>
        HttpResponse.json(page([event(1), event(2)]))),
    );
    const wrapper = await mountPanel();

    expect(wrapper.findAll("[data-event-seq]")).toHaveLength(2);
    expect(wrapper.text()).toContain("candidate_committed");
    expect(wrapper.text()).toContain("812ms");

    await wrapper.get(".jump:not(.cluster)").trigger("click");
    await wrapper.get(".jump.cluster").trigger("click");

    expect(wrapper.emitted("select-step")).toEqual([["iteration"]]);
    expect(wrapper.emitted("focus-cluster")).toEqual([
      ["cluster-abc123456"],
    ]);
  });

  it("filters by level and appends a non-duplicated next page", async () => {
    const queries: URLSearchParams[] = [];
    server.use(
      http.get(`${eventsBase}/run-events/events`, ({ request }) => {
        const query = new URL(request.url).searchParams;
        queries.push(query);
        if (query.get("level") === "error") {
          return HttpResponse.json(page([event(2, { level: "error" })]));
        }
        if (query.get("afterSeq") === "0") {
          return HttpResponse.json(page([event(1)], 1, true));
        }
        return HttpResponse.json(page([event(1), event(2, { level: "error" })]));
      }),
    );
    const wrapper = await mountPanel();

    await wrapper.get("[data-testid='load-more-events']").trigger("click");
    await flushPromises();
    expect(wrapper.findAll("[data-event-seq]")).toHaveLength(2);
    expect(wrapper.text()).toContain("已加载全部记录");
    expect(wrapper.text()).not.toContain("已到最早记录");

    const errorFilter = wrapper
      .findAll(".filters button")
      .find((button) => button.text() === "错误");
    expect(errorFilter).toBeDefined();
    await errorFilter!.trigger("click");
    await flushPromises();

    expect(queries.at(-1)?.get("level")).toBe("error");
    expect(wrapper.text()).toContain("event 2");
  });

  it("clears the previous run immediately while the next run is pending", async () => {
    let resolveNext!: (response: Response) => void;
    server.use(
      http.get(`${eventsBase}/run-a/events`, () =>
        HttpResponse.json(page([event(1, { message: "run-a event" })]))),
      http.get(
        `${eventsBase}/run-b/events`,
        () => new Promise<Response>((resolve) => {
          resolveNext = resolve;
        }),
      ),
    );
    const wrapper = await mountPanel("run-a");
    expect(wrapper.text()).toContain("run-a event");

    await wrapper.setProps({ runId: "run-b" });
    await flushPromises();

    expect(wrapper.findAll("[data-event-seq]")).toHaveLength(0);
    expect(wrapper.text()).toContain("正在读取执行日志");

    resolveNext(
      HttpResponse.json(page([event(2, { message: "run-b event" })])),
    );
    await flushPromises();

    expect(wrapper.text()).toContain("run-b event");
    expect(wrapper.text()).not.toContain("run-a event");
  });

  it("clears the previous filter immediately while the next page is pending", async () => {
    let resolveFiltered!: (response: Response) => void;
    server.use(
      http.get(`${eventsBase}/run-events/events`, ({ request }) => {
        const level = new URL(request.url).searchParams.get("level");
        if (level === "error") {
          return new Promise<Response>((resolve) => {
            resolveFiltered = resolve;
          });
        }
        return HttpResponse.json(
          page([event(1, { message: "all-level event" })]),
        );
      }),
    );
    const wrapper = await mountPanel();
    expect(wrapper.text()).toContain("all-level event");

    const errorFilter = wrapper
      .findAll(".filters button")
      .find((button) => button.text() === "错误");
    await errorFilter!.trigger("click");
    await flushPromises();

    expect(wrapper.findAll("[data-event-seq]")).toHaveLength(0);
    expect(wrapper.text()).toContain("正在读取执行日志");

    resolveFiltered(
      HttpResponse.json(
        page([
          event(2, {
            level: "error",
            message: "error-only event",
          }),
        ]),
      ),
    );
    await flushPromises();

    expect(wrapper.text()).toContain("error-only event");
    expect(wrapper.text()).not.toContain("all-level event");
  });

  it("keeps loaded events when a later page fails and retries inline", async () => {
    let appendAttempts = 0;
    server.use(
      http.get(`${eventsBase}/run-events/events`, ({ request }) => {
        const afterSeq = new URL(request.url).searchParams.get("afterSeq");
        if (afterSeq === "0") {
          return HttpResponse.json(page([event(1)], 1, true));
        }
        appendAttempts += 1;
        return appendAttempts === 1
          ? HttpResponse.json(
              { error: { code: "INTERNAL", message: "append failed" } },
              { status: 500 },
            )
          : HttpResponse.json(
              page([event(1), event(2)], 2, false),
            );
      }),
    );
    const wrapper = await mountPanel();

    await wrapper.get("[data-testid='load-more-events']").trigger("click");
    await flushPromises();

    expect(wrapper.text()).toContain("event 1");
    expect(wrapper.text()).toContain("后续日志加载失败");
    expect(wrapper.text()).not.toContain("执行日志读取失败，请重试");

    await wrapper.get("[data-testid='retry-load-more']").trigger("click");
    await flushPromises();

    expect(wrapper.findAll("[data-event-seq]")).toHaveLength(2);
    expect(wrapper.text()).toContain("event 2");
    expect(wrapper.text()).not.toContain("后续日志加载失败");
  });

  it("keeps redacted error details collapsed until requested and copies them", async () => {
    const writes: string[] = [];
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: async (value: string) => writes.push(value) },
    });
    server.use(
      http.get(`${eventsBase}/run-events/events`, () =>
        HttpResponse.json(
          page([
            event(3, {
              level: "error",
              eventType: "run_failed",
              message: "任务失败",
              error: {
                type: "GitError",
                message: "remote rejected",
                detail: "token=<redacted>\nend",
              },
            }),
          ]),
        )),
    );
    const wrapper = await mountPanel();

    const details = wrapper.get("details");
    expect(details.attributes("open")).toBeUndefined();
    await wrapper.get("summary").trigger("click");
    await wrapper.get(".copy-detail").trigger("click");
    await flushPromises();

    expect(writes).toEqual(["GitError\nremote rejected\ntoken=<redacted>\nend"]);
    expect(wrapper.text()).toContain("已复制");
  });

  it("renders attribution_partial as a warn event with its icon", async () => {
    server.use(
      http.get(`${eventsBase}/run-events/events`, () =>
        HttpResponse.json(
          page([
            event(4, {
              eventType: "attribution_partial",
              level: "warn",
              stage: "prepare",
              stepIndex: 3,
              clusterId: null,
              message:
                "归因部分失败：1 个 case 失败，保留 6 份报告并继续聚类",
            }),
          ]),
        )),
    );
    const wrapper = await mountPanel();

    const row = wrapper.get("[data-event-seq='4']");
    expect(row.classes()).toContain("warn");
    expect(row.get(".event-icon").text()).toBe("!");
    expect(row.text()).toContain("attribution_partial");
    expect(row.text()).toContain("归因部分失败");
  });

  it("does not link to a future or missing navigation target", async () => {
    server.use(
      http.get(`${eventsBase}/run-events/events`, () =>
        HttpResponse.json(
          page([
            event(1, {
              stepIndex: 6,
              clusterId: null,
            }),
            event(2, {
              stepIndex: null,
              clusterId: null,
            }),
          ]),
        )),
    );
    const wrapper = await mountPanel();

    expect(wrapper.find(".jump").exists()).toBe(false);
  });

  it("pauses auto-scroll when the operator scrolls upward", async () => {
    server.use(
      http.get(`${eventsBase}/run-events/events`, () =>
        HttpResponse.json(page([event(1), event(2)]))),
    );
    const wrapper = await mountPanel();
    const scroller = wrapper.get("[data-testid='event-scroll']");
    Object.defineProperties(scroller.element, {
      scrollHeight: { configurable: true, value: 1000 },
      clientHeight: { configurable: true, value: 300 },
      scrollTop: { configurable: true, value: 100, writable: true },
    });

    await scroller.trigger("scroll");

    expect(wrapper.text()).toContain("自动滚动已暂停");
  });

  it("shows explicit empty and retryable error states", async () => {
    let attempts = 0;
    server.use(
      http.get(`${eventsBase}/run-events/events`, () => {
        attempts += 1;
        return attempts === 1
          ? HttpResponse.json(
              { error: { code: "INTERNAL", message: "failed" } },
              { status: 500 },
            )
          : HttpResponse.json(page([]));
      }),
    );
    const wrapper = await mountPanel();

    expect(wrapper.text()).toContain("执行日志读取失败，请重试");
    await wrapper.get(".error-state button").trigger("click");
    await flushPromises();

    expect(wrapper.text()).toContain("还没有执行日志");
    expect(wrapper.text()).toContain("事件会持久出现在这里");
  });
});
