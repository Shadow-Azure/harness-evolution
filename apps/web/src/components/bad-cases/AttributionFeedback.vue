<script setup lang="ts">
import type { AttributionReview, FeedbackNotes, FeedbackWrite, ReportFeedback } from "@harness/contracts";
import { useQueryClient } from "@tanstack/vue-query";
import { computed, nextTick, ref, useId, watch } from "vue";
import { ElMessage } from "element-plus/es/components/message/index";

import { writeFeedback } from "../../api/attributionFeedback";
import { queryKeys } from "../../api/queryKeys";
import { formatApiError } from "../../app/apiError";

type Direction = FeedbackWrite["vote"];
type Reason = NonNullable<FeedbackNotes["reasons"]>[number];
const props = defineProps<{
  wid: string; caseId: string; reportId: string; revision: string; title: string;
  target: string; targetVersion?: string | null; member?: string | null; skill?: string | null;
  mine?: ReportFeedback | null; runId?: string; review?: AttributionReview | null;
  canAdjust?: boolean; attributed?: boolean; excluded?: boolean;
}>();
const query = useQueryClient();
const saved = ref<ReportFeedback | null>(props.mine ?? null);
const drawer = ref<HTMLDialogElement>();
const titleId = useId();
const direction = ref<Direction>("down");
const busy = ref(false);
const error = ref("");
const retryVote = ref(false);
const exclude = ref(false);
const notes = ref<FeedbackNotes>({ reasons: [], comment: "" });
const reasonOptions: Record<Direction, Partial<Record<Reason, string>>> = {
  up: { target_correct: "归因对象准确", evidence_sufficient: "证据充分", reasoning_clear: "推理清晰" },
  down: { wrong_target: "归因对象有误", wrong_category: "问题分类有误", unsupported_evidence: "证据不支持结论", faulty_reasoning: "推理有误" },
};
const eligible = computed(() => props.canAdjust && props.review?.phase === "review" && props.attributed && !props.excluded);
const exclusionHint = computed(() => {
  if (!props.attributed) return "该报告的结论无需参与本次聚类。";
  if (props.excluded) return "本条归因已从本次运行移出。";
  if (eligible.value) return "仅影响本次运行的聚类和后续迭代，确认名单前可恢复。";
  return props.review?.phase === "review" ? "运行管理员可调整当前名单。" : "本次聚类名单已锁定，仍可补充评价。";
});
watch(() => props.mine, value => {
  if (value && value.version >= (saved.value?.version ?? 0)) saved.value = value;
});
watch(eligible, value => { if (!value) exclude.value = false; });

function refreshViews() {
  void query.invalidateQueries({ queryKey: queryKeys.attribution(props.wid, props.caseId, props.reportId) });
  void query.invalidateQueries({ queryKey: queryKeys.evolutionRuns(props.wid) });
}
async function mutate(action: FeedbackWrite["action"]): Promise<boolean> {
  if (busy.value) return false;
  busy.value = true;
  error.value = "";
  retryVote.value = false;
  try {
    const result = await writeFeedback(props.wid, {
      action, vote: direction.value, badCaseId: props.caseId, attributionId: props.reportId,
      reportRevision: props.revision, version: saved.value?.version ?? 0, runId: props.runId,
      exclude: action === "annotate" && eligible.value === true && exclude.value,
      reviewVersion: props.review?.version,
      ...(action === "annotate" && { notes: { ...notes.value, category: notes.value.expected === "attributed" ? notes.value.category : null } }),
    });
    saved.value = result;
    if (result.inputChange === "locked") ElMessage.info("补充反馈已保存，聚类名单已锁定。");
    refreshViews();
    return true;
  } catch (cause) {
    error.value = formatApiError(cause, "归因反馈保存失败，请重试。").message;
    retryVote.value = action === "vote";
    refreshViews();
    return false;
  } finally {
    busy.value = false;
  }
}
async function choose(value: Direction) {
  if (busy.value) return;
  const existing = saved.value?.vote === value;
  direction.value = value;
  const previous = existing ? saved.value : null;
  notes.value = { reasons: [...(previous?.reasons ?? [])], expected: previous?.expected ?? null,
    category: previous?.category ?? null, comment: previous?.comment ?? "" };
  exclude.value = false;
  error.value = "";
  retryVote.value = false;
  if (props.runId || value === "down" || existing) {
    await nextTick();
    drawer.value?.showModal();
  }
  if (!existing) await mutate("vote");
}
function toggleReason(reason: Reason) {
  const current = notes.value.reasons ?? [];
  notes.value.reasons = current.includes(reason) ? current.filter(item => item !== reason) : [...current, reason];
}
async function finish(action: "annotate" | "withdraw") {
  if (await mutate(action)) drawer.value?.close();
}
</script>

