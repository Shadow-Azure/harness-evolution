// @vitest-environment jsdom

import type {
  EvolutionStepAttribution,
  EvolutionStepClusters,
  EvolutionStepFinal,
  EvolutionStepIteration,
  EvolutionStepPotential,
  EvolutionStepRange,
  EvolutionStepSessions,
  StepRound,
} from "@harness/contracts";
import { QueryClient, VueQueryPlugin } from "@tanstack/vue-query";
import { mount } from "@vue/test-utils";
import { describe, expect, it } from "vitest";

import StepAttribution from "./StepAttribution.vue";
import StepCaseTable from "./StepCaseTable.vue";
import StepClusters from "./StepClusters.vue";
import StepFinal from "./StepFinal.vue";
import StepIterations from "./StepIterations.vue";
import StepPotential from "./StepPotential.vue";
import StepRange from "./StepRange.vue";
import StepSessions from "./StepSessions.vue";

const caseItem = {
  badCaseId: "bc-1",
  title: "读取越界",
  objectName: "deep-research",
  badCaseType: "self",
  triggerAt: "2026-09-01T10:00:00+08:00",
  createdAt: "2026-09-01T10:05:00+08:00",
  memberId: "member-deep-research",
  memberName: "deep-research",
  objectLevel: false,
};

const reportCaseItem = {
  ...caseItem,
  attributionId: "attr-1",
  reportRevision: "rev-1",
  sessionId: "session-9",
  reportCategory: "prompt" as const,
  reportConclusion: "attributed" as const,
  reportDescription: "输出进入了异常分支",
  reportConfidence: 0.82,
  reportAt: "2026-09-01T10:05:00",
};

const rangeStep = {
  key: "range",
  index: 0,
  title: "选择范围",
  status: "done",
  clickable: true,
  payload: {
    condition: {
      targetType: "skill",
      targetName: "deep-research",
      targetVersion: "v2.0.0",
      from: "2026-08-20",
      to: "2026-09-10",
      policy: { preset: "default" as const },
      cacheEnabled: true,
      workspaceId: "ws-test",
    },
    stats: { sessions: 2, badCases: 2, potential: 1 },
  },
} satisfies EvolutionStepRange;

const sessionsStep = {
  key: "sessions",
  index: 1,
  title: "Session 关联",
  status: "done",
  clickable: true,
  payload: {
    summary: {
      reported: 9,
      associated: 5,
      skipped: 3,
      versionUnresolved: 1,
      pending: 0,
    },
    rows: [
      {
        sessionId: "session-1",
        title: "研究运行",
        members: ["deep-research", "code-review", "deep-research"],
        objectTriggerAt: "2026-09-01T09:00:00+08:00",
        badCaseCount: 2,
        potentialCount: 1,
      },
    ],
    total: 9,
    page: 1,
    pageSize: 4,
  },
} satisfies EvolutionStepSessions;

const potentialStep = {
  key: "potential",
  index: 2,
  title: "潜在 bad case",
  status: "done",
  clickable: true,
  payload: {
    summary: {
      badCases: 6,
      potential: 3,
      byReason: {
        selfReport: 1, customSource: 0,
        afterObject: 1,
        both: 1,
        policyExcluded: 2,
        orderUnknown: 1,
      },
    },
    rows: [
      {
        badCaseId: "case-1",
        objectName: "deep-research",
        badCaseType: "self",
        triggerAt: "2026-09-01T10:00:00+08:00",
        sessionId: "session-1",
        hitReason: "after_object",
        orderState: "unknown",
        anchorSource: "event",
        memberId: "member-deep-research",
        objectLevel: false,
        hitMembers: ["deep-research", "code-review", "deep-research"],
      },
    ],
    total: 6,
    page: 1,
    pageSize: 5,
  },
} satisfies EvolutionStepPotential;

const clustersStep = {
  key: "clusters",
  index: 4,
  title: "聚类与严重度",
  status: "done",
  clickable: true,
  payload: {
    clusters: [
      {
        clusterId: "C1",
        title: "检索索引读取失败",
        description: "读取越界",
        category: "error",
        caseCount: 1,
        cases: [caseItem],
        confidence: 0.82,
        severity: 7.4,
        rank: 1,
        memberId: "member-deep-research",
        memberName: "deep-research",
      },
    ],
  },
} satisfies EvolutionStepClusters;

const reportClustersStep = {
  ...clustersStep,
  payload: {
    clusters: [
      {
        ...clustersStep.payload.clusters[0]!,
        cases: [reportCaseItem],
      },
    ],
  },
} satisfies EvolutionStepClusters;

const attributionStep = {
  key: "attribution",
  index: 3,
  title: "对象归因",
  status: "done",
  clickable: true,
  payload: {
    summary: {
      potential: 2,
      reused: 1,
      fresh: 1,
      nonTarget: 1,
      objectLevel: 0,
      objectLevelAttributed: 0,
      objectLevelSkipped: 0,
      reports: 2,
      memberReports: 2,
      multiMemberCases: 0,
      failed: 0,
      jointCases: 0,
      multiObjectCases: 0,
      unattributedCases: 0,
    },
    rows: [
      {
        badCaseId: "case-1",
        sessionId: "session-1",
        attributionId: "attr-1",
        excluded: false,
        category: "error",
        memberId: "member-deep-research",
        memberName: "deep-research",
        objectLevel: false,
        joint: false,
        description: "读取越界",
        source: "cached",
        confidence: 0.82,
      },
      {
        badCaseId: "case-2",
        sessionId: "session-2",
        attributionId: "attr-2",
        excluded: false,
        category: null,
        memberId: "member-code-review",
        memberName: "code-review",
        objectLevel: false,
        joint: false,
        description: "与所选对象无关",
        source: "fresh",
        confidence: null,
      },
    ],
  },
} satisfies EvolutionStepAttribution;

const iterationStep = {
  key: "iteration",
  index: 5,
  title: "迭代优化",
  status: "active",
  clickable: true,
  payload: {
    rounds: [
      {
        roundId: "round-1",
        clusterId: "C1",
        title: "检索索引读取失败",
        category: "error",
        caseCount: 1,
        confidence: 0.82,
        severity: 7.4,
        memberId: "member-deep-research",
        memberName: "deep-research",
        cases: [caseItem],
        status: "evaluating",
        candidate: {
          ref: "evo/run/candidate/r1",
          commit: "abc123",
          message: "candidate",
        },
        patch: {
          files: [
            {
              file: "SKILL.md",
              lines: ["@@ -1 +1 @@", "- 读取索引", "+ 读取索引前校验快照"],
              overwrite: false,
            },
          ],
        },
        push: { status: "succeeded", attempts: 1, error: null },
        eval: {
          status: "evaluating",
          current: 84.6,
          candidate: null,
          nextPollAt: null,
        },
        accepted: false,
        finalCommit: null,
      },
    ],
  },
} satisfies EvolutionStepIteration;

const reportIterationStep = {
  ...iterationStep,
  payload: {
    rounds: [
      {
        ...iterationStep.payload.rounds[0]!,
        cases: [reportCaseItem],
      },
    ],
  },
} satisfies EvolutionStepIteration;

const finalStep = {
  key: "final",
  index: 6,
  title: "测试集终评",
  status: "done",
  clickable: true,
  payload: {
    verdict: true,
    degraded: false,
    bestVersion: "v2.0.1-best",
    bestScore: 88.9,
    initScore: 84.3,
    metrics: [
      { name: "任务完成率", init: 78, best: 84, delta: 6, unit: "%" },
    ],
    changes: [
      {
        commit: "cd34ab12ef56",
        clusterId: "C1",
        title: "检索索引读取失败",
        category: "error",
        reportCount: 1,
      },
    ],
  },
} satisfies EvolutionStepFinal;

const run = {
  runId: "run-1",
  controlState: "running" as const, canPause: false, canResume: false,
  title: "run",
  mode: "full" as const,
  evolutionObjectName: "research-suite",
  target: { type: "skill" as const, name: "deep-research", version: "v2.0.0", subDir: "skills/deep-research", matchByName: false },
  window: { from: "2026-08-20", to: "2026-09-10" },
  models: ["glm-5.3"],
  policy: { preset: "default" as const },
  cacheEnabled: false,
  createdBy: "Ada",
  createdAt: "2026-10-19T18:42:00+08:00",
  status: "running" as const,
  degraded: false,
  error: null,
  stats: {
    sessions: 2,
    versionUnresolvedSessions: 0,
    badCases: 2,
    potential: 1,
    attributed: 1,
    reused: 0,
    clusters: 1,
    failed: 0,
    byCategory: { flow: 0, context: 0, model: 0, prompt: 0, error: 1 },
  },
  progress: {
    unit: 5,
    total: 7,
    percent: 80,
    stageLabel: "第 6/7 步 · 迭代优化 · 第 1/1 轮",
    doneRounds: 0,
    accepted: 0,
  },
  final: null,
};

