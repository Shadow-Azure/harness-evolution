<script setup lang="ts">
import type { SessionFilters, SessionSort, SessionStatusFilter } from "../../api/sessions";
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from "vue";
import { useRoute, useRouter } from "vue-router";
import { useQuery, useQueryClient } from "@tanstack/vue-query";

import {
  useSessionBadCases,
  useSessionList,
  useSessionSummary,
  useSessionTree,
} from "../../composables/useSessions";
import { getAcquisitionStatus } from "../../api/acquisition";
import { queryKeys } from "../../api/queryKeys";
import { parseSessionDeepLink } from "../../router/deepLink";
import { workspacePath } from "../../router/workspace";
import { useWorkspaceId } from "../../composables/useWorkspaceId";
import SearchBox from "./components/SearchBox.vue";
import SessionList from "./components/SessionList.vue";
import SessionOverview from "./components/SessionOverview.vue";
import SortSelect from "./components/SortSelect.vue";
import StatusChips from "./components/StatusChips.vue";
import { SessionScrollMemory } from "../../utils/sessionScroll";

defineOptions({ name: "SessionsPage" });

const route = useRoute();
const router = useRouter();
const queryClient = useQueryClient();
const workspaceId = useWorkspaceId();
const pageRoot = ref<HTMLElement | null>(null);
const scrollMemory = new SessionScrollMemory();
const searchInput = ref(typeof route.query.q === "string" ? route.query.q : "");
const deepLinkNotice = ref("");
const pendingNotice = ref(false);
let noticeOwnedPath: string | null = null;
let scrollRestoreTimer: ReturnType<typeof setTimeout> | undefined;
let scrollRestoreSequence = 0;
let autoSelectionRevision = 0;
let listPanel: HTMLElement | null = null;
let overviewPanel: HTMLElement | null = null;
let initialResetTimers: ReturnType<typeof setTimeout>[] = [];
let cancelInitialReset: (() => void) | null = null;

const validStatuses = new Set<SessionStatusFilter>([
  "all",
  "ok",
  "problem",
  "partial",
  "fail",
]);
const validSorts = new Set<SessionSort>([
  "latest",
  "userTurns",
  "messages",
  "agents",
]);

const filters = computed<SessionFilters>(() => {
  const status = typeof route.query.status === "string"
    && validStatuses.has(route.query.status as SessionStatusFilter)
    ? route.query.status as SessionStatusFilter
    : "all";
  const sort = typeof route.query.sort === "string"
    && validSorts.has(route.query.sort as SessionSort)
    ? route.query.sort as SessionSort
    : "latest";
  return {
    q: typeof route.query.q === "string" ? route.query.q : "",
    status,
    sort,
    limit: 10,
  };
});

const rawSessionId = computed(() =>
  typeof route.params.sessionId === "string" ? route.params.sessionId : "",
);
const deepLinkResult = computed(() =>
  rawSessionId.value
    ? parseSessionDeepLink(
        rawSessionId.value,
        route.query as Record<string, unknown>,
      )
    : null,
);
const deepLinkError = computed(() =>
  deepLinkResult.value && !deepLinkResult.value.ok
    ? deepLinkResult.value
    : null,
);
const deepLinkState = computed(() =>
  deepLinkResult.value?.ok ? deepLinkResult.value.state : null,
);
const selectedId = computed(() => deepLinkState.value?.sessionId ?? "");
const activeStatus = computed<SessionStatusFilter>(() => {
  if (filters.value.status === "all" || filters.value.status === "ok") {
    return filters.value.status;
  }
  return "problem";
});

const listQuery = useSessionList(workspaceId, filters);
const summaryQuery = useSessionSummary(
  workspaceId,
  computed(() => selectedId.value || null),
);
const treeQuery = useSessionTree(
  workspaceId,
  computed(() => selectedId.value || null),
);
const problemsQuery = useSessionBadCases(
  workspaceId,
  computed(() => selectedId.value || null),
);
const acquisitionQuery = useQuery({
  queryKey: computed(() => [...queryKeys.acquisitionStatus, workspaceId.value]),
  queryFn: () => getAcquisitionStatus(workspaceId.value),
});

