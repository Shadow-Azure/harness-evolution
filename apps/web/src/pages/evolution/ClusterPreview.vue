<script setup lang="ts">
import type {
  EvolutionStepKey,
  PotentialPolicy,
  StepRangeCondition,
} from "@harness/contracts";
import { useQueryClient } from "@tanstack/vue-query";
import { computed, ref, watch } from "vue";
import { type LocationQueryRaw, useRoute, useRouter } from "vue-router";

import { startEvolutionRun } from "../../api/evolutionRuns";
import { queryKeys } from "../../api/queryKeys";
import { formatApiError } from "../../app/apiError";
import ErrorState from "../../components/ui/ErrorState.vue";
import LoadingSkeleton from "../../components/ui/LoadingSkeleton.vue";
import {
  runDetailRefetchInterval,
  useEvolutionRunDetail,
} from "../../composables/useEvolutionRunDetail";
import { useEvolutionRunStep } from "../../composables/useEvolutionRunStep";
import { useEvolutionTargets } from "../../composables/useEvolutionTargets";
import { useWorkspaceId } from "../../composables/useWorkspaceId";
import { workspacePath } from "../../router/workspace";
import { useAuthStore } from "../../stores/auth";
import { canManageWorkspace } from "../../utils/workspaceDisplay";
import RunControl from "./components/RunControl.vue";
import RunInfoPanel from "./components/RunInfoPanel.vue";
import RunLogPanel from "./components/RunLogPanel.vue";
import RunProblemBanner from "./components/RunProblemBanner.vue";
import RunStepContent from "./components/RunStepContent.vue";
import RunStepper from "./components/RunStepper.vue";
import {
  caseSessionMap,
  resolveRunStepKey,
  runTargets,
} from "./runDetail";

defineOptions({ name: "ClusterPreviewPage" });

/** Cluster-only runs stop after the cluster step; iteration/final stay hidden. */
const CLUSTER_STEP_COUNT = 5;

const route = useRoute();
const router = useRouter();
const queryClient = useQueryClient();
const workspaceId = useWorkspaceId();
const auth = useAuthStore();
const canManage = computed(() => canManageWorkspace(auth.workspaceById(workspaceId.value)?.role));
const runId = computed(() => String(route.params.runId ?? ""));
const {
  data,
  dataUpdatedAt,
  error,
  isPending,
  refetch,
} = useEvolutionRunDetail(workspaceId, runId, {
  refetchInterval: runDetailRefetchInterval,
});

const run = computed(() => data.value ?? null);
const workspaceName = computed(
  () => auth.workspaceById(workspaceId.value)?.name ?? "—",
);
const launching = ref(false);
const launchError = ref("");

// A full run opened through the cluster route would be mislabelled and would
// hide steps 6/7; send it to its own detail route.
watch(
  () => run.value?.mode,
  (mode) => {
    if (mode !== "full") return;
    void router.replace(
      workspacePath(
        workspaceId.value,
        `evolution/runs/${encodeURIComponent(runId.value)}`,
      ),
    );
  },
  { immediate: true },
);
const activeTab = computed<"steps" | "logs">(() =>
  route.query.tab === "logs" ? "logs" : "steps",
);
const steps = computed(() => (run.value?.steps ?? []).slice(0, CLUSTER_STEP_COUNT));
const selectedKey = computed(() => resolveRunStepKey(route.query.step, steps.value));
const selectedStep = computed(
  () => steps.value.find((step) => step.key === selectedKey.value) ?? null,
);
const rangeStep = computed(() => steps.value.find((step) => step.key === "range"));
const attributionStep = computed(
  () => steps.value.find((step) => step.key === "attribution"),
);
const stepPage = ref(1);
watch(selectedKey, () => {
  stepPage.value = 1;
});
const focusCluster = computed(() =>
  typeof route.query.cluster === "string" ? route.query.cluster : undefined,
);

