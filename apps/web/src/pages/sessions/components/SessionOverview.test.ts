// @vitest-environment jsdom
import type { SessionListItem, SessionTree } from "@harness/contracts";
import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import SessionOverview from "./SessionOverview.vue";

const item = {
  id: "root-1",
  short: "synthetic",
  title: "Synthetic session",
  repo: "example/repository",
  runtimeKey: "claude-code",
  model: "test-model",
  startedAt: "2026-11-01T00:00:00Z",
  durationSeconds: 60,
  status: "ok",
  executionOutcome: "completed",
  skills: [],
  stats: {
    userTurns: 1,
    messages: 2,
    tools: 0,
    errors: 0,
    agents: 1,
    badCases: 0,
    tokens: 10,
    failPer100Messages: 0,
    badCasesPer100Messages: 0,
  },
} satisfies SessionListItem;

const tree = {
  sessionId: "root-1",
  runtimeKey: "claude-code",
  parserVersion: 7,
  agents: [],
  badCases: [],
} satisfies SessionTree;

function mountOverview(parserVersions: Record<string, number>) {
  return mount(SessionOverview, {
    props: {
      wid: "ws-default",
      item,
      tree,
      parserVersions,
    },
    global: {
      stubs: {
        AgentFlow: true,
        BadCaseList: true,
        ErrorState: true,
        LoadingSkeleton: true,
        RouterLink: true,
        StatStrip: true,
      },
    },
  });
}

describe("SessionOverview parser version marker", () => {
  it("marks a session derived by an older parser version", () => {
    const wrapper = mountOverview({ "claude-code": 8 });

    const tag = wrapper.get("[data-testid='parser-version-tag']");
    expect(tag.text()).toBe("派生口径 v7");
  });

  it("does not mark a session derived by the current parser version", () => {
    const wrapper = mountOverview({ "claude-code": 7 });

    expect(wrapper.find("[data-testid='parser-version-tag']").exists()).toBe(false);
  });
});