const expandedBySession = ref<Record<string, string[]>>({});

const items = computed(() => listQuery.data.value?.items ?? []);
const selectedItem = computed(
  () => items.value.find((item) => item.id === selectedId.value) ?? null,
);
const isListPending = computed(() => listQuery.isPending.value);
const isListSuccess = computed(() => listQuery.isSuccess.value);
const listError = computed(() => listQuery.error.value);
const isSearchActive = computed(
  () => (filters.value.q ?? "").trim().length > 0,
);
const listTotal = computed(
  () => listQuery.data.value?.total ?? items.value.length,
);
const pendingSessions = computed(
  () => listQuery.data.value?.pendingSessions ?? 0,
);
const isListEmpty = computed(
  () => isListSuccess.value && items.value.length === 0,
);
const countLabel = computed(() => {
  if (isListPending.value) return "加载中…";
  if (listQuery.isError.value) return "加载失败";
  if (!listQuery.data.value) return "—";
  return isSearchActive.value
    ? `命中 ${listTotal.value} 个`
    : `最新 ${items.value.length} / 总数 ${listTotal.value}`;
});
const isSummaryPending = computed(
  () => summaryQuery.isPending.value && Boolean(selectedId.value),
);
const summaryError = computed(() => summaryQuery.error.value);
const sessionTree = computed(() => treeQuery.data.value ?? null);
const parserVersions = computed(
  () => acquisitionQuery.data.value?.parserVersions ?? {},
);
const treeError = computed(() => treeQuery.error.value);
const isTreePending = computed(
  () => treeQuery.isPending.value && Boolean(selectedId.value),
);
const problems = computed(() => problemsQuery.data.value?.items ?? []);
const problemsError = computed(() => problemsQuery.error.value);
const isProblemsPending = computed(
  () => problemsQuery.isPending.value && Boolean(selectedId.value),
);
const overviewItem = computed(
  () => summaryQuery.data.value ?? selectedItem.value,
);
const expandedAgentIds = computed(
  () => expandedBySession.value[selectedId.value] ?? [],
);
const requestedAgentId = computed(
  () => deepLinkState.value?.agentId ?? null,
);
const mainAgentId = computed(
  () =>
    sessionTree.value?.agents.find((agent) => agent.kind === "main")?.agentId
    ?? null,
);
const activeAgentId = computed(() => {
  const requested = requestedAgentId.value;
  if (!requested) {
    return mainAgentId.value;
  }
  if (!sessionTree.value) {
    return requested;
  }
  return sessionTree.value.agents.some((agent) => agent.agentId === requested)
    ? requested
    : mainAgentId.value;
});
const requestedEventIndex = computed(
  () => deepLinkState.value?.eventIndex ?? null,
);
const activeEventIndex = computed(() => {
  const agentId = requestedAgentId.value;
  const eventIndex = requestedEventIndex.value;
  if (!agentId || eventIndex === null || !sessionTree.value) {
    return null;
  }
  const agent = sessionTree.value.agents.find(
    (candidate) => candidate.agentId === agentId,
  );
  return agent && eventIndex >= 0 && eventIndex < agent.events.length
    ? eventIndex
    : null;
});

/**
 * Build one session route inside the current workspace shell.
 * @param sessionId Selected root session, or null for the list.
 * @returns App-relative workspace session path.
 */
function sessionPath(sessionId: string | null = null): string {
  return workspacePath(
    workspaceId.value,
    sessionId ? `sessions/${encodeURIComponent(sessionId)}` : "sessions",
  );
}