<template>
  <div class="feedback-tools">
    <button
      v-for="d in (['up', 'down'] as const)"
      :key="d"
      type="button"
      class="vote"
      :class="d"
      :aria-pressed="saved?.vote === d"
      :disabled="busy"
      @click="choose(d)"
    >
      <svg
        viewBox="0 0 24 24"
        width="14"
        height="14"
        fill="none"
        stroke="currentColor"
        stroke-width="1.7"
        aria-hidden="true"
        :class="{ flip: d === 'down' }"
      >
        <path d="M3 10h4v11H3z M7 11l5-8c.8-1.2 2.9-.4 2.6 1.3L13.8 9h5.6a2 2 0 0 1 2 2.4l-1.5 7.5a2.5 2.5 0 0 1-2.5 2H10l-3-2z" />
      </svg>{{ d === "up" ? "准确" : "有误" }}
    </button>
    <span
      v-if="error && !drawer?.open"
      class="error"
      role="alert"
    >{{ error }}</span>
    <dialog
      ref="drawer"
      class="feedback-drawer"
      :aria-labelledby="titleId"
      @click="($event.target === drawer) && drawer?.close()"
    >
      <div class="drawer-content">
        <header>
          <h2 :id="titleId">
            补充归因反馈
          </h2>
          <small role="status">{{ busy ? "记录中…" : error ? "记录失败" : "已记录" }}</small>
          <button
            type="button"
            class="close"
            aria-label="关闭补充反馈"
            @click="drawer?.close()"
          >
            ×
          </button>
        </header>
        <div class="drawer-body">
          <p class="subject">
            <strong>{{ direction === "up" ? "准确" : "有误" }}</strong> {{ title }}
          </p>
          <dl>
            <dt>来源 bad case</dt><dd>{{ caseId }}</dd>
            <dt>归因报告</dt><dd>{{ reportId }}</dd>
            <dt>被归因对象</dt><dd>
              {{ target }}<template v-if="targetVersion">
                @ {{ targetVersion }}
              </template>
            </dd>
            <template v-if="member">
              <dt>成员</dt><dd>{{ member }}</dd>
            </template>
            <dt>归因 Skill</dt><dd>{{ skill || "未记录" }}</dd>
          </dl>
          <fieldset>
            <legend>{{ direction === "up" ? "哪些地方准确？" : "哪些地方有误？" }} <small>选填，可多选</small></legend>
            <div class="reasons">
              <button
                v-for="(label, key) in reasonOptions[direction]"
                :key="key"
                type="button"
                class="vote"
                :aria-pressed="notes.reasons?.includes(key)"
                @click="toggleReason(key)"
              >
                {{ label }}
              </button>
            </div>
          </fieldset>
          <label v-if="direction === 'down'">预期归因结论 <small>选填</small>
            <select v-model="notes.expected"><option :value="null">请选择</option><option value="attributed">可归因到本对象</option><option value="non_target">非该对象问题</option><option value="inconclusive">归因证据不足</option></select>
          </label>
          <label v-if="direction === 'down' && notes.expected === 'attributed'">预期问题分类 <small>选填</small>
            <select v-model="notes.category"><option :value="null">请选择</option><option value="model">模型</option><option value="prompt">提示词</option><option value="error">错误</option><option value="flow">流程</option><option value="context">上下文</option></select>
          </label>
          <label>补充说明 <small>选填</small>
            <textarea
              v-model="notes.comment"
              rows="4"
              maxlength="500"
              placeholder="哪些证据或判断值得保留或改进？"
            />
            <small class="count">{{ notes.comment.length }} / 500</small>
          </label>
          <div
            v-if="runId && direction === 'down'"
            class="scope"
          >
            <label v-if="eligible"><input
              v-model="exclude"
              type="checkbox"
            > 从本次运行移出这条归因</label>
            <small>{{ exclusionHint }}</small>
          </div>
          <p
            v-if="error"
            class="error"
            role="alert"
          >
            {{ error }}
            <button
              v-if="retryVote"
              type="button"
              class="link"
              @click="mutate('vote')"
            >
              重试记录
            </button>
          </p>
        </div>
        <footer>
          <button
            type="button"
            class="link"
            :disabled="busy || retryVote"
            @click="finish('withdraw')"
          >
            撤回评价
          </button>
          <button
            type="button"
            class="vote"
            @click="drawer?.close()"
          >
            关闭
          </button>
          <button
            type="button"
            class="primary"
            :disabled="busy || retryVote"
            @click="finish('annotate')"
          >
            {{ exclude && eligible ? "保存并移出" : "保存补充" }}
          </button>
        </footer>
      </div>
    </dialog>
  </div>
