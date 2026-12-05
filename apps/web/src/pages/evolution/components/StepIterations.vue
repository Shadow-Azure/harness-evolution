<script setup lang="ts">
import type {
  EvolutionRunCard,
  EvolutionStepIteration,
  StepRound,
} from "@harness/contracts";
import { computed, ref, watch } from "vue";

import { renderMarkdown } from "../../../utils/markdown";
import { memberScopeDir, runTargets } from "../runDetail";
import DiffView from "./DiffView.vue";
import EvalCompare from "./EvalCompare.vue";
import StepCaseTable from "./StepCaseTable.vue";

const props = defineProps<{
  wid: string;
  step: EvolutionStepIteration;
  /** Run shell carrying the member snapshots used by the scope copy. */
  run?: EvolutionRunCard;
  blockedStage?: string | null;
  caseSessions?: Record<string, string>;
}>();

const rounds = computed(() => props.step.payload.rounds);
const expanded = ref<Set<string>>(initialExpanded(rounds.value));
/** Rounds the user explicitly collapsed; refreshes never force them open. */
const collapsedByUser = ref<Set<string>>(new Set());
const commitOpen = ref<Set<string>>(new Set());

function initialExpanded(items: StepRound[]): Set<string> {
  const active = items.find((round) => !isTerminal(round));
  const first = active ?? items[0];
  return new Set(first ? [first.roundId] : []);
}

function isTerminal(round: StepRound): boolean {
  return (
    round.status === "accepted" ||
    round.status === "rejected" ||
    round.status === "skipped" ||
    round.status === "failed"
  );
}

const activeRoundId = computed(
  () => rounds.value.find((round) => !isTerminal(round))?.roundId ?? null,
);

// A patch refresh can put a new round into execution; expand it so the patch
// is visible immediately, while leaving manually collapsed rounds closed.
watch(activeRoundId, (next) => {
  if (
    next === null ||
    expanded.value.has(next) ||
    collapsedByUser.value.has(next)
  ) {
    return;
  }
  expanded.value = new Set([...expanded.value, next]);
});

function toggle(roundId: string): void {
  const next = new Set(expanded.value);
  const collapsed = new Set(collapsedByUser.value);
  if (next.has(roundId)) {
    next.delete(roundId);
    collapsed.add(roundId);
  } else {
    next.add(roundId);
    collapsed.delete(roundId);
  }
  expanded.value = next;
  collapsedByUser.value = collapsed;
}

function typeLabel(type: StepRound["category"]): string {
  if (type === "flow") return "流程";
  if (type === "context") return "上下文";
  return type === "prompt" ? "prompt" : type === "model" ? "模型" : "错误";
}

function roundHasReports(round: StepRound): boolean {
  return round.cases.some((item) => Boolean(item.attributionId));
}

/**
 * Read the member that owns a round. A historical round with a null member is
 * object-level; only a recorded id/name (or a target id match) may name one.
 * @param round One iteration round.
 * @returns The member name, or null for the object-level fallback.
 */
function roundMemberName(round: StepRound): string | null {
  const recorded = round.memberName ?? round.patch?.memberName;
  if (recorded) return recorded;
  const memberId = round.memberId ?? round.patch?.memberId;
  if (!memberId || !props.run) return null;
  const member = runTargets(props.run).find(
    (item) => item.memberId === memberId,
  );
  return member?.name ?? null;
}

/**
 * One round's change scope above the diff: a single member directory for a
 * member round, the union of member directories for the object-level fallback.
 * @param round One iteration round.
 * @returns The scope line, or null when the run shell is unavailable.
 */
function roundScopeLine(round: StepRound): string | null {
  if (!props.run) return null;
  const scopes = memberScopeDir(
    props.run,
    round.memberId ?? round.patch?.memberId,
    round.memberName ?? round.patch?.memberName,
  )
    .split("、")
    .filter(Boolean)
    .map((dir) => (dir === "—" ? dir : `${dir}/**`))
    .join("、");
  const member = roundMemberName(round);
  if (member) return `改动范围：${scopes}（仅 ${member}）`;
  return `改动范围：${scopes || "—"} · 对象级兜底（成员并集）`;
}