function routeWithFilters(
  overrides: Partial<SessionFilters>,
  preserveDeepLink = true,
) {
  const next: Record<string, string> = {};
  for (const [key, value] of Object.entries({
    q: filters.value.q,
    status: filters.value.status,
    sort: filters.value.sort,
    ...overrides,
  })) {
    if (value && !(key === "status" && value === "all") && !(key === "sort" && value === "latest")) {
      next[key] = String(value);
    }
  }
  if (preserveDeepLink && deepLinkState.value?.agentId) {
    next.agent = deepLinkState.value.agentId;
    if (deepLinkState.value.eventIndex !== null) {
      next.evidence = String(deepLinkState.value.eventIndex);
    }
  }
  return next;
}

function sameStringQuery(
  current: Record<string, unknown>,
  next: Record<string, string>,
) {
  const currentEntries = Object.entries(current)
    .map(([key, value]) => [key, typeof value === "string" ? value : null] as const)
    .sort(([left], [right]) => left.localeCompare(right));
  const nextEntries = Object.entries(next)
    .sort(([left], [right]) => left.localeCompare(right));
  return currentEntries.length === nextEntries.length
    && currentEntries.every(([key, value], index) =>
      value !== null
      && key === nextEntries[index]?.[0]
      && value === nextEntries[index]?.[1],
    );
}

function ownDeepLinkNotice(message: string, targetPath: string, query: Record<string, string>) {
  deepLinkNotice.value = message;
  noticeOwnedPath = router.resolve({ path: targetPath, query }).fullPath;
}

async function updateFilter(overrides: Partial<SessionFilters>) {
  deepLinkNotice.value = "";
  await router.push({
    path: sessionPath(selectedId.value || null),
    query: routeWithFilters(overrides),
  });
}

function updateSearch(value: string) {
  searchInput.value = value;
}

function forgetCachedLatest(status: SessionStatusFilter, sort: SessionSort) {
  queryClient.removeQueries({
    queryKey: queryKeys.sessionList(workspaceId.value, {
      q: "",
      status,
      sort,
      limit: 10,
    }),
    exact: true,
  });
}

async function submitSearch() {
  const nextQuery = searchInput.value.trim();
  searchInput.value = nextQuery;
  if (nextQuery === (filters.value.q ?? "").trim()) return;
  if (!nextQuery) {
    await restoreLatest();
    return;
  }
  pendingNotice.value = false;
  deepLinkNotice.value = "";
  await router.push({
    path: sessionPath(null),
    query: routeWithFilters({ q: nextQuery }, false),
  });
}

async function restoreLatest() {
  searchInput.value = "";
  pendingNotice.value = false;
  deepLinkNotice.value = "";
  forgetCachedLatest("all", "latest");
  await router.push({
    path: sessionPath(null),
    query: {},
  });
}

function updateStatus(value: SessionStatusFilter) {
  void updateFilter({ status: value });
}

function updateSort(value: SessionSort) {
  void updateFilter({ sort: value });
}

function selectSession(sessionId: string) {
  deepLinkNotice.value = "";
  void router.push({
    path: sessionPath(sessionId),
    query: routeWithFilters({}, false),
  });
}

function toggleExpanded(agentId: string) {
  if (!selectedId.value) return;
  const current = expandedBySession.value[selectedId.value] ?? [];
  expandedBySession.value = {
    ...expandedBySession.value,
    [selectedId.value]: current.includes(agentId)
      ? current.filter((id) => id !== agentId)
      : [...current, agentId],
  };
}

function collapseAllBranches() {
  if (!selectedId.value) return;
  expandedBySession.value = {
    ...expandedBySession.value,
    [selectedId.value]: [],
  };
}

function agentAncestors(
  agents: NonNullable<typeof sessionTree.value>["agents"],
  targetAgentId: string,
): string[] {
  const byId = new Map(agents.map((agent) => [agent.agentId, agent]));
  const ancestors: string[] = [];
  const seen = new Set<string>([targetAgentId]);
  let parentId = byId.get(targetAgentId)?.parentAgentId ?? null;
  while (parentId && !seen.has(parentId)) {
    ancestors.push(parentId);
    seen.add(parentId);
    parentId = byId.get(parentId)?.parentAgentId ?? null;
  }
  return ancestors;
}

