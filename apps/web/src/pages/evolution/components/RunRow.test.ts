// @vitest-environment jsdom

import type { EvolutionRunCard } from "@harness/contracts";
import { mount } from "@vue/test-utils";
import { QueryClient, VueQueryPlugin } from "@tanstack/vue-query";
import { describe, expect, it } from "vitest";

import RunRow from "./RunRow.vue";

const run = (overrides: Partial<EvolutionRunCard> = {}): EvolutionRunCard => ({
  runId: "run-1",
  controlState: "running",
  canPause: false,
  canResume: false,
  title: "deep-research v2.0.0 自进化",
  mode: "full",
  target: {
    type: "skill",
    name: "deep-research",
    version: "v2.0.0",
    subDir: "skills/deep-research",
    matchByName: false,
  },
  targets: [],
  window: { from: "2026-08-20", to: "2026-09-10" },
  models: ["glm-5.3", "gpt-5"],
  policy: { preset: "default" },
  cacheEnabled: false,
  createdBy: "Ada",
  createdAt: "2026-10-19T18:42:00+08:00",
  status: "running",
  degraded: false,
  error: null,
  stats: {
    sessions: 128,
    versionUnresolvedSessions: 3,
    badCases: 46,
    potential: 28,
    attributed: 16,
    reused: 9,
    clusters: 2,
    failed: 0,
    byCategory: {
      flow: 0,
      context: 0,
      model: 6,
      prompt: 5,
      error: 5,
    },
  },
  progress: {
    unit: 4,
    total: 7,
    percent: 57,
    stageLabel: "第 6/7 步 · 迭代优化 · 第 1/2 轮",
    doneRounds: 0,
    accepted: 1,
  },
  final: null,
  ...overrides,
});

function mountRow(overrides: Partial<EvolutionRunCard> = {}) {
  return mount(RunRow, {
    props: {
      wid: "ws-test",
      workspaceName: "测试空间",
      run: run(overrides),
      canManage: false,
    },
    global: {
      plugins: [[VueQueryPlugin, { queryClient: new QueryClient() }]],
    },
  });
}

