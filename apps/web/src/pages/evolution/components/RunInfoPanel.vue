<script setup lang="ts">
import type { EvolutionRunDetail, EvolutionStep } from "@harness/contracts";
import { computed, ref } from "vue";

import { attributionCategory } from "../../../utils/attributionCategory";
import {
  runTargetLabel,
  runTargets,
  workspacePushStatusLabel,
} from "../runDetail";

const props = defineProps<{
  run: EvolutionRunDetail;
  /** Range step facts; the policy/cache chips need its persisted condition. */
  rangeStep?: EvolutionStep;
  /** Attribution step rows; the distribution stays on run.stats until loaded. */
  attributionStep?: EvolutionStep;
  workspaceName: string;
  sharedProject?: {
    validationProjectId: string;
    testProjectId: string;
    primaryMetricKey: string;
  } | null;
  /** Cluster-only runs never create a workspace, so its details stay hidden. */
  clusterOnly?: boolean;
}>();

const runMembers = computed(() => runTargets(props.run));
const changeScope = computed(() => {
  const workspace = props.run.workspace;
  return workspace.subDirs?.length ? workspace.subDirs : [workspace.subDir];
});
const branchCopied = ref(false);

const windowLabel = computed(() => {
  const value = props.run.window;
  if (!value) return "—";
  if (value.from && value.to) return `${value.from} ~ ${value.to}`;
  if (value.from) return `${value.from} ~ 至今`;
  if (value.to) return `起始未知 ~ ${value.to}`;
  return "时间窗未设置";
});

const rangeCondition = computed(() => {
  const step = props.rangeStep;
  return step?.key === "range" ? step.payload.condition : null;
});

const isDefaultPolicy = computed(() => {
  const policy = rangeCondition.value?.policy;
  if (!policy || typeof policy !== "object") return false;
  return (policy as { preset?: unknown }).preset === "default";
});

// Attribution rows are report grain (one row per member report), while the
// panel headline stays case grain. Keep the two apart: `reported` exposes the
// summary's report count, every conclusion bucket dedupes by bad case, and the
// pending count compares case counts instead of subtractive report rows.
const reportCounts = computed(() => {
  const step = props.attributionStep;
  if (step?.key !== "attribution") return null;
  const { rows, summary } = step.payload;
  const byCategory = { error: 0, prompt: 0, flow: 0, context: 0, model: 0 };
  const reportedCases = new Set<string>();
  const attributedCases = new Set<string>();
  const attributedCategory = new Map<string, keyof typeof byCategory>();
  const nonTargetCases = new Set<string>();
  const inconclusiveCases = new Set<string>();
  const reusedCases = new Set<string>();
  for (const row of rows) {
    if (row.attributionId) reportedCases.add(row.badCaseId);
    const attributed =
      row.conclusion === "attributed" ||
      (!row.conclusion && row.category !== null);
    if (attributed) {
      attributedCases.add(row.badCaseId);
      if (row.category && !attributedCategory.has(row.badCaseId)) {
        attributedCategory.set(row.badCaseId, row.category);
      }
      if (row.source === "cached") reusedCases.add(row.badCaseId);
      continue;
    }
    if (row.conclusion === "non_target") {
      nonTargetCases.add(row.badCaseId);
    } else if (row.conclusion === "inconclusive") {
      inconclusiveCases.add(row.badCaseId);
    } else if (!row.conclusion && row.category === null && row.attributionId) {
      // Legacy rows carry no conclusion; a report with no category was the
      // old non-target signal. Skipped rows have no report id and stay pending.
      nonTargetCases.add(row.badCaseId);
    }
  }
  for (const category of attributedCategory.values()) byCategory[category] += 1;
  for (const badCaseId of attributedCases) {
    nonTargetCases.delete(badCaseId);
    inconclusiveCases.delete(badCaseId);
  }
  return {
    total: summary.potential,
    reported: summary.reports,
    reportedCases: reportedCases.size,
    attributed: attributedCases.size,
    nonTarget: nonTargetCases.size,
    inconclusive: inconclusiveCases.size,
    reused: reusedCases.size,
    fresh: attributedCases.size - reusedCases.size,
    byCategory,
  };
});

const distributionTotal = computed(
  () => reportCounts.value?.total ?? props.run.stats.potential ?? 0,
);
const panelAttributed = computed(
  () => reportCounts.value?.attributed ?? props.run.stats.attributed ?? 0,
);
const pendingCount = computed(() =>
  Math.max(
    0,
    distributionTotal.value -
      (reportCounts.value?.reportedCases ?? panelAttributed.value),
  ),
);

