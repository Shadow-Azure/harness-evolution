<script setup lang="ts">
import type { EvolutionRunCard } from "@harness/contracts";
import { computed, ref } from "vue";

import { workspacePath } from "../../../router/workspace";
import { runTargets } from "../runDetail";
import RunControl from "./RunControl.vue";

const props = defineProps<{
  wid: string;
  workspaceName: string;
  run: EvolutionRunCard;
  canManage?: boolean;
}>();

const emit = defineEmits<{
  open: [path: string];
}>();

const isActive = computed(() =>
  ["preparing", "running", "blocked"].includes(props.run.status),
);
const errorOpen = ref(false);
const errorTooltipId = computed(() => `run-error-${props.run.runId}`);

const statusLabel = computed(() => {
  if (props.run.controlState === "paused") return "已暂停";
  if (props.run.controlState === "pause_requested") return "暂停中";
  if (props.run.attributionReview?.phase === "review") return "待人工复核 · 对象归因";
  if (props.run.attributionReview?.phase === "empty") return "已完成 · 复核名单为空";
  switch (props.run.status) {
    case "preparing":
      return "准备中";
    case "running":
      return "正在执行";
    case "blocked":
      return "已阻塞";
    case "completed":
      if (props.run.mode === "cluster_only") return "✓ 已完成 · 仅聚类";
      if (props.run.final === null) return "已完成 · 终评未知";
      if (props.run.degraded) return "已完成 · 聚类降级";
      return props.run.final.verdict
        ? "✓ 已完成 · 自进化有效"
        : "已完成 · 无收益";
    case "failed":
      return "失败";
    case "interrupted":
      return "已中断";
    default:
      return "未知状态";
  }
});

const statusClass = computed(() => {
  if (props.run.controlState === "paused") return "paused";
  if (props.run.controlState === "pause_requested") return "blocked";
  if (props.run.status === "completed") {
    if (props.run.mode === "cluster_only") return "done-ok";
    if (props.run.final === null) return "done-pending";
    if (props.run.degraded) return "done-pending";
    return props.run.final?.verdict ? "done-ok" : "done-no";
  }
  if (props.run.status === "blocked") return "blocked";
  if (props.run.status === "failed") return "failed";
  if (props.run.status === "interrupted") return "interrupted";
  return "running";
});

const createdAtLabel = computed(() =>
  props.run.createdAt.replace("T", " ").slice(0, 16),
);

const policyLabel = computed(() =>
  props.run.policy?.preset === "custom"
    ? "自定义潜在策略"
    : "默认潜在策略",
);

const targets = computed(() => runTargets(props.run));

const objectCount = computed(() => targets.value.length);

const windowLabel = computed(() => {
  const { from, to } = props.run.window;
  if (from && to) return `${from} ~ ${to}`;
  if (from) return `${from} ~ 至今`;
  if (to) return `起始未知 ~ ${to}`;
  return "时间窗未设置";
});

const delta = computed(() => {
  if (!props.run.final) return null;
  const value = props.run.final.bestScore - props.run.final.initScore;
  return {
    label: `${value >= 0 ? "+" : ""}${value.toFixed(1)}`,
    positive: value >= 0,
  };
});

const detailPath = computed(() =>
  workspacePath(
    props.wid,
    props.run.mode === "cluster_only"
      ? `evolution/cluster/${props.run.runId}`
      : `evolution/runs/${props.run.runId}`,
  ),
);

function open(): void {
  emit("open", detailPath.value);
}

function toggleError(): void {
  errorOpen.value = !errorOpen.value;
}
</script>

