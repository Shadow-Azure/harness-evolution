import type {
  AttributionJobList,
  AttributionJobView,
  AttributionPreviewRequest,
  AttributionPreviewResult,
  EvolutionRetryAccepted,
  EvolutionStep,
  EvolutionStepKey,
  EvolutionRunDetail,
  EvolutionRunControl,
  EvolutionRunEventLevel,
  EvolutionRunEventPage,
  EvolutionRunPage,
  PotentialPreviewRequest,
  PotentialPreviewResult,
  PreviewCondition,
  ProbeQueryRequest,
  ProbeQueryResult,
  RunAccepted,
  SessionPreviewResult,
  SessionsPreviewRequest,
  TargetHintResult,
} from "@harness/contracts";

import { request } from "./http";

function workspaceEvolutionPath(workspaceId: string, suffix: string): string {
  return `/api/workspaces/${encodeURIComponent(workspaceId)}/evolution${suffix}`;
}

/**
 * Request a cooperative pause at the next safe checkpoint.
 * @param workspaceId Owning workspace identifier.
 * @param runId Existing run identifier.
 * @returns Authoritative control state and available actions.
 */
export function pauseEvolutionRun(workspaceId: string, runId: string): Promise<EvolutionRunControl> {
  return request<EvolutionRunControl>(
    workspaceEvolutionPath(workspaceId, `/runs/${encodeURIComponent(runId)}/pause`),
    { method: "POST" }, { acceptedStatuses: [200, 202] },
  );
}

/**
 * Continue a paused run using its persisted inputs and checkpoint.
 * @param workspaceId Owning workspace identifier.
 * @param runId Existing run identifier.
 * @returns Authoritative control state and available actions.
 */
export function resumeEvolutionRun(workspaceId: string, runId: string): Promise<EvolutionRunControl> {
  return request<EvolutionRunControl>(
    workspaceEvolutionPath(workspaceId, `/runs/${encodeURIComponent(runId)}/resume`),
    { method: "POST" }, { acceptedStatuses: [200, 202] },
  );
}

/** Optional filters and page cursor for the production run list. */
export interface EvolutionRunsQuery {
  from?: string;
  to?: string;
  status?: "all" | "active" | "paused" | "done" | "failed";
  object?: string;
  policy?: "all" | "default" | "custom";
  page?: number;
  pageSize?: number;
}

/**
 * Read one filtered, flat page of evolution runs owned by one workspace.
 * @param workspaceId Route workspace identifier.
 * @param query Creation-time, status, object, policy, and page filters.
 * @returns The requested run card page and its filterable object names.
 */
export function listEvolutionRuns(
  workspaceId: string,
  query: EvolutionRunsQuery = {},
): Promise<EvolutionRunPage> {
  const parameters = new URLSearchParams();
  if (query.from) parameters.set("from", query.from);
  if (query.to) parameters.set("to", query.to);
  if (query.status && query.status !== "all") parameters.set("status", query.status);
  if (query.object) parameters.set("object", query.object);
  if (query.policy && query.policy !== "all") parameters.set("policy", query.policy);
  parameters.set("page", String(query.page ?? 1));
  parameters.set("pageSize", String(query.pageSize ?? 10));
  return request<EvolutionRunPage>(
    workspaceEvolutionPath(workspaceId, `/runs?${parameters.toString()}`),
  );
}

/**
 * Read one run detail shell with workspace and backend-owned step states.
 * @param workspaceId Route workspace identifier.
 * @param runId Evolution run identifier.
 * @returns The complete run detail contract.
 */
export function getEvolutionRunDetail(
  workspaceId: string,
  runId: string,
): Promise<EvolutionRunDetail> {
  return request<EvolutionRunDetail>(
    workspaceEvolutionPath(workspaceId, `/runs/${encodeURIComponent(runId)}`),
  );
}

/** Optional cursor, page size, and severity filter for execution-log replay. */
export interface EvolutionRunEventQuery {
  afterSeq?: number;
  limit?: number;
  level?: EvolutionRunEventLevel;
}

/**
 * Read one stable page of durable evolution events.
 * @param workspaceId Route workspace identifier.
 * @param runId Evolution run identifier.
 * @param query Cursor, page size, and optional level filter.
 * @returns The ordered event page and continuation cursor.
 */
