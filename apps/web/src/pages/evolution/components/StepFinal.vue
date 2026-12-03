<script setup lang="ts">
import type { EvolutionStepFinal } from "@harness/contracts";
import { computed } from "vue";

const props = defineProps<{
  step: EvolutionStepFinal;
  targetVersion: string;
  emptyReview?: boolean;
  pushStatus?: string;
  pushedAt?: string | null;
}>();

type Metric = {
  name: string;
  init: number | string;
  best: number | string;
  delta: number;
  unit: string;
  direction: "higher_is_better" | "lower_is_better";
  improvement: number;
};

const metrics = computed(() =>
  props.step.payload.metrics.flatMap((item): Metric[] => {
    const name = item.name;
    const init = item.init;
    const best = item.best;
    const delta = item.delta;
    if (
      typeof name !== "string" ||
      (typeof init !== "number" && typeof init !== "string") ||
      (typeof best !== "number" && typeof best !== "string") ||
      typeof delta !== "number"
    ) {
      return [];
    }
    const direction = item.direction === "lower_is_better"
      ? "lower_is_better"
      : "higher_is_better";
    return [{
      name,
      init,
      best,
      delta,
      unit: typeof item.unit === "string" ? item.unit : "",
      direction,
      improvement: direction === "lower_is_better" ? -delta : delta,
    }];
  }),
);

function deltaLabel(delta: number, unit = ""): string {
  return `${delta >= 0 ? "+" : ""}${delta.toFixed(1)}${unit}`;
}

function score(value: number | null): string {
  return value === null ? "—" : value.toFixed(1);
}

function typeLabel(type: string): string {
  if (type === "flow") return "流程";
  if (type === "context") return "上下文";
  if (type === "prompt") return "prompt";
  if (type === "model") return "模型";
  return "错误";
}

const pushLabel = computed(() => {
  switch (props.pushStatus) {
    case "succeeded":
      return "最终 push 成功";
    case "pushing":
      return "最终 push 进行中";
    case "failed":
      return "最终 push 失败";
    case "skipped":
      return "最终 push 已跳过";
    default:
      return "最终 push 待执行";
  }
});

const pushedAtLabel = computed(() =>
  props.pushedAt ? props.pushedAt.replace("T", " ").slice(0, 16) : "尚未推送",
);

const degraded = computed(() => props.step.payload.degraded === true);
</script>

<template>
  <article class="card panel">
    <h3 class="sec-title">
      第 7 步 · 测试集终评
      <span class="sub">全部迭代完成后的最终结果</span>
    </h3>
    <p
      v-if="emptyReview"
      class="waiting"
    >
      人工复核已确认空名单，本次运行结束。聚类与迭代均为 0。
    </p>
    <template v-else-if="step.payload.verdict !== null">
      <div
        class="verdict"
        :class="step.payload.verdict && !degraded ? 'ok' : 'no'"
      >
        <span class="big">{{
          degraded
            ? "聚类降级 · 结果不代表真实模型参与"
            : step.payload.verdict
              ? "✓ 自进化有效"
              : "✗ 未产生收益"
        }}</span>
        <span class="desc">
          best skill <b class="mono">{{ step.payload.bestVersion ?? "—" }}</b>
          测试集终评得分 <b class="mono">{{ score(step.payload.bestScore) }}</b>
          vs 测试集基线（初始版本） <b class="mono">{{ score(step.payload.initScore) }}</b>
          <template v-if="step.payload.bestScore !== null && step.payload.initScore !== null">
            （{{ deltaLabel(step.payload.bestScore - step.payload.initScore) }}）
          </template>
        </span>
        <span class="final-push mono">{{ pushLabel }} · {{ pushedAtLabel }}</span>
      </div>
      <p
        v-if="degraded"
        class="degraded-note"
        role="status"
      >
        聚类 AI 在本 run 中使用了确定性回退，终评分数不能作为真实模型参与的证据。
      </p>

      <section class="cb-sec">
        <p class="cb-label">
          best skill 相对初始版本的修改点（{{ step.payload.changes.length }} 个已接纳 patch）
        </p>
        <div
          v-if="step.payload.changes.length"
          class="changes-list"
        >
          <div
            v-for="change in step.payload.changes"
            :key="change.commit"
            class="ch"
          >
            <span class="commit">{{ change.commit.slice(0, 12) }}</span>
            <span>[{{ change.clusterId }}] {{ change.title }}</span>
            <span
              class="type-chip"
              :class="`type-${change.category}`"
            >{{ typeLabel(change.category) }}</span>
            <span class="muted">来源 {{ change.reportCount }} 份报告</span>
          </div>
        </div>
        <p
          v-else
          class="muted"
        >
          没有已接纳的修改点。
        </p>
      </section>

      <section class="cb-sec">
        <p class="cb-label">
          测试集对比（测试集终评 best vs 测试集基线初始版本）
        </p>
        <div
          v-if="metrics.length"
          class="table-scroll"
        >
          <table class="metrics">
            <thead>
              <tr>
                <th>指标</th>
                <th>测试集基线 {{ targetVersion }}</th>
                <th>测试集终评</th>
                <th>Δ</th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="metric in metrics"
                :key="metric.name"
              >
                <td>{{ metric.name }}</td>
                <td class="num">
                  {{ metric.init }}
                </td>
                <td class="num">
                  {{ metric.best }}
                </td>
                <td :class="metric.improvement >= 0 ? 'delta-pos' : 'delta-neg'">
                  {{ deltaLabel(metric.delta, metric.unit) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p
          v-else
          class="muted"
        >
          终评指标暂不可用。
        </p>
      </section>
    </template>
    <p
      v-else
      class="waiting"
    >
      等待全部迭代完成后，在测试集上分别评测测试集基线（初始版本）与测试集终评（best skill）。
    </p>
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

.verdict {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 14px;
  padding: 13px 16px;
  border-radius: 10px;
  flex-wrap: wrap;
}

.verdict.ok {
  border: 1px solid color-mix(in srgb, var(--green) 35%, transparent);
  background: color-mix(in srgb, var(--green) 10%, transparent);
}

.degraded-note {
  margin: 0 0 12px;
  padding: 9px 12px;
  border: 1px solid color-mix(in srgb, var(--orange) 45%, var(--border));
  border-radius: 8px;
  background: color-mix(in srgb, var(--orange) 9%, transparent);
  color: var(--orange);
  font-size: 11.5px;
  line-height: 1.5;
}

.verdict.no {
  border: 1px solid var(--border);
  background: color-mix(in srgb, var(--text-faint) 10%, transparent);
}

.big {
  color: var(--text);
  font-size: 15px;
  font-weight: 700;
}

.desc {
  color: var(--text-dim);
  font-size: 12px;
}

.final-push {
  width: 100%;
  color: var(--text-faint);
  font-size: 11px;
}

.mono,
.commit,
.num {
  font-family: var(--mono);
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

.changes-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12.5px;
}

.ch {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
}

.commit {
  color: var(--green);
  font-weight: 700;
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

.muted {
  color: var(--text-faint);
  font-size: 11.5px;
}

.table-scroll {
  overflow-x: auto;
}

table.metrics {
  width: 100%;
  border-collapse: collapse;
  color: var(--text);
  font-size: 12.5px;
}

table.metrics th,
table.metrics td {
  padding: 7px 10px;
  border-bottom: 1px solid var(--border);
  text-align: left;
}

table.metrics th {
  color: var(--text-faint);
  font-size: 11px;
  font-weight: 600;
}

.delta-pos {
  color: var(--green);
}

.delta-neg {
  color: var(--red);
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
</style>