/**
 * Patch label names the only member the round may edit.
 * @param round One iteration round.
 * @returns The patch heading text.
 */
function patchLabel(round: StepRound): string {
  const owner = roundMemberName(round) ?? "对象级兜底（成员并集）";
  return `生成的 edit patch（仅修改 ${owner}）`;
}

const hasReports = computed(() =>
  rounds.value.some((round) => roundHasReports(round)),
);

function delta(round: StepRound): number | null {
  if (round.eval.current === null || round.eval.candidate === null) return null;
  return round.eval.candidate - round.eval.current;
}

function deltaLabel(round: StepRound): string {
  const value = delta(round);
  if (value === null) return "—";
  return `${value >= 0 ? "+" : ""}${value.toFixed(1)}`;
}

function statusLabel(round: StepRound): string {
  if (props.blockedStage === "patch" && round.status === "patching") {
    return "patch 已阻塞";
  }
  if (round.push.status === "failed") {
    return "推送失败";
  }
  if (round.push.status === "skipped") {
    return "本地候选（未推送）";
  }
  if (round.eval.status === "timeout") {
    return "评测超时";
  }
  if (round.eval.status === "failed") {
    return "评测失败";
  }
  switch (round.status) {
    case "patching":
      return "生成 patch 中";
    case "pushing":
      return "推送中";
    case "evaluating":
      return "评测中";
    case "deciding":
      return "决策中";
    case "accepted":
      return `已接纳 ${deltaLabel(round)}`;
    case "rejected":
      return `未接纳 ${deltaLabel(round)}`;
    case "skipped":
      return "本地候选（未推送）";
    case "failed":
      return "失败";
    default:
      return "待执行";
  }
}

function statusClass(round: StepRound): string {
  if (round.status === "accepted") return "accepted";
  if (round.status === "rejected") return "rejected";
  if (round.status === "failed" || round.push.status === "failed") {
    return "failed";
  }
  if (
    ["failed", "timeout"].includes(round.eval.status) ||
    props.blockedStage === "patch"
  ) {
    return "blocked";
  }
  if (!isTerminal(round)) return "running";
  return "pending";
}

function candidateText(round: StepRound): string {
  if (round.candidate) {
    return `${round.candidate.ref} · ${round.candidate.commit.slice(0, 12)}`;
  }
  if (round.status === "patching") {
    return "正在生成并应用 patch，候选 ref 尚未创建";
  }
  if (round.status === "failed") return "本轮失败，未生成 candidate";
  return "尚未生成 candidate";
}

function candidateLabel(round: StepRound): string {
  if (round.status === "patching") return "candidate 生成中";
  if (round.push.status === "succeeded") return "candidate 已 push · ref / commit";
  if (round.push.status === "failed") return "candidate push 失败 · ref / commit";
  if (round.push.status === "skipped") return "candidate 已生成 · 未推送 · ref / commit";
  return "candidate ref / commit";
}

function pushLabel(status: string): string {
  return (
    {
      pending: "待推送",
      pushing: "推送中",
      succeeded: "推送成功",
      failed: "推送失败",
      skipped: "已跳过（本地模式）",
    }[status] ?? status
  );
}

function commitSubject(message: string): string {
  return message.split("\n")[0]?.trim() ?? "";
}

function commitBody(message: string): string {
  return message.split("\n").slice(1).join("\n").trim();
}

function commitBodyHtml(message: string): string {
  return renderMarkdown(commitBody(message), { images: false });
}

function toggleCommit(roundId: string): void {
  const next = new Set(commitOpen.value);
  if (next.has(roundId)) next.delete(roundId);
  else next.add(roundId);
  commitOpen.value = next;
}
</script>

