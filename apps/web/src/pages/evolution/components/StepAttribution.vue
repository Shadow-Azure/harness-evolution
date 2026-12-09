<script setup lang="ts">
import type {
  AttributionCaseFailure,
  AttributionJobView,
  ReviewWrite,
  EvolutionRunCard,
  EvolutionRunDetail,
  EvolutionStepAttribution,
  StepAttributionRow,
} from "@harness/contracts";
import { ElMessage } from "element-plus/es/components/message/index";
import { computed, ref } from "vue";
import { useQueryClient } from "@tanstack/vue-query";
import AttributionFeedback from "../../../components/bad-cases/AttributionFeedback.vue";
import AttributionDescription from "./AttributionDescription.vue";
import { updateReview } from "../../../api/attributionFeedback";
import { queryKeys } from "../../../api/queryKeys";

import { formatApiError } from "../../../app/apiError";
import { useAttributionJobs } from "../../../composables/useAttributionJobs";
import { attributionCategory } from "../../../utils/attributionCategory";
import {
  attributionFailureDetail,
  attributionFailureDuration,
  attributionFailureMemberNames,
  attributionFailureReasonLabel,
  attributionFailureTime,
} from "../../../utils/attributionFailure";
import { badCaseDeepLink } from "../../../utils/badCaseId";
import { runTargets } from "../runDetail";

type AttributionRun = EvolutionRunCard & {
  attributionSkill?: EvolutionRunDetail["attributionSkill"];
};

type EvidenceSkip = NonNullable<
  AttributionJobView["observation"]["evidenceSkips"]
>[number];

