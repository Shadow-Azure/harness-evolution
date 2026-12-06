<script setup lang="ts">
import type { EvolutionRunDetail } from "@harness/contracts";
import { useQueryClient } from "@tanstack/vue-query";
import { computed, onUnmounted, ref, watch } from "vue";

import { retryEvolutionRun } from "../../../api/evolutionRuns";
import { queryKeys } from "../../../api/queryKeys";
import { formatApiError } from "../../../app/apiError";
import { formatLocalDateTime } from "../runDetail";

const props = defineProps<{
  wid: string;
  run: EvolutionRunDetail;
  /** Workspace managers may retry; read-only members see the cause only. */
  canManage?: boolean;
}>();
const emit = defineEmits<{
  "open-logs": [];
}>();

const queryClient = useQueryClient();
const isRetrying = ref(false);
const retryAccepted = ref(false);
const retryError = ref("");
/** Blocked facts captured when a retry was accepted. */
const retryAcceptedFacts = ref<{ errorAt: string; nextRetryAt: string }>({
  errorAt: "",
  nextRetryAt: "",
});
let retryAcceptedTimer: ReturnType<typeof setTimeout> | null = null;

/** Accepted retries expire on their own so a fast failure never freezes the button. */
const RETRY_ACCEPTED_FALLBACK_MS = 10_000;

const blockedStageLabel = computed(() => {
  switch (props.run.blockedStage ?? props.run.error?.stage) {
    case "patch":
      return "补丁生成（patch）阶段";
    case "push":
      return "推送（push）阶段";
    case "eval":
      return "评测（eval）阶段";
    case "attribution":
      return "归因（attribution）阶段";
    default:
      return "未知阶段";
  }
});

function currentBlockedFacts(): { errorAt: string; nextRetryAt: string } {
  const snapshot = queryClient.getQueryData<EvolutionRunDetail>(
    queryKeys.evolutionRun(props.wid, props.run.runId),
  );
  return {
    errorAt: snapshot?.error?.at ?? "",
    nextRetryAt: snapshot?.nextRetryAt ?? "",
  };
}

function stopRetryAcceptedTimer(): void {
  if (retryAcceptedTimer !== null) {
    clearTimeout(retryAcceptedTimer);
    retryAcceptedTimer = null;
  }
}

function forgetRetryAccepted(): void {
  stopRetryAcceptedTimer();
  retryAccepted.value = false;
}

function markRetryAccepted(): void {
  stopRetryAcceptedTimer();
  retryAcceptedFacts.value = currentBlockedFacts();
  retryAccepted.value = true;
  retryAcceptedTimer = setTimeout(forgetRetryAccepted, RETRY_ACCEPTED_FALLBACK_MS);
}

onUnmounted(stopRetryAcceptedTimer);

watch(
  () => [props.run.status, props.run.error?.at ?? "", props.run.nextRetryAt ?? ""] as const,
  ([status, errorAt, nextRetryAt]) => {
    if (status !== "blocked") {
      forgetRetryAccepted();
      return;
    }
    if (!retryAccepted.value) return;
    const accepted = retryAcceptedFacts.value;
    if (accepted.errorAt !== errorAt || accepted.nextRetryAt !== nextRetryAt) {
      forgetRetryAccepted();
    }
  },
);

function retryErrorMessage(error: unknown): string {
  const code =
    error && typeof error === "object" && "code" in error
      ? String(error.code)
      : "";
  if (code === "RUN_NOT_RETRYABLE") {
    return "运行状态已变化，当前不可重试，请稍后刷新。";
  }
  if (code === "RUN_NOT_FOUND") {
    return "运行不存在或已被删除。";
  }
  return formatApiError(error, "重试请求失败").message;
}

async function retryBlockedRun(): Promise<void> {
  if (isRetrying.value || retryAccepted.value) return;
  isRetrying.value = true;
  retryError.value = "";
  let accepted = false;
  try {
    await retryEvolutionRun(props.wid, props.run.runId);
    accepted = true;
    await queryClient.invalidateQueries({
      queryKey: queryKeys.evolutionRun(props.wid, props.run.runId),
    });
  } catch (caught) {
    if (!accepted) retryError.value = retryErrorMessage(caught);
  } finally {
    isRetrying.value = false;
    if (accepted) markRetryAccepted();
  }
}
</script>

