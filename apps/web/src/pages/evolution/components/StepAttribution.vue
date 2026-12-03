<script setup lang="ts">
import type {
  AttributionJobView,
  ReviewWrite,
  EvolutionRunCard,
  EvolutionStepAttribution,
  StepAttributionRow,
} from "@harness/contracts";
import { ElMessage } from "element-plus/es/components/message/index";
import { computed, ref } from "vue";
import { useQueryClient } from "@tanstack/vue-query";
import AttributionFeedback from "../../../components/bad-cases/AttributionFeedback.vue";
import { updateReview } from "../../../api/attributionFeedback";
import { queryKeys } from "../../../api/queryKeys";

import { formatApiError } from "../../../app/apiError";
import { useAttributionJobs } from "../../../composables/useAttributionJobs";
import { attributionCategory } from "../../../utils/attributionCategory";
import { badCaseDeepLink } from "../../../utils/badCaseId";

const props = defineProps<{
  canWrite?: boolean;
  step: EvolutionStepAttribution;
  run: EvolutionRunCard;
  wid: string;
}>();

const operationError = ref("");
const attributionJobs = useAttributionJobs(
  () => props.wid,
  () => props.run.runId,
);
const latestJob = computed(() => attributionJobs.jobs.data.value?.items[0] ?? null);
const canWrite = computed(() => props.canWrite && props.run.controlState === "running");
const mutating = computed(
  () =>
    attributionJobs.start.isPending.value === true ||
    attributionJobs.retry.isPending.value === true ||
    attributionJobs.cancel.isPending.value === true,
);

const query = useQueryClient();
const savingReview = ref(false);
const review = computed(() => props.step.payload.review);
const canAdjust = computed(() => canWrite.value && review.value?.phase === "review");
async function changeInputs(action: ReviewWrite["action"], revision?: string) {
  if (!canAdjust.value || !review.value || savingReview.value) return;
  operationError.value = "";
  savingReview.value = true;
  try {
    await updateReview(props.wid, props.run.runId, { action, version: review.value.version, reportRevision: revision });
    ElMessage.success(action === "restore" ? "已恢复到本次聚类" : "已确认本次聚类名单");
  } catch (error) {
    operationError.value = formatApiError(error, "复核名单更新失败").message;
  } finally {
    await query.invalidateQueries({ queryKey: queryKeys.evolutionRuns(props.wid) });
    savingReview.value = false;
  }
}

const summary = computed(() => props.step.payload.summary);
const evolutionObjectLabel = computed(
  () => props.run.evolutionObjectName ?? props.run.target.name,
);
const targetLabel = computed(
  () => `${evolutionObjectLabel.value}@${props.run.target.version}`,
);
const evidenceSkipped = computed(
  () => latestJob.value?.observation.evidenceSkipped ?? 0,
);
const skipReasonSummary = computed(() => {
  const buckets = Object.entries(
    latestJob.value?.observation.evidenceSkipReasons ?? {},
  ).filter(([, count]) => count > 0);
  if (!buckets.length) return "取证不可用";
  return buckets
    .sort((a, b) => b[1] - a[1])
    .map(([reason, count]) => `${evidenceSkipReasonLabel(reason)} ${count}`)
    .join(" · ");
});

function evidenceSkipReasonLabel(reason: string): string {
  const labels: Record<string, string> = {
    SESSION_TREE_UNAVAILABLE: "Session 树缺失",
    PAYLOAD_LOCATOR_UNRESOLVED: "轨迹定位符无效",
    UPSTREAM_NOT_AVAILABLE: "上游不可用",
    UPSTREAM_INVALID_RESPONSE: "上游响应非法",
    SESSION_QUERY_UNAVAILABLE: "Session 查询不可用",
    SESSION_SOURCE_REQUEST_FAILED: "上游请求失败",
    SESSION_SOURCE_TIMEOUT: "上游超时",
  };
  return labels[reason] ?? "取证不可用";
}

function categoryLabel({ category, conclusion }: StepAttributionRow): string {
  if (conclusion === "inconclusive") return "证据不足";
  if (conclusion === "non_target" || (!conclusion && !category)) return "非该对象问题";
  return attributionCategory(category);
}

function categoryClass({ category, conclusion }: StepAttributionRow): string {
  if (conclusion === "inconclusive") return "type-inconclusive";
  if (conclusion === "non_target") return "type-non-target";
  return category ? `type-${category}` : "type-non-target";
}

function sourceLabel(source: StepAttributionRow["source"]): string {
  return source === "cached" ? "缓存" : "新增";
}

function confidenceLabel(value: number | null): string {
  return value === null ? "—" : `${(value * 100).toFixed(0)}%`;
}