const props = defineProps<{
  canWrite?: boolean;
  step: EvolutionStepAttribution;
  run: AttributionRun;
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
const members = computed(() => runTargets(props.run));
const multiMember = computed(() => members.value.length > 1);
const evolutionObjectLabel = computed(
  () => props.run.evolutionObjectName ?? props.run.target.name,
);
const targetLabel = computed(
  () => `${evolutionObjectLabel.value}@${props.run.target.version}`,
);
const reportRows = computed(
  () =>
    props.step.payload.rows.filter(
      (row) => row.attributionId !== null && row.attributionId !== "",
    ),
);
const reportCount = computed(() => reportRows.value.length);
const failedCases = computed<AttributionCaseFailure[]>(
  () => summary.value.failedCases ?? [],
);
const failedRowCount = computed(
  () => props.step.payload.rows.filter((row) => isFailedRow(row)).length,
);
const failedCount = computed(() =>
  Math.max(
    summary.value.failed ?? 0,
    failedCases.value.length,
    failedRowCount.value,
  ),
);
const canRetryFailedCases = computed(
  () =>
    failedCount.value > 0 &&
    latestJob.value !== null &&
    canWrite.value &&
    props.step.status === "active" &&
    latestJob.value.status !== "queued" &&
    latestJob.value.status !== "running",
);

function isFailedRow(row: StepAttributionRow): boolean {
  return row.source === "failed" || row.conclusion === "failed";
}

function failureMemberLabel(row: StepAttributionRow): string {
  return attributionFailureMemberNames(
    row.failure,
    row.memberName ?? row.objectName ?? row.caseObjectName,
  ).join(" · ");
}

function failureTimeRange(failure: AttributionCaseFailure | null | undefined): string {
  return `${attributionFailureTime(failure?.startedAt)} → ${attributionFailureTime(
    failure?.finishedAt,
  )}（${attributionFailureDuration(failure?.durationMs ?? 0)}）`;
}

const jointRows = computed(() => props.step.payload.rows.filter((row) => row.joint));
const jointCaseCount = computed(
  () => summary.value.jointCases || jointRows.value.length,
);
const multiObjectCaseCount = computed(
  () =>
    summary.value.multiObjectCases ||
    jointRows.value.filter((row) => (row.findings?.length ?? 0) > 1).length,
);
const unattributedCaseCount = computed(
  () =>
    summary.value.unattributedCases ||
    jointRows.value.filter((row) => row.outcome === "unattributed").length,
);

function findingLabel(finding: NonNullable<StepAttributionRow["findings"]>[number]): string {
  return finding.memberName || finding.objectName;
}

function findingRoleLabel(finding: NonNullable<StepAttributionRow["findings"]>[number]): string {
  if (finding.role === "primary") return "主因";
  if (finding.role === "contributing") return "次因";
  return "非目标";
}

function jointClusteredCount(row: StepAttributionRow): number {
  return (row.findings ?? []).filter(
    (finding) => finding.memberId && finding.conclusion === "attributed",
  ).length;
}

/** One bad case with every member report that points at it, in row order. */
interface AttributionCaseGroup {
  badCaseId: string;
  rows: StepAttributionRow[];
}

const caseGroups = computed<AttributionCaseGroup[]>(() => {
  const groups: AttributionCaseGroup[] = [];
  const byCase = new Map<string, AttributionCaseGroup>();
  for (const row of props.step.payload.rows) {
    let group = byCase.get(row.badCaseId);
    if (!group) {
      group = { badCaseId: row.badCaseId, rows: [] };
      byCase.set(row.badCaseId, group);
      groups.push(group);
    }
    group.rows.push(row);
  }
  return groups;
});
/** The frozen review revision is the first report row of each case group. */
const frozenRevisionByCase = computed(() => {
  const revisions = new Map<string, string>();
  for (const group of caseGroups.value) {
    const revision = group.rows.find((row) => row.reportRevision)?.reportRevision;
    if (revision) revisions.set(group.badCaseId, revision);
  }
  return revisions;
});

/** Count only real reports; a failed member row is not a report. */
function groupReportCount(group: AttributionCaseGroup): number {
  return group.rows.filter((row) => Boolean(row.attributionId)).length;
}

function groupFailureCount(group: AttributionCaseGroup): number {
  return group.rows.filter((row) => isFailedRow(row)).length;
}

/** One case keeps one header even when every row is a failure or a skip. */
function groupCaseRow(group: AttributionCaseGroup): StepAttributionRow {
  return group.rows[0] as StepAttributionRow;
}

function groupCaseObject(group: AttributionCaseGroup): string {
  return (
    group.rows.find((row) => row.caseObjectName)?.caseObjectName ??
    evolutionObjectLabel.value
  );
}

/** Label the first metadata item by the attribution target of that row. */
function attributionScopeLabel(row: StepAttributionRow): string {
  if (row.joint) return "归因结论";
  if (row.objectLevel) return "归因对象";
  return "归因成员";
}

function rowDescription(row: StepAttributionRow): string {
  if (row.joint) return row.caseSummary || row.description || "—";
  return row.description || row.caseSummary || "—";
}

/** Only the frozen row can restore a case; secondary reports follow the case. */
function canRestoreRow(row: StepAttributionRow): boolean {
  return Boolean(
    row.excluded &&
      canAdjust.value &&
      row.reportRevision &&
      row.reportRevision === frozenRevisionByCase.value.get(row.badCaseId),
  );
}

const objectLevelRows = computed(
  () => props.step.payload.rows.filter((row) => row.objectLevel),
);
const objectLevelTotal = computed(
  () => summary.value.objectLevel || objectLevelRows.value.length,
);
const objectLevelAttributed = computed(
  () =>
    summary.value.objectLevelAttributed ||
    objectLevelRows.value.filter(
      (row) => row.attributionId !== null && row.attributionId !== "",
    ).length,
);
const objectLevelSkippedTotal = computed(() =>
  Math.max(0, objectLevelTotal.value - objectLevelAttributed.value),
);
const skillLabel = computed(() => {
  const snapshot = props.run.attributionSkill;
  if (snapshot) return `${snapshot.key}@r${snapshot.revision}`;
  const fromJob = latestJob.value?.observation.skillRevision;
  if (fromJob) return fromJob;
  return props.step.payload.rows.find((row) => row.skillKey)?.skillKey ?? "—";
});

/** One row of the attribution-member distribution above the table. */
interface AttributionMemberBucket {
  key: string;
  label: string;
  objectLevel: boolean;
  unattributed?: boolean;
  reports: number;
  candidates: number;
}

const memberDistribution = computed<AttributionMemberBucket[]>(() => {
  const reportCounts = new Map<string, number>();
  const candidateCases = new Map<string, Set<string>>();
  const objectLevelCases = new Set<string>();
  const unattributedCases = new Set<string>();
  let objectLevelReports = 0;
  for (const row of props.step.payload.rows) {
    if (row.joint) {
      const findings = row.findings ?? [];
      if (!findings.length) {
        unattributedCases.add(row.badCaseId);
        continue;
      }
      for (const finding of findings) {
        const name = finding.memberName || finding.objectName;
        const cases = candidateCases.get(name) ?? new Set<string>();
        cases.add(row.badCaseId);
        candidateCases.set(name, cases);
        if (finding.memberId && finding.conclusion === "attributed") {
          reportCounts.set(name, (reportCounts.get(name) ?? 0) + 1);
        }
      }
      continue;
    }
    if (row.objectLevel) {
      objectLevelCases.add(row.badCaseId);
      if (row.attributionId) objectLevelReports += 1;
      continue;
    }
    if (!row.memberName) continue;
    const cases = candidateCases.get(row.memberName) ?? new Set<string>();
    cases.add(row.badCaseId);
    candidateCases.set(row.memberName, cases);
    if (row.attributionId) {
      reportCounts.set(
        row.memberName,
        (reportCounts.get(row.memberName) ?? 0) + 1,
      );
    }
  }
  const buckets: AttributionMemberBucket[] = members.value.map((member) => ({
    key: `member:${member.name}`,
    label: member.name,
    objectLevel: false,
    reports: reportCounts.get(member.name) ?? 0,
    candidates: candidateCases.get(member.name)?.size ?? 0,
  }));
  for (const [name, cases] of candidateCases) {
    if (buckets.some((bucket) => bucket.label === name)) continue;
    buckets.push({
      key: `member:${name}`,
      label: name,
      objectLevel: false,
      reports: reportCounts.get(name) ?? 0,
      candidates: cases.size,
    });
  }
  if (objectLevelCases.size > 0) {
    buckets.push({
      key: "object-level",
      label: "对象级",
      objectLevel: true,
      reports: objectLevelReports,
      candidates: objectLevelCases.size,
    });
  }
  if (unattributedCases.size > 0) {
    buckets.push({
      key: "unattributed",
      label: "未归因到成员",
      objectLevel: false,
      unattributed: true,
      reports: 0,
      candidates: unattributedCases.size,
    });
  }
  return buckets;
});

const evidenceSkipped = computed(
  () => latestJob.value?.observation.evidenceSkipped ?? 0,
);
const evidenceSkipReasons = computed(
  () => latestJob.value?.observation.evidenceSkipReasons ?? {},
);
const objectLevelUnattributed = computed(
  () => evidenceSkipReasons.value.OBJECT_LEVEL_UNATTRIBUTED ?? 0,
);
const objectLevelFailed = computed(
  () => evidenceSkipReasons.value.OBJECT_LEVEL_ATTRIBUTION_FAILED ?? 0,
);
const objectLevelSkipped = computed(
  () => objectLevelUnattributed.value + objectLevelFailed.value,
);
const jobObjectLevelAttributed = computed(
  () => latestJob.value?.observation.objectLevelAttributed ?? 0,
);

/**
 * Joint-caliber metrics of the latest job, or null when the job payload predates them.
 *
 * A result persisted before the report-unit keys (introduced by issue 829) has no `jointCases`/
 * `unattributedCases`; the API restores those counters as zeros, which is
 * indistinguishable from real zeros, so an absent key or an all-zero
 * report-unit/joint block both count as "no joint caliber" and the run panel
 * hides the two metrics instead of showing a misleading 联合归因 0 / 未归因 0.
 */
type JobJointObservation = Partial<
  Pick<
    AttributionJobView["observation"],
    "reports" | "memberReports" | "jointCases" | "multiObjectCases" | "unattributedCases"
  >
>;
const jobJointMetrics = computed<{
  jointCases: number;
  unattributedCases: number;
} | null>(() => {
  const observation = latestJob.value?.observation as JobJointObservation | undefined;
  if (!observation) return null;
  const { reports = 0, memberReports = 0, multiObjectCases = 0 } = observation;
  const { jointCases, unattributedCases } = observation;
  if (typeof jointCases !== "number" || typeof unattributedCases !== "number") {
    return null;
  }
  if (reports + memberReports + jointCases + multiObjectCases + unattributedCases === 0) {
    return null;
  }
  return { jointCases, unattributedCases };
});
const OBJECT_LEVEL_FAILED_DETAIL_LIMIT = 5;
const SKIP_DETAIL_PREVIEW_LIMIT = 160;
const objectLevelFailedSkips = computed(() =>
  (latestJob.value?.observation.evidenceSkips ?? []).filter(
    (skip) => skip.reason === "OBJECT_LEVEL_ATTRIBUTION_FAILED",
  ),
);
const objectLevelFailedDetails = computed(() =>
  objectLevelFailedSkips.value.slice(0, OBJECT_LEVEL_FAILED_DETAIL_LIMIT),
);
const objectLevelFailedOmitted = computed(() =>
  Math.max(
    0,
    objectLevelFailed.value - objectLevelFailedDetails.value.length,
  ),
);
function sanitizedSkipDetail(skip: EvidenceSkip): string {
  return (skip.detail ?? "").replace(/\s+/g, " ").trim();
}
function skipDetailPreview(skip: EvidenceSkip): string {
  const detail = sanitizedSkipDetail(skip);
  if (!detail) return "未提供详情";
  return detail.length > SKIP_DETAIL_PREVIEW_LIMIT
    ? `${detail.slice(0, SKIP_DETAIL_PREVIEW_LIMIT)}…`
    : detail;
}
const evidenceUnavailableSkipped = computed(() =>
  Math.max(0, evidenceSkipped.value - objectLevelSkipped.value),
);
const evidenceReasonSummary = computed(() => {
  const buckets = Object.entries(evidenceSkipReasons.value)
    .filter(
      ([reason, count]) =>
        count > 0 &&
        reason !== "OBJECT_LEVEL_UNATTRIBUTED" &&
        reason !== "OBJECT_LEVEL_ATTRIBUTION_FAILED",
    )
    .sort((a, b) => b[1] - a[1]);
  if (!buckets.length) return "取证不可用";
  return buckets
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
    OBJECT_LEVEL_UNATTRIBUTED: "对象级未归因",
    OBJECT_LEVEL_ATTRIBUTION_FAILED: "对象级报告失败",
  };
  return labels[reason] ?? "取证不可用";
}

function categoryLabel(row: StepAttributionRow): string {
  const { category, conclusion, objectLevel, source, failure } = row;
  if (source === "failed" || conclusion === "failed") {
    return `归因失败 · ${attributionFailureReasonLabel(failure?.reason)}`;
  }
  if (objectLevel) {
    if (source === "skipped") return "对象级 · 未归因";
    if (conclusion === "inconclusive") return "对象级 · 证据不足";
    if (conclusion === "non_target" || (!conclusion && !category)) return "对象级 · 非该对象问题";
    return `对象级 · ${attributionCategory(category)}`;
  }
  if (source === "skipped") return "跳过";
  if (conclusion === "inconclusive") return "证据不足";
  if (conclusion === "non_target" || (!conclusion && !category)) return "非该对象问题";
  return attributionCategory(category);
}

function categoryClass(row: StepAttributionRow): string {
  const { category, conclusion, objectLevel, source } = row;
  if (source === "failed" || conclusion === "failed") return "type-failed";
  if (objectLevel) return "type-object-level";
  if (source === "skipped") return "type-skipped";
  if (conclusion === "inconclusive") return "type-inconclusive";
  if (conclusion === "non_target") return "type-non-target";
  return category ? `type-${category}` : "type-non-target";
}

function sourceLabel(source: StepAttributionRow["source"]): string {
  if (source === "cached") return "缓存";
  if (source === "skipped") return "跳过";
  if (source === "failed") return "失败";
  return "新增";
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
    await Promise.all([
      query.invalidateQueries({
        queryKey: queryKeys.evolutionRun(props.wid, props.run.runId),
      }),
      query.invalidateQueries({
        queryKey: queryKeys.evolutionRunStep(
          props.wid,
          props.run.runId,
          "attribution",
        ),
      }),
    ]);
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
      <span
        class="sub"
        data-testid="attribution-subtitle"
      >
        <template v-if="multiMember">
          本 run 含 {{ members.length }} 个成员：
          <span
            v-for="member in members"
            :key="member.name"
            class="member-chip"
          >{{ member.name }}</span>
          · {{ run.target.version }} · 联合归因 {{ jointCaseCount }} 条 · Skill {{ skillLabel }}
        </template>
        <template v-else>
          每条结论只作用于 {{ targetLabel }}
        </template>
      </span>
    </h3>
    <div class="wz-stats">
      <span class="st"><b>{{ summary.potential }}</b><span>潜在 bad case</span></span>
      <span
        class="st"
        title="本次归因的结果行数，一个 case 可由多个成员各产出一份报告。"
      ><b>{{ summary.reports }}</b><span>归因报告</span></span>
      <span
        class="st"
        title="产出一份以上成员报告的 case 数。"
      ><b>{{ summary.multiMemberCases }}</b><span>多成员 case</span></span>
      <span
        class="st"
        title="按 case 做整对象联合归因的条数。"
      ><b>{{ jointCaseCount }}</b><span>联合归因</span></span>
      <span
        class="st"
        title="联合归因中落到两个及以上成员的 case 数。"
      ><b>{{ multiObjectCaseCount }}</b><span>多对象 case</span></span>
      <span
        class="st"
        title="联合分析后证据无法归因到任何成员的 case 数；不进入聚类。"
      ><b>{{ unattributedCaseCount }}</b><span>未归因到成员</span></span>
      <span class="st accent"><b>{{ reportCount }}</b><span>已出报告</span></span>
      <span
        class="st"
        title="对象级输入中以对象级报告落库的条数；解析到成员的报告计入归因成员分布。"
      ><b>{{ objectLevelAttributed }}</b><span>对象级已归因</span></span>
      <span
        class="st"
        title="对象级输入中没有归因报告的条数，含报告失败/超时与历史未定位。"
      ><b>{{ objectLevelSkippedTotal }}</b><span>对象级未归因/失败</span></span>
      <span class="st"><b>{{ summary.reused }}</b><span>复用缓存</span></span>
      <span class="st"><b>{{ summary.fresh }}</b><span>本次新增</span></span>
      <span class="st"><b>{{ summary.nonTarget }}</b><span>非该对象问题</span></span>
      <span
        class="st"
        :class="{ 'attr-failed': failedCount > 0 }"
        data-testid="attribution-failed-count"
        title="本次有 durable 失败标注的 case 数；失败 case 不写伪造报告，也不进入聚类。"
      ><b>{{ failedCount }}</b><span>归因失败</span></span>
      <span
        v-if="evidenceUnavailableSkipped"
        class="st warn"
        data-testid="attribution-skipped-count"
      ><b>{{ evidenceUnavailableSkipped }}</b><span>跳过 · 取证不可用</span></span>
    </div>
    <div
      v-if="failedCount > 0"
      class="skip-banner failure-banner"
      data-testid="attribution-failure-banner"
      role="status"
    >
      <span
        class="skip-mark"
        aria-hidden="true"
      >!</span>
      <div class="skip-copy">
        <b>归因部分失败</b>
        <p>
          <span class="skip-line">本次有 {{ failedCount }} 个 bad case 归因失败；已保留其余 {{ reportCount }} 份报告并继续聚类，运行不会阻塞。</span>
          <span class="skip-line">失败 case 不写伪造报告、不进入聚类；重试只补失败 case，已成功的报告不会重跑。</span>
        </p>
      </div>
      <button
        v-if="canRetryFailedCases && latestJob"
        type="button"
        class="btn primary failure-retry"
        :disabled="mutating"
        @click="retryJob(latestJob.jobId)"
      >
        重试失败 case
      </button>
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
          <span
            v-if="evidenceUnavailableSkipped"
            class="skip-line"
          >取证不可用 {{ evidenceUnavailableSkipped }} 个（{{ evidenceReasonSummary }}），未生成归因报告。</span>
          <span
            v-if="objectLevelUnattributed"
            class="skip-line"
          >对象级未归因 {{ objectLevelUnattributed }} 个：按进化对象关联，未定位到单一成员，不借用成员定义，也不回退首成员。</span>
          <span
            v-if="objectLevelFailed"
            class="skip-line"
          >对象级报告失败 {{ objectLevelFailed }} 个：归因执行未完成（含超时），未生成归因报告，已按显式跳过处理。</span>
          <span class="skip-line">跳过项不会进入聚类；批次会继续处理其余 case。</span>
          <span
            v-if="evidenceUnavailableSkipped"
            class="skip-line"
          >取证不可用的跳过项在轨迹恢复后的重试中重新尝试。</span>
        </p>
        <details
          v-if="objectLevelFailed && objectLevelFailedDetails.length"
          class="skip-details"
          data-testid="attribution-object-level-failure-details"
        >
          <summary>查看对象级失败明细（{{ objectLevelFailedDetails.length }} 条）</summary>
          <ul>
            <li
              v-for="skip in objectLevelFailedDetails"
              :key="skip.badCaseId"
              class="skip-row"
            >
              <span class="skip-case-id">{{ skip.badCaseId }}</span>
              <span
                class="skip-case-detail"
                :title="sanitizedSkipDetail(skip)"
              >{{ skipDetailPreview(skip) }}</span>
            </li>
          </ul>
          <p
            v-if="objectLevelFailedOmitted"
            class="skip-more"
          >
            仅显示前 {{ objectLevelFailedDetails.length }} 条，另有 {{ objectLevelFailedOmitted }} 条未显示明细。
          </p>
        </details>
        <p
          v-else-if="objectLevelFailed"
          class="skip-more"
          data-testid="attribution-failure-details-unavailable"
        >
          失败明细不可用（服务端仅保留最近的跳过记录）。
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
        <span
          data-testid="attribution-object-level-input"
          title="对象级输入中产出报告的条数，包括最终解析到成员的报告；统计卡的「对象级已归因」只统计仍为对象级的报告。"
        >对象级输入 {{ jobObjectLevelAttributed }}</span>
        <span
          v-if="jobJointMetrics"
          data-testid="attribution-joint-input"
          title="本次按 case 做整对象联合归因的条数，self 与 discovery 同口径；历史 job 无联合口径键时不显示。"
        >联合归因 {{ jobJointMetrics.jointCases }}</span>
        <span
          v-if="jobJointMetrics"
          data-testid="attribution-unattributed-input"
          title="联合分析后证据无法归因到任何成员的 case 数；不进入聚类；历史 job 无联合口径键时不显示。"
        >未归因 {{ jobJointMetrics.unattributedCases }}</span>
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
      class="member-summary"
      data-testid="attribution-member-summary"
    >
      <span class="ms-label">归因成员分布</span>
      <span
        v-for="bucket in memberDistribution"
        :key="bucket.key"
        class="ms-item"
        :data-member="bucket.objectLevel ? '__object__' : bucket.label"
      >
        <span
          class="member-chip"
          :class="{ 'is-object-level': bucket.objectLevel }"
        >{{ bucket.label }}</span>
        <b>{{ bucket.reports }}</b><span>条报告</span><span class="ms-sub">{{ bucket.candidates }} 条候选</span>
      </span>
      <span class="ms-total">{{ summary.reports }} 条报告 / {{ summary.potential }} 条潜在 case · {{ summary.multiMemberCases }} 条 case 产出多成员报告 · 潜在关联在进化对象级</span>
    </div>
    <p
      v-if="objectLevelTotal > 0"
      class="object-level-note"
      data-testid="attribution-object-level-note"
    >
      对象级 case 按进化对象关联，输入包含全部成员定义，不借用单一成员，也不回退首成员；有报告的 case 按分类决定是否进入聚类。
    </p>
    <div
      v-if="step.payload.rows.length"
      class="af-results"
      data-testid="attribution-results"
    >
      <section
        v-for="group in caseGroups"
        :key="group.badCaseId"
        class="af-case"
        :class="{ 'is-failed': groupFailureCount(group) > 0 }"
        :data-af-case="group.badCaseId"
        data-testid="attribution-case-group"
      >
        <header class="af-case-head">
          <span class="af-case-eyebrow">来源 bad case</span>
          <a
            class="idlink"
            :href="
              badCaseDeepLink(
                wid,
                groupCaseRow(group).sessionId,
                group.badCaseId,
                'desc',
              )
            "
            :title="group.badCaseId"
            :aria-label="`来源问题 ${group.badCaseId}，在新窗口打开问题描述`"
            rel="noopener noreferrer"
            target="_blank"
          >{{ group.badCaseId }}</a>
          <span class="af-case-object">case 对象：{{ groupCaseObject(group) }}</span>
          <span class="af-case-badge">
            <span
              v-if="groupFailureCount(group) > 0 && groupReportCount(group) === 0"
              class="member-report-badge is-failed"
              data-testid="attribution-group-failure-count"
            >归因失败</span>
            <span
              v-else-if="groupReportCount(group) > 1"
              class="member-report-badge"
              data-testid="attribution-group-report-count"
            >{{ groupReportCount(group) }} 份成员报告</span>
            <span
              v-else-if="groupReportCount(group) === 1"
              class="member-report-badge"
              data-testid="attribution-group-report-count"
            >1 份归因报告</span>
            <span
              v-else
              class="member-report-badge is-empty"
              data-testid="attribution-group-report-count"
            >无报告</span>
            <span
              v-if="groupFailureCount(group) > 0 && groupReportCount(group) > 0"
              class="member-report-badge is-failed"
              data-testid="attribution-group-failure-count"
            >{{ groupFailureCount(group) }} 个成员归因失败</span>
          </span>
        </header>
        <div
          v-for="(row, rowIndex) in group.rows"
          :key="`${row.badCaseId}:${rowIndex}`"
          class="af-report"
          :class="{
            'is-multi-report': group.rows.length > 1,
            'is-failed': isFailedRow(row),
          }"
          data-testid="attribution-report-row"
        >
          <div class="af-report-head">
            <span class="af-member">
              <span class="af-member-label">{{ attributionScopeLabel(row) }}</span>
              <template v-if="isFailedRow(row)">
                <span
                  v-if="row.objectLevel"
                  class="object-level-chip is-failed"
                >对象级 · 归因失败</span>
                <template v-else>
                  <span
                    v-for="memberName in attributionFailureMemberNames(
                      row.failure,
                      row.memberName,
                    )"
                    :key="memberName"
                    class="member-chip is-failed"
                  >{{ memberName }}</span>
                </template>
                <span
                  class="failure-badge"
                  data-testid="attribution-failure-badge"
                >归因失败</span>
              </template>
              <span
                v-else-if="row.joint"
                class="joint-chip"
                data-testid="attribution-joint-chip"
              >{{ (row.findings?.length ?? 0) ? `联合归因 · ${row.findings?.length} 个对象` : "未归因到成员" }}</span>
              <span
                v-else-if="row.objectLevel"
                class="object-level-chip"
              >对象级 · {{ row.attributionId ? "已归因" : "未归因" }}</span>
              <span
                v-else
                class="member-chip"
              >{{ row.memberName ?? "—" }}</span>
            </span>
            <span
              class="af-report-id mono"
              :title="row.attributionId || undefined"
            >
              <a
                v-if="row.attributionId"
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
              <span v-else>—</span>
            </span>
            <span
              class="type-chip"
              :class="categoryClass(row)"
            >{{ categoryLabel(row) }}</span>
            <span
              class="af-fact"
              data-testid="attribution-report-source"
            ><b>来源</b> <span
              class="source-chip"
              :class="row.source"
            >{{ isFailedRow(row) ? "失败" : row.objectLevel ? "对象级" : sourceLabel(row.source) }}</span></span>
            <span
              class="af-fact"
              data-testid="attribution-report-confidence"
            ><b>置信度</b> <span class="mono">{{ confidenceLabel(row.confidence) }}</span></span>
            <span
              class="af-fact af-membership"
              data-testid="attribution-report-membership"
            ><b>本次聚类</b>
              <template v-if="isFailedRow(row)">
                不进入聚类
              </template>
              <template v-else-if="row.objectLevel && !row.attributionId">
                未归因
              </template>
              <template v-else-if="row.source === 'skipped'">
                跳过
              </template>
              <template v-else-if="row.joint">
                {{ jointClusteredCount(row) ? `成员簇 ${jointClusteredCount(row)} 个` : "不参与" }}
              </template>
              <template v-else>
                {{ row.excluded ? "已移出" : row.conclusion === "attributed" || (!row.conclusion && row.category) ? "参与" : "不参与" }}
                <button
                  v-if="canRestoreRow(row)"
                  type="button"
                  class="restore"
                  :disabled="savingReview"
                  @click="changeInputs('restore', row.reportRevision ?? undefined)"
                >
                  恢复
                </button>
              </template>
            </span>
            <span class="af-feedback">
              <button
                v-if="isFailedRow(row) && canRetryFailedCases && latestJob"
                type="button"
                class="btn subtle af-retry"
                :disabled="mutating"
                @click="retryJob(latestJob.jobId)"
              >
                重试
              </button>
              <AttributionFeedback
                v-else-if="row.attributionId && row.reportRevision"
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
            </span>
          </div>
          <details
            v-if="isFailedRow(row)"
            class="attr-failure af-report-details"
            data-testid="attribution-failure-details"
          >
            <summary>
              <span class="failure-reason">{{ attributionFailureReasonLabel(row.failure?.reason) }}</span>
              <span
                class="caret"
                aria-hidden="true"
              >▾</span>
            </summary>
            <div class="attr-failure-detail">
              <div>
                <b>成员</b>
                <span class="v">{{ failureMemberLabel(row) }}</span>
              </div>
              <div>
                <b>错误类型</b>
                <span class="v"><code>{{ row.failure?.errorType || "—" }}</code></span>
              </div>
              <div>
                <b>脱敏 detail</b>
                <span class="v">{{ attributionFailureDetail(row.failure) }}</span>
              </div>
              <div>
                <b>尝试次数</b>
                <span class="v">第 {{ row.failure?.attempt ?? 1 }} 次</span>
              </div>
              <div>
                <b>起止时间</b>
                <span class="v mono">{{ failureTimeRange(row.failure) }}</span>
              </div>
              <div>
                <b>Job</b>
                <span class="v"><code>{{ row.failure?.jobId || "—" }}</code></span>
              </div>
              <div class="sanitized">
                只展示脱敏摘要，不含异常堆栈 / Prompt / Session 正文。
              </div>
            </div>
          </details>
          <template v-else>
            <AttributionDescription
              :text="rowDescription(row)"
              :case-id="row.badCaseId"
            />
            <details
              v-if="row.joint && row.findings?.length"
              class="joint-findings"
              data-testid="attribution-joint-findings"
            >
              <summary>逐对象结论（{{ row.findings.length }}）</summary>
              <ul>
                <li
                  v-for="finding in row.findings"
                  :key="finding.memberId || finding.objectName"
                  class="joint-finding"
                >
                  <span
                    class="finding-role"
                    :class="`is-${finding.role}`"
                  >{{ findingRoleLabel(finding) }}</span>
                  <b>{{ findingLabel(finding) }}</b>
                  <span class="finding-category">{{ finding.category ?? finding.conclusion }}</span>
                  <p class="finding-problem">
                    {{ finding.problem }}
                  </p>
                  <p class="finding-analysis">
                    {{ finding.analysis }}
                  </p>
                  <p
                    v-if="finding.evidence?.length"
                    class="finding-evidence"
                  >
                    证据：{{ finding.evidence?.join("；") }}
                  </p>
                </li>
              </ul>
            </details>
            <p
              v-else-if="row.joint"
              class="joint-unattributed"
            >
              未归因到成员：{{ row.caseSummary || "证据不足以定位成员" }}
            </p>
          </template>
        </div>
      </section>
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
.restore {border:0;background:transparent;color:var(--blue);cursor:pointer}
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
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
  color: var(--text-faint);
  font-size: 11.5px;
  font-weight: 400;
}