describe("RunRow", () => {
  it("renders the compact row fields and backend progress verbatim", () => {
    const wrapper = mountRow();

    expect(wrapper.get(".title").text()).toBe("deep-research v2.0.0 自进化");
    expect(wrapper.get(".time").text()).toBe("2026-10-19 18:42");
    expect(wrapper.get("[data-testid='run-workspace']").text()).toBe("测试空间");
    expect(wrapper.get("[data-testid='run-policy']").text()).toBe("默认潜在策略");
    expect(wrapper.get("[data-testid='run-cache']").text()).toBe("不复用缓存");
    expect(wrapper.get(".chip.kind").text()).toBe("skill:deep-research@v2.0.0");
    expect(wrapper.get(".window").text()).toBe("2026-08-20 ~ 2026-09-10");
    expect(wrapper.get("[role='progressbar']").attributes("aria-valuenow")).toBe(
      "57",
    );
    expect(wrapper.get(".txt").text()).toContain("第 6/7 步");
    const stats = wrapper.findAll(".st").map(node => node.text());
    expect(stats).toEqual([
      "128关联 Session",
      "46bad case",
      "28潜在 bad case",
      "16可归因",
      "9复用归因",
      "0/2已跑轮次",
    ]);
    wrapper.unmount();
  });

  it("shows object count for a multi-member run", () => {
    const wrapper = mountRow({
      targets: [
        {
          type: "skill",
          name: "deep-research",
          version: "v2.0.0",
          subDir: "skills/deep-research",
          matchByName: false,
        },
        {
          type: "skill",
          name: "code-review",
          version: "v2.0.0",
          subDir: "skills/code-review",
          matchByName: false,
        },
      ],
    });

    expect(wrapper.get(".object-count").text()).toBe("2 个对象");
    expect(
      wrapper.findAll(".chip.kind").map(node => node.text()),
    ).toEqual([
      "skill:deep-research@v2.0.0",
      "skill:code-review@v2.0.0",
    ]);
    wrapper.unmount();
  });

  it("keeps paused progress visible without an active pulse", () => {
    const wrapper = mountRow({
      controlState: "paused",
      canResume: true,
    });

    expect(wrapper.get(".badge").text()).toBe("已暂停");
    expect(wrapper.find(".pulse").exists()).toBe(false);
    expect(wrapper.find(".run-progress").exists()).toBe(true);
    expect(wrapper.find(".control-button").exists()).toBe(false);
    wrapper.unmount();
  });

  it("maps completed, failed, interrupted, and cluster-only labels", () => {
    const final = {
      bestVersion: "v2.0.1-best",
      branchName: "evo/run",
      pushStatus: "succeeded" as const,
      verdict: true,
      bestScore: 88.9,
      initScore: 84.3,
    };
    const cases: Array<[Partial<EvolutionRunCard>, string]> = [
      [{ status: "completed", final }, "✓ 已完成 · 自进化有效"],
      [{ status: "completed", final: null }, "已完成 · 终评未知"],
      [{ status: "completed", final, degraded: true }, "已完成 · 聚类降级"],
      [{ status: "failed", error: { stage: "eval", message: "timeout", at: "2026-10-19T18:42:00+08:00" } }, "失败"],
      [{ status: "interrupted" }, "已中断"],
      [{ status: "completed", mode: "cluster_only", final: null }, "✓ 已完成 · 仅聚类"],
    ];

    for (const [overrides, label] of cases) {
      const wrapper = mountRow(overrides);
      const badge = wrapper.get(".badge");
      expect(badge.text()).toBe(label);
      wrapper.unmount();
    }
  });

  it("opens the failed error tooltip without navigating", async () => {
    const wrapper = mountRow({
      status: "failed",
      error: { stage: "eval", message: "sandbox timeout", at: "2026-10-19T18:42:00+08:00" },
    });
    const trigger = wrapper.get(".badge.error-trigger");

    expect(trigger.attributes("aria-describedby")).toBe("run-error-run-1");
    expect(wrapper.get(".badge-tooltip").text()).toBe("sandbox timeout");
    await trigger.trigger("click");
    expect(wrapper.get(".badge-tooltip").classes()).toContain("is-open");
    expect(wrapper.emitted("open")).toBeUndefined();
    wrapper.unmount();
  });

  it("emits the detail path on row activation", async () => {
    const wrapper = mountRow();

    await wrapper.get(".run-row").trigger("click");
    expect(wrapper.emitted("open")).toEqual([
      ["/workspaces/ws-test/evolution/runs/run-1"],
    ]);

    await wrapper.get(".run-row").trigger("keydown", { key: "Enter" });
    await wrapper.get(".run-row").trigger("keydown", { key: " " });
    expect(wrapper.emitted("open")).toHaveLength(3);
    wrapper.unmount();
  });

  it("opens the failed tooltip on focus and closes it on Escape", async () => {
    const wrapper = mountRow({
      status: "failed",
      error: { stage: "eval", message: "sandbox timeout", at: "2026-10-19T18:42:00+08:00" },
    });
    const trigger = wrapper.get(".badge.error-trigger");

    await trigger.trigger("focus");
    expect(wrapper.get(".badge-tooltip").classes()).toContain("is-open");
    await trigger.trigger("keydown", { key: "Escape" });
    expect(wrapper.get(".badge-tooltip").classes()).not.toContain("is-open");
    wrapper.unmount();
  });

  it("uses the cluster preview route for cluster-only runs", async () => {
    const wrapper = mountRow({ mode: "cluster_only" });

    await wrapper.get(".run-row").trigger("click");
    expect(wrapper.emitted("open")).toEqual([
      ["/workspaces/ws-test/evolution/cluster/run-1"],
    ]);
    wrapper.unmount();
  });

  it("writes the completed cluster-only summary line", () => {
    const wrapper = mountRow({
      status: "completed",
      mode: "cluster_only",
      final: null,
      stats: { ...run().stats, clusters: 3 },
    });

    expect(wrapper.get(".final-line").text()).toContain("聚类完成");
    expect(wrapper.get(".final-line").text()).toContain("3 个簇");
    expect(wrapper.get(".final-line").text()).toContain(
      "未执行 patch / 评测迭代",
    );
    wrapper.unmount();
  });

  it("keeps the cluster-only summary even if the run shell carries a final", () => {
    const wrapper = mountRow({
      status: "completed",
      mode: "cluster_only",
      final: {
        bestVersion: "v2.0.1-best",
        branchName: "evo/run",
        pushStatus: "succeeded",
        verdict: true,
        bestScore: 88.9,
        initScore: 84.3,
      },
      stats: { ...run().stats, clusters: 3 },
    });

    expect(wrapper.get(".final-line").text()).toContain("聚类完成");
    expect(wrapper.get(".final-line").text()).not.toContain("best");
    wrapper.unmount();
  });

  it("shows an attribution-failure badge without blocking the run status", () => {
    const wrapper = mountRow({
      stats: { ...run().stats, failed: 2 },
    });

    expect(wrapper.get("[data-testid='run-attribution-failed']").text()).toBe(
      "归因失败 2",
    );
    expect(wrapper.get(".badge").text()).toBe("正在执行");
    expect(wrapper.text()).not.toContain("已阻塞");
    wrapper.unmount();
  });

  it("keeps the final result line for completed runs with a delta", () => {
    const wrapper = mountRow({
      status: "completed",
      final: {
        bestVersion: "v2.0.1-best",
        branchName: "evo/run",
        pushStatus: "succeeded",
        verdict: true,
        bestScore: 88.9,
        initScore: 84.3,
      },
    });
    const line = wrapper.get(".final-line");

    expect(line.text()).toContain("best 88.9");
    expect(line.text()).toContain("vs 初始 84.3");
    expect(line.text()).toContain("+4.6");
    expect(line.text()).toContain("接纳 1/2 个 patch");
    wrapper.unmount();
  });
});
