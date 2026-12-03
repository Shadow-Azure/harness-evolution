<script setup lang="ts">
import type { OverviewBadCaseType, SourceRule } from "@harness/contracts";
import { computed, ref, watch } from "vue";

import { ApiError } from "../../../api/http";
import { OVERVIEW_PAGE_SIZE, type OverviewCaseFilters } from "../../../api/overview";
import { useOverviewCases } from "../../../composables/useOverview";
import BadCaseTable from "./BadCaseTable.vue";

const props = defineProps<{
  workspaceId: string;
  inspection: { rule: SourceRule } | null;
  window: { from: string; to: string };
}>();
const emit = defineEmits<{ reset: [] }>();
const rule = computed(() => props.inspection?.rule);
const type = ref<OverviewBadCaseType>("all");
const tags = ref<(string | null)[]>([]);
const page = ref(1);
const types = computed(() => rule.value?.types ?? ["self", "discovery"] as const);
const allowedLabels = computed(() => rule.value?.labels ?? null);
const incomplete = computed(() => !!rule.value && (
  !rule.value.name || !types.value.length || allowedLabels.value?.length === 0
));

function resetPreview() {
  type.value = "all";
  tags.value = [];
  page.value = 1;
}
watch([() => props.inspection, () => props.workspaceId, () => rule.value?.name, () => rule.value?.kind], resetPreview);
watch([types, allowedLabels], () => {
  if (type.value !== "all" && !types.value.includes(type.value)) type.value = "all";
  if (allowedLabels.value) tags.value = tags.value.filter(label => allowedLabels.value?.includes(label));
  page.value = 1;
}, { deep: true });

function chooseType(value: OverviewBadCaseType) {
  type.value = value;
  page.value = 1;
}
function toggleLabel(label: string | null) {
  tags.value = tags.value.includes(label)
    ? tags.value.filter(item => item !== label)
    : [...tags.value, label];
  page.value = 1;
}
function allLabels() {
  tags.value = [];
  page.value = 1;
}
const filters = computed<OverviewCaseFilters>(() => ({
  ...(rule.value ? { from: props.window.from, to: props.window.to,
    source: { kind: rule.value.kind, name: rule.value.name } } : { allTime: true }),
  badCaseType: type.value === "all" && types.value.length === 1 ? types.value[0] : type.value,
  labels: tags.value.length ? tags.value : allowedLabels.value,
  includeLabels: true,
  page: page.value,
  pageSize: OVERVIEW_PAGE_SIZE,
}));
const cases = useOverviewCases(() => props.workspaceId, filters, () => !incomplete.value);
const data = computed(() => incomplete.value || cases.isPlaceholderData.value ? undefined : cases.data.value);
const labelOptions = computed(() => {
  const options = (data.value?.labelCounts ?? []).filter(({ label }) =>
    allowedLabels.value === null || allowedLabels.value.includes(label));
  // Keep a selected tag removable even when the other filter leaves it with zero matches.
  for (const label of tags.value) {
    if (!options.some(item => item.label === label)) options.push({ label, count: 0 });
  }
  return options;
});
watch(data, (value) => {
  if (value) page.value = Math.min(page.value, Math.max(1, Math.ceil(value.total / OVERVIEW_PAGE_SIZE)));
});
</script>

<template>
  <section
    class="candidate-reports"
    aria-label="已上报的 bad case"
  >
    <header class="report-heading">
      <h3>已上报的 bad case</h3>
      <span
        v-if="rule"
        class="source-scope"
      >{{ rule.kind === 'skill' ? 'Skill' : 'Agent' }} · {{ rule.name }}</span>
      <button
        v-if="rule"
        class="scope-link"
        type="button"
        @click="emit('reset')"
      >
        查看全部来源
      </button>
      <span
        v-else
        class="source-scope"
      >全部来源</span>
    </header>
    <div class="preview-filters">
      <div
        class="filter-row"
        role="group"
        aria-label="类型"
      >
        <span class="filter-name">类型</span>
        <button
          type="button"
          :aria-pressed="type === 'all'"
          @click="chooseType('all')"
        >
          全部
        </button>
        <button
          v-for="item in types"
          :key="item"
          type="button"
          :aria-pressed="type === item"
          @click="chooseType(item)"
        >
          {{ item }}
        </button>
      </div>
      <div
        class="filter-row"
        role="group"
        aria-label="标签"
      >
        <span class="filter-name">标签</span>
        <button
          type="button"
          :aria-pressed="!tags.length"
          @click="allLabels"
        >
          全部
        </button>
        <button
          v-for="option in labelOptions"
          :key="JSON.stringify(option.label)"
          type="button"
          :aria-pressed="tags.includes(option.label)"
          @click="toggleLabel(option.label)"
        >
          {{ option.label ?? '无标签' }} <span class="tag-count">{{ option.count }}</span>
        </button>
      </div>
    </div>
    <p
      v-if="incomplete"
      class="report-empty"
      role="status"
    >
      {{ allowedLabels?.length === 0 ? '至少选择一个标签后查看上报。' : '请选择来源名称和上报类型。' }}
    </p>
    <BadCaseTable
      v-else
      results-only
      open-trace-in-new-tab
      :wid="workspaceId"
      :items="data?.items ?? []"
      :total="data?.total ?? 0"
      :page="page"
      :page-size="OVERVIEW_PAGE_SIZE"
      :filtered="type !== 'all' || !!tags.length"
      :loading="cases.isPending.value || cases.isPlaceholderData.value"
      :error="cases.error.value"
      :code="cases.error.value instanceof ApiError ? cases.error.value.code : undefined"
      @update:page="page = $event"
      @clear-filters="resetPreview"
      @retry="cases.refetch()"
    />
  </section>
</template>

<style scoped>
.report-heading, .filter-row {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
}
.report-heading { margin: 0 0 14px; }
.report-heading h3 { margin: 0 auto 0 0; font-size: 14px; }
.source-scope, .filter-name, .report-empty { color: var(--text-dim); font-size: 12px; }
.source-scope { overflow-wrap: anywhere; }
.scope-link { border: 0; padding: 0; background: none; color: var(--blue); font: inherit; font-size: 12px; cursor: pointer; }
.preview-filters { display: grid; gap: 8px; margin-bottom: 14px; }
.filter-name { font-weight: 600; margin-right: 4px; }
.filter-row button {
  border: 1px solid var(--border);
  border-radius: 999px;
  padding: 3px 9px;
  background: var(--bg-card);
  color: var(--text-dim);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
  overflow-wrap: anywhere;
}
.filter-row button[aria-pressed="true"] { color: var(--blue); border-color: var(--blue); background: var(--surface-selected); }
.tag-count { font-variant-numeric: tabular-nums; }
</style>