/** Same row counts as the full run detail; other steps return whole payloads. */
const stepPageSize = computed(() => {
  if (selectedKey.value === "sessions") return 4;
  if (selectedKey.value === "potential") return 5;
  return undefined;
});
const stepPageParam = computed(() =>
  stepPageSize.value === undefined ? undefined : stepPage.value,
);

// The info panel needs the range condition and attribution rows even when the
// selected step is elsewhere; both keys stay shared with the step content.
const { data: rangeData, error: rangeError, refetch: refetchRange } =
  useEvolutionRunStep(
    workspaceId,
    runId,
    "range",
    computed(
      () => activeTab.value === "steps" && rangeStep.value?.clickable === true,
    ),
  );
const { data: attributionData, refetch: refetchAttribution } =
  useEvolutionRunStep(
    workspaceId,
    runId,
    "attribution",
    computed(
      () => activeTab.value === "steps" && attributionStep.value?.clickable === true,
    ),
  );

const runMembers = computed(() => (run.value ? runTargets(run.value) : []));
const runConfigs = useEvolutionTargets(computed(() => workspaceId.value));
const runConfig = computed(() => {
  const first = runMembers.value[0];
  if (!first) return null;
  return (
    runConfigs.data.value?.items.find((item) =>
      item.members.some(
        (member) =>
          member.objectType === first.type && member.objectName === first.name,
      ),
    ) ?? null
  );
});
const sharedProject = computed(() => {
  const config = runConfig.value;
  if (!config) return null;
  return {
    validationProjectId: config.validationProjectId,
    testProjectId: config.testProjectId,
    primaryMetricKey: config.primaryMetricKey,
  };
});

const {
  data: stepData,
  error: stepError,
  isPending: stepPending,
  isFetching: stepFetching,
  refetch: refetchStep,
} = useEvolutionRunStep(
  workspaceId,
  runId,
  selectedKey,
  computed(
    () => activeTab.value === "steps" && selectedStep.value?.clickable === true,
  ),
  stepPageParam,
  stepPageSize,
);

// Steps 5 and 6 deep-link source cases by Session; attribution rows cover
// every selected case and are not paginated.
const caseSessions = computed(() => caseSessionMap(attributionData.value));
const clustersAttributed = computed(() => {
  if (attributionData.value?.key === "attribution") {
    const { reports } = attributionData.value.payload.summary;
    return reports || attributionData.value.payload.rows.length;
  }
  return run.value?.stats.attributed ?? 0;
});

const rangeCondition = computed<StepRangeCondition | null>(() => {
  const step = rangeData.value;
  return step?.key === "range" ? step.payload.condition : null;
});

// The run's REST fallback also refreshes partial reports when SSE is disconnected.
watch(dataUpdatedAt, () => {
  if (
    activeTab.value === "steps" &&
    attributionData.value?.status === "active" &&
    attributionStep.value?.clickable
  ) {
    void refetchAttribution({ cancelRefetch: false });
  }
  if (
    activeTab.value === "steps" &&
    selectedKey.value === "clusters" &&
    selectedStep.value?.clickable === true &&
    stepData.value?.key === "clusters" &&
    stepData.value.payload.clusters.length === 0 &&
    !stepData.value.payload.failure
  ) {
    void refetchStep({ cancelRefetch: false });
  }
});

// Every run snapshot advance marks the clusters step stale, so a cluster-only
// run that finishes while the user reads another step still shows the clusters
// on the next visit and refreshes immediately when step 5 is already open.
watch(
  () => run.value?.progress.unit,
  () => {
    if (!run.value) return;
    void queryClient.invalidateQueries({
      queryKey: queryKeys.evolutionRunStep(
        workspaceId.value,
        runId.value,
        "clusters",
      ),
      refetchType: "active",
    });
  },
);

const progressStep = computed(() => {
  const total = run.value?.progress.total || CLUSTER_STEP_COUNT;
  const unit = run.value?.progress.unit ?? 0;
  return Math.min(Math.max(unit + 1, 1), total);
});

