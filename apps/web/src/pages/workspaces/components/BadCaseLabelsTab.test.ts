// @vitest-environment jsdom

import type {
  WorkspaceBadCaseLabelConfiguration,
  WorkspaceBadCaseLabelOptions,
} from "@harness/contracts";
import { QueryClient, VueQueryPlugin } from "@tanstack/vue-query";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { http, HttpResponse } from "msw";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";

import { server } from "../../../test/server";
import { elementPlusComponents } from "../../../test/setup";
import BadCaseLabelsTab from "./BadCaseLabelsTab.vue";

const workspaceId = "ws-labels";
const base = `/api/workspaces/${workspaceId}`;
const wrappers: VueWrapper[] = [];

const catalogOptions: WorkspaceBadCaseLabelOptions = {
  items: [
    { label: "api-regression", count: 41 },
    { label: "code-review", count: 96 },
    { label: "flaky-test", count: 35 },
    { label: "tool-use", count: 64 },
  ],
};

function config(
  items: string[],
  assignedBadCaseCount = 0,
): WorkspaceBadCaseLabelConfiguration {
  return { items, assignedBadCaseCount };
}

function optionPayload(
  items: WorkspaceBadCaseLabelOptions["items"],
): WorkspaceBadCaseLabelOptions {
  return { items };
}

function newClient(gcTime = 0): QueryClient {
  return new QueryClient({
    defaultOptions: { queries: { gcTime, retry: false } },
  });
}

/**
 * Mock the label configuration endpoint and the options endpoint together;
 * the picker query runs for every manager mount.
 * @param items Saved label configuration.
 * @param assignedBadCaseCount Distinct assigned case count.
 * @param options Options payload served to the picker.
 * @returns No value.
 */
function mockLabelEndpoints(
  items: string[],
  assignedBadCaseCount = 0,
  options: WorkspaceBadCaseLabelOptions = catalogOptions,
): void {
  server.use(
    http.get(`${base}/bad-case-labels`, () =>
      HttpResponse.json(config(items, assignedBadCaseCount)),
    ),
    http.get(`${base}/bad-case-labels/options`, () =>
      HttpResponse.json(options),
    ),
  );
}

async function mountTab(
  canManage = true,
  client: QueryClient = newClient(),
  wid: string = workspaceId,
): Promise<VueWrapper> {
  const wrapper = mount(BadCaseLabelsTab, {
    props: { workspaceId: wid, canManage },
    global: {
      components: elementPlusComponents,
      plugins: [[VueQueryPlugin, { queryClient: client }]],
    },
    attachTo: document.body,
  });
  wrappers.push(wrapper);
  await flushPromises();
  return wrapper;
}

function chipLabels(wrapper: VueWrapper): string[] {
  return wrapper
    .findAll("[data-testid='bad-case-label-chips'] .chip")
    .map((chip) => chip.text().replace("×", "").trim());
}

async function openPicker(wrapper: VueWrapper): Promise<void> {
  await wrapper.get("[data-testid='badcase-label-search']").trigger("focus");
  await flushPromises();
}

async function checkOption(
  wrapper: VueWrapper,
  label: string,
  checked = true,
): Promise<void> {
  const row = wrapper.get(`[data-testid='badcase-label-option'][data-label='${label}']`);
  await row.get("input[type='checkbox']").setValue(checked);
  await flushPromises();
}

beforeAll(() => server.listen({ onUnhandledRequest: "error" }));
afterEach(() => {
  for (const wrapper of wrappers.splice(0)) {
    wrapper.unmount();
  }
  server.resetHandlers();
});
afterAll(() => server.close());