export function listEvolutionRunEvents(
  workspaceId: string,
  runId: string,
  query: EvolutionRunEventQuery = {},
): Promise<EvolutionRunEventPage> {
  const parameters = new URLSearchParams();
  parameters.set("afterSeq", String(query.afterSeq ?? 0));
  parameters.set("limit", String(query.limit ?? 100));
  if (query.level) parameters.set("level", query.level);
  return request<EvolutionRunEventPage>(
    workspaceEvolutionPath(
      workspaceId,
      `/runs/${encodeURIComponent(runId)}/events?${parameters.toString()}`,
    ),
  );
}

/** Default row counts of the two server-paged steps. */
const STEP_PAGE_SIZES: Partial<Record<EvolutionStepKey, number>> = {
  sessions: 4,
  potential: 5,
};

/**
 * Read one reached step projection for an evolution run.
 * @param workspaceId Route workspace identifier.
 * @param runId Evolution run identifier.
 * @param key Stable step key selected in the detail route.
 * @param page One-based row offset for the paged steps, defaulting to the first page.
 * @param pageSize Rows per page, defaulting to 4 for sessions and 5 for potential.
 * @returns The key-discriminated step payload.
 */
export function getEvolutionRunStep(
  workspaceId: string,
  runId: string,
  key: EvolutionStepKey,
  page?: number,
  pageSize?: number,
): Promise<EvolutionStep> {
  const defaultSize = STEP_PAGE_SIZES[key];
  const parameters = new URLSearchParams();
  if (page !== undefined || pageSize !== undefined) {
    parameters.set("page", String(page ?? 1));
    parameters.set("pageSize", String(pageSize ?? defaultSize ?? 1));
  } else if (defaultSize !== undefined) {
    parameters.set("page", "1");
    parameters.set("pageSize", String(defaultSize));
  }
  const query = parameters.toString();
  return request<EvolutionStep>(
    workspaceEvolutionPath(
      workspaceId,
      `/runs/${encodeURIComponent(runId)}/steps/${key}${query ? `?${query}` : ""}`,
    ),
  );
}

const LAUNCH_STATUSES = [200, 202] as const;

/**
 * Preview probe hits for one wizard condition.
 *
 * The compatibility query filters by every workspace visible to the caller;
 * the wizard only offers targets configured in the current workspace.
 * @param body Wizard filter condition.
 * @returns Hit statistics plus the requested probe page.
 */
