<script setup lang="ts">
import ElPagination from "element-plus/es/components/pagination/index";
import ElDialog from "element-plus/es/components/dialog/index";
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import type {
  CandidatePolicy,
  SourceCount,
  SourceReportPage,
  SourceRule,
} from "@harness/contracts";
import { request } from "../../../../api/http";

const props = defineProps<{
  workspaceId: string;
  window?: { from: string; to: string } | null;
  create?: boolean;
  readonly?: boolean;
  own?: { objectType?: string | null; objectName?: string | null };
}>();
const policy = defineModel<CandidatePolicy>({ required: true });
const rules = computed(() => policy.value.rules ?? []);
const modes = [
  ["default", "默认规则", "纳入对象自身的 self，以及触发点在目标之后的 case。"],
  [
    "combined",
    "默认规则 + 自定义来源",
    "在默认候选基础上，加入命中来源规则的 case。",
  ],
  ["custom", "仅自定义来源", "候选须命中至少一条来源规则。"],
] as const;
const sources = ref<SourceCount[]>([]);
const sourceError = ref("");
const sourceLoading = ref(false);
const refresh = ref(0);
const root = computed(
  () =>
    "/api/workspaces/" + encodeURIComponent(props.workspaceId) + "/evolution/",
);
const period = computed(() =>
  new URLSearchParams(props.window ?? {}).toString(),
);
watch(
  [root, period, refresh, () => policy.value.mode === "default"],
  async (_, __, onCleanup) => {
    let stale = false;
    onCleanup(() => {
      stale = true;
    });
    sources.value = [];
    sourceError.value = "";
    if (!props.workspaceId || policy.value.mode === "default") return;
    sourceLoading.value = true;
    try {
      const result = await request<SourceCount[]>(
        root.value + "candidate-sources?" + period.value,
      );
      if (!stale) sources.value = result;
    } catch {
      if (!stale) sourceError.value = "来源加载失败";
    } finally {
      if (!stale) sourceLoading.value = false;
    }
  },
  { immediate: true },
);
const viewing = ref<SourceRule | null>(null);
const popup = ref(false);
const openLabels = ref<SourceRule | null>(null);
const labelMenuStyle = ref<Record<string, string>>({});
const labelQuery = ref("");
const filterType = ref("");
const page = ref(1);
const result = ref<SourceReportPage | null>(null);
const reportError = ref(false);
const options = ref<SourceReportPage | null>(null);
const optionsError = ref(false);