.member-chip {
  display: inline-block;
  margin: 0 4px 2px 0;
  padding: 1px 8px;
  border: 1px solid color-mix(in srgb, var(--cyan) 35%, var(--border));
  border-radius: 999px;
  background: color-mix(in srgb, var(--cyan) 7%, transparent);
  color: var(--cyan);
  font-size: 10.5px;
}

.joint-chip {
  display: inline-block;
  padding: 1px 8px;
  border: 1px solid color-mix(in srgb, var(--purple) 40%, var(--border));
  border-radius: 999px;
  background: color-mix(in srgb, var(--purple) 8%, transparent);
  color: var(--purple);
  font-size: 10.5px;
}

.joint-findings {
  margin-top: 6px;
  font-size: 11px;
}

.joint-findings summary {
  cursor: pointer;
  color: var(--purple);
}

.joint-findings ul {
  margin: 6px 0 0;
  padding-left: 16px;
}

.joint-finding {
  margin-bottom: 8px;
  line-height: 1.55;
}

.finding-role {
  display: inline-block;
  margin-right: 4px;
  padding: 0 6px;
  border-radius: 4px;
  font-size: 10px;
  background: var(--bg-inset);
  color: var(--text-dim);
}

.finding-role.is-primary {
  color: var(--red);
}