function selectAgent(agentId: string) {
  if (!selectedId.value) return;
  deepLinkNotice.value = "";
  void router.push({
    path: sessionPath(selectedId.value),
    query: {
      ...routeWithFilters({}, false),
      agent: agentId,
    },
  });
}

function panelScrollTop(selector: string): number {
  return pageRoot.value?.querySelector<HTMLElement>(selector)?.scrollTop ?? 0;
}

function savePanelScroll(sessionId: string) {
  if (!sessionId) return;
  scrollMemory.save(sessionId, {
    list: panelScrollTop(".session-list"),
    overview: panelScrollTop(".overview"),
  });
}

function rememberPanelScroll() {
  if (selectedId.value) savePanelScroll(selectedId.value);
}

function bindScrollPanels() {
  const list = pageRoot.value?.querySelector<HTMLElement>(".session-list");
  const overview = pageRoot.value?.querySelector<HTMLElement>(".overview");
  if (list !== listPanel) {
    listPanel?.removeEventListener("scroll", rememberPanelScroll);
    listPanel = list ?? null;
    listPanel?.addEventListener("scroll", rememberPanelScroll, { passive: true });
  }
  if (overview !== overviewPanel) {
    overviewPanel?.removeEventListener("scroll", rememberPanelScroll);
    overviewPanel = overview ?? null;
    overviewPanel?.addEventListener("scroll", rememberPanelScroll, { passive: true });
  }
}

function restorePanelScroll(sessionId: string) {
  scrollRestoreSequence += 1;
  const sequence = scrollRestoreSequence;
  clearTimeout(scrollRestoreTimer);
  const apply = async (delay: number) => {
    if (delay > 0) {
      await new Promise<void>((resolve) => {
        scrollRestoreTimer = setTimeout(resolve, delay);
      });
    }
    if (sequence !== scrollRestoreSequence || selectedId.value !== sessionId) {
      return;
    }
    await nextTick();
    bindScrollPanels();
    const position = scrollMemory.get(sessionId);
    const list = pageRoot.value?.querySelector<HTMLElement>(".session-list");
    const overview = pageRoot.value?.querySelector<HTMLElement>(".overview");
    if (list) list.scrollTop = position.list;
    if (overview) overview.scrollTop = position.overview;
  };
  void apply(0);
  void apply(60);
  void apply(220);
}

function focusBadCase(badCaseId: string) {
  cancelInitialReset?.();
  cancelInitialReset = null;
  scrollRestoreSequence += 1;
  clearTimeout(scrollRestoreTimer);
  scrollRestoreTimer = undefined;

  if (!selectedId.value || !sessionTree.value) return;
  const problem =
    problems.value.find((item) => item.badCaseId === badCaseId)
    ?? sessionTree.value.badCases.find(
      (item) => item.badCaseId === badCaseId,
    );
  if (!problem) return;
  const ancestors = agentAncestors(
    sessionTree.value.agents,
    problem.anchor.agentId,
  );
  if (ancestors.length === 0) return;
  const current = expandedBySession.value[selectedId.value] ?? [];
  const expanded = [...new Set([...current, ...ancestors])];
  if (expanded.length === current.length) return;
  expandedBySession.value = {
    ...expandedBySession.value,
    [selectedId.value]: expanded,
  };
}

watch(
  selectedId,
  (next, previous) => {
    if (
      previous &&
      !scrollMemory.has(previous) &&
      (panelScrollTop(".session-list") > 0 || panelScrollTop(".overview") > 0)
    ) {
      savePanelScroll(previous);
    }
    if (next) restorePanelScroll(next);
  },
  { flush: "pre" },
);

