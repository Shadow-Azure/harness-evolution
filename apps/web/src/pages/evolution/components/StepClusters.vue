<script setup lang="ts">
import type {
  EvolutionRunCard,
  EvolutionStepClusters,
  StepCluster,
} from "@harness/contracts";
import { computed, nextTick, ref, watch } from "vue";

import StepCaseTable from "./StepCaseTable.vue";

const props = defineProps<{
  wid: string;
  step: EvolutionStepClusters;
  focusCluster?: string;
  title?: string;
  subtitle?: string;
  caseSessions?: Record<string, string>;
  /** Run shell behind the step; absent on the cluster-preview page. */
  run?: EvolutionRunCard;
  /** Ready attribution conclusions (step-4 rows); falls back to run stats. */
  attributedCount?: number;
}>();
const emit = defineEmits<{
  "missing-focus": [];
  "open-logs": [];
  "refresh-step": [];
  "goto-attribution": [];
}>();

const clusters = computed(() => props.step.payload.clusters);
const expanded = ref<Set<string>>(
  new Set(clusters.value[0] ? [clusters.value[0].clusterId] : []),
);
const highlighted = ref<string | null>(null);
const missingNotice = ref(false);

const totalCases = computed(
  () =>
    new Set(
      clusters.value.flatMap((cluster) =>
        cluster.cases.map((item) => item.badCaseId),
      ),
    ).size,
);

const hasReports = computed(() =>
  clusters.value.some((cluster) =>
    cluster.cases.some((item) => Boolean(item.attributionId)),
  ),
);

const totalReports = computed(() =>
  clusters.value.reduce((total, cluster) => total + cluster.cases.length, 0),
);

function clusterHasReports(cluster: StepCluster): boolean {
  return cluster.cases.some((item) => Boolean(item.attributionId));
}

/** One member bucket of the clusters step, in payload first-appearance order. */
interface ClusterMemberGroup {
  key: string;
  memberName: string | null;
  clusters: StepCluster[];
}

const memberGroups = computed<ClusterMemberGroup[]>(() => {
  const groups: ClusterMemberGroup[] = [];
  const byKey = new Map<string, ClusterMemberGroup>();
  for (const cluster of clusters.value) {
    const key = cluster.memberId ?? cluster.memberName ?? "__object__";
    let group = byKey.get(key);
    if (!group) {
      group = { key, memberName: cluster.memberName ?? null, clusters: [] };
      byKey.set(key, group);
      groups.push(group);
    }
    if (!group.memberName && cluster.memberName) {
      group.memberName = cluster.memberName;
    }
    group.clusters.push(cluster);
  }
  return groups;
});

/** Members that own at least one cluster; the object-level bucket is not one. */
const coveredMemberCount = computed(
  () => memberGroups.value.filter((group) => group.key !== "__object__").length,
);

/**
 * Audit that clustering never merged two members into one cluster. The payload
 * is already grouped by (member × root cause), so this stays 0 unless a future
 * writer regresses the member key.
 */
const crossMemberClusterCount = computed(() => {
  let count = 0;
  for (const group of memberGroups.value) {
    for (const cluster of group.clusters) {
      const members = new Set<string>();
      const owner = cluster.memberName ?? cluster.memberId;
      if (owner) members.add(owner);
      for (const item of cluster.cases) {
        const member = item.memberName ?? item.memberId;
        if (member) members.add(member);
      }
      if (members.size > 1) count += 1;
    }
  }
  return count;
});

/** Payload index keeps the rank stable across member grouping. */
const clusterIndexes = computed(
  () =>
    new Map(
      clusters.value.map((cluster, index) => [cluster.clusterId, index]),
    ),
);

function clusterRank(cluster: StepCluster): number {
  return cluster.rank ?? (clusterIndexes.value.get(cluster.clusterId) ?? 0) + 1;
}

/** Display label of a member group; null is the muted object-level bucket. */
function groupMemberLabel(group: ClusterMemberGroup): string | null {
  if (group.memberName) return group.memberName;
  return group.key === "__object__" ? null : group.key;
}

const averageConfidence = computed(() => {
  const values = clusters.value
    .map((cluster) => cluster.confidence)
    .filter((value): value is number => value !== null);
  if (values.length === 0) return null;
  return values.reduce((total, value) => total + value, 0) / values.length;
});