.finding-role.is-contributing {
  color: var(--orange);
}

.finding-category {
  margin-left: 6px;
  color: var(--text-faint);
}

.finding-problem {
  margin: 2px 0 0;
  color: var(--text);
}

.finding-analysis,
.finding-evidence {
  margin: 2px 0 0;
  color: var(--text-faint);
}

.joint-unattributed {
  margin: 4px 0 0;
  color: var(--text-faint);
}

.member-chip.is-object-level {
  border-color: color-mix(in srgb, var(--text-faint) 30%, var(--border));
  background: transparent;
  color: var(--text-dim);
}

.member-chip.is-failed {
  border-color: color-mix(in srgb, var(--red) 35%, var(--border));
  background: color-mix(in srgb, var(--red) 6%, transparent);
  color: var(--red);
}

.object-level-chip.is-failed {
  border-color: color-mix(in srgb, var(--red) 35%, var(--border));
  color: var(--red);
}

.failure-badge {
  display: inline-block;
  margin-left: 4px;
  padding: 1px 8px;
  border: 1px solid color-mix(in srgb, var(--red) 40%, transparent);
  border-radius: 999px;
  background: color-mix(in srgb, var(--red) 8%, transparent);
  color: var(--red);
  font-size: 10.5px;
  white-space: nowrap;
}