<template>
  <article class="card panel">
    <h3 class="sec-title">
      第 6 步 · 迭代优化
      <span class="sub">基于第 5 步聚类与严重度排序，逐轮执行 patch → 推送 → 评测 → 接纳 / 拒绝</span>
    </h3>
    <section
      v-for="(round, index) in rounds"
      :id="`cluster-${round.clusterId}`"
      :key="round.roundId"
      class="cluster"
      :class="{ open: expanded.has(round.roundId) }"
      :data-round-id="round.roundId"
    >
      <button
        class="cluster-head"
        type="button"
        :aria-expanded="expanded.has(round.roundId)"
        @click="toggle(round.roundId)"
      >
        <span class="rank">#{{ index + 1 }}</span>
        <span class="cid">{{ round.clusterId }}</span>
        <span class="ctitle">{{ round.title }}</span>
        <span
          class="type-chip"
          :class="`type-${round.category}`"
        >{{ typeLabel(round.category) }}</span>
        <span class="meta">{{ roundHasReports(round) ? "报告" : "bad case" }} ×{{ round.cases.length }}</span>
        <span
          class="member-chip"
          :class="{ 'is-object-level': roundMemberName(round) === null }"
        >{{ roundMemberName(round) ?? "对象级" }}</span>
        <span
          v-if="round.severity !== null"
          class="meta"
        >严重程度 {{ round.severity.toFixed(1) }}</span>
        <span class="tail">
          <span
            class="badge"
            :class="statusClass(round)"
          >{{ statusLabel(round) }}</span>
          <span class="caret">▶</span>
        </span>
      </button>

      <div
        v-if="expanded.has(round.roundId)"
        class="cluster-body"
      >
        <section class="cb-sec">
          <p class="cb-label">
            {{ roundHasReports(round)
              ? `来源归因报告（${round.cases.length} 份 · 由归因结论聚类而来）`
              : `来源 bad case（${round.cases.length} 个 · 由归因结论聚类而来）` }}
          </p>
          <StepCaseTable
            :cases="round.cases"
            :wid="wid"
            :case-sessions="caseSessions"
            :source-grain="hasReports ? 'report' : 'case'"
          />
        </section>

        <section
          v-if="round.patch"
          class="cb-sec"
        >
          <p class="cb-label">
            {{ patchLabel(round) }}
          </p>
          <p
            v-if="roundScopeLine(round)"
            class="scope-note"
            data-testid="iteration-scope"
          >
            {{ roundScopeLine(round) }}
          </p>
          <DiffView :patch="round.patch" />
        </section>

        <section class="cb-sec">
          <p class="cb-label">
            {{ candidateLabel(round) }}
          </p>
          <div
            class="candidate"
            :class="{ empty: !round.candidate }"
          >
            {{ candidateText(round) }}
          </div>
        </section>

        <section class="cb-sec">
          <p class="cb-label">
            推送状态
          </p>
          <p class="phase-line">
            <b>{{ pushLabel(round.push.status) }}</b>
            · 尝试 {{ round.push.attempts }} 次
            <span
              v-if="round.push.error"
              class="error-copy"
            > · {{ round.push.error }}</span>
          </p>
        </section>

        <section class="cb-sec">
          <p class="cb-label">
            评测对比
          </p>
          <EvalCompare
            :evaluation="round.eval"
            :accepted="round.status === 'accepted'"
            :round-status="round.status"
          />
          <p
            v-if="round.eval.nextPollAt"
            class="muted"
          >
            下一次轮询：{{ round.eval.nextPollAt }}
          </p>
        </section>

        <section
          v-if="round.status === 'accepted' && round.finalCommit"
          class="cb-sec"
        >
          <p class="cb-label">
            已接纳 · amend 后的 run 分支 commit
          </p>
          <div
            v-if="round.candidate"
            class="evaluated-commit"
            :title="round.candidate.commit"
          >
            <span class="commit-label">Harness-Evaluated-Commit</span>
            <span class="hash">{{ round.candidate.commit.slice(0, 12) }}</span>
          </div>
          <div class="commit">
            <div class="commit-head">
              <span class="hash">{{ round.finalCommit.hash.slice(0, 12) }}</span>
              <span
                class="commit-subject"
                :title="commitSubject(round.finalCommit.message)"
              >{{ commitSubject(round.finalCommit.message) }}</span>
            </div>
            <template v-if="commitBody(round.finalCommit.message)">
              <button
                class="commit-toggle"
                type="button"
                :aria-expanded="commitOpen.has(round.roundId)"
                :aria-controls="`commit-message-${round.roundId}`"
                @click="toggleCommit(round.roundId)"
              >
                <span>
                  {{ commitOpen.has(round.roundId)
                    ? "收起完整 commit message"
                    : "查看完整 commit message" }}
                </span>
                <span class="commit-caret">{{ commitOpen.has(round.roundId) ? "▾" : "▸" }}</span>
              </button>
              <!-- eslint-disable vue/no-v-html -- MarkdownIt raw HTML is disabled and links are hardened. -->
              <div
                v-if="commitOpen.has(round.roundId)"
                :id="`commit-message-${round.roundId}`"
                class="commit-message markdown"
                v-html="commitBodyHtml(round.finalCommit.message)"
              />
              <!-- eslint-enable vue/no-v-html -->
            </template>
          </div>
        </section>

        <section
          v-else-if="round.status === 'rejected'"
          class="cb-sec"
        >
          <p class="reject-note">
            未接纳：candidate 已删除，run 分支保持不变。
          </p>
        </section>
      </div>
    </section>

    <p
      v-if="rounds.length === 0"
      class="waiting"
    >
      当前还没有进入迭代轮次。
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

