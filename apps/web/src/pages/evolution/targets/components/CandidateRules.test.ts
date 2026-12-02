// @vitest-environment jsdom

import { enableAutoUnmount, flushPromises, mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";
import { reactive } from "vue";

import type { CandidatePolicy, SourceReportPage, SourceRule } from "@harness/contracts";

import { request } from "../../../../api/http";
import { elementPlusComponents } from "../../../../test/setup";
import CandidateRules from "./CandidateRules.vue";

enableAutoUnmount(afterEach);

vi.mock("../../../../api/http", () => ({ request: vi.fn() }));
const mockedRequest = vi.mocked(request);

const sources = [
  { kind: "agent", name: "claude-code", selfCount: 6, discoveryCount: 4 },
];

function page(
  labels: { label: string | null; count: number }[],
  total = 0,
): SourceReportPage {
  return {
    items: [],
    labels: labels.map((item) => item.label),
    labelCounts: labels,
    total,
    sourceTotal: labels.reduce((sum, item) => sum + item.count, 0),
  };
}

const labelCounts = [
  { label: "review", count: 2 },
  { label: "tool-use", count: 2 },
  { label: "ux", count: 1 },
  { label: null, count: 1 },
];

function firstRule(model: CandidatePolicy): SourceRule {
  const rule = model.rules?.[0];
  if (!rule) throw new Error("expected one source rule");
  return rule;
}

function policy(labels: (string | null)[] | null | undefined = null): CandidatePolicy {
  return {
    mode: "combined",
    rules: [
      {
        kind: "agent",
        name: "claude-code",
        types: ["self", "discovery"],
        relation: "any",
        ...(labels === undefined ? {} : { labels }),
      },
    ],
  };
}

async function mountRules(options: {
  model?: CandidatePolicy;
  create?: boolean;
} = {}) {
  const model = reactive<CandidatePolicy>(options.model ?? policy());
  const wrapper = mount(CandidateRules, {
    props: {
      modelValue: model,
      "onUpdate:modelValue": (value: CandidatePolicy) => {
        Object.assign(model, value);
      },
      workspaceId: "ws-agent",
      window: { from: "2026-09-04", to: "2026-12-02" },
      create: options.create ?? false,
    },
    global: { components: elementPlusComponents },
    attachTo: document.body,
  });
  await flushPromises();
  return { wrapper, model };
}

function reportUrls(): string[] {
  return mockedRequest.mock.calls
    .map(([url]) => String(url))
    .filter((url) => url.includes("candidate-source-reports"));
}

describe("CandidateRules labels", () => {
  it("shows all labels by default and keeps the preview in sync with the rule", async () => {
    mockedRequest.mockReset();
    mockedRequest.mockImplementation(async (url: string) => {
      if (url.includes("candidate-sources?")) return sources;
      return page(labelCounts, 4);
    });
    const { wrapper, model } = await mountRules();
    expect(firstRule(model).labels).toBeNull();
    expect(wrapper.get(".label-trigger").text()).toContain("全部标签");
    expect(wrapper.get(".tag-summary").text()).toContain("全部");
    expect(reportUrls().some((url) => url.includes("page="))).toBe(true);
    expect(reportUrls().some((url) => url.includes("labels="))).toBe(false);

    firstRule(model).labels = ["review", null];
    await flushPromises();

    expect(wrapper.get(".label-trigger").text()).toContain("已选 2 个标签");
    expect(wrapper.get(".tag-summary").text()).toContain("review");
    const preview = reportUrls().at(-1) ?? "";
    expect(preview).toContain("labels=review");
    expect(preview).toContain("unlabelled=true");
  });

  it("opens a searchable dropdown with counts and supports per-label toggling", async () => {
    mockedRequest.mockReset();
    mockedRequest.mockImplementation(async (url: string) => {
      if (url.includes("candidate-sources?")) return sources;
      return page(labelCounts, 4);
    });
    const { wrapper, model } = await mountRules({ create: true });
    await wrapper.get(".label-trigger").trigger("click");
    await flushPromises();

    const options = Array.from(document.querySelectorAll<HTMLElement>(".label-opt"));
    expect(options).toHaveLength(4);
    expect(options[0]?.textContent).toContain("review");
    expect(options[0]?.textContent).toContain("2 条");
    expect(options[3]?.textContent).toContain("无标签");

    const search = document.querySelector<HTMLInputElement>(".label-menu .search");
    if (!search) throw new Error("missing label search");
    search.value = "re";
    search.dispatchEvent(new Event("input"));
    await flushPromises();
    expect(document.querySelectorAll(".label-opt")).toHaveLength(1);

    document.querySelector<HTMLInputElement>(".label-opt input")?.click();
    await flushPromises();
    expect(firstRule(model).labels).toEqual(["tool-use", "ux", null]);
    expect(wrapper.get(".label-trigger").text()).toContain("已选 3 个标签");
  });

  it("supports select-all and clear, and clear blocks saving", async () => {
    mockedRequest.mockReset();
    mockedRequest.mockImplementation(async (url: string) => {
      if (url.includes("candidate-sources?")) return sources;
      return page(labelCounts, 4);
    });
    const { wrapper, model } = await mountRules();
    await wrapper.get(".label-trigger").trigger("click");
    await flushPromises();

    const actions = document.querySelectorAll<HTMLElement>(".label-actions .link");
    actions[actions.length - 1]?.click();
    await flushPromises();
    expect(firstRule(model).labels).toEqual([]);
    expect(wrapper.get(".label-error").text()).toContain("至少选择一个标签");
    expect(wrapper.get(".report-empty").text()).toContain("至少选择一个标签");

    const links = document.querySelectorAll<HTMLElement>(".label-actions .link");
    links[0]?.click();
    await flushPromises();
    expect(firstRule(model).labels).toBeNull();
    expect(wrapper.get(".label-trigger").text()).toContain("全部标签");
  });

  it("resets labels to all when the source object or report types change", async () => {
    mockedRequest.mockReset();
    mockedRequest.mockImplementation(async (url: string) => {
      if (url.includes("candidate-sources?")) return sources;
      return page(labelCounts, 4);
    });
    const { wrapper, model } = await mountRules({ create: true });
    await wrapper.get(".label-trigger").trigger("click");
    await flushPromises();
    document.querySelector<HTMLInputElement>(".label-opt input")?.click();
    await flushPromises();
    expect(firstRule(model).labels).not.toBeNull();

    await wrapper.findAll(".types input")[0]?.setValue(false);
    await flushPromises();
    expect(firstRule(model).labels).toBeNull();
  });

  it("renders an empty-selection notice instead of showing all reports", async () => {
    mockedRequest.mockReset();
    mockedRequest.mockImplementation(async (url: string) => {
      if (url.includes("candidate-sources?")) return sources;
      return page(labelCounts, 4);
    });
    const { wrapper } = await mountRules({ model: policy([]) });
    expect(wrapper.get(".label-trigger").text()).toContain("未选择标签");
    expect(wrapper.get(".report-empty").text()).toContain("至少选择一个标签");
    expect(
      reportUrls().some((url) => url.includes("page=") && url.includes("labels=")),
    ).toBe(false);
  });
});