<template>
  <article
    class="run-row"
    :data-run-id="run.runId"
    :title="run.title"
    role="link"
    tabindex="0"
    @click="open"
    @keydown.enter="open"
    @keydown.space.prevent="open"
  >
    <div class="run-main">
      <div class="run-head">
        <span class="title">{{ run.title }}</span>
        <span
          v-if="!run.error"
          class="badge"
          :class="statusClass"
        >
          <span
            v-if="isActive && run.controlState !== 'paused'"
            class="pulse"
            aria-hidden="true"
          />
          {{ statusLabel }}
        </span>
        <span
          v-else
          class="error-status"
          @click.stop
          @keydown.stop
          @mouseenter="errorOpen = true"
          @mouseleave="errorOpen = false"
        >
          <button
            class="badge error-trigger"
            :class="statusClass"
            type="button"
            :title="run.error.message"
            :aria-describedby="errorTooltipId"
            :aria-expanded="errorOpen ? 'true' : 'false'"
            @focus="errorOpen = true"
            @blur="errorOpen = false"
            @click="toggleError"
            @keydown.esc="errorOpen = false"
          >
            <span
              v-if="isActive && run.controlState !== 'paused'"
              class="pulse"
              aria-hidden="true"
            />
            {{ statusLabel }}
          </button>
          <span
            :id="errorTooltipId"
            class="badge-tooltip"
            :class="{ 'is-open': errorOpen }"
            role="tooltip"
          >
            {{ run.error.message }}
          </span>
        </span>
      </div>

      <div class="run-meta">
        <span
          v-for="target in targets"
          :key="`${target.type}:${target.name}@${target.version}`"
          class="chip kind"
        >{{ target.type }}:{{ target.name }}@{{ target.version }}</span>
        <span
          v-if="objectCount > 1"
          class="object-count"
        >{{ objectCount }} 个对象</span>
        <span class="window">{{ windowLabel }}</span>
        <template v-if="workspaceName">
          <span class="sep">·</span>
          <span
            class="plain"
            data-testid="run-workspace"
          >{{ workspaceName }}</span>
        </template>
        <span class="sep">·</span>
        <span
          class="plain"
          data-testid="run-policy"
        >{{ policyLabel }}</span>
        <span
          v-if="run.cacheEnabled"
          class="chip model"
          data-testid="run-cache"
        >复用缓存</span>
        <span
          v-else
          class="plain"
          data-testid="run-cache"
        >不复用缓存</span>
        <span
          v-if="run.stats.failed > 0"
          class="chip failed"
          data-testid="run-attribution-failed"
          :title="`${run.stats.failed} 个 bad case 归因失败；成功报告已保留并继续聚类，运行不会因单个 case 失败而阻塞。`"
        >归因失败 {{ run.stats.failed }}</span>
      </div>

      <div
        v-if="isActive"
        class="run-progress"
      >
        <div
          class="bar"
          role="progressbar"
          :aria-label="run.progress.stageLabel"
          aria-valuemin="0"
          aria-valuemax="100"
          :aria-valuenow="run.progress.percent"
        >
          <div
            class="fill"
            :style="{ width: `${run.progress.percent}%` }"
          />
        </div>
        <span class="txt">
          {{ run.progress.stageLabel }} · {{ run.progress.percent }}%
        </span>
      </div>
      <div
        v-else-if="run.final && delta && run.mode !== 'cluster_only'"
        class="final-line"
      >
        <span>
          best <b class="mono">{{ run.final.bestScore.toFixed(1) }}</b>
          vs 初始 <b class="mono">{{ run.final.initScore.toFixed(1) }}</b>
        </span>
        <b
          class="delta mono"
          :class="delta.positive ? 'delta-pos' : 'delta-neg'"
        >{{ delta.label }}</b>
        <span class="accepted-copy">
          · 接纳 {{ run.progress.accepted }}/{{ run.stats.clusters }} 个 patch
        </span>
      </div>
      <div
        v-else-if="run.mode === 'cluster_only'"
        class="final-line unavailable"
      >
        <template v-if="run.status === 'completed'">
          聚类完成 · <b class="mono">{{ run.stats.clusters }}</b> 个簇 · 未执行 patch / 评测迭代
        </template>
        <template v-else>
          仅聚类分析 · 未执行 patch 生成与评测迭代
        </template>
      </div>
      <div
        v-else-if="run.status === 'completed'"
        class="final-line unavailable"
      >
        终评数据暂不可用
      </div>
    </div>

    <div class="run-side">
      <div class="run-side-head">
        <span class="time">{{ createdAtLabel }}</span>
        <RunControl
          :wid="wid"
          :run="run"
          :can-manage="canManage ?? false"
          :operation-label="run.progress.stageLabel"
          compact
        />
      </div>
      <div class="run-stats">
        <span class="st"><b>{{ run.stats.sessions }}</b><span>关联 Session</span></span>
        <span class="st"><b>{{ run.stats.badCases }}</b><span>bad case</span></span>
        <span class="st"><b>{{ run.stats.potential }}</b><span>潜在 bad case</span></span>
        <span class="st"><b>{{ run.stats.attributed }}</b><span>可归因</span></span>
        <span class="st"><b>{{ run.stats.reused }}</b><span>复用归因</span></span>
        <span
          v-if="run.mode === 'cluster_only'"
          class="st"
        ><b>{{ run.stats.clusters }}</b><span>聚类</span></span>
        <span
          v-else
          class="st"
        ><b>{{ run.progress.doneRounds }}/{{ run.stats.clusters }}</b><span>已跑轮次</span></span>
      </div>
    </div>
  </article>
</template>

<style scoped>
.mono {
  font-family: var(--mono);
}

.run-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 344px;
  column-gap: 28px;
  row-gap: 4px;
  min-height: 80px;
  padding: 9px 14px 9px 16px;
  cursor: pointer;
  transition: background 0.1s;
}

.run-row + .run-row {
  border-top: 1px solid var(--border);
}

.run-row:hover {
  background: var(--bg-panel);
}

.run-row:focus-visible {
  outline: 2px solid var(--blue);
  outline-offset: -2px;
}

