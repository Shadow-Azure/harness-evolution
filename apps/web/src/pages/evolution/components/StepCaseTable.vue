<script setup lang="ts">
import type { StepClusterCase } from "@harness/contracts";
import { computed } from "vue";

import { attributionCategory } from "../../../utils/attributionCategory";
import { badCaseDeepLink, shortBadCaseId } from "../../../utils/badCaseId";
import { formatLocalDateTime } from "../runDetail";

const props = defineProps<{
  cases: StepClusterCase[];
  wid?: string;
  caseSessions?: Record<string, string>;
  /** Run-level grain; keeps V2 fallback rows in the report table. */
  sourceGrain?: "report" | "case";
}>();

const hasReports = computed(() =>
  props.sourceGrain
    ? props.sourceGrain === "report"
    : props.cases.some((item) => Boolean(item.attributionId)),
);

function typeLabel(type: string): string {
  if (type === "prompt") return "prompt";
  if (type === "model") return "模型";
  if (type === "error") return "错误";
  return type;
}

function rowKey(item: StepClusterCase): string {
  return item.attributionId || item.badCaseId;
}

function sessionFor(item: StepClusterCase): string | null {
  return item.sessionId ?? props.caseSessions?.[item.badCaseId] ?? null;
}

/**
 * Build the error-detail deep link for a source bad case.
 * @param item Source row.
 * @returns Workspace error-detail path, or null when the owning Session is unknown.
 */
function sourceLink(item: StepClusterCase): string | null {
  const sessionId = sessionFor(item);
  if (!props.wid || !sessionId) return null;
  return badCaseDeepLink(props.wid, sessionId, item.badCaseId, "desc");
}

/**
 * Build the attribution-report deep link for a report row.
 * @param item Source row.
 * @returns Workspace error-detail attribution path, or null when the report is incomplete.
 */
function reportLink(item: StepClusterCase): string | null {
  if (!props.wid || !item.attributionId) return null;
  const sessionId = sessionFor(item);
  if (!sessionId) return null;
  return badCaseDeepLink(
    props.wid,
    sessionId,
    item.badCaseId,
    "attr",
    item.attributionId,
    item.reportRevision,
  );
}

/**
 * Build the legacy bad-case link used before report rows existed.
 * @param badCaseId Source bad case identifier.
 * @returns Workspace error-detail attribution path, or null when the Session is unknown.
 */
function legacyCaseLink(badCaseId: string): string | null {
  const sessionId = props.caseSessions?.[badCaseId];
  if (!props.wid || !sessionId) return null;
  return badCaseDeepLink(props.wid, sessionId, badCaseId, "attr");
}