const maxSeverity = computed(() => {
  const values = clusters.value
    .map((cluster) => cluster.severity)
    .filter((value): value is number => value !== null);
  return values.length === 0 ? null : Math.max(...values);
});

const degradedLabel = computed(() => (props.step.payload.degraded ?? []).join("、"));

const failurePolicyLabel = computed(() =>
  props.step.payload.failurePolicy === "strict" ? "严格（失败即中止）" : "允许降级",
);

/**
 * Idle state of an empty clusters step, mirroring the V2 prototype's
 * `evClusterWaitingState` precedence (failed, blocked, paused,
 * pause_requested, then the step-fact states unreached / empty / running).
 * A done clusters step always wins over run-level recovery states so a
 * finished zero result is never overwritten; `interrupted` sits behind it as
 * a prototype-unmodeled extension for runs stopped before clustering ends.
 * `null` means clusters exist or the payload failure banner already explains
 * the emptiness; `legacy` keeps the historical one-line copy for callers
 * without a run shell (cluster preview).
 */
type ClustersEmptyState =
  | "legacy"
  | "failed"
  | "blocked"
  | "paused"
  | "pause_requested"
  | "interrupted"
  | "unreached"
  | "empty"
  | "running";

const emptyState = computed<ClustersEmptyState | null>(() => {
  if (clusters.value.length > 0 || props.step.payload.failure) return null;
  if (!props.run) return "legacy";
  if (props.run.status === "failed") return "failed";
  if (props.run.status === "blocked") return "blocked";
  if (props.run.controlState === "paused") return "paused";
  if (props.run.controlState === "pause_requested") return "pause_requested";
  // A finished clusters step keeps its zero-result panel: a later run-level
  // interruption must not overwrite the completed clustering fact.
  if (props.step.status === "done" || props.run.status === "completed") {
    return "empty";
  }
  if (props.run.status === "interrupted") return "interrupted";
  if (props.step.status === "pending") return "unreached";
  return "running";
});

/** Waiting variants whose skeleton must stop animating. */
const waitingFrozen = computed(() => {
  const state = emptyState.value;
  return (
    state === "paused" ||
    state === "pause_requested" ||
    state === "blocked" ||
    state === "interrupted"
  );
});

const waitingHeadline = computed(() => {
  const state = emptyState.value;
  return state === "paused" || state === "pause_requested"
    ? "聚类已暂停"
    : state === "blocked" || state === "interrupted"
      ? "聚类等待恢复"
      : "正在聚类与严重度排序";
});

const waitingCopy = computed(() => {
  switch (emptyState.value) {
    case "paused":
      return "聚类已暂停，当前进度已保留；继续执行后会从这里接着聚类。";
    case "pause_requested":
      return "暂停请求已受理，等待当前聚类操作结束。";
    case "blocked":
      return "运行当前受阻；恢复后会继续聚类并生成问题簇。";
    case "interrupted":
      return "任务被中断，系统将自动恢复；恢复后继续聚类。";
    default:
      return "归因结论已就绪，正在按根因聚类；完成后会在这里生成问题簇。";
  }
});

const waitingBadge = computed(() => {
  switch (emptyState.value) {
    case "paused":
      return "已暂停";
    case "pause_requested":
      return "暂停中";
    case "blocked":
      return "已阻塞";
    case "interrupted":
      return "已中断";
    default:
      return "进行中";
  }
});

const clusteringLabel = computed(() => {
  switch (emptyState.value) {
    case "paused":
      return "已暂停";
    case "pause_requested":
      return "等待暂停";
    case "blocked":
      return "已阻塞";
    case "interrupted":
      return "已中断";
    default:
      return "进行中";
  }
});

/** Blocked and interrupted runs do not self-advance, so no auto-refresh promise. */
const waitingFootHint = computed(() =>
  emptyState.value === "blocked" || emptyState.value === "interrupted"
    ? "聚类等待恢复；可手动刷新查看最新状态。"
    : "聚类在后台继续；完成后本页自动刷新，也可以手动刷新。",
);

const attributedTotal = computed(
  () => props.attributedCount ?? props.run?.stats.attributed ?? 0,
);

const progressPercent = computed(() =>
  Math.max(0, Math.min(100, Math.round(props.run?.progress.percent ?? 0))),
);