.member-report-badge.is-failed {
  background: color-mix(in srgb, var(--red) 9%, transparent);
  color: var(--red);
}

.member-summary {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin: 0 0 10px;
  padding: 9px 12px;
  border: 1px solid var(--border);
  border-radius: 9px;
  background: var(--bg-inset);
  font-size: 11px;
}

.ms-label {
  color: var(--text-faint);
  font-size: 11px;
  font-weight: 600;
}

.ms-item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.ms-item b {
  color: var(--text);
  font-family: var(--mono);
  font-size: 12px;
}

.ms-item span:not(.member-chip) {
  color: var(--text-faint);
}

.ms-sub {
  margin-left: 2px;
  color: var(--text-faint);
  font-size: 10.5px;
}

.ms-total {
  margin-left: auto;
  color: var(--text-faint);
  white-space: nowrap;
}

.object-level-note {
  margin: 0 0 10px;
  color: var(--text-faint);
  font-size: 11px;
  line-height: 1.6;
}

.af-results {
  border: 1px solid var(--border);
  border-radius: 10px;
  overflow: hidden;
  background: var(--bg-card);
}

.af-case + .af-case {
  border-top: 1px solid var(--border);
}

.af-case-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 7px 12px 6px;
  background: color-mix(in srgb, var(--bg-panel) 65%, transparent);
  border-bottom: 1px solid color-mix(in srgb, var(--border) 75%, transparent);
}