const distribution = computed(() => {
  const stats = reportCounts.value?.byCategory ?? props.run.stats.byCategory;
  if (!stats) return [];
  const items = [
    { key: "error", label: attributionCategory("error"), value: stats.error, color: "var(--red)" },
    { key: "prompt", label: attributionCategory("prompt"), value: stats.prompt, color: "var(--orange)" },
    { key: "flow", label: attributionCategory("flow"), value: stats.flow ?? 0, color: "var(--blue)" },
    { key: "context", label: attributionCategory("context"), value: stats.context ?? 0, color: "var(--green)" },
    { key: "model", label: attributionCategory("model"), value: stats.model, color: "var(--purple)" },
  ];
  if (reportCounts.value) {
    items.push({
      key: "nonTarget",
      label: "非该对象",
      value: reportCounts.value.nonTarget,
      color: "var(--text-faint)",
    });
  }
  if (reportCounts.value?.inconclusive) {
    items.push({
      key: "inconclusive",
      label: "证据不足",
      value: reportCounts.value.inconclusive,
      color: "var(--text-dim)",
    });
  }
  if (pendingCount.value > 0) {
    items.push({
      key: "pending",
      label: "未归因",
      value: pendingCount.value,
      color: "var(--border)",
    });
  }
  return items;
});

async function copyBranch(): Promise<void> {
  const branch = props.run.workspace.branchName;
  if (!branch) return;
  try {
    await navigator.clipboard.writeText(branch);
    branchCopied.value = true;
  } catch {
    branchCopied.value = false;
  }
}
</script>

