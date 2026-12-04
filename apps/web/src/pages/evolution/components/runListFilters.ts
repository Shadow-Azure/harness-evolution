/** Filter state shared by the evolution run list page and its filter header. */

/** Status buckets offered by the run-list filter; `all` disables the filter. */
export type RunListStatus = "all" | "active" | "paused" | "done" | "failed";

/** Policy presets offered by the run-list filter; `all` disables the filter. */
export type RunListPolicy = "all" | "default" | "custom";

/** Filter values shared by the page and the list header; empty dates mean no bound. */
export interface RunListFilters {
  from: string;
  to: string;
  status: RunListStatus;
  object: string;
  policy: RunListPolicy;
}

/** Default filter state that clears every bound and shows the first page. */
export const DEFAULT_RUN_LIST_FILTERS: RunListFilters = {
  from: "",
  to: "",
  status: "all",
  object: "all",
  policy: "all",
};