describe("Badcase 类型 label management tab", () => {
  it("renders sorted chips and the assigned case count from the server", async () => {
    mockLabelEndpoints(["code-review", "tool-use"], 142);
    const wrapper = await mountTab();

    expect(chipLabels(wrapper)).toEqual(["code-review", "tool-use"]);
    expect(wrapper.get("[data-testid='bad-case-label-assigned-count']").text()).toBe(
      "已关联 142 条",
    );
  });

  it("keeps a standing search box that expands the option panel on focus and click", async () => {
    mockLabelEndpoints([]);
    const wrapper = await mountTab();
    const search = () => wrapper.get("[data-testid='badcase-label-search']");

    expect(wrapper.find("[data-testid='badcase-label-menu']").exists()).toBe(false);
    expect(search().attributes("placeholder")).toBe("搜索标签");
    expect(search().attributes("type")).toBe("search");

    await search().trigger("focus");
    await flushPromises();
    expect(wrapper.find("[data-testid='badcase-label-menu']").exists()).toBe(true);
    expect(wrapper.findAll("[data-testid='badcase-label-option']")).toHaveLength(4);
    expect(wrapper.get("[data-testid='badcase-label-options']").text()).toContain(
      "公共 41 条",
    );
    expect(wrapper.get("[data-testid='badcase-label-footer']").text()).toContain(
      "已选 0 / 4 · 标签来自公共 badcase 仓库",
    );
    expect(search().attributes("data-open")).toBe("true");

    await search().trigger("keydown", { key: "Escape" });
    await flushPromises();
    expect(wrapper.find("[data-testid='badcase-label-menu']").exists()).toBe(false);
    expect((search().element as HTMLInputElement).value).toBe("");

    await search().trigger("click");
    await flushPromises();
    expect(wrapper.find("[data-testid='badcase-label-menu']").exists()).toBe(true);

    // A pointer press outside the picker collapses the panel again.
    document.body.dispatchEvent(new Event("pointerdown", { bubbles: true }));
    await flushPromises();
    expect(wrapper.find("[data-testid='badcase-label-menu']").exists()).toBe(false);
  });

  it("filters options live while typing and shows the empty hint when nothing matches", async () => {
    mockLabelEndpoints([]);
    const wrapper = await mountTab();
    const search = () => wrapper.get("[data-testid='badcase-label-search']");

    await openPicker(wrapper);
    await search().setValue("code");
    await flushPromises();

    let rows = wrapper.findAll("[data-testid='badcase-label-option']");
    expect(rows).toHaveLength(1);
    expect(rows.map((row) => row.attributes("data-label"))).toEqual(["code-review"]);
    expect(wrapper.find("[data-testid='badcase-label-empty']").isVisible()).toBe(false);

    await search().setValue("API");
    await flushPromises();
    rows = wrapper.findAll("[data-testid='badcase-label-option']");
    expect(rows.map((row) => row.attributes("data-label"))).toEqual(["api-regression"]);

    await search().setValue("zzz");
    await flushPromises();
    expect(wrapper.findAll("[data-testid='badcase-label-option']")).toHaveLength(0);
    const hint = wrapper.get("[data-testid='badcase-label-empty']");
    expect(hint.isVisible()).toBe(true);
    expect(hint.text()).toBe("没有匹配的标签");
    expect(wrapper.find("[data-testid='badcase-label-footer']").exists()).toBe(true);
  });

  it("checks options into chips, marks the draft dirty, and saves the same PUT payload", async () => {
    let savedBody: unknown = null;
    let current = config([]);
    server.use(
      http.get(`${base}/bad-case-labels`, () => HttpResponse.json(current)),
      http.get(`${base}/bad-case-labels/options`, () =>
        HttpResponse.json(catalogOptions),
      ),
      http.put(`${base}/bad-case-labels`, async ({ request }) => {
        savedBody = await request.json();
        current = config(["code-review"], 1);
        return HttpResponse.json(current);
      }),
    );
    const wrapper = await mountTab();

    expect(wrapper.find("[data-testid='bad-case-label-dirty']").exists()).toBe(false);

    await openPicker(wrapper);
    await checkOption(wrapper, "code-review");

    expect(chipLabels(wrapper)).toEqual(["code-review"]);
    expect(wrapper.find("[data-testid='bad-case-label-dirty']").exists()).toBe(true);
    expect(wrapper.get("[data-testid='badcase-label-footer']").text()).toContain(
      "已选 1 / 4",
    );

    await checkOption(wrapper, "code-review", false);
    expect(chipLabels(wrapper)).toEqual([]);

    await checkOption(wrapper, "code-review");
    await wrapper.get("[data-testid='save-bad-case-labels']").trigger("click");
    await flushPromises();

    expect(savedBody).toEqual({ items: ["code-review"] });
    expect(wrapper.find("[data-testid='bad-case-label-dirty']").exists()).toBe(false);
    expect(chipLabels(wrapper)).toEqual(["code-review"]);
  });

  it("adds only the visible options when select-all runs behind an active filter", async () => {
    mockLabelEndpoints([]);
    const wrapper = await mountTab();

    await openPicker(wrapper);
    await wrapper.get("[data-testid='badcase-label-search']").setValue("a");
    await flushPromises();
    await wrapper.get("[data-testid='badcase-label-select-all']").trigger("click");
    await flushPromises();

    expect(chipLabels(wrapper)).toEqual(["api-regression", "flaky-test"]);
    expect(wrapper.get("[data-testid='badcase-label-footer']").text()).toContain(
      "已选 2 / 4",
    );
  });

  it("empties the whole draft from the clear button and keeps the search box standing", async () => {
    mockLabelEndpoints(["code-review", "tool-use"], 2);
    const wrapper = await mountTab();

    await openPicker(wrapper);
    await wrapper.get("[data-testid='badcase-label-clear']").trigger("click");
    await flushPromises();

    expect(chipLabels(wrapper)).toEqual([]);
    expect(wrapper.get("[data-testid='no-bad-case-labels']").text()).toContain(
      "还没有配置 label",
    );
    expect(wrapper.get("[data-testid='badcase-label-footer']").text()).toContain(
      "已选 0 / 4",
    );
    expect(wrapper.find("[data-testid='bad-case-label-dirty']").exists()).toBe(true);
    expect(wrapper.find("[data-testid='badcase-label-search']").exists()).toBe(true);
  });

  it("renders an empty options warehouse gracefully", async () => {
    mockLabelEndpoints([], 0, optionPayload([]));
    const wrapper = await mountTab();

    await openPicker(wrapper);
    await flushPromises();

    expect(wrapper.findAll("[data-testid='badcase-label-option']")).toHaveLength(0);
    expect(wrapper.get("[data-testid='badcase-label-empty']").text()).toBe(
      "没有匹配的标签",
    );
    expect(wrapper.get("[data-testid='badcase-label-footer']").text()).toContain(
      "已选 0 / 0 · 标签来自公共 badcase 仓库",
    );
  });

  it("keeps write controls hidden for read-only members while showing chips", async () => {
    server.use(
      http.get(`${base}/bad-case-labels`, () =>
        HttpResponse.json(config(["review"], 5)),
      ),
    );
    const wrapper = await mountTab(false);

    expect(wrapper.find("[data-testid='save-bad-case-labels']").exists()).toBe(false);
    expect(wrapper.find("[data-testid='badcase-label-search']").exists()).toBe(false);
    expect(wrapper.find("[data-testid='badcase-label-options']").exists()).toBe(false);
    expect(wrapper.find(".chip-remove").exists()).toBe(false);
    expect(wrapper.findAll("[data-testid='bad-case-label-chips'] .chip")).toHaveLength(1);
  });

  it("keeps the save button disabled until a change is made", async () => {
    mockLabelEndpoints(["review"], 2);
    const wrapper = await mountTab();
    const save = () => wrapper.get("[data-testid='save-bad-case-labels']");

    expect(save().attributes("disabled")).toBeDefined();

    await openPicker(wrapper);
    await checkOption(wrapper, "tool-use");
    expect(save().attributes("disabled")).toBeUndefined();

    await wrapper.get("[aria-label='移除 tool-use']").trigger("click");
    await flushPromises();
    expect(save().attributes("disabled")).toBeDefined();
  });

  it("discards unsaved edits when the tab is left and re-entered", async () => {
    mockLabelEndpoints([]);
    const client = newClient(30_000);

    const first = await mountTab(true, client);
    await openPicker(first);
    await checkOption(first, "tool-use");
    expect(chipLabels(first)).toEqual(["tool-use"]);
    expect(first.find("[data-testid='bad-case-label-dirty']").exists()).toBe(true);

    // Leaving the tab unmounts the editor; coming back must hydrate the saved
    // server snapshot (still empty) instead of the abandoned draft.
    first.unmount();
    wrappers.splice(wrappers.indexOf(first), 1);

    const second = await mountTab(true, client);
    expect(chipLabels(second)).toEqual([]);
    expect(second.find("[data-testid='bad-case-label-dirty']").exists()).toBe(false);
    expect(second.get("[data-testid='no-bad-case-labels']").text()).toContain(
      "还没有配置 label",
    );
  });

  it("renders draft chips that are missing from the options warehouse", async () => {
    mockLabelEndpoints(["legacy-label"], 0, optionPayload([{ label: "tool-use", count: 64 }]));
    const wrapper = await mountTab();

    expect(chipLabels(wrapper)).toEqual(["legacy-label"]);

    await openPicker(wrapper);
    const rows = wrapper.findAll("[data-testid='badcase-label-option']");
    expect(rows.map((row) => row.attributes("data-label"))).toEqual(["tool-use"]);
    expect(wrapper.get("[data-testid='badcase-label-footer']").text()).toContain(
      "已选 1 / 1",
    );
  });

  it("treats reordering the same label set as clean when the server order differs", async () => {
    // Server snapshots arrive in SQL collation order; the draft re-sorts with
    // JS order after every toggle, so equal sets may sit in different orders.
    mockLabelEndpoints(["tool-use", "code-review"]);
    const wrapper = await mountTab();

    await openPicker(wrapper);
    await checkOption(wrapper, "code-review", false);
    await checkOption(wrapper, "code-review", true);

    expect(chipLabels(wrapper)).toEqual(["code-review", "tool-use"]);
    expect(wrapper.find("[data-testid='bad-case-label-dirty']").exists()).toBe(false);
  });

  it("compares mixed-case label sets by content, not by sort order", async () => {
    // Under a case-insensitive MySQL collation the server may return
    // ["review", "Review"] while the JS draft sorts it as ["Review", "review"];
    // dirty tracking follows the label content, never the ordering.
    mockLabelEndpoints(
      ["review", "Review"],
      0,
      optionPayload([
        { label: "review", count: 1 },
        { label: "Review", count: 2 },
      ]),
    );
    const wrapper = await mountTab();

    await openPicker(wrapper);
    await checkOption(wrapper, "Review", false);
    await checkOption(wrapper, "Review", true);

    expect(chipLabels(wrapper)).toEqual(["Review", "review"]);
    expect(wrapper.find("[data-testid='bad-case-label-dirty']").exists()).toBe(false);
  });
});