function labelText(label: string | null): string {
  return label ?? "无标签";
}
const labelOptions = computed(() => options.value?.labelCounts ?? []);
const labelKeys = computed(() => labelOptions.value.map((item) => item.label));
const filteredLabelOptions = computed(() => {
  const query = labelQuery.value.trim().toLowerCase();
  if (!query) return labelOptions.value;
  return labelOptions.value.filter((item) =>
    labelText(item.label).toLowerCase().includes(query),
  );
});
function ruleLabels(rule: SourceRule): (string | null)[] | null {
  return rule.labels ?? null;
}
function labelSelectedCount(rule: SourceRule): number {
  const labels = ruleLabels(rule);
  if (labels === null) {
    return viewing.value === rule ? labelKeys.value.length : 0;
  }
  if (viewing.value !== rule || !labelKeys.value.length) return labels.length;
  return labels.filter((label) => labelKeys.value.includes(label)).length;
}
function labelTriggerText(rule: SourceRule): string {
  const labels = ruleLabels(rule);
  if (labels === null) return "全部标签";
  if (!labels.length) return "未选择标签";
  return `已选 ${labelSelectedCount(rule)} 个标签`;
}
function isLabelSelected(rule: SourceRule, label: string | null): boolean {
  const labels = ruleLabels(rule);
  if (labels === null) return true;
  return labels.includes(label);
}
function toggleLabel(rule: SourceRule, label: string | null) {
  const keys = labelKeys.value;
  const labels = ruleLabels(rule);
  let next: (string | null)[];
  if (labels === null) {
    next = keys.filter((key) => key !== label);
  } else if (labels.includes(label)) {
    next = labels.filter((key) => key !== label);
  } else {
    next = [...labels, label];
  }
  rule.labels = keys.length && next.length === keys.length
      && keys.every((key) => next.includes(key))
    ? null
    : next;
  page.value = 1;
}
function selectAllLabels(rule: SourceRule) {
  rule.labels = null;
  page.value = 1;
}
function clearLabels(rule: SourceRule) {
  rule.labels = [];
  page.value = 1;
}
function view(rule: SourceRule) {
  selectRule(rule);
  closeLabelMenu();
  if (props.create) popup.value = true;
}
function selectRule(rule: SourceRule) {
  viewing.value = rule;
  filterType.value = "";
  page.value = 1;
}
function closeLabelMenu() {
  openLabels.value = null;
  labelQuery.value = "";
}
function openLabelMenu(rule: SourceRule, event: MouseEvent) {
  if (props.readonly || !rule.name || !rule.types.length) return;
  if (openLabels.value === rule) {
    closeLabelMenu();
    return;
  }
  if (viewing.value !== rule) selectRule(rule);
  const trigger = event.currentTarget as HTMLElement | null;
  const rect = trigger?.getBoundingClientRect();
  labelMenuStyle.value = rect
    ? {
      top: `${Math.round(rect.bottom + 4)}px`,
      left: `${Math.round(rect.left)}px`,
      width: `${Math.round(rect.width)}px`,
    }
    : {};
  labelQuery.value = "";
  openLabels.value = rule;
}
function closeOnOutsidePointer(event: PointerEvent) {
  if (!openLabels.value) return;
  const target = event.target as HTMLElement | null;
  if (target?.closest(".label-menu") || target?.closest(".label-trigger")) return;
  closeLabelMenu();
}
function closeOnScroll(event: Event) {
  if (!openLabels.value) return;
  const target = event.target as HTMLElement | null;
  if (target?.closest?.(".label-menu")) return;
  closeLabelMenu();
}
onMounted(() => {
  document.addEventListener("pointerdown", closeOnOutsidePointer);
  window.addEventListener("scroll", closeOnScroll, true);
});
onBeforeUnmount(() => {
  document.removeEventListener("pointerdown", closeOnOutsidePointer);
  window.removeEventListener("scroll", closeOnScroll, true);
});
function initialView() {
  viewing.value = null;
  if (props.create) return;
  if (policy.value.mode !== "default") {
    if (rules.value[0]) view(rules.value[0]);
    return;
  }
  if (
    props.own?.objectName &&
    (props.own.objectType === "agent" || props.own.objectType === "skill")
  )
    view({
      kind: props.own.objectType,
      name: props.own.objectName,
      types: ["self"],
      relation: "any",
      labels: null,
    });
}
watch(() => policy.value.mode, initialView, { immediate: true });
function add() {
  if (policy.value.mode === "default") policy.value.mode = "combined";
  (policy.value.rules ??= []).push({
    kind: "skill",
    name: "",
    types: ["self", "discovery"],
    relation: "any",
    labels: null,
  });
}
function clearView(rule: SourceRule) {
  if (viewing.value === rule) viewing.value = null;
  if (openLabels.value === rule) closeLabelMenu();
}
function resetRuleLabels(rule: SourceRule) {
  clearView(rule);
  rule.labels = null;
}
function reportParams(rule: SourceRule, withLabels: boolean): URLSearchParams {
  const q = new URLSearchParams(period.value);
  q.set("kind", rule.kind);
  q.set("name", rule.name);
  rule.types.forEach((type) => q.append("types", type));
  if (withLabels) {
    const labels = ruleLabels(rule);
    labels?.forEach((label) =>
      label === null ? q.set("unlabelled", "true") : q.append("labels", label),
    );
  }
  return q;
}
function reportQuery(rule: SourceRule, withLabels: boolean): string {
  if (!rule.name || !rule.types.length) return "";
  return root.value + "candidate-source-reports?" + reportParams(rule, withLabels);
}
const optionsQuery = computed(() => {
  const rule = viewing.value;
  if (!rule) return "";
  return reportQuery(rule, false);
});
const query = computed(() => {
  const rule = viewing.value;
  if (!rule || (props.create && !popup.value)) return "";
  if (ruleLabels(rule)?.length === 0) return "";
  const params = reportParams(rule, true);
  params.set("page", String(page.value));
  if (filterType.value) params.set("filterType", filterType.value);
  return root.value + "candidate-source-reports?" + params;
});
const labelSummary = computed(() => {
  const rule = viewing.value;
  if (!rule) return "";
  const labels = ruleLabels(rule);
  if (labels === null) return "全部";
  if (!labels.length) return "未选择";
  return labels.map(labelText).join(" · ");
});
const emptyLabelSelection = computed(() => {
  const rule = viewing.value;
  return !!rule && ruleLabels(rule)?.length === 0;
});
const sourceTotal = computed(
  () => options.value?.sourceTotal ?? result.value?.sourceTotal ?? 0,
);
watch(
  [query, refresh],
  async (_, __, onCleanup) => {
    let stale = false;
    onCleanup(() => {
      stale = true;
    });
    result.value = null;
    reportError.value = false;
    if (!query.value) return;
    try {
      const data = await request<SourceReportPage>(query.value);
      if (!stale) result.value = data;
    } catch {
      if (!stale) reportError.value = true;
    }
  },
  { immediate: true },
);
watch(
  [optionsQuery, refresh],
  async (_, __, onCleanup) => {
    let stale = false;
    onCleanup(() => {
      stale = true;
    });
    options.value = null;
    optionsError.value = false;
    if (!optionsQuery.value) return;
    try {
      const data = await request<SourceReportPage>(optionsQuery.value);
      if (!stale) options.value = data;
    } catch {
      if (!stale) optionsError.value = true;
    }
  },
  { immediate: true },
);
</script>
<template>
  <div
    class="candidate-layout"
    :class="{ single: create }"
  >
    <section class="editor">
      <h3>策略模式</h3>
      <label
        v-for="[value, title, description] in modes"
        :key="value"
        class="mode"
        :class="{ selected: policy.mode === value }"
      >
        <input
          v-model="policy.mode"
          type="radio"
          :value="value"
          :disabled="readonly"
        >
        <span><b>{{ title }}</b><small>{{ description }}</small></span>
      </label>
      <header>
        <h3>来源规则</h3>
        <button
          v-if="!readonly"
          type="button"
          class="btn"
          @click="add"
        >
          ＋ 添加来源
        </button>
      </header>
      <small>来源名称取自当前工作区已有上报的 Skill 或 Agent。</small>
      <p
        v-if="sourceError"
        role="alert"
      >
        {{ sourceError }} <button
          type="button"
          @click="refresh++"
        >
          重试
        </button>
      </p>
      <p v-if="policy.mode === 'default'">
        选择包含自定义来源的模式即可配置。
      </p>
      <template v-else>
        <fieldset
          v-for="(rule, i) in rules"
          :key="i"
          :class="{ current: viewing === rule }"
        >
          <legend>来源 {{ i + 1 }} · {{ labelTriggerText(rule) }}</legend>
          <button
            v-if="!readonly"
            class="remove"
            type="button"
            @click="
              clearView(rule);
              rules.splice(i, 1);
            "
          >
            移除
          </button>
          <div class="fields">
            <label>来源类型<select
              v-model="rule.kind"
              class="evolution-form-select"
              :disabled="readonly"
              @change="
                resetRuleLabels(rule);
                rule.name = '';
              "
            >
              <option value="skill">Skill</option>
              <option value="agent">Agent</option>
            </select></label>
            <div class="name-field">
              <span>来源名称</span>
              <ElSelect
                v-model="rule.name"
                aria-label="来源名称"
                placeholder="请选择已上报的对象"
                :disabled="readonly"
                :loading="sourceLoading"
                fit-input-width
                no-data-text="暂无已上报的对象"
                popper-class="candidate-source-menu"
                @change="resetRuleLabels(rule)"
              >
                <template #header>
                  <div class="source-option">
                    <span>所选时段</span><span>self</span><span>discovery</span>
                  </div>
                </template>
                <ElOption
                  v-for="s in sources.filter((item) => item.kind === rule.kind)"
                  :key="s.name"
                  :value="s.name"
                  :label="s.name"
                >
                  <div class="source-option">
                    <span>{{ s.name }}</span><span>{{ s.selfCount }}</span><span>{{ s.discoveryCount }}</span>
                  </div>
                </ElOption>
              </ElSelect>
            </div>
          </div>
          <div class="label-field">
            <span class="label-caption">标签</span>
            <div class="label-picker">
              <button
                type="button"
                class="label-trigger"
                :disabled="readonly || !rule.name || !rule.types.length"
                :aria-expanded="openLabels === rule"
                aria-haspopup="listbox"
                @click="openLabelMenu(rule, $event)"
              >
                <span>{{ rule.name ? labelTriggerText(rule) : '先选择来源' }}</span>
                <span
                  class="caret"
                  aria-hidden="true"
                >⌄</span>
              </button>
              <Teleport to="body">
                <div
                  v-if="openLabels === rule"
                  class="label-menu"
                  role="listbox"
                  aria-multiselectable="true"
                  :style="labelMenuStyle"
                >
                  <input
                    v-model="labelQuery"
                    class="search"
                    type="search"
                    placeholder="搜索标签"
                    aria-label="搜索标签"
                  >
                  <div class="label-options">
                    <label
                      v-for="option in filteredLabelOptions"
                      :key="JSON.stringify(option.label)"
                      class="label-opt"
                      :class="{ on: isLabelSelected(rule, option.label) }"
                    >
                      <input
                        type="checkbox"
                        :checked="isLabelSelected(rule, option.label)"
                        :disabled="readonly"
                        @change="toggleLabel(rule, option.label)"
                      >
                      <span class="label-name">{{ labelText(option.label) }}</span>
                      <span class="label-count">{{ option.count }} 条</span>
                    </label>
                  </div>
                  <p
                    v-if="!filteredLabelOptions.length"
                    class="label-empty"
                  >
                    {{ optionsError ? '标签加载失败' : (options ? '当前来源没有可用标签' : '正在读取标签…') }}
                  </p>
                  <div class="label-foot">
                    <span>默认全选</span>
                    <span class="label-actions">
                      <button
                        type="button"
                        class="link"
                        :disabled="readonly"
                        @click="selectAllLabels(rule)"
                      >
                        全选
                      </button>
                      <button
                        type="button"
                        class="link"
                        :disabled="readonly"
                        @click="clearLabels(rule)"
                      >
                        清空
                      </button>
                    </span>
                  </div>
                </div>
              </Teleport>
            </div>
            <div
              v-if="ruleLabels(rule)?.length === 0"
              class="label-error"
            >
              至少选择一个标签
            </div>
          </div>
          <div class="types">
            上报类型
            <label
              v-for="t in ['self', 'discovery']"
              :key="t"
            ><input
              v-model="rule.types"
              :disabled="readonly"
              type="checkbox"
              :value="t"
              @change="resetRuleLabels(rule)"
            >{{ t }}</label>
            <button
              type="button"
              class="btn"
              :disabled="!rule.name || !rule.types.length"
              @click="view(rule)"
            >
              查看 badcase
            </button>
          </div>
          <label>轨迹顺序<select
            v-model="rule.relation"
            class="evolution-form-select"
            :disabled="readonly"
          >
            <option value="any">同一 Session 内执行过目标</option>
            <option value="before">目标在 case 锚点之前执行</option>
            <option value="after">目标在 case 锚点之后执行</option>
          </select></label>
        </fieldset>
      </template>
    </section>
    <component
      :is="create ? ElDialog : 'section'"
      v-if="!create || popup"
      v-bind="
        create
          ? {
            modelValue: popup,
            title: '查看 badcase',
            appendToBody: true,
            width: 'min(560px, 94vw)',
          }
          : {}
      "
      @close="popup = false"
    >
      <section class="reports">
        <header>
          <h3>来源已上报的 bad case</h3>
          <span v-if="viewing">{{ viewing.kind }} · {{ viewing.name }}</span>
        </header>
        <p v-if="!viewing">
          选择来源后点击「查看 badcase」。
        </p>
        <template v-else>
          <small v-if="window">{{ window.from }} 至 {{ window.to }}</small>
          <div class="filters">
            类型
            <button
              type="button"
              :aria-pressed="!filterType"
              @click="
                filterType = '';
                page = 1;
              "
            >
              全部
            </button>
            <button
              v-for="t in viewing.types"
              :key="t"
              type="button"
              :aria-pressed="filterType === t"
              @click="
                filterType = t;
                page = 1;
              "
            >
              {{ t }}
            </button>
          </div>
          <p class="tag-summary">
            标签：<b>{{ labelSummary }}</b><span>在来源规则中调整</span>
          </p>
          <p
            v-if="emptyLabelSelection"
            class="report-empty"
          >
            已清空标签，至少选择一个标签后查看上报。
          </p>
          <template v-else-if="result">
            <p>显示 {{ result.total }} / {{ sourceTotal }} 条上报</p>
            <article
              v-for="row in result.items"
              :key="row.id"
            >
              <header>
                <span>{{ row.id }}</span><time>{{ row.createdAt.slice(0, 10) }}</time>
              </header>
              <b>{{ row.title }}</b><small>{{ viewing.name }} · {{ row.reportType }}
                {{ labelText(row.label) }}</small>
            </article>
            <p v-if="!result.total">
              当前来源和筛选条件下没有上报记录。
            </p>
            <ElPagination
              v-if="result.total > 20"
              v-model:current-page="page"
              layout="prev, pager, next"
              :total="result.total"
              :page-size="20"
            />
          </template>
          <p
            v-else-if="reportError"
            role="alert"
          >
            上报记录加载失败
            <button
              type="button"
              @click="refresh++"
            >
              重试
            </button>
          </p>
          <p v-else>
            正在读取上报记录…
          </p>
        </template>
      </section>
    </component>
  </div>
