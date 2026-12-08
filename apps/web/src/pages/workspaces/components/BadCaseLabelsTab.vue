<script setup lang="ts">
import { ElMessage } from "element-plus/es/components/message/index";
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";

import ErrorState from "../../../components/ui/ErrorState.vue";
import LoadingSkeleton from "../../../components/ui/LoadingSkeleton.vue";
import {
  useReplaceWorkspaceBadCaseLabels,
  useWorkspaceBadCaseLabelOptions,
  useWorkspaceBadCaseLabels,
} from "../../../composables/useWorkspaces";

const props = defineProps<{
  workspaceId: string;
  canManage: boolean;
}>();

const labelsQuery = useWorkspaceBadCaseLabels(() => props.workspaceId);
const optionsQuery = useWorkspaceBadCaseLabelOptions(
  () => props.workspaceId,
  () => props.canManage,
);
const mutation = useReplaceWorkspaceBadCaseLabels(() => props.workspaceId);

const savedItems = computed<string[]>(() => labelsQuery.data.value?.items ?? []);
const assignedCount = computed(
  () => labelsQuery.data.value?.assignedBadCaseCount ?? 0,
);
const catalogOptions = computed(() => optionsQuery.data.value?.items ?? []);
const totalOptions = computed(() => catalogOptions.value.length);

const draft = ref<string[]>([...savedItems.value]);
const menuOpen = ref(false);
const searchQuery = ref("");
const operationError = ref("");
const pickerRoot = ref<HTMLElement | null>(null);
const searchInput = ref<HTMLInputElement | null>(null);

/**
 * Multiset comparison for label lists: the same labels with the same
 * repetitions compare clean in any order, because the draft sorts with JS
 * order while the server snapshot arrives in SQL collation order.
 * @param left One label list.
 * @param right The other label list.
 * @returns Whether both lists hold the same labels with equal repetitions.
 */
function sameLabels(left: string[], right: string[]): boolean {
  if (left.length !== right.length) return false;
  const counts = new Map<string, number>();
  for (const label of left) counts.set(label, (counts.get(label) ?? 0) + 1);
  for (const label of right) {
    const remaining = (counts.get(label) ?? 0) - 1;
    if (remaining < 0) return false;
    counts.set(label, remaining);
  }
  return true;
}

// Switching workspace discards unsaved edits: adopt the new workspace's snapshot.
watch(
  () => props.workspaceId,
  () => {
    draft.value = [...savedItems.value];
    closeMenu();
  },
);

// Adopt every server snapshot only while the draft still matches the previous
// one (cold load, remount after a tab switch, or a background refetch). A user
// who already edited keeps their draft until they save or leave the tab.
watch(savedItems, (items, previous) => {
  if (sameLabels(draft.value, previous ?? [])) {
    draft.value = [...items];
  }
});

const isDirty = computed(() => !sameLabels(draft.value, savedItems.value));

/** Live client-side filter: case-insensitive substring over the label text. */
const filteredOptions = computed(() => {
  const query = searchQuery.value.trim().toLowerCase();
  if (!query) return catalogOptions.value;
  return catalogOptions.value.filter((option) =>
    option.label.toLowerCase().includes(query),
  );
});

/**
 * Expand the option panel; the search input keeps its text and focus.
 * @returns No value.
 */
function openMenu(): void {
  if (menuOpen.value) return;
  menuOpen.value = true;
}

/**
 * Collapse the option panel and reset the filter, matching the prototype.
 * @returns No value.
 */
function closeMenu(): void {
  if (!menuOpen.value && searchQuery.value === "") return;
  menuOpen.value = false;
  searchQuery.value = "";
}

/**
 * Refocus the search input after a draft mutation re-renders the picker.
 * @returns No value.
 */
function focusSearch(): void {
  void nextTick(() => searchInput.value?.focus());
}

/**
 * Write one checkbox flip into the pending draft, keeping lexical order.
 * @param label Toggled catalog label.
 * @param checked New checkbox state.
 * @returns No value.
 */
function toggleOption(label: string, checked: boolean): void {
  draft.value = checked
    ? [...draft.value, label].sort()
    : draft.value.filter((item) => item !== label);
  focusSearch();
}

/**
 * Add the union of currently visible (filtered) options to the draft.
 * @returns No value.
 */