watch(
  () => summaryQuery.data.value?.id,
  (id) => {
    if (id && id === selectedId.value) restorePanelScroll(id);
  },
  { flush: "post" },
);

watch(
  () => route.query.q,
  (value) => {
    searchInput.value = typeof value === "string" ? value : "";
  },
);

watch(
  () => route.fullPath,
  (fullPath) => {
    if (noticeOwnedPath !== null && fullPath !== noticeOwnedPath) {
      deepLinkNotice.value = "";
      noticeOwnedPath = null;
    }
  },
);

watch(
  [deepLinkResult, () => route.query],
  ([result]) => {
    if (!result?.ok) return;
    const next = routeWithFilters({}, false);
    Object.assign(next, result.canonicalQuery);
    if (sameStringQuery(route.query, next)) return;
    void router.replace({
      path: sessionPath(result.state.sessionId),
      query: next,
    });
  },
  { immediate: true, flush: "post" },
);

watch(
  [items, selectedId, isListSuccess, deepLinkError],
  async ([currentItems, currentId, success, invalidLink]) => {
    const revision = ++autoSelectionRevision;
    if (!success) return;
    if (invalidLink) return;
    if (!currentId) {
      const firstId = currentItems[0]?.id;
      if (!firstId) return;
      await nextTick();
      await new Promise<void>((resolve) => requestAnimationFrame(() => resolve()));
      if (revision !== autoSelectionRevision || selectedId.value) return;
      void router.replace({
        path: sessionPath(firstId),
        query: routeWithFilters({}),
      });
    }
  },
  { immediate: true },
);

watch(
  [
    selectedId,
    requestedAgentId,
    requestedEventIndex,
    () => treeQuery.data.value,
  ],
  ([currentId, , , currentTree]) => {
    const currentAgents = currentTree?.agents;
    if (!currentId || !currentAgents?.length) return;
    const requested = requestedAgentId.value;
    if (
      !requested &&
      currentAgents.some((agent) => agent.kind === "main")
    ) {
      return;
    }
    if (!requested) return;
    const agent = currentAgents.find(
      (candidate) => candidate.agentId === requested,
    );
    if (!agent) {
      const targetPath = sessionPath(currentId);
      const targetQuery = routeWithFilters({}, false);
      ownDeepLinkNotice(
        "链接中的 Agent 已不存在，已返回主会话。",
        targetPath,
        targetQuery,
      );
      void router.replace({
        path: targetPath,
        query: targetQuery,
      });
      return;
    }
    const requiredExpanded = agentAncestors(currentAgents, agent.agentId);
    const currentExpanded = expandedBySession.value[currentId] ?? [];
    const missingExpanded = requiredExpanded.filter(
      (agentId) => !currentExpanded.includes(agentId),
    );
    if (missingExpanded.length > 0) {
      expandedBySession.value = {
        ...expandedBySession.value,
        [currentId]: [...currentExpanded, ...missingExpanded],
      };
    }
    if (
      requestedEventIndex.value !== null &&
      (requestedEventIndex.value < 0 ||
        requestedEventIndex.value >= agent.events.length)
    ) {
      const targetPath = sessionPath(currentId);
      const targetQuery = {
        ...routeWithFilters({}, false),
        agent: agent.agentId,
      };
      ownDeepLinkNotice(
        "链接中的证据位置无效，已定位到 Agent。",
        targetPath,
        targetQuery,
      );
      void router.replace({
        path: targetPath,
        query: targetQuery,
      });
      return;
    }
  },
  { immediate: true },
);