<template>
  <article
    class="card panel info-panel"
    data-testid="run-info-panel"
  >
    <h2 class="sec-title">
      目标与输入
      <span class="sub">{{ clusterOnly ? "时间段内当前空间上报的 bad case 是本次聚类分析的候选集" : "时间段内当前空间上报的 bad case 是本次进化的候选集" }}</span>
    </h2>
    <div class="kv-grid">
      <div class="kv">
        <div class="k">
          进化对象 · {{ runTargetLabel(run) }}
        </div>
        <div
          class="v target-chips"
          data-testid="run-target-members"
        >
          <span
            v-for="member in runMembers"
            :key="`${member.type}:${member.name}`"
            class="chip kind"
            :title="member.subDir || undefined"
          >{{ member.type }}:{{ member.name }}</span>
        </div>
      </div>
      <div class="kv">
        <div class="k">
          版本
        </div>
        <div class="v mono">
          <span>{{ run.target.version }}</span>
          <span
            v-if="run.target.targetRevision"
            class="revision"
            data-testid="run-target-revision"
            :title="run.target.targetRevision"
          >{{ run.target.targetRevision }}</span>
          <span
            v-else
            class="revision muted"
            data-testid="run-target-revision-missing"
          >历史运行未记录 revision</span>
          <span
            v-if="runMembers.length > 1"
            class="muted"
          > · 全部成员共用</span>
        </div>
      </div>
      <div
        v-if="sharedProject"
        class="kv"
        data-testid="run-test-project"
      >
        <div class="k">
          测试工程
        </div>
        <div class="v">
          <span class="mono">验证集 {{ sharedProject.validationProjectId || "—" }} · 测试集 {{ sharedProject.testProjectId || "—" }} · 主指标 {{ sharedProject.primaryMetricKey || "—" }}</span>
          <span class="muted"> · 成员共用</span>
        </div>
      </div>
      <div class="kv">
        <div class="k">
          时间段（bad case 上报）
        </div>
        <div class="v mono">
          {{ windowLabel }}
        </div>
      </div>
      <div class="kv">
        <div class="k">
          工作空间
        </div>
        <div class="v">
          {{ workspaceName }}
        </div>
      </div>
      <div class="kv">
        <div class="k">
          关联 Session
        </div>
        <div class="v big">
          {{ run.stats.sessions }}
          <span class="muted">/ 版本未知 {{ run.stats.versionUnresolvedSessions }}</span>
        </div>
      </div>
      <div class="kv">
        <div class="k">
          时间段内 bad case
        </div>
        <div class="v big">
          {{ run.stats.badCases }}
        </div>
      </div>
      <div class="kv">
        <div class="k">
          潜在 bad case
        </div>
        <div class="v big accent">
          {{ distributionTotal }}
        </div>
      </div>
      <div class="kv">
        <div class="k">
          可归因 / 非该对象
        </div>
        <div class="v big">
          {{ panelAttributed }} <span class="muted">/ {{ reportCounts?.nonTarget ?? "—" }}</span>
        </div>
      </div>
      <div
        v-if="run.attributionSkill"
        class="kv"
        data-testid="run-attribution-skill"
      >
        <div class="k">
          归因 Skill 快照
        </div>
        <div class="v">
          <span class="mono">{{ run.attributionSkill.key }}@r{{ run.attributionSkill.revision }}</span>
          <span class="muted"> · {{ run.attributionSkill.engine }}</span>
          <span
            class="mono muted"
            :title="run.attributionSkill.contentHash"
          > · sha256:{{ run.attributionSkill.contentHash.slice(0, 12) }}</span>
        </div>
      </div>
    </div>
    <p class="cb-label">
      潜在 bad case 的归因结论分布（{{ distributionTotal }} 条）
    </p>
    <div
      class="typebar"
      aria-label="潜在 bad case 的归因结论分布"
    >
      <span
        v-for="item in distribution"
        :key="item.key"
        :style="{
          width: `${distributionTotal ? (item.value / distributionTotal) * 100 : 0}%`,
          background: item.color,
        }"
      />
    </div>
    <div class="legend">
      <span
        v-for="item in distribution"
        :key="item.key"
      >
        <span
          class="dot"
          :style="{ background: item.color }"
        />
        {{ item.label }} <b>{{ item.value }}</b>
      </span>
      <span class="muted">＝ 归因 {{ panelAttributed }} · 报告 {{ reportCounts?.reported ?? "—" }} · 复用缓存 {{ reportCounts?.reused ?? "—" }} · 本次新增 {{ reportCounts?.fresh ?? "—" }}</span>
    </div>
    <div
      v-if="rangeCondition"
      class="f-inline policy-row"
      data-testid="run-policy-cache"
    >
      <span
        class="v2-badge"
        :class="{ ok: isDefaultPolicy }"
      >{{ isDefaultPolicy ? "默认策略 · 对象自身 self 上报 或 触发点在其后" : "自定义策略" }}</span>
      <span
        class="v2-badge"
        :class="rangeCondition.cacheEnabled ? 'ok' : 'warn'"
      >{{ rangeCondition.cacheEnabled ? "复用缓存归因" : "不复用缓存" }}</span>
    </div>
    <details
      v-if="!clusterOnly"
      class="workspace-detail"
      data-testid="run-workspace"
    >
      <summary>
        工作区
        <span class="sub">分支 / 基线 / 仓库 / 推送与评测状态</span>
      </summary>
      <div class="workspace-grid">
        <div class="kv">
          <div class="k">
            run 分支
          </div>
          <div class="v">
            <button
              v-if="run.workspace.branchName"
              class="branch-copy mono"
              type="button"
              data-testid="copy-branch"
              :title="`点击复制分支名 ${run.workspace.branchName}`"
              @click="copyBranch"
            >
              {{ run.workspace.branchName }}
              <span aria-live="polite">{{ branchCopied ? " · 已复制" : " · 复制" }}</span>
            </button>
            <span
              v-else
              class="muted"
            >尚未创建</span>
          </div>
        </div>
        <div class="kv">
          <div class="k">
            基线 ref / commit
          </div>
          <div class="v mono">
            {{ run.workspace.baseRef ?? "—" }} /
            {{ run.workspace.baseCommit?.slice(0, 12) ?? "—" }}
          </div>
        </div>
        <div class="kv">
          <div class="k">
            仓库
          </div>
          <div class="v mono workspace-path">
            {{ run.workspace.repoUrl }}
          </div>
        </div>
        <div class="kv">
          <div class="k">
            改动范围
          </div>
          <div
            class="v mono"
            data-testid="run-change-scope"
          >
            <div
              v-for="dir in changeScope"
              :key="dir"
            >
              {{ dir }}/**
            </div>
          </div>
        </div>
        <div class="kv">
          <div class="k">
            推送状态
          </div>
          <div class="v mono">
            {{ workspacePushStatusLabel(run.workspace.pushStatus) }}
          </div>
        </div>
        <div class="kv">
          <div class="k">
            推送时间
          </div>
          <div class="v mono">
            {{ run.workspace.pushedAt?.replace("T", " ").slice(0, 16) ?? "尚未推送" }}
          </div>
        </div>
        <div class="kv">
          <div class="k">
            评测状态
          </div>
          <div class="v mono">
            {{ run.evalStatus }}
          </div>
        </div>
        <div class="kv">
          <div class="k">
            推送目标
          </div>
          <div
            class="v mono workspace-path"
            data-testid="run-push-repo"
          >
            {{ run.workspace.pushRepoUrl }}
          </div>
        </div>
      </div>
      <p
        v-if="run.workspace.pushError"
        class="workspace-error"
      >
        推送错误：{{ run.workspace.pushError }}
      </p>
      <details
        v-if="run.workspace.workspacePath || run.workspace.repoPath"
        class="workspace-paths"
      >
        <summary>查看本地路径</summary>
        <p class="mono">
          workspace: {{ run.workspace.workspacePath ?? "—" }}<br>
          repo: {{ run.workspace.repoPath ?? "—" }}
        </p>
      </details>
    </details>
  </article>
</template>

<style scoped>
.card {
  min-width: 0;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: var(--bg-card);
  box-shadow: var(--shadow-card);
}

.panel {
  padding: 16px 18px;
}

.sec-title {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0 0 10px;
  color: var(--text);
  font-size: 13.5px;
  font-weight: 650;
}

.sub {
  color: var(--text-faint);
  font-size: 11.5px;
  font-weight: 400;
}

.kv-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px 20px;
  margin-bottom: 14px;
}

.target-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.kv .v .chip {
  display: inline-block;
  max-width: 100%;
  padding: 1px 9px;
  border: 1px solid var(--border);
  border-radius: 999px;
  font-size: 10.5px;
  overflow-wrap: anywhere;
}

.kv .v .chip.kind {
  border-color: color-mix(in srgb, var(--purple) 35%, transparent);
  background: color-mix(in srgb, var(--purple) 9%, transparent);
  color: var(--purple);
  font-family: var(--mono);
}

.workspace-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px 20px;
}

.workspace-path {
  word-break: break-all;
}

.branch-copy {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--text-dim);
  font-size: inherit;
  text-align: left;
  cursor: pointer;
}

.branch-copy:hover,
.branch-copy:focus-visible {
  color: var(--blue);
}

.branch-copy span {
  color: var(--text-faint);
  font-size: 10.5px;
}

.workspace-paths {
  margin-top: 12px;
  color: var(--text-dim);
  font-size: 11.5px;
}

.workspace-error {
  margin: 10px 0 0;
  color: var(--red);
  font-size: 11.5px;
}

.workspace-paths summary {
  cursor: pointer;
  color: var(--text-faint);
}

.workspace-paths p {
  margin: 8px 0 0;
  word-break: break-all;
}

.k,
.cb-label {
  margin: 0 0 2px;
  color: var(--text-faint);
  font-size: 11px;
}

.v {
  display: flex;
  gap: 5px;
  flex-wrap: wrap;
  color: var(--text);
  font-size: 13px;
  font-weight: 600;
}

.v.big {
  font-family: var(--mono);
  font-size: 15px;
}

.v.accent {
  color: var(--blue);
}

.chip {
  display: inline-block;
  max-width: 100%;
  padding: 1px 9px;
  border: 1px solid var(--border);
  border-radius: 999px;
  font-size: 10.5px;
  overflow-wrap: anywhere;
}

.chip.kind {
  border-color: color-mix(in srgb, var(--purple) 35%, transparent);
  background: color-mix(in srgb, var(--purple) 9%, transparent);
  color: var(--purple);
  font-family: var(--mono);
}

.f-inline {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}

.policy-row {
  margin-top: 10px;
}

.v2-badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 1px 8px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--bg-card);
  color: var(--text-dim);
  font-size: 10.5px;
  white-space: nowrap;
}

.v2-badge.ok {
  border-color: color-mix(in srgb, var(--green) 38%, transparent);
  background: color-mix(in srgb, var(--green) 8%, transparent);
  color: var(--green);
}

.v2-badge.warn {
  border-color: color-mix(in srgb, var(--orange) 40%, transparent);
  background: color-mix(in srgb, var(--orange) 8%, transparent);
  color: var(--orange);
}

.workspace-detail {
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid var(--border);
}

.workspace-detail > summary {
  cursor: pointer;
  color: var(--text-dim);
  font-size: 12px;
  font-weight: 600;
}

.workspace-detail > summary .sub {
  margin-left: 8px;
}

.workspace-detail .workspace-grid {
  margin-top: 12px;
}

.typebar {
  display: flex;
  height: 10px;
  margin: 6px 0 8px;
  overflow: hidden;
  border-radius: 5px;
}

.typebar span {
  display: block;
  height: 100%;
}

.legend {
  display: flex;
  gap: 14px;
  flex-wrap: wrap;
  color: var(--text-dim);
  font-size: 11.5px;
}

.dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  margin-right: 5px;
  border-radius: 2px;
}

.legend b {
  font-family: var(--mono);
}

.mono {
  font-family: var(--mono);
}

.muted {
  color: var(--text-faint);
}

.revision {
  display: block;
  max-width: 260px;
  margin-top: 2px;
  overflow-wrap: anywhere;
  color: var(--text-faint);
  font-size: 10.5px;
}

@media (max-width: 860px) {
  .kv-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .workspace-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 560px) {
  .kv-grid {
    grid-template-columns: 1fr;
  }

  .workspace-grid {
    grid-template-columns: 1fr;
  }
}
</style>