const statusLabel = computed(() => {
  const snapshot = run.value;
  if (snapshot?.controlState === "paused") return "已暂停";
  if (snapshot?.controlState === "pause_requested") return "暂停中";
  if (snapshot?.attributionReview?.phase === "review") {
    return "待人工复核 · 对象归因";
  }
  if (snapshot?.attributionReview?.phase === "empty") {
    return "已完成 · 复核名单为空";
  }
  switch (snapshot?.status) {
    case "preparing":
      return "准备中";
    case "running":
      return `正在执行 · 第 ${progressStep.value}/${snapshot.progress.total} 步`;
    case "blocked":
      return "已阻塞";
    case "completed":
      return "✓ 已完成 · 仅聚类";
    case "failed":
      return "失败";
    case "interrupted":
      return "已中断";
    default:
      return "";
  }
});

const statusClass = computed(() => {
  if (
    run.value?.controlState === "paused" ||
    run.value?.controlState === "pause_requested"
  ) {
    return "blocked";
  }
  if (run.value?.attributionReview?.phase === "empty") return "accepted";
  switch (run.value?.status) {
    case "completed":
      return "accepted";
    case "blocked":
    case "interrupted":
      return "blocked";
    case "failed":
      return "failed";
    default:
      return "running";
  }
});

const completed = computed(() => run.value?.status === "completed");
const canLaunch = computed(
  () =>
    completed.value &&
    rangeCondition.value !== null &&
    !launching.value,
);
const launchDisabledReason = computed(() => {
  if (canLaunch.value || launching.value) return "";
  if (!completed.value) return "聚类完成后可启动完整自进化。";
  if (rangeCondition.value === null) {
    return rangeError.value
      ? "条件快照读取失败，暂时无法启动完整自进化。"
      : "正在读取条件快照…";
  }
  return "";
});

const stepErrorCode = computed(() => {
  const failure = stepError.value;
  if (failure && typeof failure === "object" && "code" in failure) {
    return String(failure.code);
  }
  return "";
});

const runErrorCode = computed(() => {
  const failure = error.value;
  if (failure && typeof failure === "object" && "code" in failure) {
    return String(failure.code);
  }
  return "";
});

/**
 * Create a full run from the completed cluster-only run's selection snapshot.
 * @returns Nothing; navigation follows the accepted run.
 */
async function launchFullRun(): Promise<void> {
  const condition = rangeCondition.value;
  if (!condition || launching.value) return;
  launching.value = true;
  launchError.value = "";
  try {
    const accepted = await startEvolutionRun(workspaceId.value, {
      evolutionObjectId: condition.evolutionObjectId ?? undefined,
      targetType: condition.targetType,
      targetName: condition.targetName,
      targetVersion: condition.targetVersion,
      from: condition.from ?? undefined,
      to: condition.to ?? undefined,
      models: run.value?.models ?? [],
      mode: "full",
      policy: condition.policy as PotentialPolicy,
      cacheEnabled: condition.cacheEnabled,
      ...(!condition.cacheEnabled && condition.attributionPackageId && {
        attributionPackageId: condition.attributionPackageId,
      }),
      page: 1,
      pageSize: 5,
    });
    await queryClient.invalidateQueries({
      queryKey: queryKeys.evolutionRuns(workspaceId.value),
    });
    await router.push(
      workspacePath(
        workspaceId.value,
        `evolution/runs/${encodeURIComponent(accepted.runId)}`,
      ),
    );
  } catch (failure) {
    launchError.value = formatApiError(failure, "启动自进化失败").message;
  } finally {
    launching.value = false;
  }
}

function selectStep(key: EvolutionStepKey): void {
  const step = steps.value.find((candidate) => candidate.key === key);
  if (!step?.clickable) return;
  if (key !== selectedKey.value) stepPage.value = 1;
  const query: LocationQueryRaw = { ...route.query, step: key };
  delete query.tab;
  if (key !== "clusters") delete query.cluster;
  void router.replace({ query });
}

function openTab(tab: "steps" | "logs"): void {
  const query: LocationQueryRaw = { ...route.query };
  if (tab === "logs") query.tab = "logs";
  else delete query.tab;
  void router.replace({ query });
}