function selectAll(): void {
  const visible = filteredOptions.value.map((option) => option.label);
  draft.value = [...new Set([...draft.value, ...visible])].sort();
  focusSearch();
}

/**
 * Empty the whole draft; saving afterwards clears every rule explicitly.
 * @returns No value.
 */
function clearAll(): void {
  draft.value = [];
  focusSearch();
}

/**
 * Collapse the panel when a pointer press lands outside the picker.
 * @param event Document-level pointer press.
 * @returns No value.
 */
function onDocumentPointerDown(event: PointerEvent): void {
  if (!menuOpen.value) return;
  const root = pickerRoot.value;
  if (root && event.target instanceof Node && root.contains(event.target)) return;
  closeMenu();
}

/**
 * Collapse the panel on Escape from anywhere inside the tab.
 *
 * Escape must not refocus the input: the focus handler would immediately
 * reopen the panel, so focus stays where the user moved it.
 * @param event Document-level key press.
 * @returns No value.
 */
function onDocumentKeyDown(event: KeyboardEvent): void {
  if (event.key !== "Escape") return;
  if (!menuOpen.value) return;
  closeMenu();
}

onMounted(() => {
  document.addEventListener("pointerdown", onDocumentPointerDown, true);
  document.addEventListener("keydown", onDocumentKeyDown);
});

onBeforeUnmount(() => {
  document.removeEventListener("pointerdown", onDocumentPointerDown, true);
  document.removeEventListener("keydown", onDocumentKeyDown);
});

/**
 * Remove one label from the pending draft.
 * @param label Label to remove.
 * @returns No value.
 */
function removeLabel(label: string): void {
  draft.value = draft.value.filter((item) => item !== label);
}

/**
 * Persist the pending draft as a full replacement and refresh the read boundary.
 * @returns No value.
 */
async function saveLabels(): Promise<void> {
  if (!props.canManage) return;
  operationError.value = "";
  try {
    await mutation.replaceLabels({ items: [...draft.value] });
    ElMessage.success("Badcase 类型已保存，历史数据已重新划分");
  } catch (error) {
    operationError.value = labelErrorMessage(error);
  }
}

/**
 * Map label mutation failures onto actionable Chinese copy.
 * @param error Unknown mutation failure.
 * @returns User-facing message.
 */
function labelErrorMessage(error: unknown): string {
  if (error && typeof error === "object" && "code" in error) {
    const code = String(error.code);
    if (code === "WORKSPACE_FORBIDDEN") return "当前角色没有配置 Badcase 类型的权限。";
    if (code === "VALIDATION_INVALID") return "label 不合法：需为 1–128 字符且首尾无空白。";
  }
  return "保存失败，请稍后重试。";
}
</script>