const memberRun = {
  ...run,
  target: { ...run.target, memberId: "member-deep-research" },
};

const multiMemberRun = {
  ...memberRun,
  targets: [
    { ...memberRun.target },
    {
      ...memberRun.target,
      name: "code-review",
      subDir: "skills/code-review",
      memberId: "member-code-review",
    },
  ],
};

const emptyClustersStep = {
  key: "clusters",
  index: 4,
  title: "聚类与严重度",
  status: "active",
  clickable: true,
  payload: {
    clusters: [],
  },
} satisfies EvolutionStepClusters;

const waitingRun = {
  ...run,
  status: "running" as const,
  stats: { ...run.stats, clusters: 0 },
  progress: {
    unit: 4,
    total: 7,
    percent: 57,
    stageLabel: "第 5/7 步 · 聚类与严重度",
    doneRounds: 0,
    accepted: 0,
  },
};

describe("evolution step content", () => {
  it("summarizes the selection condition and headline counts", () => {
    const wrapper = mount(StepRange, {
      props: {
        step: rangeStep,
        targetRevision: "digest:9080a1b2",
      },
    });

    expect(wrapper.text()).toContain("skill:deep-research@v2.0.0");
    expect(wrapper.text()).toContain("2026-08-20 ~ 2026-09-10");
    expect(wrapper.text()).toContain("默认策略");
    expect(wrapper.text()).toContain("复用最近一次成功归因");
    expect(wrapper.text()).toContain("ws-test");
    expect(wrapper.text()).toContain("时间段内 bad case");
    expect(wrapper.text()).toContain("潜在 bad case");
    expect(wrapper.get("[data-testid='step-target-revision']").text()).toBe(
      "digest:9080a1b2",
    );
  });

  it("shows every configuration member, the shared test project, and the change scope", () => {
    const multiStep = {
      ...rangeStep,
      payload: {
        ...rangeStep.payload,
        condition: {
          ...rangeStep.payload.condition,
          targetVersion: "v2.4.0",
          targets: [
            {
              objectType: "skill",
              objectName: "deep-research",
              targetVersion: "v2.4.0",
              targetRevision: "digest:member-a",
              subDir: "skills/deep-research",
            },
            {
              objectType: "skill",
              objectName: "code-review",
              targetVersion: "v2.4.0",
              targetRevision: "digest:member-b",
              subDir: "skills/code-review",
            },
          ],
        },
      },
    } satisfies EvolutionStepRange;
    const wrapper = mount(StepRange, {
      props: {
        step: multiStep,
        targetRevision: "digest:member-a",
        subDirs: ["skills/deep-research", "skills/code-review"],
        sharedProject: {
          validationProjectId: "val-skills-2026q4",
          testProjectId: "test-skills-2026q4",
          primaryMetricKey: "resolved_rate",
        },
      },
    });

    expect(wrapper.text()).toContain("skill:deep-research +1@v2.4.0");
    const members = wrapper.get("[data-testid='step-range-members']");
    expect(members.text()).toContain("skills/deep-research");
    expect(members.text()).toContain("skills/code-review");
    expect(members.text()).toContain("digest:member-a");
    expect(members.text()).toContain("digest:member-b");
    const project = wrapper.get("[data-testid='step-range-test-project']");
    expect(project.text()).toContain("val-skills-2026q4");
    expect(project.text()).toContain("test-skills-2026q4");
    expect(project.text()).toContain("resolved_rate");
    const scope = wrapper.get("[data-testid='step-range-change-scope']");
    expect(scope.text()).toContain("skills/deep-research/**");
    expect(scope.text()).toContain("skills/code-review/**");
  });

  it("keeps a missing target revision explicit instead of guessing a tag", () => {
    const wrapper = mount(StepRange, {
      props: { step: rangeStep },
    });

    expect(
      wrapper.get("[data-testid='step-target-revision-missing']").text(),
    ).toContain("历史运行未记录 revision");
    expect(wrapper.text()).not.toContain("digest:");
  });

  it("prefers the step-condition revision over the run-target snapshot", () => {
    const step = {
      ...rangeStep,
      payload: {
        ...rangeStep.payload,
        condition: {
          ...rangeStep.payload.condition,
          targetRevision: "digest:condition",
        },
      },
    } satisfies EvolutionStepRange;
    const wrapper = mount(StepRange, {
      props: { step, targetRevision: "digest:snapshot" },
    });

    expect(wrapper.get("[data-testid='step-target-revision']").text()).toBe(
      "digest:condition",
    );
  });

  it("falls back to the run-target snapshot when the condition has no revision", () => {
    const step = {
      ...rangeStep,
      payload: {
        ...rangeStep.payload,
        condition: {
          ...rangeStep.payload.condition,
          targetRevision: null,
        },
      },
    } satisfies EvolutionStepRange;
    const wrapper = mount(StepRange, {
      props: { step, targetRevision: "digest:snapshot" },
    });

    expect(wrapper.get("[data-testid='step-target-revision']").text()).toBe(
      "digest:snapshot",
    );
  });

  it("shows a custom potential policy verbatim", () => {
    const wrapper = mount(StepRange, {
      props: {
        step: {
          ...rangeStep,
          payload: {
            ...rangeStep.payload,
            condition: {
              ...rangeStep.payload.condition,
              policy: { includeSelfReport: true, includeAfterObject: false },
              cacheEnabled: false,
            },
          },
        },
      },
    });

    expect(wrapper.text()).toContain("自定义策略");
    expect(wrapper.text()).toContain("includeSelfReport");
    expect(wrapper.text()).toContain("全部重新归因");
  });

  it("renders the session partition and pages through associated Sessions", async () => {
    const wrapper = mount(StepSessions, {
      props: { step: sessionsStep },
    });

    expect(wrapper.text()).toContain("研究运行");
    expect(wrapper.text()).toContain("session-1");
    expect(wrapper.text()).toContain("上报过 bad case");
    expect(wrapper.text()).toContain("版本未知");
    expect(wrapper.text()).toContain("共 9 个关联 Session");
    expect(wrapper.text()).toContain("命中成员");
    expect(
      wrapper.findAll("td.hit-members .member-chip").map((chip) => chip.text()),
    ).toEqual(["deep-research", "code-review"]);

    const buttons = wrapper.findAll(".pager button");
    expect(buttons[0]?.attributes("disabled")).toBeDefined();
    expect(buttons[1]?.attributes("disabled")).toBeUndefined();

    await buttons[1]?.trigger("click");
    expect(wrapper.emitted("page-change")).toEqual([[2]]);
  });

  it("renders potential rows with hit reasons and order-state caveats", async () => {
    const wrapper = mount(StepPotential, {
      props: { wid: "ws-test", step: potentialStep, run: memberRun },
    });

    expect(wrapper.text()).toContain("时间段内 bad case");
    expect(wrapper.text()).toContain("策略排除");
    expect(wrapper.text()).toContain("触发点在对象后");
    expect(wrapper.text()).toContain("触发点顺序待轨迹时间戳重放");
    expect(wrapper.text()).toContain("deep-research");
    expect(wrapper.text()).toContain("进化对象");
    expect(wrapper.text()).toContain("case 对象");
    expect(wrapper.text()).toContain("上报成员（提示）");
    expect(wrapper.text()).toContain("Session 命中成员");
    expect(wrapper.get("td.evo-object").text()).toContain("research-suite");
    expect(wrapper.get("td.case-object").text()).toBe("deep-research");
    expect(wrapper.get("td.reported-by .member-chip").text()).toBe("deep-research");
    expect(
      wrapper.findAll("td.hit-members .member-chip").map((chip) => chip.text()),
    ).toEqual(["deep-research", "code-review"]);
    expect(
      wrapper.get("[data-testid='potential-object-level-note']").text(),
    ).toContain("整对象联合归因");
    expect(wrapper.text()).toContain("锚点来源");
    expect(wrapper.get("[data-anchor-source='event']").text()).toBe("事件锚点");

    const link = wrapper.get("td.id a");
    expect(link.attributes("href")).toBe(
      "/workspaces/ws-test/sessions/session-1/errors?case=case-1&tab=desc",
    );

    const buttons = wrapper.findAll(".pager button");
    await buttons[1]?.trigger("click");
    expect(wrapper.emitted("page-change")).toEqual([[2]]);
  });

  it("shows the post-process anchor source badge from the required row field", () => {
    const withAnchorSource = {
      ...potentialStep,
      payload: {
        ...potentialStep.payload,
        rows: [
          {
            ...potentialStep.payload.rows[0]!,
            anchorSource: "post_process" as const,
          },
        ],
      },
    } satisfies EvolutionStepPotential;
    const wrapper = mount(StepPotential, {
      props: { wid: "ws-test", step: withAnchorSource, run },
    });

    expect(
      wrapper.get("[data-anchor-source='post_process']").text(),
    ).toBe("后处理上报");
    expect(wrapper.text()).not.toContain("2147483647");
  });

  it("keeps a non-member case object object-level instead of showing it as a member", () => {
    const objectLevel = {
      ...potentialStep,
      payload: {
        ...potentialStep.payload,
        rows: [
          {
            ...potentialStep.payload.rows[0]!,
            badCaseId: "case-object-level",
            objectName: "claude-code",
            objectLevel: true,
            memberId: null,
            hitMembers: [],
          },
        ],
      },
    } satisfies EvolutionStepPotential;
    const wrapper = mount(StepPotential, {
      props: { wid: "ws-test", step: objectLevel, run },
    });

    expect(wrapper.get("td.evo-object").text()).toContain("research-suite");
    expect(wrapper.get("td.evo-object").text()).toContain("潜在关联 · 对象级");
    expect(wrapper.get("td.case-object").text()).toBe("claude-code");
    expect(wrapper.get("td.hit-members").text()).toBe("—");
    expect(wrapper.get("td.hit-members").text()).not.toContain("claude-code");
    expect(wrapper.get("td.reported-by").text()).toBe("—");
    expect(wrapper.get("td.evo-object").text()).not.toContain("联合待归因");
    expect(wrapper.find("td.evo-member").exists()).toBe(false);
    expect(wrapper.text()).toContain("不会被强行归到某个成员");
  });

  it("shows joint-pending potential rows and keeps historical object-level chips in a multi-member run", () => {
    const jointPendingStep = {
      ...potentialStep,
      payload: {
        ...potentialStep.payload,
        rows: [
          {
            ...potentialStep.payload.rows[0]!,
            badCaseId: "case-self",
            objectName: "deep-research",
            memberId: "member-deep-research",
            objectLevel: false,
            hitMembers: ["deep-research"],
          },
          {
            ...potentialStep.payload.rows[0]!,
            badCaseId: "case-historical",
            objectName: "claude-code",
            memberId: null,
            objectLevel: true,
            hitMembers: [],
          },
        ],
      },
    } satisfies EvolutionStepPotential;
    const wrapper = mount(StepPotential, {
      props: { wid: "ws-test", step: jointPendingStep, run: multiMemberRun },
    });

    const rows = wrapper.findAll("tbody tr");
    expect(rows).toHaveLength(2);

    const jointRow = rows[0]!;
    expect(jointRow.get("td.evo-object").text()).toContain("research-suite");
    expect(jointRow.get("td.evo-object").text()).toContain("联合待归因");
    expect(jointRow.get("td.evo-object").text()).not.toContain("对象级");
    expect(jointRow.get("td.reported-by .member-chip").text()).toBe("deep-research");
    expect(jointRow.get("td.hit-members .member-chip").text()).toBe("deep-research");

    const historicalRow = rows[1]!;
    expect(historicalRow.get("td.evo-object").text()).toContain("潜在关联 · 对象级");
    expect(historicalRow.get("td.evo-object").text()).not.toContain("联合待归因");
    expect(historicalRow.get("td.reported-by").text()).toBe("—");
    expect(
      wrapper.get("[data-testid='potential-object-level-note']").text(),
    ).toContain("带历史对象级报告");
  });

  it("falls back to the raw reporter id when the run snapshot misses the member", () => {
    const unknownReporterStep = {
      ...potentialStep,
      payload: {
        ...potentialStep.payload,
        rows: [
          {
            ...potentialStep.payload.rows[0]!,
            memberId: "member-gone",
          },
        ],
      },
    } satisfies EvolutionStepPotential;
    const wrapper = mount(StepPotential, {
      props: { wid: "ws-test", step: unknownReporterStep, run: memberRun },
    });

    expect(wrapper.get("td.reported-by .member-chip").text()).toBe("member-gone");
  });

  it("opens the first cluster and expands its source bad cases", async () => {
    const wrapper = mount(StepClusters, {
      props: { wid: "ws-test", step: clustersStep },
    });

    expect(wrapper.text()).toContain("聚类问题描述");
    expect(wrapper.text()).toContain("读取越界");
    expect(wrapper.text()).toContain("bc-1");
    expect(wrapper.text()).toContain("归因成员 / 对象级");
    expect(wrapper.get(".member-chip").text()).toBe("deep-research");
    expect(wrapper.get(".cluster-head").attributes("aria-expanded")).toBe("true");

    await wrapper.get(".cluster-head").trigger("click");
    expect(wrapper.get(".cluster-head").attributes("aria-expanded")).toBe("false");
    expect(wrapper.text()).not.toContain("bc-1");
  });

  it("deep-links step 5 source cases to their Session error detail", () => {
    const wrapper = mount(StepClusters, {
      props: {
        wid: "ws-test",
        step: clustersStep,
        caseSessions: { "bc-1": "session-9" },
      },
    });

    const link = wrapper.get("td.id a");
    expect(link.attributes("href")).toBe(
      "/workspaces/ws-test/sessions/session-9/errors?case=bc-1&tab=attr",
    );
    expect(link.attributes("target")).toBe("_blank");
    expect(link.attributes("rel")).toBe("noopener noreferrer");
    expect(link.text()).toBe("bc-1");
  });

  it("deep-links step 6 source cases to their Session error detail", () => {
    const wrapper = mount(StepIterations, {
      props: {
        wid: "ws-test",
        step: iterationStep,
        caseSessions: { "bc-1": "session-9" },
      },
    });

    const link = wrapper.get("td.id a");
    expect(link.attributes("href")).toBe(
      "/workspaces/ws-test/sessions/session-9/errors?case=bc-1&tab=attr",
    );
    expect(link.attributes("target")).toBe("_blank");
    expect(link.attributes("rel")).toBe("noopener noreferrer");
  });

  it("falls back to plain text when a source case has no Session mapping", () => {
    const wrapper = mount(StepIterations, {
      props: { wid: "ws-test", step: iterationStep },
    });

    expect(wrapper.find("td.id a").exists()).toBe(false);
    expect(wrapper.get("td.id").text()).toBe("bc-1");
  });

  it("renders one attribution report row per source report in step 5", () => {
    const wrapper = mount(StepClusters, {
      props: {
        wid: "ws-test",
        step: reportClustersStep,
        caseSessions: { "bc-1": "session-9" },
      },
    });

    for (const heading of [
      "归因报告",
      "归因问题描述",
      "进化对象 · 成员",
      "分类",
      "来源 bad case",
      "报告时间",
    ]) {
      expect(wrapper.text()).toContain(heading);
    }
    expect(wrapper.text()).toContain("来源归因报告");
    expect(wrapper.text()).toContain("报告 ×1");
    expect(wrapper.text()).toContain("输出进入了异常分支");
    expect(wrapper.text()).toContain("case 对象：deep-research");
    expect(wrapper.get("td.attr-report a").attributes("href")).toBe(
      "/workspaces/ws-test/sessions/session-9/errors?case=bc-1&tab=attr&at=attr-1&revision=rev-1",
    );
    expect(wrapper.get("td.attr-report a").text()).toBe("attr-1");
    expect(wrapper.get("td.source-case a").attributes("href")).toBe(
      "/workspaces/ws-test/sessions/session-9/errors?case=bc-1&tab=desc",
    );
    expect(wrapper.get("td .type-chip").text()).toBe("提示词问题");
    expect(wrapper.get("td.report-time").text()).toBe("2026-09-01 10:05");
  });

  it("renders attribution report rows in step 6", () => {
    const wrapper = mount(StepIterations, {
      props: { wid: "ws-test", step: reportIterationStep },
    });

    expect(wrapper.text()).toContain("报告 ×1");
    expect(wrapper.text()).toContain("来源归因报告");
    expect(wrapper.get("td.attr-report a").text()).toBe("attr-1");
    expect(wrapper.get("td.source-case a").attributes("href")).toContain("tab=desc");
  });

  it("keeps a bad-case fallback row when its attribution report is missing", () => {
    const wrapper = mount(StepCaseTable, {
      props: {
        cases: [reportCaseItem, caseItem],
        wid: "ws-test",
        caseSessions: { "bc-1": "session-9" },
      },
    });

    const rows = wrapper.findAll("tbody tr");
    expect(rows).toHaveLength(2);
    expect(rows[0]!.get("td.attr-report").text()).toBe("attr-1");
    expect(rows[1]!.get("td.attr-report").text()).toBe("—");
    expect(rows[1]!.get("td.attr-desc").text()).toBe("—");
    expect(rows[1]!.find("td.source-case a").exists()).toBe(true);
  });

  it("auto-expands a newly active round and keeps a manual collapse", async () => {
    const base = iterationStep.payload.rounds[0];
    if (!base) throw new Error("iteration fixture has no round");
    const first = (status: StepRound["status"]): StepRound => ({
      ...base,
      roundId: "round-1",
      status,
    });
    const second = (status: StepRound["status"]): StepRound => ({
      ...base,
      roundId: "round-2",
      title: "第二轮问题",
      status,
      patch: null,
      candidate: null,
    });
    const stepWith = (rounds: StepRound[]): EvolutionStepIteration => ({
      ...iterationStep,
      payload: { rounds },
    });
    const wrapper = mount(StepIterations, {
      props: {
        wid: "ws-test",
        step: stepWith([first("evaluating")]),
      },
    });

    // The first active round starts expanded; the second round appears later.
    expect(wrapper.find('[data-round-id="round-1"] .cluster-body').exists()).toBe(true);
    await wrapper.setProps({ step: stepWith([first("accepted"), second("patching")]) });

    expect(
      wrapper.get('[data-round-id="round-2"] .cluster-head').attributes("aria-expanded"),
    ).toBe("true");

    // A user collapse is remembered across a later data refresh.
    await wrapper.get('[data-round-id="round-2"] .cluster-head').trigger("click");
    expect(
      wrapper.get('[data-round-id="round-2"] .cluster-head').attributes("aria-expanded"),
    ).toBe("false");
    await wrapper.setProps({ step: stepWith([first("accepted"), second("evaluating")]) });

    expect(
      wrapper.get('[data-round-id="round-2"] .cluster-head').attributes("aria-expanded"),
    ).toBe("false");
  });

  it("shows the algorithm, fallback tasks and strict failure reason", () => {
    const degraded = mount(StepClusters, {
      props: {
        wid: "ws-test",
        step: {
          ...clustersStep,
          payload: {
            ...clustersStep.payload,
            algorithm: "hybrid-lexical-llm-v1",
            failurePolicy: "degrade" as const,
            degraded: ["cluster.review"],
          },
        },
      },
    });
    const failed = mount(StepClusters, {
      props: {
        wid: "ws-test",
        step: {
          ...clustersStep,
          payload: {
            ...clustersStep.payload,
            failurePolicy: "strict" as const,
            failure: "cluster.review failed: AgentProviderError: could not start",
          },
        },
      },
    });

    expect(degraded.text()).toContain("hybrid-lexical-llm-v1");
    expect(degraded.text()).toContain("AI 聚类使用了确定性回退");
    expect(degraded.text()).toContain("cluster.review");
    expect(failed.text()).toContain("真实 AI 聚类失败");
    expect(failed.text()).toContain("could not start");
    expect(failed.text()).not.toContain("当前运行还没有生成问题簇");
  });

  it("highlights an addressed cluster and reports a missing target", async () => {
    const highlighted = mount(StepClusters, {
      props: { wid: "ws-test", step: clustersStep, focusCluster: "C1" },
    });
    const missing = mount(StepClusters, {
      props: { wid: "ws-test", step: clustersStep, focusCluster: "missing" },
    });
    await highlighted.vm.$nextTick();

    expect(highlighted.get("#cluster-C1").classes()).toContain("highlighted");
    expect(missing.text()).toContain("目标簇已不存在");
    expect(missing.emitted("missing-focus")).toHaveLength(1);
  });

  it("renders the clustering waiting panel while the run is clustering", async () => {
    const wrapper = mount(StepClusters, {
      props: {
        wid: "ws-test",
        step: { ...emptyClustersStep, status: "active" },
        run: waitingRun,
        attributedCount: 3,
      },
    });
    const waiting = wrapper.get("[data-testid='cluster-waiting']");

    expect(waiting.classes()).not.toContain("is-paused");
    expect(waiting.text()).toContain("正在聚类与严重度排序");
    expect(waiting.text()).toContain("归因结论已就绪，正在按根因聚类；完成后会在这里生成问题簇。");
    expect(waiting.text()).toContain("进行中");
    expect(waiting.text()).toContain("运行进度 57%");
    expect(waiting.text()).toContain("归因结论已就绪");
    expect(waiting.text()).toContain("3 条");
    expect(waiting.text()).toContain("按根因聚类");
    expect(waiting.text()).toContain("计算严重度并排序");
    expect(waiting.text()).toContain("聚类完成后");
    expect(waiting.text()).toContain("聚类在后台继续；完成后本页自动刷新，也可以手动刷新。");
    expect(wrapper.find(".wz-stats").exists()).toBe(false);

    await wrapper.get("[data-testid='cluster-waiting-refresh']").trigger("click");
    await wrapper.get("[data-testid='cluster-waiting-logs']").trigger("click");
    expect(wrapper.emitted("refresh-step")).toHaveLength(1);
    expect(wrapper.emitted("open-logs")).toHaveLength(1);
  });

  it("freezes the waiting panel for paused and pause-requested runs", () => {
    const paused = mount(StepClusters, {
      props: {
        wid: "ws-test",
        step: { ...emptyClustersStep, status: "active" },
        run: { ...waitingRun, controlState: "paused" as const },
        attributedCount: 3,
      },
    });
    const requested = mount(StepClusters, {
      props: {
        wid: "ws-test",
        step: { ...emptyClustersStep, status: "active" },
        run: { ...waitingRun, controlState: "pause_requested" as const },
        attributedCount: 3,
      },
    });

    expect(paused.get("[data-testid='cluster-waiting']").classes()).toContain("is-paused");
    expect(paused.text()).toContain("聚类已暂停");
    expect(paused.text()).toContain("当前进度已保留；继续执行后会从这里接着聚类");
    expect(paused.text()).toContain("已暂停");
    expect(requested.get("[data-testid='cluster-waiting']").classes()).toContain("is-paused");
    expect(requested.text()).toContain("暂停请求已受理，等待当前聚类操作结束。");
    expect(requested.text()).toContain("暂停中");
    expect(requested.text()).toContain("等待暂停");
  });

  it("renders blocked clustering as a frozen state without auto-refresh promises", () => {
    const blocked = mount(StepClusters, {
      props: {
        wid: "ws-test",
        step: { ...emptyClustersStep, status: "active" },
        run: { ...waitingRun, status: "blocked" as const },
        attributedCount: 3,
      },
    });

    expect(blocked.get("[data-testid='cluster-waiting']").classes()).toContain("is-paused");
    expect(blocked.text()).toContain("已阻塞");
    expect(blocked.text()).toContain("运行当前受阻；恢复后会继续聚类并生成问题簇。");
    expect(blocked.text()).toContain("聚类等待恢复；可手动刷新查看最新状态。");
    expect(blocked.text()).not.toContain("完成后本页自动刷新");
  });

  it("keeps a finished zero result over the interrupted panel and points later stops at recovery", () => {
    // Backend-truthful: clustering finished (step done, zero clusters) before
    // the run was interrupted, so the card must keep the neutral zero result.
    const finished = mount(StepClusters, {
      props: {
        wid: "ws-test",
        step: { ...emptyClustersStep, status: "done" },
        run: { ...waitingRun, status: "interrupted" as const },
        attributedCount: 3,
      },
    });
    // Defensive pin: a pending clusters step under an interrupted run keeps
    // the frozen recovery panel; unreachable through the run detail page,
    // which gates on step.clickable before mounting this component.
    const stopped = mount(StepClusters, {
      props: {
        wid: "ws-test",
        step: { ...emptyClustersStep, status: "pending" },
        run: { ...waitingRun, status: "interrupted" as const },
        attributedCount: 3,
      },
    });

    expect(finished.find("[data-testid='cluster-waiting']").exists()).toBe(false);
    expect(finished.get("[data-testid='cluster-empty']").text()).toContain(
      "聚类完成，没有生成问题簇",
    );
    expect(stopped.get("[data-testid='cluster-waiting']").classes()).toContain("is-paused");
    expect(stopped.text()).toContain("已中断");
    expect(stopped.text()).toContain("任务被中断，系统将自动恢复；恢复后继续聚类。");
    expect(stopped.text()).not.toContain("完成后本页自动刷新");
  });

  it("distinguishes a finished empty clustering from the waiting state", async () => {
    const wrapper = mount(StepClusters, {
      props: {
        wid: "ws-test",
        step: { ...emptyClustersStep, status: "done" },
        run: waitingRun,
        attributedCount: 3,
      },
    });

    expect(wrapper.find("[data-testid='cluster-waiting']").exists()).toBe(false);
    expect(wrapper.get("[data-testid='cluster-empty']").text()).toContain(
      "聚类完成，没有生成问题簇",
    );
    expect(wrapper.get("[data-testid='cluster-empty']").text()).toContain(
      "本次运行没有可聚类的归因结论，第 6 步不会进入迭代。",
    );

    await wrapper.get("[data-testid='cluster-empty-attribution']").trigger("click");
    await wrapper.get("[data-testid='cluster-empty-logs']").trigger("click");
    expect(wrapper.emitted("goto-attribution")).toHaveLength(1);
    expect(wrapper.emitted("open-logs")).toHaveLength(1);
  });

  it("points a failed run at the failure summary instead of a zero result", () => {
    const wrapper = mount(StepClusters, {
      props: {
        wid: "ws-test",
        step: { ...emptyClustersStep, status: "active" },
        run: { ...waitingRun, status: "failed" as const },
        attributedCount: 3,
      },
    });

    expect(wrapper.get("[data-testid='cluster-failed']").text()).toContain(
      "聚类中断，运行已停止",
    );
    expect(wrapper.get("[data-testid='cluster-failed']").text()).toContain(
      "失败阶段与原因见上方错误摘要或执行日志。",
    );
    expect(wrapper.find("[data-testid='cluster-empty']").exists()).toBe(false);
    expect(wrapper.find("[data-testid='cluster-waiting']").exists()).toBe(false);
  });

  it("keeps the unreached copy for a pending clusters step", () => {
    const wrapper = mount(StepClusters, {
      props: {
        wid: "ws-test",
        step: { ...emptyClustersStep, status: "pending" },
        run: waitingRun,
        attributedCount: 3,
      },
    });

    expect(wrapper.get("[data-testid='cluster-unreached']").text()).toBe(
      "该步骤尚未到达；运行进入第 5 步后会在这里显示聚类进度。",
    );
    expect(wrapper.find("[data-testid='cluster-waiting']").exists()).toBe(false);
  });

  it("keeps the legacy zero-cluster card when no run shell is provided", () => {
    const wrapper = mount(StepClusters, {
      props: { wid: "ws-test", step: emptyClustersStep },
    });

    expect(wrapper.find(".wz-stats").exists()).toBe(true);
    expect(wrapper.text()).toContain("当前运行还没有生成问题簇。");
    expect(wrapper.find("[data-testid='cluster-waiting']").exists()).toBe(false);
  });

  it("suppresses the waiting panel when the payload records a clustering failure", () => {
    const wrapper = mount(StepClusters, {
      props: {
        wid: "ws-test",
        step: {
          ...emptyClustersStep,
          status: "active",
          payload: {
            clusters: [],
            failure: "cluster.review failed: AgentProviderError: could not start",
          },
        },
        run: waitingRun,
        attributedCount: 3,
      },
    });

    expect(wrapper.text()).toContain("真实 AI 聚类失败");
    expect(wrapper.find("[data-testid='cluster-waiting']").exists()).toBe(false);
    expect(wrapper.find("[data-testid='cluster-empty']").exists()).toBe(false);
    expect(wrapper.find(".waiting").exists()).toBe(false);
  });

  it("renders attribution rows with cached and fresh sources", () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { initialData: { items: [] }, staleTime: Infinity } },
    });
    const wrapper = mount(StepAttribution, {
      global: { plugins: [[VueQueryPlugin, { queryClient }]] },
      props: { wid: "ws-test", step: attributionStep, run },
    });

    expect(wrapper.text()).toContain("读取越界");
    expect(wrapper.text()).toContain("缓存");
    expect(wrapper.text()).toContain("新增");
    expect(wrapper.text()).toContain("82%");
    expect(wrapper.text()).toContain("非该对象问题");
    expect(wrapper.text()).toContain("attr-1");
    expect(wrapper.get(".af-member-label").text()).toBe("归因成员");
    expect(wrapper.get(".af-member .member-chip").text()).toBe("deep-research");
    expect(
      wrapper.get(".af-report-id a").attributes("href"),
    ).toContain("tab=attr&at=attr-1");
    expect(wrapper.get(".af-case-head .idlink").attributes("href")).toContain(
      "tab=desc",
    );
  });

  it("marks a failed member row with fixed reason, sanitized details and partial banner", () => {
    const failure = {
      badCaseId: "case-1",
      memberId: "member-code-review",
      objectName: "code-review",
      reason: "timeout" as const,
      errorType: "TimeoutError",
      detail:
        "归因 Skill 运行超过 1200 秒上限后被中止；原始输出与异常堆栈未保留。",
      attempt: 2,
      durationMs: 1_222_000,
      startedAt: "2026-12-05T23:03:20+08:00",
      finishedAt: "2026-12-05T23:23:42+08:00",
      jobId: "job-01M9298056Q3HMDW37Z6HCCPKD",
    };
    const failedRow = {
      badCaseId: "case-1",
      sessionId: "session-1",
      attributionId: null,
      excluded: false,
      category: null,
      conclusion: "failed" as const,
      memberId: "member-code-review",
      memberName: "code-review",
      objectLevel: false,
      joint: false,
      description: "",
      source: "failed" as const,
      confidence: null,
      failure,
    };
    const failedStep = {
      ...attributionStep,
      payload: {
        summary: {
          ...attributionStep.payload.summary,
          failed: 1,
          failedCases: [failure],
        },
        rows: [failedRow, attributionStep.payload.rows[0]!],
      },
    } satisfies EvolutionStepAttribution;
    const queryClient = new QueryClient({
      defaultOptions: { queries: { initialData: { items: [] }, staleTime: Infinity } },
    });
    const wrapper = mount(StepAttribution, {
      global: { plugins: [[VueQueryPlugin, { queryClient }]] },
      props: { wid: "ws-test", step: failedStep, run },
    });

    const failedStat = wrapper
      .findAll(".wz-stats .st")
      .find((item) => item.text().includes("归因失败"));
    expect(failedStat?.get("b").text()).toBe("1");
    const banner = wrapper.get("[data-testid='attribution-failure-banner']");
    expect(banner.text()).toContain("本次有 1 个 bad case 归因失败");
    expect(banner.text()).toContain("已保留其余 1 份报告并继续聚类，运行不会阻塞");
    expect(banner.text()).toContain("重试只补失败 case");
    expect(banner.find("button").exists()).toBe(false);

    const group = wrapper.get("[data-testid='attribution-case-group']");
    expect(group.find(".af-case-head").text()).toContain("case-1");
    expect(group.text()).not.toContain("份成员报告");
    expect(group.text()).toContain("1 个成员归因失败");

    const failed = wrapper.get("[data-testid='attribution-report-row'].is-failed");
    expect(failed.get(".af-report-id").text()).toBe("—");
    expect(failed.get(".af-member").text()).toContain("code-review");
    expect(failed.get(".af-member").text()).toContain("归因失败");
    expect(failed.get(".type-chip").text()).toBe(
      "归因失败 · 归因执行超时（上限 1200 秒）",
    );
    expect(failed.get(".source-chip").text()).toBe("失败");
    expect(failed.get("[data-testid='attribution-report-membership']").text()).toContain(
      "不进入聚类",
    );
    expect(
      failed.get("[data-testid='attribution-report-confidence'] .mono").text(),
    ).toBe("—");

    const details = failed.get("[data-testid='attribution-failure-details']");
    expect((details.element as HTMLDetailsElement).open).toBe(false);
    expect(details.text()).toContain("归因执行超时（上限 1200 秒）");
    expect(details.text()).toContain("code-review");
    expect(details.text()).toContain("TimeoutError");
    expect(details.text()).toContain("第 2 次");
    expect(details.text()).toContain(
      "2026-12-05 23:03:20 → 2026-12-05 23:23:42（1222.0s）",
    );
    expect(details.text()).toContain("job-01M9298056Q3HMDW37Z6HCCPKD");
    expect(details.text()).toContain(
      "只展示脱敏摘要，不含异常堆栈 / Prompt / Session 正文。",
    );

    const success = wrapper.findAll("[data-testid='attribution-report-row']")[1]!;
    expect(success.get(".af-report-id a").text()).toBe("attr-1");
    expect(success.get(".type-chip").text()).toBe("错误");
    const successMembership = success
      .get("[data-testid='attribution-report-membership']")
      .text();
    expect(successMembership).toContain("本次聚类");
    expect(successMembership).toContain("参与");
  });

  it("lists every member and keeps object-level attribution rows unbundled", () => {
    const multiRun = {
      ...run,
      targets: [
        { ...run.target },
        {
          ...run.target,
          name: "code-review",
          subDir: "skills/code-review",
        },
      ],
    };
    const multiStep = {
      ...attributionStep,
      payload: {
        summary: {
          potential: 3,
          reused: 1,
          fresh: 1,
          nonTarget: 1,
          objectLevel: 1,
          objectLevelAttributed: 0,
          objectLevelSkipped: 1,
          reports: 3,
          memberReports: 2,
          multiMemberCases: 0,
          failed: 0,
          jointCases: 0,
          multiObjectCases: 0,
          unattributedCases: 0,
        },
        rows: [
          {
            ...attributionStep.payload.rows[0]!,
            skillKey: "attribute-badcases",
          },
          {
            ...attributionStep.payload.rows[1]!,
            memberId: "member-deep-research",
            memberName: "deep-research",
          },
          {
            badCaseId: "case-3",
            sessionId: "session-3",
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
      defaultOptions: { queries: { initialData: { items: [] }, staleTime: Infinity } },
    });
    const wrapper = mount(StepAttribution, {
      global: { plugins: [[VueQueryPlugin, { queryClient }]] },
      props: { wid: "ws-test", step: multiStep, run: multiRun },
    });

    const subtitle = wrapper.get("[data-testid='attribution-subtitle']").text();
    expect(subtitle).toContain("本 run 含 2 个成员");
    expect(subtitle).toContain("deep-research");
    expect(subtitle).toContain("code-review");
    expect(subtitle).toContain("Skill attribute-badcases");

    const summary = wrapper.get("[data-testid='attribution-member-summary']");
    expect(summary.text()).toContain("归因成员分布");
    expect(summary.get("[data-member='deep-research']").text()).toContain("2");
    expect(summary.get("[data-member='code-review']").text()).toContain("0");
    expect(summary.get("[data-member='__object__']").text()).toContain("1");
    expect(summary.text()).toContain("对象级");

    const reportStat = wrapper
      .findAll(".wz-stats .st")
      .find((stat) => stat.text().includes("已出报告"));
    expect(reportStat?.text()).toContain("2");

    const attributedStat = wrapper
      .findAll(".wz-stats .st")
      .find((stat) => stat.text().includes("对象级已归因"));
    expect(attributedStat?.get("b").text()).toBe("0");
    const skippedStat = wrapper
      .findAll(".wz-stats .st")
      .find((stat) => stat.text().includes("对象级未归因/失败"));
    expect(skippedStat?.get("b").text()).toBe("1");

    const rows = wrapper.findAll("[data-testid='attribution-report-row']");
    expect(rows).toHaveLength(3);
    const objectRow = rows[2]!;
    expect(objectRow.get(".af-member").text()).toContain("对象级 · 未归因");
    expect(objectRow.get(".af-report-id").text()).toBe("—");
    expect(objectRow.find(".af-report-id a").exists()).toBe(false);
    expect(objectRow.get(".type-chip").text()).toBe("对象级 · 未归因");
    expect(objectRow.get(".source-chip").text()).toBe("对象级");
    expect(
      objectRow.get("[data-testid='attribution-report-membership']").text(),
    ).toContain("未归因");
    expect(objectRow.find("button.restore").exists()).toBe(false);
    expect(
      wrapper.get("[data-testid='attribution-object-level-note']").text(),
    ).toBe("对象级 case 按进化对象关联，输入包含全部成员定义，不借用单一成员，也不回退首成员；有报告的 case 按分类决定是否进入聚类。");
  });

  it("renders an object-level report with its category and cluster membership", () => {
    const multiRun = {
      ...run,
      targets: [
        { ...run.target },
        {
          ...run.target,
          name: "code-review",
          subDir: "skills/code-review",
        },
      ],
    };
    const multiStep = {
      ...attributionStep,
      payload: {
        summary: {
          potential: 1,
          reused: 0,
          fresh: 1,
          nonTarget: 0,
          objectLevel: 1,
          objectLevelAttributed: 1,
          objectLevelSkipped: 0,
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
            badCaseId: "case-object",
            sessionId: "session-object",
            attributionId: "attr-object",
            reportRevision: "rev-object",
            excluded: false,
            category: "prompt" as const,
            conclusion: "attributed" as const,
            memberId: null,
            memberName: null,
            objectLevel: true,
            joint: false,
            description: "对象级归因结论",
            source: "fresh" as const,
            confidence: 0.8,
          },
        ],
      },
    } satisfies EvolutionStepAttribution;
    const queryClient = new QueryClient({
      defaultOptions: { queries: { initialData: { items: [] }, staleTime: Infinity } },
    });
    const wrapper = mount(StepAttribution, {
      global: { plugins: [[VueQueryPlugin, { queryClient }]] },
      props: { wid: "ws-test", step: multiStep, run: multiRun },
    });

    const row = wrapper.get("[data-testid='attribution-report-row']");
    expect(row.get(".af-member").text()).toContain("对象级 · 已归因");
    expect(row.get(".type-chip").text()).toBe("对象级 · 提示词问题");
    const membership = row
      .get("[data-testid='attribution-report-membership']")
      .text();
    expect(membership).toContain("本次聚类");
    expect(membership).toContain("参与");
    expect(row.get(".af-report-id a").text()).toBe("attr-object");
    const summary = wrapper.get("[data-testid='attribution-member-summary']");
    expect(summary.get("[data-member='__object__']").text()).toContain("1");
    expect(summary.get("[data-member='__object__']").text()).toContain("条报告");
  });

  it("groups a multi-member bad case under one shared case header", () => {
    const baseRow = attributionStep.payload.rows[0]!;
    const groupedStep = {
      ...attributionStep,
      payload: {
        summary: {
          potential: 2,
          reused: 0,
          fresh: 3,
          nonTarget: 0,
          objectLevel: 0,
          objectLevelAttributed: 0,
          objectLevelSkipped: 0,
          reports: 3,
          memberReports: 3,
          multiMemberCases: 1,
          failed: 0,
          jointCases: 0,
          multiObjectCases: 0,
          unattributedCases: 0,
        },
        rows: [
          { ...baseRow, attributionId: "attr-a" },
          {
            ...baseRow,
            attributionId: "attr-b",
            category: "prompt" as const,
            memberId: "member-code-review",
            memberName: "code-review",
          },
          {
            ...baseRow,
            badCaseId: "case-2",
            sessionId: "session-2",
            attributionId: "attr-c",
          },
        ],
      },
    } satisfies EvolutionStepAttribution;
    const queryClient = new QueryClient({
      defaultOptions: { queries: { initialData: { items: [] }, staleTime: Infinity } },
    });
    const wrapper = mount(StepAttribution, {
      global: { plugins: [[VueQueryPlugin, { queryClient }]] },
      props: { wid: "ws-test", step: groupedStep, run },
    });

    const groups = wrapper.findAll("[data-testid='attribution-case-group']");
    expect(groups).toHaveLength(2);
    expect(groups[0]!.find(".af-case-head").text()).toContain("case-1");
    expect(
      groups[0]!.get("[data-testid='attribution-group-report-count']").text(),
    ).toBe("2 份成员报告");
    expect(
      groups[1]!.get("[data-testid='attribution-group-report-count']").text(),
    ).toBe("1 份归因报告");

    const rows = wrapper.findAll("[data-testid='attribution-report-row']");
    expect(rows).toHaveLength(3);
    expect(rows[0]!.get(".af-member .member-chip").text()).toBe("deep-research");
    expect(rows[1]!.get(".af-member .member-chip").text()).toBe("code-review");
    expect(rows[1]!.classes()).toContain("is-multi-report");

    const stat = (label: string) =>
      wrapper.findAll(".wz-stats .st").find((item) => item.text().includes(label));
    expect(stat("归因报告")?.get("b").text()).toBe("3");
    expect(stat("多成员 case")?.get("b").text()).toBe("1");

    const distribution = wrapper.get("[data-testid='attribution-member-summary']");
    expect(distribution.get("[data-member='deep-research']").text()).toContain("2");
    expect(distribution.get("[data-member='code-review']").text()).toContain("1");
  });

  it("clamps a long description and expands it in place", async () => {
    const scrollHeight = Object.getOwnPropertyDescriptor(
      HTMLElement.prototype,
      "scrollHeight",
    );
    const clientHeight = Object.getOwnPropertyDescriptor(
      HTMLElement.prototype,
      "clientHeight",
    );
    Object.defineProperty(HTMLElement.prototype, "scrollHeight", {
      configurable: true,
      get: () => 80,
    });
    Object.defineProperty(HTMLElement.prototype, "clientHeight", {
      configurable: true,
      get: () => 20,
    });
    try {
      const longDescription =
        "归因报告描述了检索越界、证据链不完整以及上下文拼接顺序错误等多个连续问题，".repeat(
          4,
        );
      const baseRow = attributionStep.payload.rows[0]!;
      const longStep = {
        ...attributionStep,
        payload: {
          summary: attributionStep.payload.summary,
          rows: [
            {
              ...baseRow,
              description: longDescription,
              reportRevision: "rev-long",
            },
          ],
        },
      } satisfies EvolutionStepAttribution;
      const queryClient = new QueryClient({
        defaultOptions: { queries: { initialData: { items: [] }, staleTime: Infinity } },
      });
      const wrapper = mount(StepAttribution, {
        global: { plugins: [[VueQueryPlugin, { queryClient }]] },
        props: { wid: "ws-test", step: longStep, run },
      });

      await wrapper.vm.$nextTick();
      const description = wrapper.get(".af-desc");
      expect(description.classes()).not.toContain("is-expanded");
      const toggle = description.get("[data-testid='attribution-desc-toggle']");
      expect(toggle.text()).toBe("展开全文");
      expect(toggle.attributes("aria-expanded")).toBe("false");

      await toggle.trigger("click");
      expect(description.classes()).toContain("is-expanded");
      expect(
        description.get("[data-testid='attribution-desc-toggle']").text(),
      ).toBe("收起");
      expect(description.text()).toContain(longDescription);

      await description.get("[data-testid='attribution-desc-toggle']").trigger("click");
      expect(description.classes()).not.toContain("is-expanded");
      expect(
        description.get("[data-testid='attribution-desc-toggle']").text(),
      ).toBe("展开全文");
    } finally {
      Object.defineProperty(
        HTMLElement.prototype,
        "scrollHeight",
        scrollHeight ?? { configurable: true, value: 0 },
      );
      Object.defineProperty(
        HTMLElement.prototype,
        "clientHeight",
        clientHeight ?? { configurable: true, value: 0 },
      );
    }
  });

  it("renders report feedback and a no-report case header", () => {
    const baseRow = attributionStep.payload.rows[0]!;
    const mixedStep = {
      ...attributionStep,
      payload: {
        summary: attributionStep.payload.summary,
        rows: [
          { ...baseRow, reportRevision: "rev-feedback" },
          {
            ...baseRow,
            badCaseId: "case-noreport",
            sessionId: "session-noreport",
            attributionId: null,
            category: null,
            conclusion: "non_target" as const,
            description: "证据不足以归因",
            source: "skipped" as const,
            confidence: null,
          },
        ],
      },
    } satisfies EvolutionStepAttribution;
    const queryClient = new QueryClient({
      defaultOptions: { queries: { initialData: { items: [] }, staleTime: Infinity } },
    });
    const wrapper = mount(StepAttribution, {
      global: { plugins: [[VueQueryPlugin, { queryClient }]] },
      props: { wid: "ws-test", step: mixedStep, run },
    });

    const reportRows = wrapper.findAll("[data-testid='attribution-report-row']");
    expect(reportRows).toHaveLength(2);
    expect(reportRows[0]!.find(".af-feedback .feedback-tools").exists()).toBe(true);
    expect(reportRows[1]!.find(".af-feedback .feedback-tools").exists()).toBe(false);
    expect(reportRows[1]!.get(".af-report-id").text()).toBe("—");

    const groups = wrapper.findAll("[data-testid='attribution-case-group']");
    expect(
      groups[1]!.get("[data-testid='attribution-group-report-count']").text(),
    ).toBe("无报告");
  });

  it("groups clusters by member and audits zero cross-member clusters", () => {
    const baseCluster = clustersStep.payload.clusters[0]!;
    const groupedStep = {
      ...clustersStep,
      payload: {
        clusters: [
          { ...baseCluster, clusterId: "C1", rank: 1 },
          {
            ...baseCluster,
            clusterId: "C2",
            rank: 2,
            title: "代码审查遗漏",
            memberId: "member-code-review",
            memberName: "code-review",
            cases: [
              {
                ...caseItem,
                badCaseId: "bc-2",
                memberId: "member-code-review",
                memberName: "code-review",
              },
            ],
          },
          { ...baseCluster, clusterId: "C3", rank: 3, title: "另一个检索问题" },
          {
            ...baseCluster,
            clusterId: "C4",
            rank: 4,
            title: "对象级兜底问题",
            memberId: null,
            memberName: null,
            cases: [
              {
                ...caseItem,
                badCaseId: "bc-4",
                memberId: null,
                memberName: null,
                objectLevel: true,
              },
            ],
          },
        ],
      },
    } satisfies EvolutionStepClusters;
    const wrapper = mount(StepClusters, {
      props: { wid: "ws-test", step: groupedStep },
    });

    const groups = wrapper.findAll("[data-testid='cluster-member-group']");
    expect(groups.map((group) => group.attributes("data-member"))).toEqual([
      "member-deep-research",
      "member-code-review",
      "__object__",
    ]);
    expect(groups[0]!.text()).toContain("deep-research");
    expect(groups[0]!.text()).toContain("2 个簇");
    expect(groups[0]!.text()).toContain("同成员内按根因聚类");
    expect(groups[2]!.text()).toContain("对象级");
    expect(groups[2]!.text()).toContain("对象级兜底");
    expect(groups[0]!.findAll(".cluster-head")).toHaveLength(2);

    for (const head of wrapper.findAll(".cluster-head")) {
      expect(head.findAll(".member-chip")).toHaveLength(1);
    }

    const stat = (label: string) =>
      wrapper.findAll(".wz-stats .st").find((item) => item.text().includes(label));
    expect(stat("覆盖成员")?.get("b").text()).toBe("2");
    expect(stat("跨成员簇")?.get("b").text()).toBe("0");
  });

  it("falls back to object-level without inventing a historical member", () => {
    const baseCluster = clustersStep.payload.clusters[0]!;
    const historicalStep = {
      ...clustersStep,
      payload: {
        clusters: [
          {
            ...baseCluster,
            memberId: null,
            memberName: null,
            cases: [
              {
                ...caseItem,
                memberId: null,
                memberName: null,
                objectLevel: true,
              },
            ],
          },
        ],
      },
    } satisfies EvolutionStepClusters;
    const wrapper = mount(StepClusters, {
      props: { wid: "ws-test", step: historicalStep },
    });

    expect(
      wrapper.get("[data-testid='cluster-member-group']").attributes("data-member"),
    ).toBe("__object__");
    expect(wrapper.get(".cluster-head .member-chip").text()).toBe("对象级");
    expect(wrapper.get("[data-testid='cluster-member-group']").text()).toContain(
      "对象级兜底",
    );
  });

  it("scopes an iteration patch to its member and unions members at object level", () => {
    const multiRun = {
      ...run,
      target: { ...run.target, memberId: "member-deep-research" },
      targets: [
        {
          ...run.target,
          memberId: "member-deep-research",
          subDir: "skills/deep-research",
        },
        {
          ...run.target,
          memberId: "member-code-review",
          name: "code-review",
          subDir: "skills/code-review",
        },
      ],
    };
    const memberWrapper = mount(StepIterations, {
      props: { wid: "ws-test", step: iterationStep, run: multiRun },
    });

    expect(memberWrapper.get(".cluster-head .member-chip").text()).toBe(
      "deep-research",
    );
    expect(memberWrapper.get("[data-testid='iteration-scope']").text()).toBe(
      "改动范围：skills/deep-research/**（仅 deep-research）",
    );
    expect(memberWrapper.text()).toContain(
      "生成的 edit patch（仅修改 deep-research）",
    );

    const baseRound = iterationStep.payload.rounds[0]!;
    const objectLevelStep = {
      ...iterationStep,
      payload: {
        rounds: [{ ...baseRound, memberId: null, memberName: null }],
      },
    } satisfies EvolutionStepIteration;
    const objectWrapper = mount(StepIterations, {
      props: { wid: "ws-test", step: objectLevelStep, run: multiRun },
    });

    const scope = objectWrapper.get("[data-testid='iteration-scope']").text();
    expect(scope).toContain("对象级兜底（成员并集）");
    expect(scope).toContain("skills/deep-research/**");
    expect(scope).toContain("skills/code-review/**");
    expect(objectWrapper.get(".cluster-head .member-chip").text()).toBe("对象级");
    expect(objectWrapper.text()).toContain(
      "生成的 edit patch（仅修改 对象级兜底（成员并集））",
    );
  });

  it("renders an empty case table for clusters without source cases", () => {
    const wrapper = mount(StepCaseTable, {
      props: { cases: [] },
    });

    expect(wrapper.text()).toContain("无来源归因报告");
  });

  it("marks a source case without an attribution member as object-level", () => {
    const wrapper = mount(StepCaseTable, {
      props: {
        cases: [
          {
            ...caseItem,
            memberId: null,
            memberName: null,
            objectLevel: true,
            objectName: "claude-code",
          },
        ],
      },
    });

    expect(wrapper.get(".object-level-chip").text()).toBe("对象级");
    expect(wrapper.find(".member-chip").exists()).toBe(false);
    expect(wrapper.text()).toContain("claude-code");
  });

  it("marks a degraded final step as not model-backed", () => {
    const wrapper = mount(StepFinal, {
      props: {
        step: {
          ...finalStep,
          payload: {
            ...finalStep.payload,
            degraded: true,
          },
        },
        targetVersion: "v2.0.0",
      },
    });

    expect(wrapper.text()).toContain("聚类降级 · 结果不代表真实模型参与");
    expect(wrapper.text()).toContain("终评分数不能作为真实模型参与的证据");
    expect(wrapper.text()).not.toContain("✓ 自进化有效");
  });

  it("renders the final verdict against the original target version", () => {
    const wrapper = mount(StepFinal, {
      props: {
        step: finalStep,
        targetVersion: "v2.0.0",
      },
    });

    expect(wrapper.text()).toContain("✓ 自进化有效");
    expect(wrapper.text()).toContain("测试集终评得分");
    expect(wrapper.text()).toContain("测试集基线（初始版本）");
    expect(wrapper.text()).toContain("测试集基线 v2.0.0");
    expect(wrapper.text()).toContain("任务完成率");
    expect(wrapper.text()).toContain("cd34ab12ef56");
    expect(wrapper.text()).toContain("错误");
  });

  it("renders one joint attribution row for a self case with per-object findings", () => {
    const jointRun = {
      ...run,
      targets: [
        { ...run.target },
        { ...run.target, name: "code-review", subDir: "skills/code-review" },
      ],
    };
    const jointStep: EvolutionStepAttribution = {
      key: "attribution",
      index: 3,
      title: "对象归因",
      status: "done",
      clickable: true,
      payload: {
        summary: {
          potential: 1,
          reused: 0,
          fresh: 1,
          nonTarget: 0,
          objectLevel: 0,
          objectLevelAttributed: 0,
          objectLevelSkipped: 0,
          reports: 3,
          memberReports: 2,
          multiMemberCases: 1,
          jointCases: 1,
          multiObjectCases: 1,
          unattributedCases: 0,
          failed: 0,
        },
        rows: [
          {
            badCaseId: "case-joint-self",
            sessionId: "session-joint",
            attributionId: "attr-joint",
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
            caseSummary: "两个成员共同导致该 case",
            description: "联合归因结论",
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
                evidence: ["event:1"],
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
        ],
      },
    };
    const queryClient = new QueryClient({
      defaultOptions: { queries: { initialData: { items: [] }, staleTime: Infinity } },
    });
    const wrapper = mount(StepAttribution, {
      global: { plugins: [[VueQueryPlugin, { queryClient }]] },
      props: { wid: "ws-test", step: jointStep, run: jointRun },
    });

    const stats = wrapper.get(".wz-stats").text();
    expect(stats).toContain("1联合归因");
    expect(stats).toContain("1多对象 case");

    expect(wrapper.find("[data-testid='attribution-joint-chip']").text()).toContain(
      "联合归因",
    );
    expect(wrapper.text()).toContain("联合归因");
    expect(wrapper.text()).toContain("两个成员共同导致该 case");
    expect(
      wrapper.get("[data-testid='attribution-case-group']").text(),
    ).toContain("case 对象：deep-research");
    expect(wrapper.find("[data-testid='attribution-joint-findings']").exists()).toBe(
      true,
    );
    expect(wrapper.text()).toContain("主因");
    expect(wrapper.text()).toContain("次因");
    expect(wrapper.text()).toContain("deep-research");
    expect(wrapper.text()).toContain("code-review");
  });

  it("renders a self unattributed joint row beside legacy member and object rows", () => {
    const legacyRun = {
      ...run,
      targets: [
        { ...run.target },
        { ...run.target, name: "code-review", subDir: "skills/code-review" },
      ],
    };
    const legacyStep: EvolutionStepAttribution = {
      key: "attribution",
      index: 3,
      title: "对象归因",
      status: "done",
      clickable: true,
      payload: {
        summary: {
          potential: 3,
          reused: 1,
          fresh: 1,
          nonTarget: 1,
          objectLevel: 1,
          objectLevelAttributed: 0,
          objectLevelSkipped: 1,
          reports: 2,
          memberReports: 1,
          multiMemberCases: 0,
          jointCases: 1,
          multiObjectCases: 0,
          unattributedCases: 1,
          failed: 0,
        },
        rows: [
          {
            badCaseId: "case-self-unattributed",
            sessionId: "session-self",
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
            badCaseId: "case-legacy-member",
            sessionId: "session-legacy",
            attributionId: "attr-legacy",
            excluded: false,
            category: "error",
            conclusion: "attributed",
            memberId: "member-code-review",
            memberName: "code-review",
            objectLevel: false,
            joint: false,
            description: "历史成员报告",
            source: "cached",
            confidence: 0.75,
          },
          {
            badCaseId: "case-historical-object",
            sessionId: "session-object",
            attributionId: "",
            excluded: false,
            category: null,
            memberId: null,
            memberName: null,
            objectLevel: true,
            joint: false,
            description: "历史对象级行",
            source: "skipped",
            confidence: null,
          },
        ],
      },
    };
    const queryClient = new QueryClient({
      defaultOptions: { queries: { initialData: { items: [] }, staleTime: Infinity } },
    });
    const wrapper = mount(StepAttribution, {
      global: { plugins: [[VueQueryPlugin, { queryClient }]] },
      props: { wid: "ws-test", step: legacyStep, run: legacyRun },
    });

    const stats = wrapper.get(".wz-stats").text();
    expect(stats).toContain("1联合归因");
    expect(stats).toContain("0多对象 case");
    expect(stats).toContain("1未归因到成员");

    const rows = wrapper.findAll("[data-testid='attribution-report-row']");
    expect(rows).toHaveLength(3);

    const selfUnattributed = rows[0]!;
    expect(selfUnattributed.get("[data-testid='attribution-joint-chip']").text()).toBe(
      "未归因到成员",
    );
    expect(selfUnattributed.get(".joint-unattributed").text()).toContain(
      "证据不足以定位到单一成员",
    );
    expect(selfUnattributed.find("[data-testid='attribution-joint-findings']").exists()).toBe(
      false,
    );
    expect(
      selfUnattributed.get("[data-testid='attribution-report-membership']").text(),
    ).toContain("不参与");

    const legacyMember = rows[1]!;
    expect(legacyMember.get(".af-member-label").text()).toBe("归因成员");
    expect(legacyMember.get(".af-member .member-chip").text()).toBe("code-review");
    expect(legacyMember.find(".joint-unattributed").exists()).toBe(false);

    const historicalObject = rows[2]!;
    expect(historicalObject.get(".object-level-chip").text()).toContain("对象级");
    expect(historicalObject.get(".type-chip").text()).toBe("对象级 · 未归因");
  });

  it("renders a joint finding row and a failed row in the same step", () => {
    const failure = {
      badCaseId: "case-failed",
      memberId: "member-code-review",
      objectName: "code-review",
      reason: "timeout" as const,
      errorType: "TimeoutError",
      detail: "归因 Skill 运行超过 1200 秒上限后被中止。",
      attempt: 1,
      durationMs: 1_200_000,
      startedAt: "2026-12-05T23:03:20+08:00",
      finishedAt: "2026-12-05T23:23:20+08:00",
      jobId: "job-mixed",
    };
    const mixedRun = {
      ...run,
      targets: [
        { ...run.target },
        { ...run.target, name: "code-review", subDir: "skills/code-review" },
      ],
    };
    const mixedStep: EvolutionStepAttribution = {
      key: "attribution",
      index: 3,
      title: "对象归因",
      status: "active",
      clickable: true,
      payload: {
        summary: {
          potential: 2,
          reused: 0,
          fresh: 2,
          nonTarget: 0,
          objectLevel: 0,
          objectLevelAttributed: 0,
          objectLevelSkipped: 0,
          reports: 2,
          memberReports: 1,
          multiMemberCases: 1,
          jointCases: 1,
          multiObjectCases: 1,
          unattributedCases: 0,
          failed: 1,
          failedCases: [failure],
        },
        rows: [
          {
            badCaseId: "case-joint",
            sessionId: "session-joint",
            attributionId: "attr-joint",
            excluded: false,
            category: null,
            conclusion: "attributed",
            memberId: null,
            memberName: null,
            objectLevel: false,
            joint: true,
            targetScope: "joint",
            outcome: "attributed",
            caseSummary: "两个成员共同导致该 case",
            description: "联合归因结论",
            source: "fresh",
            confidence: 0.8,
            findings: [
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
            badCaseId: "case-failed",
            sessionId: "session-failed",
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
            failure,
          },
        ],
      },
    };
    const queryClient = new QueryClient({
      defaultOptions: { queries: { initialData: { items: [] }, staleTime: Infinity } },
    });
    const wrapper = mount(StepAttribution, {
      global: { plugins: [[VueQueryPlugin, { queryClient }]] },
      props: { wid: "ws-test", step: mixedStep, run: mixedRun },
    });

    const stats = wrapper.get(".wz-stats").text();
    expect(stats).toContain("1联合归因");
    expect(stats).toContain("1多对象 case");
    expect(stats).toContain("1归因失败");

    expect(wrapper.get("[data-testid='attribution-joint-chip']").text()).toContain(
      "联合归因 · 1 个对象",
    );
    expect(wrapper.find("[data-testid='attribution-joint-findings']").exists()).toBe(
      true,
    );
    expect(
      wrapper.get("[data-testid='attribution-report-membership']").text(),
    ).toContain("成员簇 1 个");
    expect(wrapper.text()).toContain("两个成员共同导致该 case");

    const failed = wrapper.get("[data-testid='attribution-report-row'].is-failed");
    expect(failed.get(".source-chip").text()).toBe("失败");
    expect(failed.get("[data-testid='attribution-report-membership']").text()).toContain(
      "不进入聚类",
    );
    expect(
      failed.get("[data-testid='attribution-failure-details']").text(),
    ).toContain("归因执行超时（上限 1200 秒）");
    expect(
      wrapper.get("[data-testid='attribution-failure-banner']").text(),
    ).toContain("本次有 1 个 bad case 归因失败");
    expect(wrapper.findAll("[data-testid='attribution-report-row']")).toHaveLength(2);
  });
});