function selectEventStep(key: EvolutionStepKey): void {
  if (!steps.value.some((step) => step.key === key)) return;
  selectStep(key);
}

function focusEventCluster(clusterId: string): void {
  const clusterStep = steps.value.find((step) => step.key === "clusters");
  if (!clusterStep?.clickable) return;
  const query: LocationQueryRaw = {
    ...route.query,
    step: "clusters",
    cluster: clusterId,
  };
  delete query.tab;
  void router.replace({ query });
}

function retry(): void {
  void refetch();
}

function retryRange(): void {
  void refetchRange();
}

function retryStep(): void {
  void refetchStep();
}

/** Manual refresh keeps the run shell and the visible clusters step in one beat. */
function refreshClustersStep(): void {
  void refetch();
  void refetchStep({ cancelRefetch: false });
}

function clearMissingClusterFocus(): void {
  // A stale empty cache refetches while the deep link is being restored; only
  // clear the query once the clusters query has settled without the target.
  if (stepFetching.value) return;
  if (!("cluster" in route.query)) return;
  const query: LocationQueryRaw = { ...route.query };
  delete query.cluster;
  void router.replace({ query });
}

function backToList(): void {
  void router.push(workspacePath(workspaceId.value, "evolution"));
}
</script>

<template>
  <section
    class="cluster-preview-page"
    data-testid="evolution-cluster-preview"
  >
    <button
      class="back"
      type="button"
      @click="backToList"
    >
      ← 返回自进化列表
    </button>

    <LoadingSkeleton
      v-if="isPending"
      label="正在读取仅聚类详情"
      :rows="4"
    />
    <ErrorState
      v-else-if="runErrorCode === 'RUN_NOT_FOUND'"
      code="EVOLUTION_RUN_NOT_FOUND"
      message="运行不存在或已被删除"
      :retryable="false"
    />
    <ErrorState
      v-else-if="error"
      code="EVOLUTION_CLUSTER_UNAVAILABLE"
      message="仅聚类预览读取失败，请重试"
      @retry="retry"
    />
    <template v-else-if="run">
      <header class="detail-head">
        <h1>{{ run.title }}</h1>
        <span
          class="badge"
          :class="statusClass"
          data-testid="cluster-status"
        >{{ statusLabel }}</span>
        <span
          class="badge space"
          data-testid="cluster-workspace"
        >{{ workspaceName }}</span>
        <RunControl
          v-if="run.controlState"
          :wid="workspaceId"
          :run="run"
          :can-manage="canManage"
          :operation-label="run.progress.stageLabel"
        />
      </header>

      <RunProblemBanner
        :wid="workspaceId"
        :run="run"
        :can-manage="canManage"
        @open-logs="openTab('logs')"
      />

      <div
        class="detail-tabs"
        role="tablist"
        aria-label="仅聚类详情视图"
      >
        <button
          type="button"
          role="tab"
          data-testid="steps-tab"
          :aria-selected="activeTab === 'steps'"
          :class="{ active: activeTab === 'steps' }"
          @click="openTab('steps')"
        >
          五步详情
        </button>
        <button
          type="button"
          role="tab"
          data-testid="logs-tab"
          :aria-selected="activeTab === 'logs'"
          :class="{ active: activeTab === 'logs' }"
          @click="openTab('logs')"
        >
          执行日志
          <span
            v-if="run.lastEventSeq"
            class="tab-count mono"
          >≤ {{ run.lastEventSeq }}</span>
        </button>
      </div>

      <template v-if="activeTab === 'steps'">
        <div class="mode-note">
          <span class="mode-copy">
            仅聚类分析 · 展示该对象在所选条件下识别出的问题，未执行
            patch 生成与评测迭代。
          </span>
          <span
            v-if="!completed && !launching"
            class="mode-hint"
          >聚类完成后可启动完整自进化。</span>
          <span
            v-else-if="!launching && completed && rangeCondition === null && !rangeError"
            class="mode-hint"
          >正在读取条件快照…</span>
          <span class="mode-spacer" />
          <button
            class="btn primary"
            type="button"
            data-testid="cluster-launch-full"
            :disabled="!canLaunch"
            :title="launchDisabledReason || '以这批问题创建完整自进化运行'"
            @click="launchFullRun"
          >
            {{ launching ? "正在启动…" : "以这批问题启动自进化 →" }}
          </button>
        </div>
        <p
          v-if="launchError"
          class="inline-error"
          role="alert"
        >
          {{ launchError }}
        </p>

        <RunInfoPanel
          :run="run"
          :range-step="rangeData"
          :attribution-step="attributionData"
          :workspace-name="workspaceName"
          :shared-project="sharedProject"
          cluster-only
        />

        <article
          class="card panel"
          data-testid="run-progress"
        >
          <h2 class="sec-title">
            流程进度
            <span class="sub">
              当前查看：第 {{ (selectedStep?.index ?? 0) + 1 }} 步 ·
              {{ selectedStep?.title ?? "选择范围" }}
            </span>
          </h2>
          <RunStepper
            :steps="steps"
            :selected="selectedKey"
            :paused="run.controlState === 'paused'"
            @select="selectStep"
          />
        </article>

        <div
          v-if="run.status === 'preparing' && run.controlState !== 'paused'"
          class="preparing-copy"
        >
          <span class="pulse" />
          已受理，正在准备筛选与聚类。此步骤完成前后续节点保持禁用。
        </div>

        <ErrorState
          v-if="stepError && stepErrorCode !== 'STEP_NOT_READY'"
          code="EVOLUTION_RUN_STEP_UNAVAILABLE"
          message="当前步骤读取失败，请重试"
          @retry="retryStep"
        />
        <p
          v-else-if="stepErrorCode === 'STEP_NOT_READY'"
          class="pending-copy"
        >
          该步骤尚未到达。
        </p>
        <RunStepContent
          v-else
          :wid="workspaceId"
          :run="run"
          :step="stepData"
          :is-pending="selectedStep?.clickable === true && stepPending"
          :is-unreached="selectedStep?.clickable !== true"
          :focus-cluster="focusCluster"
          :can-write="canManage"
          :case-sessions="caseSessions"
          :attributed-count="clustersAttributed"
          :shared-project="sharedProject"
          :sub-dirs="run.workspace.subDirs"
          @page-change="stepPage = $event"
          @missing-cluster-focus="clearMissingClusterFocus"
          @open-logs="openTab('logs')"
          @refresh-step="refreshClustersStep"
          @goto-attribution="selectStep('attribution')"
        />

        <p
          v-if="completed && rangeError"
          class="inline-error"
          role="status"
        >
          条件快照读取失败，暂时无法启动完整自进化。
          <button
            class="link-button"
            type="button"
            @click="retryRange"
          >
            重试
          </button>
        </p>
      </template>
      <RunLogPanel
        v-else
        :wid="workspaceId"
        :run-id="run.runId"
        :steps="steps"
        @select-step="selectEventStep"
        @focus-cluster="focusEventCluster"
      />
    </template>
    <ErrorState
      v-else
      code="EVOLUTION_RUN_NOT_FOUND"
      message="运行不存在或已被删除"
      :retryable="false"
    />
  </section>