</template>

<style scoped>
.feedback-tools,.reasons,header,footer,.subject {display:flex;align-items:center;gap:6px}
.feedback-tools {flex-wrap:wrap;min-width:max-content}
button {font:inherit;cursor:pointer}
button:disabled {opacity:.55;cursor:default}
.vote,.primary {display:inline-flex;align-items:center;justify-content:center;gap:4px;padding:4px 9px;border:1px solid var(--border);border-radius:7px;background:var(--bg-card);color:var(--text-dim);font-size:12px;white-space:nowrap}
.vote[aria-pressed=true] {color:var(--blue);border-color:var(--blue);background:color-mix(in srgb,var(--blue) 8%,var(--bg-card))}
.down[aria-pressed=true] {color:var(--red);border-color:var(--red);background:color-mix(in srgb,var(--red) 6%,var(--bg-card))}
.flip {transform:rotate(180deg)}
.feedback-drawer {position:fixed;inset:0 0 0 auto;margin:0;padding:0;width:min(416px,100%);max-width:100%;height:100dvh;max-height:100dvh;border:0;border-left:1px solid var(--border);background:var(--bg-card);color:var(--text);font:inherit;box-sizing:border-box;text-align:left;white-space:normal}
.feedback-drawer::backdrop {background:color-mix(in srgb,var(--text) 30%,transparent)}
.drawer-content {display:flex;height:100%;flex-direction:column}
header,footer {padding:14px 18px;border-bottom:1px solid var(--border)}
header h2 {font-size:17px;margin:0}
.close,.link {border:0;background:transparent;color:var(--blue)}
.close {margin-left:auto;font-size:22px;color:var(--text-dim)}
.drawer-body {padding:4px 18px 20px;overflow:auto;flex:1;min-height:0;font-size:13px}
.subject {gap:8px}.subject strong {color:var(--blue)}
dl,.scope {background:var(--bg-inset);border:1px solid var(--border);border-radius:8px;padding:10px 12px}
dl {display:grid;grid-template-columns:auto 1fr;gap:6px 12px;margin-bottom:18px}
dt,small {font-size:11px;color:var(--text-faint)} dd {margin:0;overflow-wrap:anywhere;font-family:var(--mono)}
fieldset {border:0;padding:0;margin:0 0 16px} legend {padding:0;margin-bottom:7px}.reasons {flex-wrap:wrap}
.drawer-body>label {display:block;margin:14px 0}
select,textarea {display:block;width:100%;margin-top:5px;padding:7px 9px;color:var(--text);border:1px solid var(--border);border-radius:7px;background:var(--bg-card);font:inherit;box-sizing:border-box}
textarea {resize:vertical}.count {display:block;text-align:right}
.scope label {display:block;margin-bottom:4px}
footer {gap:8px;border:0;border-top:1px solid var(--border)}
footer .link {margin-right:auto}.primary {background:var(--blue);border-color:var(--blue);color:var(--bg-card)}
.error {color:var(--red);font-size:12px}
</style>