onMounted(() => {
  void nextTick().then(() => {
    bindScrollPanels();
    if (selectedId.value) restorePanelScroll(selectedId.value);
    const resetPanels = () => {
      const list = pageRoot.value?.querySelector<HTMLElement>(".session-list");
      const overview = pageRoot.value?.querySelector<HTMLElement>(".overview");
      if (list) list.scrollTop = 0;
      if (overview) overview.scrollTop = 0;
    };
    initialResetTimers = [0, 250, 750].map(
      (delay) => setTimeout(resetPanels, delay),
    );
    const cancel = () => {
      for (const timer of initialResetTimers) clearTimeout(timer);
      initialResetTimers = [];
    };
    cancelInitialReset = cancel;
    pageRoot.value?.addEventListener("wheel", cancel, {
      capture: true,
      once: true,
      passive: true,
    });
  });
});

onBeforeUnmount(() => {
  savePanelScroll(selectedId.value);
  scrollRestoreSequence += 1;
  clearTimeout(scrollRestoreTimer);
  scrollRestoreTimer = undefined;
  listPanel?.removeEventListener("scroll", rememberPanelScroll);
  overviewPanel?.removeEventListener("scroll", rememberPanelScroll);
  listPanel = null;
  overviewPanel = null;
  for (const timer of initialResetTimers) clearTimeout(timer);
  initialResetTimers = [];
  cancelInitialReset?.();
  cancelInitialReset = null;
});
</script>

<template>
  <section
    ref="pageRoot"
    class="session-browser"
    :data-selected-id="selectedId"
  >
    <aside class="sidebar">
      <header class="sidebar-head">
        <div class="sidebar-title">
          <h1>Session 浏览器</h1>
          <div class="sidebar-meta">
            <span
              class="count"
              data-testid="session-browser-count"
            >
              {{ countLabel }}
            </span>
            <button
              v-if="pendingSessions > 0"
              class="pending-badge"
              type="button"
              data-testid="session-pending-badge"
              :aria-controls="pendingNotice ? 'session-pending-hint' : undefined"
              :aria-expanded="pendingNotice"
              @click="pendingNotice = !pendingNotice"
            >
              {{ pendingSessions }} 个待同步
            </button>
          </div>
        </div>
        <SearchBox
          :model-value="searchInput"
          @submit="submitSearch"
          @update:model-value="updateSearch"
        />
        <p
          v-if="pendingNotice && pendingSessions > 0"
          id="session-pending-hint"
          class="pending-hint"
          data-testid="session-pending-hint"
        >
          待同步表示 bad case 已上报但轨迹尚未归一化；列表只展示已归一化
          Session，补齐后刷新页面可见。
        </p>
        <div class="filters">
          <div class="filter-row">
            <span class="filter-label">状态</span>
            <StatusChips
              :model-value="activeStatus"
              @update:model-value="updateStatus"
            />
          </div>
          <div class="filter-row">
            <span class="filter-label">排序</span>
            <SortSelect
              :model-value="filters.sort ?? 'latest'"
              @update:model-value="updateSort"
            />
          </div>
        </div>
        <p
          v-if="deepLinkError || deepLinkNotice"
          class="deep-link-notice"
          data-testid="deep-link-notice"
          role="alert"
        >
          {{ deepLinkError?.message ?? deepLinkNotice }}
        </p>
      </header>
      <SessionList
        :items="items"
        :selected-id="selectedId"
        :loading="isListPending"
        :error="listError"
        :search-query="filters.q ?? ''"
        :filter-active="filters.status !== 'all'"
        :pending-sessions="pendingSessions"
        @reset="restoreLatest"
        @retry="listQuery.refetch"
        @select="selectSession"
      />
    </aside>
    <SessionOverview
      v-if="!deepLinkError"
      :wid="workspaceId"
      :active-agent-id="activeAgentId"
      :active-event-index="activeEventIndex"
      :expanded-agent-ids="expandedAgentIds"
      :item="overviewItem"
      :loading="isSummaryPending"
      :problems="problems"
      :problems-error="problemsError"
      :problems-loading="isProblemsPending"
      :list-empty="isListEmpty"
      :filter-active="filters.status !== 'all'"
      :pending-sessions="pendingSessions"
      :search-active="isSearchActive"
      :tree="sessionTree"
      :parser-versions="parserVersions"
      :tree-error="treeError"
      :tree-loading="isTreePending"
      :error="summaryError"
      @badcase-select="focusBadCase"
      @collapse-all="collapseAllBranches"
      @node-select="selectAgent"
      @problems-retry="problemsQuery.refetch"
      @retry="summaryQuery.refetch"
      @toggle-expanded="toggleExpanded"
      @tree-retry="treeQuery.refetch"
    />
    <section
      v-else
      class="overview"
      data-testid="deep-link-error"
    >
      <div class="deep-link-error">
        <strong>Session 深链无效</strong>
        <span>{{ deepLinkError.message }}</span>
      </div>
    </section>
  </section>
