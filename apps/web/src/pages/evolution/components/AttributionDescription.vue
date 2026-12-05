<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";

const props = defineProps<{
  text: string;
  caseId: string;
}>();

const expanded = ref(false);
const overflowing = ref(false);
const description = ref<HTMLElement | null>(null);
const textNode = ref<HTMLElement | null>(null);
let resizeObserver: ResizeObserver | null = null;

/** Reveal the expand control only when the clamped text actually overflows. */
function measure(): void {
  const node = textNode.value;
  if (!node || expanded.value) return;
  overflowing.value = node.scrollHeight > node.clientHeight + 1;
}

async function remeasure(): Promise<void> {
  await nextTick();
  measure();
}

function toggle(): void {
  expanded.value = !expanded.value;
  if (!expanded.value) void remeasure();
}

watch(
  () => props.text,
  () => {
    expanded.value = false;
    void remeasure();
  },
);

onMounted(() => {
  measure();
  if (typeof ResizeObserver !== "undefined" && description.value) {
    resizeObserver = new ResizeObserver(() => measure());
    resizeObserver.observe(description.value);
  }
  if (typeof document !== "undefined" && document.fonts) {
    void document.fonts.ready.then(measure);
  }
});

onBeforeUnmount(() => resizeObserver?.disconnect());
</script>

<template>
  <p
    ref="description"
    class="af-desc"
    :class="{ 'is-expanded': expanded }"
    :data-af-desc="caseId"
  >
    <span
      ref="textNode"
      class="af-desc-text"
    >{{ text || "—" }}</span>
    <button
      v-if="overflowing"
      type="button"
      class="af-desc-toggle"
      data-testid="attribution-desc-toggle"
      :aria-expanded="expanded"
      @click="toggle"
    >
      {{ expanded ? "收起" : "展开全文" }}
    </button>
  </p>
</template>

<style scoped>
.af-desc {
  display: flex;
  align-items: flex-end;
  gap: 6px;
  margin: 5px 0 0;
  color: var(--text-dim);
  font-size: 11.5px;
  line-height: 1.6;
}

.af-desc-text {
  flex: 1;
  min-width: 0;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  overflow-wrap: anywhere;
}

.af-desc.is-expanded .af-desc-text {
  display: block;
  overflow: visible;
}

.af-desc-toggle {
  flex-shrink: 0;
  margin: 1px 0 0;
  padding: 0;
  border: 0;
  background: none;
  color: var(--blue);
  font: inherit;
  font-size: 10.5px;
  cursor: pointer;
  white-space: nowrap;
}

.af-desc-toggle:hover {
  text-decoration: underline;
}
</style>