<template>
  <div data-testid="bad-case-labels-tab">
    <div class="admin-head">
      <div>
        <h2>Badcase 类型</h2>
        <p class="sub">
          选择当前空间从公共仓库接收的 badcase 大类型；未配置时公共 badcase 不会进入当前空间。
        </p>
      </div>
      <div
        v-if="canManage"
        class="actions"
      >
        <button
          class="btn primary"
          data-testid="save-bad-case-labels"
          :disabled="!isDirty || mutation.isPending.value"
          type="button"
          @click="saveLabels"
        >
          {{ mutation.isPending.value ? "保存中…" : "保存配置" }}
        </button>
      </div>
    </div>

    <p
      v-if="operationError"
      class="operation-error"
      role="alert"
      data-testid="bad-case-labels-operation-error"
    >
      {{ operationError }}
    </p>

    <LoadingSkeleton
      v-if="labelsQuery.isPending.value"
      label="正在读取 Badcase 类型"
      :rows="2"
    />
    <ErrorState
      v-else-if="labelsQuery.error.value"
      code="BAD_CASE_LABELS_UNAVAILABLE"
      message="Badcase 类型读取失败，请重试。"
      @retry="labelsQuery.refetch"
    />
    <div
      v-else
      class="ingest-card"
    >
      <h3>已配置 label <span class="badge">{{ savedItems.length }} 个</span></h3>

      <div
        v-if="draft.length === 0"
        class="empty-chips"
        data-testid="no-bad-case-labels"
      >
        还没有配置 label。未配置时，公共 badcase 不会进入当前空间。
      </div>
      <div
        v-else
        class="chip-list"
        data-testid="bad-case-label-chips"
      >
        <span
          v-for="label in draft"
          :key="label"
          class="chip"
          :data-testid="`bad-case-label-${label}`"
        >
          {{ label }}
          <button
            v-if="canManage"
            class="chip-remove"
            type="button"
            :aria-label="`移除 ${label}`"
            @click="removeLabel(label)"
          >
            ×
          </button>
        </span>
      </div>

      <div
        v-if="canManage"
        class="add-row"
      >
        <div
          ref="pickerRoot"
          class="label-picker"
        >
          <input
            ref="searchInput"
            v-model="searchQuery"
            class="label-search"
            type="search"
            placeholder="搜索标签"
            aria-label="搜索标签"
            autocomplete="off"
            data-testid="badcase-label-search"
            :data-open="menuOpen"
            @click="openMenu"
            @focus="openMenu"
          >
          <div
            v-if="menuOpen"
            class="label-menu"
            role="listbox"
            aria-multiselectable="true"
            data-testid="badcase-label-menu"
          >
            <div
              class="label-options"
              data-testid="badcase-label-options"
            >
              <label
                v-for="option in filteredOptions"
                :key="option.label"
                class="label-opt"
                :class="{ on: draft.includes(option.label) }"
                :data-label="option.label"
                data-testid="badcase-label-option"
              >
                <input
                  type="checkbox"
                  :checked="draft.includes(option.label)"
                  :value="option.label"
                  :aria-label="`选择标签 ${option.label}`"
                  @change="toggleOption(option.label, ($event.target as HTMLInputElement).checked)"
                >
                <span class="label-name">{{ option.label }}</span>
                <span class="label-count">公共 {{ option.count }} 条</span>
              </label>
              <div
                v-show="filteredOptions.length === 0"
                class="label-empty"
                data-testid="badcase-label-empty"
              >
                <template v-if="optionsQuery.isPending.value">
                  正在读取标签…
                </template>
                <template v-else-if="optionsQuery.isError.value">
                  标签读取失败，请重试。
                </template>
                <template v-else>
                  没有匹配的标签
                </template>
              </div>
            </div>
            <div
              class="label-foot"
              data-testid="badcase-label-footer"
            >
              <span>已选 {{ draft.length }} / {{ totalOptions }} · 标签来自公共 badcase 仓库</span>
              <span class="label-actions">
                <button
                  type="button"
                  class="btn-link"
                  data-testid="badcase-label-select-all"
                  @click="selectAll"
                >
                  全选
                </button>
                <button
                  type="button"
                  class="btn-link"
                  data-testid="badcase-label-clear"
                  @click="clearAll"
                >
                  清空
                </button>
              </span>
            </div>
          </div>
        </div>
      </div>

      <div class="rule-row">
        <div>
          <p class="rule-title">
            当前划分
          </p>
          <p
            class="rule-count"
            data-testid="bad-case-label-assigned-count"
          >
            已关联 {{ assignedCount }} 条
          </p>
        </div>
        <p
          v-if="isDirty"
          class="dirty-hint"
          data-testid="bad-case-label-dirty"
        >
          有未保存更改
        </p>
      </div>

      <p class="field-help">
        label 区分大小写、精确匹配；同一 label 可配置给多个空间，一条公共 badcase 会同时进入所有匹配空间。
      </p>
    </div>
  </div>
</template>

<style scoped>
.admin-head {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  margin-bottom: 14px;
  flex-wrap: wrap;
}

.admin-head h2 {
  margin: 0;
  color: var(--text);
  font-size: 15px;
  font-weight: 650;
}

.admin-head .sub {
  margin: 2px 0 0;
  color: var(--text-faint);
  font-size: 11px;
  line-height: 1.6;
}

.admin-head .actions {
  display: flex;
  gap: 8px;
  flex-shrink: 0;
  margin-left: auto;
}

.operation-error {
  margin: 0 0 10px;
  padding: 8px 10px;
  border: 1px solid color-mix(in srgb, var(--red) 35%, var(--border));
  border-radius: 8px;
  background: color-mix(in srgb, var(--red) 6%, var(--bg-card));
  color: var(--red);
  font-size: 11px;
}

.ingest-card {
  padding: 12px 13px;
  border: 1px solid var(--border);
  border-radius: 9px;
  background: var(--bg-panel);
}

.ingest-card h3 {
  display: flex;
  align-items: center;
  gap: 7px;
  margin: 0 0 8px;
  color: var(--text-dim);
  font-size: 11.5px;
  font-weight: 650;
}