function statusLabel(status: AttributionJobView["status"]): string {
  const labels: Record<AttributionJobView["status"], string> = {
    queued: "排队中",
    running: "执行中",
    completed: "已完成",
    failed: "失败",
    interrupted: "已中断",
    cancelled: "已取消",
  };
  return labels[status];
}

async function startJob(): Promise<void> {
  operationError.value = "";
  try {
    await attributionJobs.start.mutateAsync();
    ElMessage.success("归因任务已进入队列");
  } catch (error) {
    operationError.value = formatApiError(error, "启动归因任务失败").message;
  }
}

async function retryJob(jobId: string): Promise<void> {
  operationError.value = "";
  try {
    await attributionJobs.retry.mutateAsync(jobId);
    ElMessage.success("归因任务已重新排队");
  } catch (error) {
    operationError.value = formatApiError(error, "重试归因任务失败").message;
  }
}

async function cancelJob(jobId: string): Promise<void> {
  operationError.value = "";
  try {
    await attributionJobs.cancel.mutateAsync(jobId);
    ElMessage.success("归因任务已取消");
  } catch (error) {
    operationError.value = formatApiError(error, "取消归因任务失败").message;
  }
}
</script>

<template>
  <article class="card panel">
    <h3 class="sec-title">
      第 4 步 · 对象归因
      <span class="sub">每条结论只作用于 {{ targetLabel }}</span>
    </h3>
    <div class="wz-stats">
      <span class="st"><b>{{ summary.potential }}</b><span>潜在 bad case</span></span>
      <span class="st"><b>{{ step.payload.rows.length }}</b><span>已出报告</span></span>
      <span class="st"><b>{{ summary.reused }}</b><span>复用缓存</span></span>
      <span class="st accent"><b>{{ summary.fresh }}</b><span>本次新增</span></span>
      <span class="st"><b>{{ summary.nonTarget }}</b><span>非该对象问题</span></span>
      <span
        v-if="evidenceSkipped"
        class="st warn"
        data-testid="attribution-skipped-count"
      ><b>{{ evidenceSkipped }}</b><span>跳过 · 取证不可用</span></span>
    </div>
    <div
      v-if="evidenceSkipped"
      class="skip-banner"
      data-testid="attribution-skip-banner"
      role="status"
    >
      <span
        class="skip-mark"
        aria-hidden="true"
      >!</span>
      <div class="skip-copy">
        <b>本次跳过 {{ evidenceSkipped }} 个 bad case 的归因</b>
        <p>
          取证不可用（{{ skipReasonSummary }}），未生成归因报告，也不会进入聚类；批次会继续处理其余 case，跳过项在轨迹恢复后的重试中重新尝试。
        </p>
      </div>
    </div>
    <section
      v-if="latestJob"
      class="runtime-panel"
      data-testid="attribution-job-runtime"
    >
      <div class="runtime-head">
        <div>
          <b>{{ statusLabel(latestJob.status) }}</b>
          <span> · 第 {{ latestJob.attempt }}/{{ latestJob.maxAttempts }} 次</span>
          <span> · {{ latestJob.observation.executor }}</span>
          <span v-if="latestJob.observation.skillRevision"> · {{ latestJob.observation.skillRevision }}</span>
        </div>
        <div
          v-if="canWrite && (!review || review.phase === 'preparing')"
          class="runtime-actions"
        >
          <button
            v-if="latestJob.status === 'queued' || latestJob.status === 'running'"
            type="button"
            class="btn subtle"
            :disabled="mutating"
            @click="cancelJob(latestJob.jobId)"
          >
            取消
          </button>
          <button
            v-else-if="latestJob.status === 'failed' || latestJob.status === 'interrupted' || latestJob.status === 'cancelled'"
            type="button"
            class="btn primary"
            :disabled="mutating || latestJob.attempt >= latestJob.maxAttempts"
            @click="retryJob(latestJob.jobId)"
          >
            重试未完成项
          </button>
        </div>
      </div>
      <div class="progress-track">
        <span :style="{ width: `${Math.round(latestJob.progress * 100)}%` }" />
      </div>
      <div class="runtime-metrics">
        <span>完成 {{ latestJob.observation.completed }}/{{ latestJob.observation.total }}</span>
        <span>缓存 {{ latestJob.observation.reused }}</span>
        <span>失败 {{ latestJob.observation.failed }}</span>
        <span>P95 {{ latestJob.observation.p95LatencyMs.toFixed(0) }}ms</span>
        <span>Token {{ latestJob.observation.tokenCount ?? "—" }}</span>
        <span>证据覆盖 {{ (latestJob.observation.evidenceCoverageRate * 100).toFixed(0) }}%</span>
        <span>warning {{ latestJob.observation.warningCount }}</span>
        <span>上下文 {{ latestJob.observation.contextHash?.slice(0, 12) ?? "—" }}</span>
      </div>
      <p
        v-if="latestJob.error"
        class="runtime-error"
      >
        {{ latestJob.error }}
      </p>
    </section>
    <p
      v-if="attributionJobs.jobs.isError.value"
      class="runtime-error"
      role="alert"
    >
      归因任务进度读取失败，正在重试。
    </p>
    <div
      v-else-if="canWrite && attributionJobs.jobs.isSuccess.value && !latestJob && run.status === 'blocked' && step.status === 'active'"
      class="runtime-empty"
    >
      <span>当前没有归因执行记录。</span>
      <button
        type="button"
        class="btn primary"
        :disabled="mutating"
        @click="startJob"
      >
        启动归因
      </button>
    </div>
    <p
      v-if="operationError"
      class="runtime-error"
      role="alert"
    >
      {{ operationError }}
    </p>
    <section
      v-if="review"
      class="review-bar"
    >
      <div><b>聚类前人工复核</b><span> · {{ review.phase === "review" ? "待确认" : review.phase === "preparing" ? "等待归因完成" : "名单已锁定" }}</span></div>
      <div>
        <span>{{ review.included }} 条参与 · {{ review.excluded }} 条已移出</span>
        <button
          v-if="canAdjust"
          type="button"
          class="btn primary"
          :disabled="savingReview"
          @click="changeInputs('confirm')"
        >
          {{ review.included ? "确认并开始聚类" : "确认结束本次运行" }}
        </button>
      </div>
    </section>
    <div
      v-if="step.payload.rows.length"
      class="table-scroll"
    >
      <table class="rep">
        <thead>
          <tr>
            <th>来源 bad case</th>
            <th>进化对象 · 成员</th>
            <th>归因报告 ID</th>
            <th>分类</th>
            <th>问题现象 / 描述</th>
            <th>结果来源</th>
            <th>置信度</th>
            <th>本次聚类</th>
            <th>我的反馈</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="row in step.payload.rows"
            :key="row.badCaseId + row.attributionId"
          >
            <td
              class="id mono"
              :title="row.badCaseId"
            >
              <a
                :href="badCaseDeepLink(wid, row.sessionId, row.badCaseId, 'desc')"
                :title="row.badCaseId"
                :aria-label="`来源问题 ${row.badCaseId}，在新窗口打开问题描述`"
                rel="noopener noreferrer"
                target="_blank"
              >{{ row.badCaseId }}</a>
            </td>
            <td class="evo-member">
              <span class="evo-object">{{ evolutionObjectLabel }}</span> ·
              <span class="evo-name">{{ row.memberName ?? "—" }}</span>
            </td>
            <td
              class="report-id mono"
              :title="row.attributionId"
            >
              <a
                :href="
                  badCaseDeepLink(
                    wid,
                    row.sessionId,
                    row.badCaseId,
                    'attr',
                    row.attributionId,
                    row.reportRevision,
                  )
                "
                :aria-label="`归因报告 ${row.attributionId}，在新窗口打开归因分析`"
                rel="noopener noreferrer"
                target="_blank"
                title="归因报告 ID · 打开归因分析"
              >{{ row.attributionId }}</a>
            </td>
            <td>
              <span
                class="type-chip"
                :class="categoryClass(row)"
              >{{ categoryLabel(row) }}</span>
            </td>
            <td class="desc">
              {{ row.description }}
            </td>
            <td>
              <span
                class="source-chip"
                :class="row.source"
              >{{ sourceLabel(row.source) }}</span>
            </td>
            <td class="mono">
              {{ confidenceLabel(row.confidence) }}
            </td>
            <td class="membership">
              {{ row.excluded ? "已移出" : row.conclusion === "attributed" || (!row.conclusion && row.category) ? "参与" : "不参与" }}
              <button
                v-if="row.excluded && canAdjust && row.reportRevision"
                type="button"
                class="restore"
                :disabled="savingReview"
                @click="changeInputs('restore', row.reportRevision)"
              >
                恢复
              </button>
            </td>
            <td>
              <AttributionFeedback
                v-if="row.reportRevision"
                :key="row.reportRevision"
                :wid="wid"
                :run-id="run.runId"
                :case-id="row.badCaseId"
                :report-id="row.attributionId"
                :revision="row.reportRevision"
                :target="run.evolutionObjectName || row.objectName || run.target.name"
                :member="row.memberId ? row.memberName : null"
                :target-version="row.objectVersion || run.target.version"
                :title="row.description"
                :skill="row.skillKey"
                :mine="row.feedback"
                :review="review"
                :attributed="row.conclusion === 'attributed'"
                :excluded="row.excluded"
                :can-adjust="canAdjust"
              />
              <span v-else>—</span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <p
      v-else
      class="waiting"
    >
      {{ summary.potential ? "当前还没有归因报告" : "没有需要归因的潜在 bad case" }}
    </p>
  </article>