function toggle(clusterId: string): void {
  const next = new Set(expanded.value);
  if (next.has(clusterId)) next.delete(clusterId);
  else next.add(clusterId);
  expanded.value = next;
}

function categoryLabel(category: StepCluster["category"]): string {
  if (category === "flow") return "流程";
  if (category === "context") return "上下文";
  return category === "prompt" ? "prompt" : category === "model" ? "模型" : "错误";
}

watch(
  () => [props.focusCluster, clusters.value] as const,
  async ([clusterId]) => {
    highlighted.value = null;
    if (!clusterId) return;
    const exists = clusters.value.some(
      (cluster) => cluster.clusterId === clusterId,
    );
    if (!exists) {
      missingNotice.value = true;
      emit("missing-focus");
      return;
    }
    missingNotice.value = false;
    expanded.value = new Set([...expanded.value, clusterId]);
    await nextTick();
    highlighted.value = clusterId;
    const target = document.getElementById(`cluster-${clusterId}`);
    if (!target) return;
    target.scrollIntoView?.({ block: "center", behavior: "smooth" });
  },
  { immediate: true, flush: "post" },
);
</script>

<template>
  <article class="card panel">
    <h3 class="sec-title">
      {{ title ?? "第 5 步 · 聚类与严重度" }}
      <span class="sub">{{ subtitle ?? "按归因根因聚类，按严重程度降序；每簇含根因标题与聚类问题描述" }}</span>
    </h3>
    <div
      v-if="emptyState === null || emptyState === 'legacy'"
      class="wz-stats"
    >
      <span class="st"><b>{{ clusters.length }}</b><span>聚类问题</span></span>
      <span class="st"><b>{{ coveredMemberCount }}</b><span>覆盖成员</span></span>
      <span class="st"><b>{{ crossMemberClusterCount }}</b><span>跨成员簇</span></span>
      <span class="st"><b>{{ hasReports ? totalReports : totalCases }}</b><span>{{ hasReports ? "来源归因报告" : "来源 bad case" }}</span></span>
      <span class="st">
        <b>{{ averageConfidence === null ? "—" : `${(averageConfidence * 100).toFixed(0)}%` }}</b>
        <span>平均置信度</span>
      </span>
      <span class="st accent"><b>{{ maxSeverity === null ? "—" : maxSeverity.toFixed(1) }}</b><span>最高严重度</span></span>
    </div>
    <p
      v-if="(emptyState === null || emptyState === 'legacy') && (step.payload.algorithm || step.payload.failurePolicy)"
      class="ai-audit"
    >
      <span v-if="step.payload.algorithm">聚类算法 <code>{{ step.payload.algorithm }}</code></span>
      <span v-if="step.payload.failurePolicy">失败策略 <code>{{ failurePolicyLabel }}</code></span>
    </p>
    <p
      v-if="(step.payload.degraded?.length ?? 0) > 0"
      class="ai-warning"
      role="status"
    >
      <b>AI 聚类使用了确定性回退。</b>
      <span>回退任务：{{ degradedLabel }}。该步骤的置信度与严重度不代表真实模型参与。</span>
    </p>
    <p
      v-if="step.payload.failure"
      class="ai-failure"
      role="alert"
    >
      <b>真实 AI 聚类失败，运行已显式中止。</b>
      <span>{{ step.payload.failure }}</span>
    </p>
    <p
      v-if="missingNotice"
      class="missing-focus"
      role="status"
    >
      目标簇已不存在。
    </p>
    <div class="cluster-list">
      <section
        v-for="group in memberGroups"
        :key="group.key"
        class="member-group"
        data-testid="cluster-member-group"
        :data-member="group.key"
      >
        <div class="member-group-head">
          <span
            v-if="groupMemberLabel(group)"
            class="member-chip"
          >{{ groupMemberLabel(group) }}</span>
          <span
            v-else
            class="member-chip is-object-level"
          >对象级</span>
          <span>{{ group.clusters.length }} 个簇</span>
          <span class="hint">{{ groupMemberLabel(group) ? "同成员内按根因聚类" : "对象级兜底" }}</span>
        </div>
        <div
          v-for="cluster in group.clusters"
          :id="`cluster-${cluster.clusterId}`"
          :key="cluster.clusterId"
          class="cluster"
          :class="{
            open: expanded.has(cluster.clusterId),
            highlighted: highlighted === cluster.clusterId,
          }"
        >
          <button
            class="cluster-head"
            type="button"
            :aria-expanded="expanded.has(cluster.clusterId)"
            @click="toggle(cluster.clusterId)"
          >
            <span class="rank">#{{ clusterRank(cluster) }}</span>
            <span class="cid">{{ cluster.clusterId }}</span>
            <span class="ctitle">{{ cluster.title }}</span>
            <span
              class="type-chip"
              :class="`type-${cluster.category}`"
            >{{ categoryLabel(cluster.category) }}</span>
            <span class="meta">{{ clusterHasReports(cluster) ? "报告" : "bad case" }} ×{{ cluster.cases.length }}</span>
            <span
              class="member-chip"
              :class="{ 'is-object-level': !cluster.memberName }"
            >{{ cluster.memberName ?? "对象级" }}</span>
            <span
              v-if="cluster.confidence !== null"
              class="meta"
            >置信度 {{ (cluster.confidence * 100).toFixed(0) }}%</span>
            <span
              v-if="cluster.severity !== null"
              class="meta"
            >严重程度 {{ cluster.severity.toFixed(1) }}</span>
            <span class="tail">
              <span class="caret">▶</span>
            </span>
          </button>
          <div
            v-if="expanded.has(cluster.clusterId)"
            class="cluster-body"
          >
            <section class="cb-sec">
              <p class="cb-label">
                聚类问题描述
              </p>
              <p class="cluster-desc">
                {{ cluster.description || "暂无聚类问题描述" }}
              </p>
            </section>
            <section class="cb-sec">
              <p class="cb-label">
                {{ clusterHasReports(cluster)
                  ? `来源归因报告（${cluster.cases.length} 份 · 由归因结论聚类而来）`
                  : `来源 bad case（${cluster.cases.length} 个 · 由归因结论聚类而来）` }}
              </p>
              <StepCaseTable
                :cases="cluster.cases"
                :wid="wid"
                :case-sessions="caseSessions"
                :source-grain="hasReports ? 'report' : 'case'"
              />
            </section>
          </div>
        </div>
      </section>
    </div>
    <!-- Cluster preview keeps the historical zero-cluster layout. -->
    <p
      v-if="emptyState === 'legacy'"
      class="waiting"
    >
      当前运行还没有生成问题簇。
    </p>
    <div
      v-else-if="emptyState === 'unreached'"
      class="waiting"
      data-testid="cluster-unreached"
    >
      该步骤尚未到达；运行进入第 5 步后会在这里显示聚类进度。
    </div>
    <div
      v-else-if="emptyState === 'failed'"
      class="cw-empty"
      data-testid="cluster-failed"
    >
      <div class="ico">
        !
      </div>
      <h4>聚类中断，运行已停止</h4>
      <p>本次运行还没有生成问题簇。失败阶段与原因见上方错误摘要或执行日志。</p>
      <div class="actions">
        <button
          type="button"
          class="cw-btn"
          data-testid="cluster-failed-logs"
          @click="$emit('open-logs')"
        >
          查看执行日志
        </button>
      </div>
    </div>
    <div
      v-else-if="emptyState === 'empty'"
      class="cw-empty"
      data-testid="cluster-empty"
    >
      <div class="ico">
        ◌
      </div>
      <h4>聚类完成，没有生成问题簇</h4>
      <p>本次运行没有可聚类的归因结论，第 6 步不会进入迭代。可回到第 4 步检查归因结论，或调整时间段后重新启动。</p>
      <div class="actions">
        <button
          type="button"
          class="cw-btn"
          data-testid="cluster-empty-attribution"
          @click="$emit('goto-attribution')"
        >
          查看第 4 步归因
        </button>
        <button
          type="button"
          class="cw-btn"
          data-testid="cluster-empty-logs"
          @click="$emit('open-logs')"
        >
          查看执行日志
        </button>
      </div>
    </div>
    <div
      v-else-if="emptyState !== null"
      class="cluster-waiting"
      :class="{ 'is-paused': waitingFrozen }"
      data-testid="cluster-waiting"
      aria-live="polite"
    >
      <div class="cw-head">
        <span class="cw-orb">
          <span
            v-if="!waitingFrozen"
            class="pulse"
          />
          <template v-else>Ⅱ</template>
        </span>
        <div>
          <h4>{{ waitingHeadline }}</h4>
          <p>{{ waitingCopy }}</p>
        </div>
        <span
          class="v2-badge"
          :class="waitingFrozen ? 'warn' : 'ok'"
        >{{ waitingBadge }}</span>
      </div>
      <div class="cw-progress">
        <span class="cw-bar"><span :style="{ width: `${progressPercent}%` }" /></span>
        <span class="cw-pct">运行进度 {{ progressPercent }}%</span>
      </div>
      <ol
        class="cw-steps"
        aria-label="聚类进度"
      >
        <li class="cw-step done">
          <span class="mark">✓</span>
          <span class="txt"><b>归因结论已就绪</b><span>{{ attributedTotal }} 条</span></span>
        </li>
        <li class="cw-step active">
          <span class="mark">
            <span
              v-if="!waitingFrozen"
              class="pulse"
            />
            <template v-else>Ⅱ</template>
          </span>
          <span class="txt"><b>按根因聚类</b><span>{{ clusteringLabel }}</span></span>
        </li>
        <li class="cw-step">
          <span class="mark">3</span>
          <span class="txt"><b>计算严重度并排序</b><span>聚类完成后</span></span>
        </li>
      </ol>
      <div
        class="cw-skeleton"
        aria-hidden="true"
      >
        <div class="cw-skel">
          <div class="chips">
            <span class="chip-sk" /><span class="chip-sk" />
          </div>
          <div class="row w1" />
          <div class="row w2" />
          <div class="row w3" />
          <div class="row w4" />
        </div>
        <div class="cw-skel">
          <div class="chips">
            <span class="chip-sk" /><span class="chip-sk" />
          </div>
          <div class="row w1" />
          <div class="row w2" />
          <div class="row w3" />
          <div class="row w4" />
        </div>
      </div>
      <div class="cw-foot">
        <span class="hint">{{ waitingFootHint }}</span>
        <span class="spacer" />
        <button
          type="button"
          class="cw-btn"
          data-testid="cluster-waiting-logs"
          @click="$emit('open-logs')"
        >
          查看执行日志
        </button>
        <button
          type="button"
          class="cw-btn"
          data-testid="cluster-waiting-refresh"
          @click="$emit('refresh-step')"
        >
          刷新
        </button>
      </div>
    </div>
  </article>