</template>

<style scoped>
.session-browser {
  display: grid;
  grid-template-columns: 360px minmax(0, 1fr);
  width: 100%;
  height: calc(100vh - var(--shell-header-height));
  height: calc(100dvh - var(--shell-header-height));
  min-height: 0;
  overflow: hidden;
  background: var(--bg);
}

.sidebar {
  display: grid;
  grid-template-rows: auto minmax(0, 1fr);
  min-width: 0;
  min-height: 0;
  border-right: 1px solid var(--border);
  background: var(--bg-panel);
}

.sidebar-head {
  display: grid;
  gap: 9px;
  padding: 13px 11px 10px;
  border-bottom: 1px solid var(--border);
}

.sidebar-title {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}

.sidebar-title h1 {
  margin: 0;
  color: var(--text);
  font-size: 14px;
  font-weight: 650;
}

.count {
  color: var(--text-faint);
  font-family: var(--mono);
  font-size: 11px;
  white-space: nowrap;
}

.sidebar-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.pending-badge {
  padding: 1px 7px;
  border: 1px solid color-mix(in srgb, var(--orange) 38%, var(--border));
  border-radius: 999px;
  background: color-mix(in srgb, var(--orange) 8%, var(--bg-card));
  color: var(--orange);
  font: inherit;
  font-size: 10px;
  white-space: nowrap;
  cursor: pointer;
}

.pending-badge:hover,
.pending-badge[aria-expanded="true"] {
  border-color: var(--orange);
}

.pending-hint {
  margin: 0;
  padding: 6px 8px;
  border: 1px solid color-mix(in srgb, var(--orange) 30%, var(--border));
  border-radius: 7px;
  background: color-mix(in srgb, var(--orange) 6%, var(--bg-card));
  color: var(--text-dim);
  font-size: 10.5px;
  line-height: 1.5;
}

.filters {
  display: grid;
  gap: 8px;
}

.filter-row {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.filter-label {
  width: 28px;
  flex-shrink: 0;
  color: var(--text-faint);
  font-size: 11px;
}

.deep-link-notice {
  margin: 0;
  padding: 6px 8px;
  border: 1px solid color-mix(in srgb, var(--orange) 32%, var(--border));
  border-radius: 7px;
  background: color-mix(in srgb, var(--orange) 7%, var(--bg-card));
  color: var(--text-dim);
  font-size: 11px;
  line-height: 1.5;
}

.overview {
  min-width: 0;
  min-height: 0;
  overflow-y: auto;
  padding: 18px 20px;
}

.deep-link-error {
  display: grid;
  gap: 6px;
  padding: 16px;
  border: 1px solid var(--state-error-border);
  border-left: 3px solid var(--red);
  border-radius: var(--radius-md);
  background: var(--state-error-surface);
  color: var(--text-dim);
}

.deep-link-error strong {
  color: var(--state-error-text);
}

@media (max-width: 860px) {
  .session-browser {
    grid-template-columns: 1fr;
    height: auto;
    max-height: none;
    overflow: visible;
  }

  .sidebar {
    height: auto;
    max-height: none;
    border-right: 0;
    border-bottom: 1px solid var(--border);
  }

  .session-list {
    max-height: 58vh;
  }
}
</style>