</template>

<style scoped>
.review-bar {display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;border:1px solid var(--border);border-radius:8px;padding:10px;margin:12px 0;background:var(--bg-inset);font-size:12px}
.review-bar span {color:var(--text-dim)} .review-bar button {margin-left:8px}
.membership {white-space:nowrap}.restore {border:0;background:transparent;color:var(--blue);cursor:pointer}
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

.evo-member {
  white-space: nowrap;
}

.evo-object {
  color: var(--text);
  font-weight: 600;
}

.evo-name {
  color: var(--cyan);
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

.st.warn b {
  color: var(--orange);
}

.skip-banner {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  margin: 0 0 12px;
  padding: 10px 12px;
  border: 1px solid color-mix(in srgb, var(--orange) 35%, transparent);
  border-radius: 9px;
  background: color-mix(in srgb, var(--orange) 6%, var(--bg-card));
}

.skip-mark {
  flex-shrink: 0;
  display: grid;
  place-items: center;
  width: 18px;
  height: 18px;
  margin-top: 1px;
  border-radius: 50%;
  background: var(--orange);
  color: var(--bg-card);
  font: 700 11px/1 var(--mono);
}

.skip-copy b {
  display: block;
  color: var(--text);
  font-size: 12px;
}

.skip-copy p {
  margin: 2px 0 0;
  color: var(--text-dim);
  font-size: 11px;
  line-height: 1.6;
}

.runtime-panel,
.runtime-empty {
  margin-bottom: 12px;
  padding: 10px 12px;
  border: 1px solid var(--border);
  border-radius: 9px;
  background: var(--bg-inset);
}

.runtime-head,
.runtime-empty {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  color: var(--text-faint);
  font-size: 11.5px;
}

.runtime-head b {
  color: var(--text);
}

.runtime-actions {
  display: flex;
  gap: 6px;
}

.btn {
  padding: 5px 10px;
  border: 1px solid var(--border);
  border-radius: 7px;
  background: var(--bg-card);
  color: var(--text);
  cursor: pointer;
  font-size: 11px;
}

.btn.primary {
  border-color: var(--blue);
  background: var(--blue);
  color: var(--bg-card);
}

.btn:disabled {
  cursor: not-allowed;
  opacity: 0.55;
}

.progress-track {
  height: 5px;
  margin: 9px 0;
  overflow: hidden;
  border-radius: 999px;
  background: var(--border);
}

.progress-track span {
  display: block;
  height: 100%;
  border-radius: inherit;
  background: var(--blue);
  transition: width 180ms ease;
}

.runtime-metrics {
  display: flex;
  gap: 12px;
  flex-wrap: wrap;
  color: var(--text-faint);
  font-family: var(--mono);
  font-size: 10.5px;
}

.runtime-error {
  margin: 8px 0 0;
  color: var(--red);
  font-size: 11px;
}

.table-scroll {
  overflow-x: auto;
}

table.rep {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

table.rep th,
table.rep td {
  padding: 7px 9px;
  border-bottom: 1px solid var(--border);
  text-align: left;
  vertical-align: top;
}

table.rep th {
  color: var(--text-faint);
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
}

table.rep tr:last-child td {
  border-bottom: 0;
}

.id {
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.report-id {
  white-space: nowrap;
}

.id a {
  display: inline-block;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  vertical-align: bottom;
}

.id a,
.report-id a {
  color: var(--blue);
  font-family: var(--mono);
  text-decoration: none;
  border-bottom: 1px dashed color-mix(in srgb, var(--blue) 45%, transparent);
}

.id a:hover,
.report-id a:hover {
  border-bottom-style: solid;
  text-decoration: none;
}

.id a:focus-visible,
.report-id a:focus-visible {
  border-radius: 2px;
  outline: 2px solid var(--blue);
  outline-offset: 1px;
}

.desc {
  max-width: 320px;
}

.type-chip,
.source-chip {
  display: inline-block;
  padding: 1px 8px;
  border: 1px solid var(--border);
  border-radius: 999px;
  font-size: 10.5px;
  white-space: nowrap;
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

.type-inconclusive {
  color: var(--text-dim);
}

.type-non-target {
  color: var(--orange);
}

.source-chip.cached {
  border-color: color-mix(in srgb, var(--text-faint) 28%, transparent);
  color: var(--text-dim);
}

.source-chip.fresh {
  border-color: color-mix(in srgb, var(--green) 32%, transparent);
  background: color-mix(in srgb, var(--green) 7%, transparent);
  color: var(--green);
}

.mono {
  font-family: var(--mono);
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