.af-case.is-failed .af-case-head {
  background: color-mix(in srgb, var(--red) 4%, var(--bg-panel));
}

.af-case-eyebrow {
  color: var(--text-faint);
  font-size: 10px;
  font-weight: 600;
  letter-spacing: 0.02em;
}

.af-case-head .idlink {
  font-family: var(--mono);
  font-size: 11.5px;
  font-weight: 600;
}

.af-case-object {
  color: var(--text-faint);
  font-size: 10.5px;
}

.af-case-badge {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
  min-width: 90px;
  margin-left: auto;
}

.af-case-badge .member-report-badge {
  margin-left: 0;
}

.af-report {
  padding: 9px 12px 10px;
}

.af-report + .af-report {
  border-top: 1px dashed var(--border);
}

.af-report.is-failed {
  background: color-mix(in srgb, var(--red) 3.5%, transparent);
}

.af-report-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
}

.af-member {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
  min-width: 0;
  color: var(--text);
  font-size: 11.5px;
  font-weight: 600;
}

.af-member-label {
  color: var(--text-faint);
  font-size: 10.5px;
  font-weight: 500;
}

.af-member .member-chip,
.af-member .joint-chip,
.af-member .object-level-chip,
.af-member .failure-badge {
  margin: 0;
}

.af-report-id {
  font-family: var(--mono);
  font-size: 10.5px;
  white-space: nowrap;
}