</template>

<style scoped>
.card {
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

.wz-stats {
  display: flex;
  gap: 18px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}

.st {
  color: var(--text-faint);
  font-size: 11px;
}

.st b {
  margin-right: 3px;
  color: var(--text);
  font-family: var(--mono);
  font-size: 14px;
  font-weight: 650;
}

.st.accent b {
  color: var(--blue);
}

.cluster-list {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.member-group {
  min-width: 0;
}

.member-group-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin: 0 0 8px;
  color: var(--text-faint);
  font-size: 11px;
}

.member-group-head .hint {
  color: var(--text-faint);
  font-size: 10.5px;
}

.member-chip {
  display: inline-block;
  padding: 1px 8px;
  border: 1px solid color-mix(in srgb, var(--cyan) 35%, var(--border));
  border-radius: 999px;
  background: color-mix(in srgb, var(--cyan) 7%, transparent);
  color: var(--cyan);
  font-size: 10.5px;
  white-space: nowrap;
}

.member-chip.is-object-level {
  border-color: color-mix(in srgb, var(--text-faint) 30%, var(--border));
  background: transparent;
  color: var(--text-dim);
}

.cluster {
  overflow: hidden;
  margin-bottom: 10px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--bg-card);
}

.cluster:last-of-type {
  margin-bottom: 0;
}