export function queryProbeHits(
  body: ProbeQueryRequest,
): Promise<ProbeQueryResult> {
  return request<ProbeQueryResult>("/api/evolution/probes/query", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

/**
 * Preview one page of Sessions whose trace contains the selected target.
 * @param workspaceId Route workspace identifier.
 * @param body Step 2 condition with page and page size.
 * @returns Associated Sessions plus the non-overlapping partition.
 */
export function previewSessions(
  workspaceId: string,
  body: SessionsPreviewRequest,
): Promise<SessionPreviewResult> {
  return request<SessionPreviewResult>(
    workspaceEvolutionPath(workspaceId, "/preview/sessions"),
    { method: "POST", body: JSON.stringify(body) },
  );
}

/**
 * Preview one page of policy-included potential bad cases.
 * @param workspaceId Route workspace identifier.
 * @param body Step 3 condition with policy and pagination.
 * @returns Included cases plus the closed reason distribution.
 */
export function previewPotential(
  workspaceId: string,
  body: PotentialPreviewRequest,
): Promise<PotentialPreviewResult> {
  return request<PotentialPreviewResult>(
    workspaceEvolutionPath(workspaceId, "/preview/potential"),
    { method: "POST", body: JSON.stringify(body) },
  );
}

/**
 * Preview attribution cache reuse without executing the attribution engine.
 * @param workspaceId Route workspace identifier.
 * @param body Step 4 condition with the cache switch and no pagination.
 * @returns Cache reuse and historical non-target reference counts.
 */
export function previewAttribution(
  workspaceId: string,
  body: AttributionPreviewRequest,
): Promise<AttributionPreviewResult> {
  return request<AttributionPreviewResult>(
    workspaceEvolutionPath(workspaceId, "/preview/attribution"),
    { method: "POST", body: JSON.stringify(body) },
  );
}

/**
 * Read the template separator hint of the selected target version.
 * @param workspaceId Route workspace identifier.
 * @param body Step 1 condition with the selected target and version.
 * @returns Per-member separator diagnostics; nothing is written.
 */
export function previewTargetHint(
  workspaceId: string,
  body: PreviewCondition,
): Promise<TargetHintResult> {
  return request<TargetHintResult>(
    workspaceEvolutionPath(workspaceId, "/preview/target-hint"),
    { method: "POST", body: JSON.stringify(body) },
  );
}

/**
 * Accepted manual retry for one blocked run.
 *
 * Kept as a re-export so callers can import the generated contract from this
 * API module without duplicating its shape.
 */
export type { EvolutionRetryAccepted };

const RETRY_STATUSES = [202] as const;

/**
 * Request one manual retry for a blocked evolution run.
 * @param workspaceId Route workspace identifier.
 * @param runId Evolution run identifier.
 * @returns The accepted retry job and whether an active job was reused.
 */
export function retryEvolutionRun(
  workspaceId: string,
  runId: string,
): Promise<EvolutionRetryAccepted> {
  return request<EvolutionRetryAccepted>(
    workspaceEvolutionPath(
      workspaceId,
      `/runs/${encodeURIComponent(runId)}/retry`,
    ),
    { method: "POST" },
    { acceptedStatuses: RETRY_STATUSES },
  );
}

/**
 * Read newest-first durable attribution batches for one run.
 * @param workspaceId Route workspace identifier.
 * @param runId Evolution run identifier.
 * @returns Sanitized attribution job history.
 */
export function listAttributionJobs(
  workspaceId: string,
  runId: string,
): Promise<AttributionJobList> {
  return request<AttributionJobList>(
    workspaceEvolutionPath(
      workspaceId,
      `/runs/${encodeURIComponent(runId)}/attribution-jobs`,
    ),
  );
}

/**
 * Start or join the manual attribution batch for one run.
 * @param workspaceId Route workspace identifier.
 * @param runId Evolution run identifier.
 * @returns Accepted or reused durable attribution job.
 */
export function startAttributionJob(
  workspaceId: string,
  runId: string,
): Promise<AttributionJobView> {
  return request<AttributionJobView>(
    workspaceEvolutionPath(
      workspaceId,
      `/runs/${encodeURIComponent(runId)}/attribution-jobs`,
    ),
    { method: "POST" },
    { acceptedStatuses: RETRY_STATUSES },
  );
}

/**
 * Retry one failed attribution batch, preserving its audit identity.
 * @param workspaceId Route workspace identifier.
 * @param runId Evolution run identifier.
 * @param jobId Durable attribution job identifier.
 * @returns Requeued attribution job.
 */
export function retryAttributionJob(
  workspaceId: string,
  runId: string,
  jobId: string,
): Promise<AttributionJobView> {
  return request<AttributionJobView>(
    workspaceEvolutionPath(
      workspaceId,
      `/runs/${encodeURIComponent(runId)}/attribution-jobs/${encodeURIComponent(jobId)}/retry`,
    ),
    { method: "POST" },
    { acceptedStatuses: RETRY_STATUSES },
  );
}

/**
 * Cancel queued or running attribution work without deleting its audit row.
 * @param workspaceId Route workspace identifier.
 * @param runId Evolution run identifier.
 * @param jobId Durable attribution job identifier.
 * @returns Cancelled or already-terminal job.
 */
export function cancelAttributionJob(
  workspaceId: string,
  runId: string,
  jobId: string,
): Promise<AttributionJobView> {
  return request<AttributionJobView>(
    workspaceEvolutionPath(
      workspaceId,
      `/runs/${encodeURIComponent(runId)}/attribution-jobs/${encodeURIComponent(jobId)}/cancel`,
    ),
    { method: "POST" },
  );
}

/**
 * Start one full evolution run after backend validation.
 * @param workspaceId Route workspace identifier.
 * @param body Wizard filter condition with `mode: "full"`.
 * @returns Accepted run and job identifiers in preparing state.
 */
export function startEvolutionRun(
  workspaceId: string,
  body: ProbeQueryRequest,
): Promise<RunAccepted> {
  return request<RunAccepted>(
    workspaceEvolutionPath(workspaceId, "/runs"),
    { method: "POST", body: JSON.stringify(body) },
    { acceptedStatuses: LAUNCH_STATUSES },
  );
}

/**
 * Start one cluster-only preview run.
 * @param workspaceId Route workspace identifier.
 * @param body Wizard filter condition with `mode: "cluster_only"`.
 * @returns Accepted run and job identifiers in preparing state.
 */
export function startClusterPreview(
  workspaceId: string,
  body: ProbeQueryRequest,
): Promise<RunAccepted> {
  return request<RunAccepted>(
    workspaceEvolutionPath(workspaceId, "/cluster-previews"),
    { method: "POST", body: JSON.stringify(body) },
    { acceptedStatuses: LAUNCH_STATUSES },
  );
}