.af-fact {
  color: var(--text-faint);
  font-size: 10.5px;
  white-space: nowrap;
}

.af-fact b {
  margin-right: 2px;
  color: var(--text-dim);
  font-weight: 500;
}

.af-membership {
  white-space: nowrap;
}

.af-feedback {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-left: auto;
}

.af-report-details {
  margin-top: 6px;
}

.member-report-badge {
  display: inline-block;
  margin-left: 6px;
  padding: 1px 8px;
  border-radius: 999px;
  background: color-mix(in srgb, var(--purple) 10%, transparent);
  color: var(--purple);
  font-size: 10.5px;
  white-space: nowrap;
}

.member-report-badge.is-empty {
  background: color-mix(in srgb, var(--text-faint) 8%, transparent);
  color: var(--text-faint);
}

.object-level-chip {
  display: inline-block;
  padding: 1px 8px;
  border: 1px solid color-mix(in srgb, var(--text-faint) 30%, var(--border));
  border-radius: 999px;
  color: var(--text-dim);
  font-size: 10.5px;
  white-space: nowrap;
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

.st.attr-failed b {
  color: var(--red);
}

.skip-banner.failure-banner {
  align-items: center;
  border-left: 3px solid var(--orange);
}

.failure-banner .skip-copy {
  flex: 1;
}

.failure-retry {
  flex-shrink: 0;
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

.skip-line {
  display: block;
}

.skip-details {
  margin-top: 6px;
  color: var(--text-dim);
  font-size: 11px;
}

.skip-details summary {
  color: var(--text-faint);
  cursor: pointer;
  font-size: 11px;
}

.skip-details ul {
  margin: 4px 0 0;
  padding: 0;
  list-style: none;
}

.skip-details li {
  display: flex;
  gap: 8px;
  padding: 2px 0;
  border-top: 1px dashed var(--border);
}

.skip-case-id {
  flex-shrink: 0;
  color: var(--text);
  font-family: var(--mono);
  font-size: 10.5px;
}

.skip-case-detail {
  min-width: 0;
  color: var(--text-faint);
  overflow-wrap: anywhere;
}

.skip-details .skip-more {
  margin: 4px 0 0;
  color: var(--text-faint);
  font-size: 10.5px;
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

.idlink {
  display: inline-block;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  vertical-align: bottom;
}

.af-report-id a,
.idlink {
  color: var(--blue);
  font-family: var(--mono);
  text-decoration: none;
  border-bottom: 1px dashed color-mix(in srgb, var(--blue) 45%, transparent);
}

.af-report-id a:hover,
.idlink:hover {
  border-bottom-style: solid;
  text-decoration: none;
}

.af-report-id a:focus-visible,
.idlink:focus-visible {
  border-radius: 2px;
  outline: 2px solid var(--blue);
  outline-offset: 1px;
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

.type-failed {
  border-color: color-mix(in srgb, var(--red) 40%, transparent);
  background: color-mix(in srgb, var(--red) 7%, transparent);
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

.type-object-level,
.type-skipped {
  border-color: color-mix(in srgb, var(--text-faint) 30%, var(--border));
  color: var(--text-dim);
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

.source-chip.skipped {
  border-color: color-mix(in srgb, var(--text-faint) 30%, transparent);
  color: var(--text-dim);
}

.source-chip.failed {
  border-color: color-mix(in srgb, var(--red) 38%, transparent);
  background: color-mix(in srgb, var(--red) 6%, transparent);
  color: var(--red);
}

.attr-failure {
  display: block;
  min-width: 0;
}

.attr-failure summary {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--red);
  cursor: pointer;
  font-weight: 650;
  list-style: none;
}

.attr-failure summary::-webkit-details-marker {
  display: none;
}

.attr-failure summary .caret {
  color: var(--text-faint);
  font-size: 9px;
}

.attr-failure-detail {
  margin-top: 7px;
  padding: 7px 9px;
  border: 1px solid var(--border);
  border-radius: 7px;
  background: var(--bg-card);
  color: var(--text-dim);
  font-size: 10.5px;
  line-height: 1.7;
}

.attr-failure-detail > div {
  display: flex;
  gap: 8px;
}

.attr-failure-detail b {
  flex: 0 0 56px;
  color: var(--text-faint);
  font-weight: 500;
}

.attr-failure-detail .v {
  min-width: 0;
  overflow-wrap: anywhere;
}

.attr-failure-detail code {
  color: var(--text-dim);
  font-family: var(--mono);
  font-size: 10px;
}

.attr-failure-detail .sanitized {
  margin-top: 4px;
  color: var(--text-faint);
  font-size: 9.5px;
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