.cluster.highlighted {
  border-color: var(--blue);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--blue) 16%, transparent);
}

.cluster-head {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 11px 14px;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  flex-wrap: wrap;
  cursor: pointer;
}

.cluster-head:hover {
  background: var(--bg-panel);
}

.rank {
  padding: 1px 7px;
  border-radius: 6px;
  background: var(--orange);
  color: white;
  font-family: var(--mono);
  font-size: 11px;
  font-weight: 700;
}

.cid,
.meta {
  color: var(--text-faint);
  font-family: var(--mono);
  font-size: 11px;
}

.ctitle {
  color: var(--text);
  font-size: 13px;
  font-weight: 600;
}

.type-chip {
  padding: 1px 8px;
  border: 1px solid var(--border);
  border-radius: 999px;
  font-size: 10.5px;
}

.type-error {
  color: var(--red);
}

.type-prompt {
  color: var(--orange);
}

.type-model {
  color: var(--purple);
}

.tail {
  display: flex;
  margin-left: auto;
}

.caret {
  color: var(--text-faint);
  font-size: 11px;
  transition: transform 0.15s;
}

.cluster.open .caret {
  transform: rotate(90deg);
}

.cluster-body {
  padding: 14px 16px;
  border-top: 1px solid var(--border);
}

.cb-sec {
  margin-bottom: 14px;
}