</template>
<style scoped>
.candidate-layout {
  display: grid;
  grid-template-columns: minmax(325px, 2fr) minmax(0, 3fr);
  height: 100%;
}
.candidate-layout.single {
  display: block;
  height: auto;
}
.candidate-layout:not(.single) > * {
  overflow-y: auto;
  min-height: 0;
}
.candidate-layout:not(.single) > .editor,
.candidate-layout:not(.single) > section > .reports {
  padding: 18px 24px;
}
.candidate-layout:not(.single) > section:has(> .reports) {
  border-left: 1px solid var(--border);
  background: var(--bg-panel);
}
.editor,
.reports,
.fields > * {
  min-width: 0;
}
.editor h3,
.reports h3 {
  margin: 0;
  font-size: 14px;
}
.editor header,
.reports header,
.types,
.filters {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.editor header,
.reports header {
  justify-content: space-between;
  margin: 14px 0 8px;
}
.mode,
fieldset,
article {
  padding: 10px;
  border: 1px solid var(--border);
  border-radius: 8px;
  margin: 6px 0;
  background: var(--bg-card);
}
.mode {
  display: flex;
  align-items: start;
  gap: 8px;
}
.selected {
  border-color: var(--blue);
  background: var(--surface-selected);
}
fieldset.current { border-color: var(--blue); }
small {
  display: block;
  color: var(--text-dim);
  font-size: 12px;
}
fieldset {
  min-width: 0;
  position: relative;
}
legend,
.remove,
.reports header span {
  color: var(--blue);
}
.remove {
  position: absolute;
  right: 12px;
  top: -16px;
  border: 0;
  background: var(--bg-card);
  cursor: pointer;
}
.fields {
  display: grid;
  grid-template-columns: 88px minmax(0, 1fr);
  gap: 8px;
}
.name-field span,
fieldset select {
  display: block;
}
.types,
.filters {
  margin: 12px 0;
  font-size: 12px;
}
.editor .btn {
  padding: 3px 9px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-card);
  color: var(--text-dim);
  font-size: 12px;
  cursor: pointer;
}
.editor .btn:hover:enabled {
  border-color: var(--blue);
  color: var(--blue);
}
.editor .btn:disabled {
  color: var(--text-faint);
  cursor: not-allowed;
}
.types button {
  margin-left: auto;
}
.label-field {
  margin: 10px 0;
  font-size: 12px;
}
.label-caption {
  display: block;
  margin-bottom: 4px;
  color: var(--text-dim);
}
.label-picker {
  position: relative;
}
.label-trigger {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
  padding: 6px 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--bg-card);
  color: var(--text);
  font-size: 12px;
  cursor: pointer;
}
.label-trigger:disabled {
  color: var(--text-faint);
  cursor: not-allowed;
}
.label-trigger .caret {
  color: var(--text-dim);
}
.label-menu {
  position: fixed;
  z-index: 3000;
  padding: 8px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--bg-card);
  box-shadow: var(--shadow-popover);
}
.label-menu .search {
  box-sizing: border-box;
  width: 100%;
  padding: 5px 8px;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: var(--bg-panel);
  color: var(--text);
  font-size: 12px;
}
.label-options {
  max-height: 150px;
  margin: 6px 0;
  overflow-y: auto;
}
.label-opt {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  gap: 6px;
  align-items: center;
  padding: 4px 2px;
  font-size: 12px;
  cursor: pointer;
}
.label-opt.on {
  color: var(--blue);
}
.label-name {
  overflow-wrap: anywhere;
}
.label-count {
  color: var(--text-dim);
  font-variant-numeric: tabular-nums;
}
.label-empty {
  margin: 6px 0;
  color: var(--text-dim);
  font-size: 12px;
}
.label-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-top: 6px;
  border-top: 1px solid var(--border);
  color: var(--text-dim);
  font-size: 12px;
}
.label-actions {
  display: flex;
  gap: 8px;
}
.label-actions .link {
  padding: 0;
  border: 0;
  background: none;
  color: var(--blue);
  font-size: 12px;
  cursor: pointer;
}
.label-actions .link:disabled {
  color: var(--text-faint);
  cursor: not-allowed;
}
.label-error {
  margin-top: 4px;
  color: var(--orange);
  font-size: 12px;
}
.tag-summary {
  display: flex;
  gap: 6px;
  align-items: center;
  margin: 8px 0;
  color: var(--text-dim);
  font-size: 12px;
}
.tag-summary b {
  color: var(--text);
  font-weight: 600;
}
.tag-summary span {
  color: var(--text-faint);
}
.report-empty {
  color: var(--text-dim);
  font-size: 12px;
}
.reports {
  background: var(--bg-panel);
  padding: 12px;
  border-radius: 8px;
}
.filters button {
  border: 1px solid var(--border);
  border-radius: 12px;
  background: var(--bg-card);
  padding: 3px 8px;
  color: var(--text-dim);
  cursor: pointer;
}
.filters [aria-pressed="true"] {
  color: var(--blue);
  border-color: var(--blue);
}
.source-option {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 48px 72px;
  gap: 5px;
  align-items: center;
  font-size: 12px;
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.source-option span:first-child {
  text-align: left;
  white-space: normal;
  overflow-wrap: anywhere;
  line-height: 1.3;
}
:global(.candidate-source-menu .el-select-dropdown__item) {
  height: auto;
  min-height: 44px;
  padding: 8px;
  align-content: center;
}
:global(.candidate-source-menu .el-select-dropdown__header) {
  padding-inline: 8px;
}
@media (max-width: 720px) {
  .candidate-layout {
    display: block;
  }
  .reports {
    margin-top: 12px;
  }
}
</style>