</template>

<style scoped>
.cluster-preview-page {
  /* Page-level scroll container: the workspace shell fixes main's height and
     hides overflow, so this page owns the scrollbar and centers the same
     1720px content column as run detail. */
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 14px;
  min-width: 0;
  height: 100%;
  padding: 20px max(24px, calc((100% - 1720px) / 2 + 24px)) 64px;
  overflow-y: auto;
  align-content: start;
}

.back {
  justify-self: start;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--text-dim);
  font-size: 12px;
  cursor: pointer;
}

.back:hover {
  color: var(--blue);
}

.detail-head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.detail-head h1 {
  min-width: 0;
  margin: 0;
  color: var(--text);
  font-size: 17px;
  font-weight: 700;
  overflow-wrap: anywhere;
}

.detail-head :deep(.run-control) {
  margin-left: auto;
}

.badge {
  padding: 2px 10px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
}

.badge.space {
  background: color-mix(in srgb, var(--blue) 8%, transparent);
  color: var(--text-dim);
}

.badge.running {
  background: color-mix(in srgb, var(--blue) 13%, transparent);
  color: var(--blue);
}

.badge.accepted {
  background: color-mix(in srgb, var(--green) 13%, transparent);
  color: var(--green);
}

.badge.blocked {
  background: color-mix(in srgb, var(--orange) 12%, transparent);
  color: var(--orange);
}