.cb-sec:last-child {
  margin-bottom: 0;
}

.cb-label {
  margin: 0 0 6px;
  color: var(--text-faint);
  font-size: 11px;
  font-weight: 600;
}

.cluster-desc {
  margin: 0;
  color: var(--text-dim);
  font-size: 12px;
  line-height: 1.6;
}

.waiting {
  margin: 0;
  padding: 18px;
  border: 1px dashed var(--border);
  border-radius: 10px;
  color: var(--text-faint);
  font-size: 12.5px;
  text-align: center;
}

.missing-focus {
  margin: 0 0 10px;
  color: var(--orange);
  font-size: 11.5px;
}

.ai-audit {
  display: flex;
  gap: 14px;
  flex-wrap: wrap;
  margin: -4px 0 10px;
  color: var(--text-faint);
  font-size: 11px;
}

.ai-audit code {
  font-family: var(--mono);
}

.ai-warning,
.ai-failure {
  display: flex;
  flex-direction: column;
  gap: 3px;
  margin: 0 0 10px;
  padding: 9px 12px;
  border-radius: 8px;
  font-size: 11.5px;
  line-height: 1.5;
}

.ai-warning {
  border: 1px solid color-mix(in srgb, var(--orange) 45%, var(--border));
  background: color-mix(in srgb, var(--orange) 9%, transparent);
  color: var(--orange);
}

.ai-failure {
  border: 1px solid color-mix(in srgb, var(--red) 45%, var(--border));
  background: color-mix(in srgb, var(--red) 9%, transparent);
  color: var(--red);
}

.cluster-waiting {
  padding: 15px 16px;
  border: 1px solid color-mix(in srgb, var(--blue) 22%, var(--border));
  border-radius: 10px;
  background: color-mix(in srgb, var(--blue) 3%, var(--bg-card));
}

.cluster-waiting.is-paused {
  border-color: var(--border);
  background: var(--bg-panel);
}

.cw-head {
  display: flex;
  align-items: flex-start;
  gap: 11px;
}

.cw-orb {
  flex-shrink: 0;
  display: grid;
  place-items: center;
  width: 30px;
  height: 30px;
  border: 1px solid color-mix(in srgb, var(--blue) 30%, var(--border));
  border-radius: 50%;
  background: color-mix(in srgb, var(--blue) 8%, var(--bg-card));
  color: var(--blue);
  font-size: 12px;
}

.cluster-waiting.is-paused .cw-orb {
  border-color: var(--border);
  background: var(--bg-card);
  color: var(--text-faint);
}

.cw-head h4 {
  margin: 0;
  color: var(--text);
  font-size: 13.5px;
}

.cw-head p {
  max-width: 760px;
  margin: 3px 0 0;
  color: var(--text-dim);
  font-size: 12px;
  line-height: 1.6;
}

.cw-head .v2-badge {
  flex-shrink: 0;
  margin-left: auto;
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

.pulse {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--blue);
  animation: cw-pulse 1.4s infinite;
}

@keyframes cw-pulse {
  0%,
  100% {
    opacity: 1;
  }

  50% {
    opacity: 0.25;
  }
}

.cw-progress {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 13px 0 12px;
}

.cw-bar {
  flex: 1;
  height: 6px;
  border-radius: 999px;
  background: var(--density-track);
  overflow: hidden;
}

.cw-bar > span {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, color-mix(in srgb, var(--blue) 70%, transparent), var(--blue));
  transition: width 0.3s;
}

.cw-pct {
  flex-shrink: 0;
  color: var(--text-faint);
  font-size: 11px;
  font-family: var(--mono);
}

.cw-steps {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  margin: 0 0 13px;
  padding: 0;
  list-style: none;
}

.cw-step {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  padding: 8px 10px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--bg-card);
}