<template>
  <div
    v-if="run.status === 'blocked'"
    class="blocked-banner"
    data-testid="blocked-banner"
    role="alert"
  >
    <span class="blocked-title">运行在{{ blockedStageLabel }}阻塞</span>
    <span>{{ run.error?.message ?? "错误详情暂不可用" }}</span>
    <span class="mono muted">自动重试 {{ run.retryAttempts }} 次</span>
    <span
      v-if="run.nextRetryAt"
      class="retry-copy mono muted"
      data-testid="next-retry-at"
    >等待自动重试 · {{ formatLocalDateTime(run.nextRetryAt) }}</span>
    <span
      v-else-if="run.retryAttempts >= 3"
      class="mono muted"
    >自动重试次数已用尽</span>
    <span
      v-if="run.error"
      class="mono muted"
    >{{ formatLocalDateTime(run.error.at) }}</span>
    <button
      v-if="canManage !== false"
      type="button"
      class="retry-run"
      data-testid="run-retry"
      :disabled="isRetrying || retryAccepted"
      @click="retryBlockedRun"
    >
      {{ isRetrying ? "提交中…" : retryAccepted ? "已提交重试" : "重试" }}
    </button>
    <span
      v-if="retryAccepted"
      class="retry-note"
      data-testid="retry-accepted"
    >重试任务已受理，等待运行推进。</span>
    <span
      v-if="retryError"
      class="retry-error"
      data-testid="retry-error"
    >{{ retryError }}</span>
    <button
      type="button"
      class="log-jump"
      data-testid="open-error-log"
      @click="emit('open-logs')"
    >
      查看执行日志
    </button>
  </div>
  <div
    v-else-if="run.status === 'interrupted'"
    class="interrupted-banner"
    data-testid="interrupted-banner"
    role="status"
  >
    <span class="blocked-title">任务被中断，系统将自动恢复；可查看最后事件</span>
    <span v-if="run.error">{{ run.error.message }}</span>
    <button
      type="button"
      class="log-jump"
      data-testid="open-error-log"
      @click="emit('open-logs')"
    >
      查看执行日志
    </button>
  </div>
  <div
    v-else-if="run.error"
    class="error-banner"
    role="alert"
  >
    <b>{{ run.error.stage }}</b>
    <span>{{ run.error.message }}</span>
    <span class="mono muted">{{ run.error.at }}</span>
    <button
      type="button"
      class="log-jump"
      data-testid="open-error-log"
      @click="emit('open-logs')"
    >
      查看执行日志
    </button>
  </div>
</template>

<style scoped>
.blocked-banner,
.interrupted-banner,
.error-banner {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 11px 14px;
  border-radius: 10px;
  flex-wrap: wrap;
  font-size: 12.5px;
}

.blocked-banner {
  border: 1px solid color-mix(in srgb, var(--orange) 42%, transparent);
  background: color-mix(in srgb, var(--orange) 8%, transparent);
  color: var(--text-dim);
}

.interrupted-banner {
  border: 1px solid color-mix(in srgb, var(--orange) 30%, transparent);
  background: color-mix(in srgb, var(--orange) 6%, transparent);
  color: var(--text-dim);
}

.error-banner {
  border: 1px solid color-mix(in srgb, var(--red) 38%, transparent);
  background: color-mix(in srgb, var(--red) 7%, transparent);
  color: var(--text-dim);
}

.blocked-title {
  color: var(--orange);
  font-weight: 700;
}

.log-jump {
  margin-left: auto;
  padding: 3px 8px;
  border: 1px solid color-mix(in srgb, var(--red) 35%, transparent);
  border-radius: 6px;
  background: var(--bg-card);
  color: var(--red);
  font: inherit;
  font-size: 11px;
  cursor: pointer;
}

.retry-run {
  padding: 3px 12px;
  border: 1px solid color-mix(in srgb, var(--orange) 45%, transparent);
  border-radius: 6px;
  background: color-mix(in srgb, var(--orange) 12%, transparent);
  color: var(--orange);
  font: inherit;
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
}

.retry-run:disabled {
  cursor: wait;
  opacity: 0.6;
}

.retry-note {
  color: var(--green);
  font-size: 11px;
}

.retry-error {
  color: var(--red);
  font-size: 11.5px;
}

.retry-copy {
  margin-left: auto;
  color: var(--text-faint);
  font-size: 11.5px;
}

.mono {
  font-family: var(--mono);
}

.muted {
  color: var(--text-faint);
}

@media (max-width: 560px) {
  .retry-copy {
    width: 100%;
    margin-left: 0;
  }
}
</style>
