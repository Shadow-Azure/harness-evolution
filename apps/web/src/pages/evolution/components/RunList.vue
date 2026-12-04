<script setup lang="ts">
import type { EvolutionRunCard } from "@harness/contracts";

import RunRow from "./RunRow.vue";
import type { RunListFilters } from "./runListFilters";

const props = defineProps<{
  wid: string;
  runs: EvolutionRunCard[];
  total: number;
  page: number;
  pageCount: number;
  objects: string[];
  filters: RunListFilters;
  workspaceName: string;
  canManage?: boolean;
}>();

const emit = defineEmits<{
  open: [path: string];
  page: [page: number];
  reset: [];
  filter: [key: keyof RunListFilters, value: string];
}>();

const statusOptions: Array<{ value: RunListFilters["status"]; label: string }> = [
  { value: "all", label: "全部状态" },
  { value: "active", label: "正在执行" },
  { value: "paused", label: "已暂停" },
  { value: "done", label: "已完成" },
  { value: "failed", label: "失败" },
];

const policyOptions: Array<{ value: RunListFilters["policy"]; label: string }> = [
  { value: "all", label: "全部策略" },
  { value: "default", label: "默认潜在策略" },
  { value: "custom", label: "自定义潜在策略" },
];

function onInput(key: keyof RunListFilters, event: Event): void {
  const target = event.target as HTMLInputElement | HTMLSelectElement;
  emit("filter", key, target.value);
}
</script>

<template>
  <section
    class="run-list-card"
    aria-label="运行列表"
  >
    <div class="run-list-head">
      <div>
        <h2>运行列表</h2>
        <div class="hint">
          创建时间、状态、对象与策略均可筛选；点击行查看运行详情。
        </div>
      </div>
      <div class="run-filters">
        <input
          class="inp"
          type="date"
          :value="filters.from"
          title="创建起始日"
          aria-label="创建起始日"
          @change="onInput('from', $event)"
        >
        <span class="sep">~</span>
        <input
          class="inp"
          type="date"
          :value="filters.to"
          title="创建结束日"
          aria-label="创建结束日"
          @change="onInput('to', $event)"
        >
        <select
          class="inp"
          :value="filters.status"
          aria-label="运行状态"
          @change="onInput('status', $event)"
        >
          <option
            v-for="option in statusOptions"
            :key="option.value"
            :value="option.value"
          >
            {{ option.label }}
          </option>
        </select>
        <select
          class="inp"
          :value="filters.object"
          aria-label="进化对象"
          @change="onInput('object', $event)"
        >
          <option value="all">
            全部对象
          </option>
          <option
            v-for="name in props.objects"
            :key="name"
            :value="name"
          >
            {{ name }}
          </option>
        </select>
        <select
          class="inp"
          :value="filters.policy"
          aria-label="潜在策略"
          @change="onInput('policy', $event)"
        >
          <option
            v-for="option in policyOptions"
            :key="option.value"
            :value="option.value"
          >
            {{ option.label }}
          </option>
        </select>
        <button
          class="reset"
          type="button"
          @click="emit('reset')"
        >
          重置
        </button>
      </div>
    </div>

    <div
      v-if="runs.length"
      class="run-list"
    >
      <RunRow
        v-for="run in runs"
        :key="run.runId"
        :wid="wid"
        :workspace-name="workspaceName"
        :run="run"
        :can-manage="canManage"
        @open="emit('open', $event)"
      />
    </div>
    <div
      v-else
      class="run-empty"
      data-testid="run-list-empty"
    >
      <b>没有匹配的运行</b>
      调整筛选条件或点击「重置」。
    </div>

    <div class="run-pager">
      <span class="info">共 {{ total }} 条 · 第 {{ page }} / {{ pageCount }} 页</span>
      <button
        type="button"
        :disabled="page <= 1"
        @click="emit('page', page - 1)"
      >
        ← 上一页
      </button>
      <button
        type="button"
        :disabled="page >= pageCount"
        @click="emit('page', page + 1)"
      >
        下一页 →
      </button>
    </div>
  </section>
</template>

<style scoped>
.run-list-card {
  height: max-content;
  overflow: hidden;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--bg-card);
  box-shadow: 0 1px 3px rgb(30 40 60 / 4%);
}

.run-list-head {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
  padding: 11px 14px;
  border-bottom: 1px solid var(--border);
}

.run-list-head h2 {
  margin: 0;
  color: var(--text);
  font-size: 13.5px;
  font-weight: 650;
}

.hint {
  margin-top: 2px;
  color: var(--text-faint);
  font-size: 10.5px;
}

.run-filters {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-left: auto;
}

.inp {
  height: 26px;
  padding: 0 7px;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: var(--bg-card);
  color: var(--text);
  font: inherit;
  font-size: 11px;
}

.inp[type="date"] {
  width: 126px;
}

.sep {
  color: var(--text-faint);
  font-size: 11px;
}

.reset {
  padding: 3px 10px;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: var(--bg-card);
  color: var(--text-dim);
  font: inherit;
  font-size: 11px;
  cursor: pointer;
}

.reset:hover {
  border-color: var(--blue);
  color: var(--text);
}

.run-list {
  display: flex;
  flex-direction: column;
}

.run-empty {
  padding: 32px 16px;
  color: var(--text-faint);
  font-size: 12px;
  text-align: center;
}

.run-empty b {
  display: block;
  margin-bottom: 4px;
  color: var(--text-dim);
  font-size: 13px;
}

.run-pager {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
  padding: 9px 14px;
  border-top: 1px solid var(--border);
  color: var(--text-dim);
  font-size: 11px;
}

.info {
  color: var(--text-faint);
  font-family: var(--mono);
  font-size: 10.5px;
}

.run-pager button {
  padding: 2px 10px;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: var(--bg-card);
  color: var(--text-dim);
  font: inherit;
  font-size: 11px;
  cursor: pointer;
}

.run-pager button:hover:not(:disabled) {
  border-color: var(--blue);
  color: var(--text);
}

.run-pager button:disabled {
  cursor: not-allowed;
  opacity: 0.4;
}

@media (max-width: 640px) {
  .run-filters {
    width: 100%;
    margin-left: 0;
  }

  .inp[type="date"] {
    width: calc(50% - 13px);
  }
}
</style>
