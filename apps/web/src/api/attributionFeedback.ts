import type { AttributionReview, FeedbackWrite, FeedbackReceipt, ReviewWrite } from "@harness/contracts";
import { request } from "./http";

/**
 * Record a version-checked vote, correction or withdrawal from the current user.
 * @param wid Workspace owning the report.
 * @param body Exact report version, vote and optional run operation.
 * @returns Current persisted personal feedback.
 */
export function writeFeedback(wid: string, body: FeedbackWrite): Promise<FeedbackReceipt> {
  return request(`/api/workspaces/${encodeURIComponent(wid)}/attribution-feedback`, {
    method: "PUT", body: JSON.stringify(body),
  });
}

/**
 * Restore a report to the current run or freeze its clustering inputs.
 * @param wid Workspace owning the run.
 * @param runId Run being reviewed.
 * @param body Mutation and last observed membership version.
 * @returns Committed review state.
 */
export function updateReview(wid: string, runId: string, body: ReviewWrite): Promise<AttributionReview> {
  return request(`/api/workspaces/${encodeURIComponent(wid)}/evolution/runs/${encodeURIComponent(runId)}/attribution-review`, {
    method: "POST", body: JSON.stringify(body),
  });
}