.cw-step .mark {
  flex-shrink: 0;
  display: grid;
  place-items: center;
  width: 18px;
  height: 18px;
  border: 1px solid var(--border);
  border-radius: 50%;
  background: var(--bg-panel);
  color: var(--text-faint);
  font-size: 10px;
  font-family: var(--mono);
}

.cw-step .mark .pulse {
  width: 6px;
  height: 6px;
}

.cw-step .txt {
  min-width: 0;
}

.cw-step .txt b {
  display: block;
  overflow: hidden;
  color: var(--text-dim);
  font-size: 11.5px;
  font-weight: 600;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.cw-step .txt span {
  display: block;
  margin-top: 1px;
  color: var(--text-faint);
  font-size: 10px;
}

.cw-step.done .mark {
  border-color: var(--green);
  background: var(--green);
  color: var(--text-on-accent);
}

.cw-step.done .txt b {
  color: var(--text);
}

.cw-step.active {
  border-color: color-mix(in srgb, var(--blue) 35%, var(--border));
  background: color-mix(in srgb, var(--blue) 6%, var(--bg-card));
}

.cw-step.active .mark {
  border-color: var(--blue);
  color: var(--blue);
}

.cw-step.active .txt b {
  color: var(--blue);
}

.cw-skeleton {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 9px;
  margin-bottom: 12px;
}

.cw-skel {
  min-height: 104px;
  padding: 11px 12px;
  border: 1px dashed var(--border);
  border-radius: 9px;
  background: color-mix(in srgb, var(--bg-panel) 62%, transparent);
  overflow: hidden;
}

.cw-skel .chips {
  display: flex;
  gap: 9px;
  margin-bottom: 10px;
}

.cw-skel .chip-sk {
  width: 54px;
  height: 16px;
  border-radius: 999px;
  background: var(--bg-inset);
}

.cw-skel .row {
  height: 8px;
  margin-bottom: 8px;
  border-radius: 999px;
  background: linear-gradient(90deg, var(--bg-inset) 20%, var(--bg-panel) 50%, var(--bg-inset) 80%);
  background-size: 220% 100%;
  animation: cw-shimmer 1.6s linear infinite;
}

.cw-skel .row.w1 {
  width: 46%;
  height: 10px;
}

.cw-skel .row.w2 {
  width: 88%;
}

.cw-skel .row.w3 {
  width: 72%;
}

.cw-skel .row.w4 {
  width: 54%;
  margin-bottom: 0;
}

@keyframes cw-shimmer {
  from {
    background-position: 110% 0;
  }

  to {
    background-position: -110% 0;
  }
}

.cluster-waiting.is-paused .cw-skel .row {
  animation: none;
}

@media (prefers-reduced-motion: reduce) {
  .cw-skel .row,
  .pulse {
    animation: none;
  }
}

.cw-foot {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding-top: 11px;
  border-top: 1px solid color-mix(in srgb, var(--border) 70%, transparent);
}

.cw-foot .hint {
  color: var(--text-faint);
  font-size: 11.5px;
}

.cw-foot .spacer {
  flex: 1;
}

.cw-empty {
  padding: 22px 18px;
  border: 1px dashed var(--border);
  border-radius: 10px;
  background: color-mix(in srgb, var(--bg-panel) 55%, transparent);
  text-align: center;
}

.cw-empty .ico {
  display: grid;
  place-items: center;
  width: 36px;
  height: 36px;
  margin: 0 auto 9px;
  border: 1px solid var(--border);
  border-radius: 50%;
  background: var(--bg-card);
  color: var(--text-faint);
  font-size: 15px;
}

.cw-empty h4 {
  margin: 0;
  color: var(--text);
  font-size: 14px;
}

.cw-empty p {
  max-width: 560px;
  margin: 6px auto 12px;
  color: var(--text-faint);
  font-size: 12px;
  line-height: 1.65;
}

.cw-empty .actions {
  display: flex;
  justify-content: center;
  gap: 8px;
  flex-wrap: wrap;
}

.cw-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  padding: 3px 10px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--bg-card);
  color: var(--text-dim);
  font: inherit;
  font-size: 11.5px;
  white-space: nowrap;
  cursor: pointer;
}

.cw-btn:hover {
  border-color: color-mix(in srgb, var(--blue) 40%, var(--border));
  color: var(--blue);
}
</style>
