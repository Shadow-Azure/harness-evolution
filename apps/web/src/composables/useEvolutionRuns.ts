import { keepPreviousData, useQuery } from "@tanstack/vue-query";
import { computed, toValue, type MaybeRefOrGetter } from "vue";

import {
  listEvolutionRuns,
  type EvolutionRunsQuery,
} from "../api/evolutionRuns";
import { queryKeys } from "../api/queryKeys";

const ACTIVE_STATUSES = new Set(["preparing", "running", "blocked"]);

/**
 * Read the filtered, server-paged evolution run list of one workspace.
 * @param workspaceId Workspace route identifier.
 * @param query Creation-time, status, object, policy, and page filters.
 * @returns Query state for the flat run list page.
 */
export function useEvolutionRuns(
  workspaceId: MaybeRefOrGetter<string>,
  query: MaybeRefOrGetter<EvolutionRunsQuery> = {},
) {
  return useQuery({
    queryKey: computed(() => [
      ...queryKeys.evolutionRuns(toValue(workspaceId)),
      toValue(query),
    ]),
    queryFn: () => listEvolutionRuns(toValue(workspaceId), toValue(query)),
    enabled: computed(() => toValue(workspaceId).length > 0),
    placeholderData: keepPreviousData,
    refetchInterval: (result) => {
      const items = result.state.data?.items ?? [];
      if (items.some(run => run.controlState === "pause_requested")) return 1_000;
      return items.some(run => ACTIVE_STATUSES.has(run.status)) ? 15_000 : false;
    },
  });
}