.run-main {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.run-head {
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
}

.title {
  flex: 0 1 auto;
  min-width: 0;
  overflow: hidden;
  color: var(--text);
  font-size: 13.5px;
  font-weight: 650;
  line-height: 1.4;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.badge {
  display: inline-flex;
  flex-shrink: 0;
  align-items: center;
  gap: 5px;
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 10.5px;
  font-weight: 600;
  white-space: nowrap;
}

.badge.running {
  color: var(--blue);
  background: color-mix(in srgb, var(--blue) 13%, transparent);
}

.badge.done-ok {
  color: var(--green);
  background: color-mix(in srgb, var(--green) 13%, transparent);
}

.badge.done-no,
.badge.done-pending {
  color: var(--text-dim);
  background: color-mix(in srgb, var(--text-faint) 22%, transparent);
}

.badge.blocked,
.badge.paused,
.badge.interrupted {
  color: var(--orange);
  background: color-mix(in srgb, var(--orange) 12%, transparent);
}

.badge.failed {
  color: var(--red);
  background: color-mix(in srgb, var(--red) 11%, transparent);
}

.error-status {
  position: relative;
  display: inline-flex;
}

.error-trigger {
  border: 0;
  cursor: pointer;
  font: inherit;
}

.badge-tooltip {
  position: absolute;
  top: calc(100% + 6px);
  left: 0;
  z-index: 20;
  width: max-content;
  max-width: min(320px, calc(100vw - 64px));
  padding: 7px 9px;
  border: 1px solid var(--border);
  border-radius: 7px;
  background: var(--bg-card);
  box-shadow: var(--shadow-popover);
  color: var(--text-dim);
  font-size: 11px;
  line-height: 1.5;
  opacity: 0;
  pointer-events: none;
  transform: translateY(-2px);
  visibility: hidden;
  white-space: normal;
}

.badge-tooltip.is-open {
  opacity: 1;
  transform: translateY(0);
  visibility: visible;
}

.pulse {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--blue);
  animation: pulse 1.4s infinite;
}

.run-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  min-width: 0;
  color: var(--text-faint);
  font-size: 11px;
}

.chip {
  display: inline-block;
  padding: 0 7px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--bg-card);
  font-size: 10.5px;
  line-height: 1.55;
  white-space: nowrap;
}

.chip.kind {
  color: var(--purple);
  border-color: color-mix(in srgb, var(--purple) 35%, transparent);
  background: color-mix(in srgb, var(--purple) 9%, transparent);
  font-family: var(--mono);
}

.chip.model {
  color: var(--cyan);
  border-color: color-mix(in srgb, var(--cyan) 35%, transparent);
  background: color-mix(in srgb, var(--cyan) 9%, transparent);
  font-size: 10.5px;
}

.chip.failed {
  color: var(--red);
  border-color: color-mix(in srgb, var(--red) 38%, transparent);
  background: color-mix(in srgb, var(--red) 8%, transparent);
  font-size: 10.5px;
}

.object-count {
  color: var(--text-dim);
  font-size: 10.5px;
  white-space: nowrap;
}

.window {
  color: var(--text-dim);
  font-family: var(--mono);
  font-size: 10.5px;
  white-space: nowrap;
}

.plain {
  color: var(--text-dim);
  white-space: nowrap;
}

.sep {
  color: color-mix(in srgb, var(--text-faint) 55%, transparent);
}

.run-progress {
  display: flex;
  align-items: center;
  gap: 10px;
}

.bar {
  flex: 1;
  height: 4px;
  overflow: hidden;
  border-radius: 2px;
  background: var(--density-track);
}

.fill {
  height: 100%;
  border-radius: 2px;
  background: linear-gradient(
    90deg,
    color-mix(in srgb, var(--blue) 55%, white),
    var(--blue)
  );
  transition: width 0.4s;
}

.txt {
  color: var(--text-dim);
  font-family: var(--mono);
  font-size: 10.5px;
  white-space: nowrap;
}

.final-line {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  color: var(--text-dim);
  font-size: 12px;
}

.delta {
  font-weight: 600;
}

.delta-pos {
  color: var(--green);
}

.delta-neg {
  color: var(--red);
}

.accepted-copy,
.unavailable {
  color: var(--text-faint);
}

.run-side {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.run-side-head {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  min-height: 19px;
}

.time {
  color: var(--text-faint);
  font-family: var(--mono);
  font-size: 10.5px;
  white-space: nowrap;
}

.run-stats {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 1px 12px;
}

.st {
  display: flex;
  align-items: baseline;
  gap: 4px;
  min-width: 0;
  color: var(--text-faint);
  font-size: 10.5px;
  white-space: nowrap;
}

.st b {
  color: var(--text);
  font-family: var(--mono);
  font-size: 11.5px;
  font-weight: 600;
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

@media (max-width: 900px) {
  .run-row {
    grid-template-columns: minmax(0, 1fr);
    row-gap: 7px;
  }

  .run-side-head {
    justify-content: flex-start;
  }

  .run-stats {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 640px) {
  .run-head {
    align-items: flex-start;
    flex-wrap: wrap;
  }

  .title {
    flex-basis: 100%;
  }

  .run-progress {
    align-items: flex-start;
    flex-direction: column;
  }

  .txt {
    white-space: normal;
  }
}
</style>