.cluster {
  overflow: hidden;
  margin-bottom: 10px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--bg-card);
}

.cluster-head {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 11px 14px;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  flex-wrap: wrap;
  cursor: pointer;
}

.cluster-head:hover {
  background: var(--bg-panel);
}

.rank {
  padding: 1px 7px;
  border-radius: 6px;
  background: var(--orange);
  color: white;
  font-family: var(--mono);
  font-size: 11px;
  font-weight: 700;
}

.cid,
.meta {
  color: var(--text-faint);
  font-family: var(--mono);
  font-size: 11px;
}

.ctitle {
  color: var(--text);
  font-size: 13px;
  font-weight: 600;
}

.type-chip,
.badge {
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

.member-chip.is-object-level {
  border-color: color-mix(in srgb, var(--text-faint) 30%, var(--border));
  background: transparent;
  color: var(--text-dim);
}

.scope-note {
  margin: 0 0 7px;
  color: var(--text-faint);
  font-family: var(--mono);
  font-size: 11px;
  line-height: 1.5;
}

.badge.accepted {
  border-color: color-mix(in srgb, var(--green) 32%, transparent);
  background: color-mix(in srgb, var(--green) 10%, transparent);
  color: var(--green);
}

.badge.rejected {
  background: color-mix(in srgb, var(--red) 11%, transparent);
  color: var(--red);
}

.badge.running {
  background: color-mix(in srgb, var(--blue) 12%, transparent);
  color: var(--blue);
}

.badge.blocked {
  background: color-mix(in srgb, var(--orange) 12%, transparent);
  color: var(--orange);
}

.badge.failed {
  background: color-mix(in srgb, var(--red) 11%, transparent);
  color: var(--red);
}

.badge.pending {
  color: var(--text-faint);
}

.tail {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-left: auto;
}

.caret {
  color: var(--text-faint);
  font-size: 11px;
  transition: transform 0.15s;
}

.cluster.open .caret {
  transform: rotate(90deg);
}

.cluster-body {
  padding: 14px 16px;
  border-top: 1px solid var(--border);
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

.report-chips {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.report-chip {
  padding: 1px 7px;
  border: 1px solid var(--border);
  border-radius: 5px;
  background: var(--bg-panel);
  color: var(--text-dim);
  font-family: var(--mono);
  font-size: 10.5px;
  text-decoration: none;
}

.candidate,
.commit {
  padding: 8px 10px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--bg-panel);
  color: var(--text-dim);
  font-family: var(--mono);
  font-size: 11.5px;
}

.candidate {
  word-break: break-all;
}

.commit {
  overflow-wrap: anywhere;
}

.candidate.empty {
  border-style: dashed;
  color: var(--text-faint);
}

.phase-line {
  margin: 0;
  color: var(--text-dim);
  font-size: 12px;
}

.phase-line b {
  color: var(--text);
  font-family: var(--mono);
}

.error-copy {
  color: var(--red);
}

.commit {
  border-color: color-mix(in srgb, var(--green) 35%, transparent);
  background: color-mix(in srgb, var(--green) 6%, transparent);
}

.commit-head {
  display: flex;
  gap: 6px;
  align-items: baseline;
  min-width: 0;
}

.commit-subject {
  min-width: 0;
  overflow: hidden;
  color: var(--text);
  text-overflow: ellipsis;
  white-space: nowrap;
}

.commit-toggle {
  display: inline-flex;
  gap: 4px;
  align-items: center;
  margin-top: 8px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--blue);
  font: inherit;
  font-size: 11px;
  cursor: pointer;
}

.commit-toggle:hover {
  text-decoration: underline;
}

.commit-caret {
  font-size: 10px;
}

.commit-message {
  overflow: auto;
  max-height: 520px;
  margin-top: 9px;
  padding-top: 9px;
  border-top: 1px dashed var(--border);
  color: var(--text-dim);
  font-family:
    -apple-system, "SF Pro Text", "Segoe UI", Roboto, "PingFang SC",
    "Microsoft YaHei", sans-serif;
  font-size: 12px;
  line-height: 1.7;
  overflow-wrap: anywhere;
}

.commit-message :deep(p) {
  margin: 0 0 6px;
}

.commit-message :deep(p:last-child) {
  margin-bottom: 0;
}

.commit-message :deep(h1),
.commit-message :deep(h2),
.commit-message :deep(h3),
.commit-message :deep(h4),
.commit-message :deep(h5),
.commit-message :deep(h6) {
  margin: 9px 0 4px;
  color: var(--text);
  font-size: 12px;
  font-weight: 700;
  line-height: 1.5;
}

.commit-message :deep(h1:first-child),
.commit-message :deep(h2:first-child),
.commit-message :deep(h3:first-child),
.commit-message :deep(h4:first-child),
.commit-message :deep(h5:first-child),
.commit-message :deep(h6:first-child) {
  margin-top: 0;
}

.commit-message :deep(ul),
.commit-message :deep(ol) {
  margin: 3px 0 8px;
  padding-left: 18px;
}

.commit-message :deep(li) {
  margin: 1px 0;
}

.commit-message :deep(a) {
  color: var(--blue);
}

.commit-message :deep(code) {
  padding: 0 4px;
  border: 1px solid var(--border);
  border-radius: 4px;
  background: var(--bg-inset);
  color: var(--text);
  font-family: var(--mono);
  font-size: 10.5px;
  overflow-wrap: anywhere;
}

.commit-message :deep(pre) {
  overflow-x: auto;
  margin: 6px 0 8px;
  padding: 7px 9px;
  border: 1px solid var(--border);
  border-radius: 7px;
  background: var(--bg-inset);
}

.commit-message :deep(pre code) {
  padding: 0;
  border: 0;
  background: transparent;
  font-size: 10.5px;
  line-height: 1.55;
  white-space: pre;
}

.commit-message :deep(strong) {
  color: var(--text);
  font-weight: 650;
}

.commit-message :deep(em) {
  font-style: italic;
}

.commit-message :deep(hr) {
  margin: 9px 0;
  border: 0;
  border-top: 1px solid var(--border);
}

.evaluated-commit {
  display: flex;
  gap: 6px;
  align-items: center;
  margin-bottom: 6px;
  padding: 6px 9px;
  border: 1px dashed var(--border);
  border-radius: 8px;
  background: var(--bg-panel);
  font-family: var(--mono);
  font-size: 11.5px;
}

.commit-label {
  color: var(--text-faint);
}

.hash {
  color: var(--green);
  font-weight: 700;
  white-space: nowrap;
}

.reject-note {
  margin: 0;
  padding: 9px 12px;
  border: 1px dashed var(--border);
  border-radius: 8px;
  color: var(--text-dim);
  font-size: 12px;
}

.muted {
  color: var(--text-faint);
  font-size: 11.5px;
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