.empty-chips {
  padding: 14px;
  border: 1px dashed var(--border);
  border-radius: 8px;
  color: var(--text-faint);
  font-size: 11px;
}

.chip-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 8px;
  border: 1px solid color-mix(in srgb, var(--blue) 30%, var(--border));
  border-radius: 999px;
  background: color-mix(in srgb, var(--blue) 7%, var(--bg-card));
  color: var(--blue);
  font-size: 11px;
}

.chip-remove {
  padding: 0 2px;
  border: 0;
  background: transparent;
  color: inherit;
  cursor: pointer;
  font: inherit;
  font-size: 13px;
  line-height: 1;
}

.add-row {
  display: flex;
  gap: 8px;
  margin-top: 10px;
}

.label-picker {
  position: relative;
  flex: 1;
  min-width: 0;
}

.label-search {
  width: 100%;
  min-height: 29px;
  padding: 5px 9px;
  border: 1px solid var(--border);
  border-radius: 7px;
  background: var(--bg-card);
  color: var(--text);
  font: inherit;
  font-size: 12px;
}

.label-search::placeholder {
  color: var(--text-faint);
}

.label-search:focus {
  outline: none;
  border-color: var(--blue);
}

.label-search[data-open="true"] {
  border-color: var(--blue);
}

.label-menu {
  position: absolute;
  top: calc(100% + 5px);
  left: 0;
  right: 0;
  z-index: 30;
  padding: 5px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--bg-card);
  box-shadow: var(--shadow-popover);
}

.label-options {
  display: grid;
  gap: 3px;
  margin-top: 2px;
  overflow-y: auto;
  max-height: 168px;
}

.label-opt {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  padding: 5px 6px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: var(--bg-inset);
  cursor: pointer;
}

.label-opt:hover {
  border-color: var(--border);
}

.label-opt.on {
  border-color: color-mix(in srgb, var(--blue) 32%, var(--border));
  background: color-mix(in srgb, var(--blue) 6%, var(--bg-card));
}

.label-opt input {
  accent-color: var(--blue);
}

.label-opt .label-name {
  overflow: hidden;
  color: var(--text);
  font-family: var(--mono);
  font-size: 11px;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.label-opt .label-count {
  margin-left: auto;
  color: var(--text-faint);
  font-size: 9.5px;
  white-space: nowrap;
}

.label-empty {
  padding: 10px 6px;
  color: var(--text-faint);
  font-size: 10.5px;
  text-align: center;
}

.label-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 4px;
  padding-top: 5px;
  border-top: 1px solid var(--border);
  color: var(--text-faint);
  font-size: 9.5px;
}

.label-foot .label-actions {
  display: flex;
  gap: 6px;
}

.label-foot .btn-link {
  border: 0;
  padding: 0;
  background: none;
  color: var(--blue);
  font: inherit;
  font-size: 10px;
  cursor: pointer;
}

.label-foot .btn-link:hover {
  text-decoration: underline;
}

.rule-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px solid var(--border);
}

.rule-title {
  margin: 0;
  color: var(--text-faint);
  font-size: 10px;
  font-weight: 650;
}

.rule-count {
  margin: 2px 0 0;
  color: var(--text);
  font-family: var(--mono);
  font-size: 13px;
  font-weight: 650;
}

.dirty-hint {
  margin: 0;
  color: var(--orange);
  font-size: 10.5px;
}

.field-help {
  margin: 10px 0 0;
  color: var(--text-faint);
  font-size: 10.5px;
  line-height: 1.6;
}

.badge {
  padding: 0 7px;
  border: 1px solid var(--border);
  border-radius: 999px;
  color: var(--text-faint);
  font-size: 9.5px;
  font-weight: 400;
  white-space: nowrap;
}

.btn {
  padding: 5px 11px;
  border: 1px solid var(--border);
  border-radius: 7px;
  background: var(--bg-card);
  color: var(--text-dim);
  cursor: pointer;
  font: inherit;
  font-size: 11.5px;
  white-space: nowrap;
}

.btn:hover {
  border-color: var(--border-strong);
  color: var(--text);
}

.btn.primary {
  border-color: var(--blue);
  background: var(--blue);
  color: white;
  font-weight: 600;
}

.btn.primary:hover {
  background: var(--blue-deep);
}

.btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
</style>