function minuteTime(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (part: number) => String(part).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${
    pad(date.getHours())
  }:${pad(date.getMinutes())}`;
}

function reportTime(item: StepClusterCase): string {
  const value = item.reportAt ?? item.createdAt ?? item.triggerAt;
  return value ? minuteTime(value) : "—";
}

function categoryLabel(item: StepClusterCase): string {
  if (!item.attributionId) return "—";
  return attributionCategory(item.reportCategory ?? null);
}

function categoryClass(item: StepClusterCase): string {
  return item.reportCategory ? `type-${item.reportCategory}` : "";
}
</script>

<template>
  <div
    v-if="cases.length"
    class="table-scroll"
  >
    <table class="case-rep">
      <thead v-if="hasReports">
        <tr>
          <th>归因报告</th>
          <th>归因问题描述</th>
          <th>进化对象 · 成员</th>
          <th>分类</th>
          <th>来源 bad case</th>
          <th>报告时间</th>
        </tr>
      </thead>
      <thead v-else>
        <tr>
          <th>bad case</th>
          <th>标题</th>
          <th>归因成员 / 对象级</th>
          <th>object_name</th>
          <th>类型</th>
          <th>触发点</th>
          <th>上报时间</th>
        </tr>
      </thead>
      <tbody v-if="hasReports">
        <tr
          v-for="item in cases"
          :key="rowKey(item)"
        >
          <td
            class="id mono attr-report"
            :title="item.attributionId || undefined"
          >
            <a
              v-if="reportLink(item)"
              :href="reportLink(item)!"
              :title="item.attributionId!"
              :aria-label="`归因报告 ${item.attributionId}，在新窗口打开归因分析`"
              target="_blank"
              rel="noopener noreferrer"
            >{{ item.attributionId }}</a>
            <span v-else>—</span>
          </td>
          <td class="attr-desc">
            <span :title="item.reportDescription || ''">{{ item.reportDescription || "—" }}</span>
          </td>
          <td class="evo-member">
            <span
              v-if="item.objectLevel"
              class="object-level-chip"
            >对象级</span>
            <span
              v-else-if="item.memberName"
              class="member-chip"
            >{{ item.memberName }}</span>
            <span
              v-else
              class="object-level-chip"
            >{{ item.memberId ?? "—" }}</span>
            <span class="cell-sub">case 对象：{{ item.objectName }}</span>
          </td>
          <td>
            <span
              v-if="item.attributionId"
              class="type-chip"
              :class="categoryClass(item)"
            >{{ categoryLabel(item) }}</span>
            <span v-else>—</span>
          </td>
          <td
            class="id mono source-case"
            :title="item.title"
          >
            <a
              v-if="sourceLink(item)"
              :href="sourceLink(item)!"
              :title="item.badCaseId"
              :aria-label="`来源问题 ${item.badCaseId}，在新窗口打开问题描述`"
              target="_blank"
              rel="noopener noreferrer"
            >{{ item.badCaseId }}</a>
            <template v-else>
              {{ item.badCaseId }}
            </template>
          </td>
          <td class="mono report-time">
            {{ reportTime(item) }}
          </td>
        </tr>
      </tbody>
      <tbody v-else>
        <tr
          v-for="item in cases"
          :key="item.badCaseId"
        >
          <td
            class="id mono"
            :title="item.badCaseId"
          >
            <a
              v-if="legacyCaseLink(item.badCaseId)"
              :href="legacyCaseLink(item.badCaseId)!"
              :title="item.badCaseId"
              :aria-label="`来源问题 ${item.badCaseId}，在新窗口打开问题描述`"
              target="_blank"
              rel="noopener noreferrer"
            >{{ shortBadCaseId(item.badCaseId) }}</a>
            <template v-else>
              {{ shortBadCaseId(item.badCaseId) }}
            </template>
          </td>
          <td>{{ item.title }}</td>
          <td>
            <span
              v-if="!item.objectLevel && item.memberName"
              class="member-chip"
            >{{ item.memberName }}</span>
            <span
              v-else-if="item.objectLevel"
              class="object-level-chip"
            >对象级</span>
            <span
              v-else
              class="object-level-chip"
            >{{ item.memberId ?? "—" }}</span>
          </td>
          <td class="mono">
            {{ item.objectName }}
          </td>
          <td>
            <span
              class="type-chip"
              :class="`type-${item.badCaseType}`"
            >{{ typeLabel(item.badCaseType) }}</span>
          </td>
          <td class="mono">
            {{ item.triggerAt ? formatLocalDateTime(item.triggerAt) : "—" }}
          </td>
          <td class="mono">
            {{ item.createdAt ? formatLocalDateTime(item.createdAt) : "—" }}
          </td>
        </tr>
      </tbody>
    </table>
  </div>
  <p
    v-else
    class="empty-copy"
  >
    无来源归因报告
  </p>
</template>

<style scoped>
.table-scroll {
  overflow-x: auto;
}

.case-rep {
  width: 100%;
  border-collapse: collapse;
  font-size: 11.5px;
}

.case-rep th {
  padding: 6px 9px;
  border-bottom: 1px solid var(--border);
  color: var(--text-faint);
  font-size: 10.5px;
  font-weight: 600;
  text-align: left;
  white-space: nowrap;
}

.case-rep td {
  padding: 7px 9px;
  border-bottom: 1px solid var(--border);
  color: var(--text-dim);
  vertical-align: top;
}

.case-rep tr:last-child td {
  border-bottom: 0;
}

.mono {
  font-family: var(--mono);
}

.id {
  color: var(--text-dim);
  white-space: nowrap;
}

.id a {
  border-bottom: 1px dashed color-mix(in srgb, var(--blue) 45%, transparent);
  color: var(--blue);
  cursor: pointer;
  text-decoration: none;
}

.id a:hover {
  border-bottom-style: solid;
}

.id a:focus-visible {
  border-radius: 2px;
  outline: 2px solid var(--blue);
  outline-offset: 1px;
}

.attr-report {
  white-space: nowrap;
}

.attr-desc {
  max-width: 320px;
  color: var(--text-dim);
  font-size: 11px;
  line-height: 1.55;
}

.attr-desc span {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.evo-member {
  white-space: nowrap;
}

.cell-sub {
  display: block;
  margin-top: 2px;
  color: var(--text-faint);
  font-size: 10px;
}

.type-chip {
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

.member-chip {
  display: inline-block;
  padding: 1px 8px;
  border: 1px solid color-mix(in srgb, var(--cyan) 35%, var(--border));
  border-radius: 999px;
  background: color-mix(in srgb, var(--cyan) 7%, transparent);
  color: var(--cyan);
  font-size: 10.5px;
  white-space: nowrap;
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

.empty-copy {
  margin: 0;
  color: var(--text-faint);
  font-size: 11.5px;
}
</style>
