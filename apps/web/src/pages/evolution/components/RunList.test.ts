// @vitest-environment jsdom

import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import RunList from "./RunList.vue";
import { DEFAULT_RUN_LIST_FILTERS } from "./runListFilters";

function mountList(overrides = {}) {
  return mount(RunList, {
    props: {
      wid: "ws-test",
      runs: [],
      total: 12,
      page: 1,
      pageCount: 2,
      objects: ["Explore", "deep-research"],
      filters: { ...DEFAULT_RUN_LIST_FILTERS },
      workspaceName: "测试空间",
      canManage: false,
      ...overrides,
    },
  });
}

describe("RunList", () => {
  it("emits one filter change per input without resetting inside the child", async () => {
    const wrapper = mountList();

    await wrapper.get("select[aria-label='运行状态']").setValue("done");
    await wrapper.get("input[aria-label='创建起始日']").setValue("2026-11-01");
    await wrapper.get("select[aria-label='进化对象']").setValue("Explore");
    await wrapper.get("select[aria-label='潜在策略']").setValue("custom");

    expect(wrapper.emitted("filter")).toEqual([
      ["status", "done"],
      ["from", "2026-11-01"],
      ["object", "Explore"],
      ["policy", "custom"],
    ]);
    wrapper.unmount();
  });

  it("renders object options from the API and keeps the empty state", () => {
    const wrapper = mountList();

    expect(
      wrapper.findAll("select[aria-label='进化对象'] option").map(option => option.text()),
    ).toEqual(["全部对象", "Explore", "deep-research"]);
    expect(wrapper.get("[data-testid='run-list-empty']").text()).toContain(
      "没有匹配的运行",
    );
    expect(wrapper.get(".run-pager .info").text()).toBe("共 12 条 · 第 1 / 2 页");
    wrapper.unmount();
  });

  it("emits reset and page changes at the edges", async () => {
    const wrapper = mountList();

    const [previous, next] = wrapper.findAll(".run-pager button");
    if (!previous || !next) throw new Error("run pager buttons are missing");
    expect(previous.attributes("disabled")).toBeDefined();
    expect(next.attributes("disabled")).toBeUndefined();

    await wrapper.get("button.reset").trigger("click");
    await next.trigger("click");
    expect(wrapper.emitted("reset")).toHaveLength(1);
    expect(wrapper.emitted("page")).toEqual([[2]]);
    wrapper.unmount();
  });
});