.badge.failed {
  background: color-mix(in srgb, var(--red) 11%, transparent);
  color: var(--red);
}

.detail-tabs {
  display: flex;
  gap: 3px;
  border-bottom: 1px solid var(--border);
}

.detail-tabs button {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 7px 12px 8px;
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--text-faint);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}

.detail-tabs button.active {
  border-bottom-color: var(--blue);
  color: var(--text);
  font-weight: 650;
}

.tab-count {
  color: var(--text-faint);
  font-size: 10px;
}

.mode-note {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 12px;
  padding: 9px 12px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--bg-card);
  color: var(--text-dim);
  font-size: 12.5px;
  line-height: 1.6;
}

.mode-copy {
  min-width: 0;
  overflow-wrap: anywhere;
}

.mode-hint {
  color: var(--text-faint);
  font-size: 11.5px;
}

.mode-spacer {
  flex: 1;
}

.btn {
  padding: 5px 12px;
  border: 1px solid var(--border-strong);
  border-radius: 8px;
  background: var(--bg-card);
  color: var(--text-dim);
  font-size: 12px;
  white-space: nowrap;
  cursor: pointer;
}

.mode-note .btn {
  flex: none;
}

.btn:hover:not(:disabled) {
  border-color: var(--blue);
  color: var(--text);
}

.btn.primary {
  border-color: var(--blue);
  background: var(--blue);
  color: white;
  font-weight: 600;
}

.btn:disabled {
  cursor: not-allowed;
  opacity: 0.45;
}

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

.preparing-copy,
.pending-copy {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 0;
  padding: 12px 14px;
  border: 1px dashed var(--border);
  border-radius: 10px;
  color: var(--text-dim);
  font-size: 12.5px;
}

.pulse {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--blue);
  animation: pulse 1.4s infinite;
}

.inline-error {
  margin: 0;
  color: var(--red);
  font-size: 12px;
}

.link-button {
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--blue);
  font-size: 12px;
  cursor: pointer;
}

.mono {
  font-family: var(--mono);
}

@keyframes pulse {
  0%,
  100% {
    opacity: 1;
  }

  50% {
    opacity: 0.25;
  }
}

@media (prefers-reduced-motion: reduce) {
  .pulse {
    animation: none;
  }
}

@media (max-width: 640px) {
  /* The workspace shell switches main to document flow at this breakpoint,
     so the page must stop owning scrolling and let the document scroll. */
  .cluster-preview-page {
    height: auto;
    padding: 14px 12px 48px;
    overflow-y: visible;
  }

  .mode-note {
    align-items: flex-start;
  }

  .mode-note .btn {
    margin-left: 0;
  }
}

/* The cluster page includes the shared StepRange card, whose four-column
   table and nowrap chips overflow a 390px document. Keep the fix local to
   this page so the full run detail step 1 is not re-laid out. */
@media (max-width: 560px) {
  .cluster-preview-page :deep(table.rep) {
    table-layout: fixed;
  }

  .cluster-preview-page :deep(table.rep th) {
    width: 96px;
  }

  .cluster-preview-page :deep(table.rep th),
  .cluster-preview-page :deep(table.rep td) {
    overflow-wrap: anywhere;
  }

  .cluster-preview-page :deep(.chip),
  .cluster-preview-page :deep(.policy-badge) {
    max-width: 100%;
    white-space: normal;
    overflow-wrap: anywhere;
  }
}
</style>
