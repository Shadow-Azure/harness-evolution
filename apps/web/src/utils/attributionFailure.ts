import type {
  AttributionCaseFailure,
  AttributionFailureReason,
} from "@harness/contracts";

/**
 * Fixed copy for the closed attribution-failure reason vocabulary.
 *
 * The backend persists only a sanitized reason code; the page never renders a
 * free-form provider message, stack trace, prompt, or Session body.
 */
export const ATTRIBUTION_FAILURE_REASON_COPY: Record<
  AttributionFailureReason,
  string
> = {
  timeout: "归因执行超时（上限 1200 秒）",
  provider_error: "Provider 调用失败",
  report_invalid: "归因报告校验失败",
  evidence_unavailable: "案例证据不可用",
  unknown: "归因执行失败",
};

/**
 * Render the fixed Chinese copy for one attribution-failure reason.
 * @param reason Persisted reason code, possibly absent on legacy rows.
 * @returns The fixed reason copy, falling back to ``unknown``.
 */
export function attributionFailureReasonLabel(
  reason: AttributionFailureReason | string | null | undefined,
): string {
  if (
    reason &&
    Object.prototype.hasOwnProperty.call(ATTRIBUTION_FAILURE_REASON_COPY, reason)
  ) {
    return ATTRIBUTION_FAILURE_REASON_COPY[
      reason as AttributionFailureReason
    ];
  }
  return ATTRIBUTION_FAILURE_REASON_COPY.unknown;
}

/**
 * List the member names (or object-level marker) named by one failure.
 * @param failure Durable failure view from the read path.
 * @param fallbackMemberName Row-level member name when the view omits it.
 * @returns Display labels without duplicates.
 */
export function attributionFailureMemberNames(
  failure: AttributionCaseFailure | null | undefined,
  fallbackMemberName?: string | null,
): string[] {
  const names = new Set<string>();
  for (const member of failure?.members ?? []) {
    const label = member.objectName || member.memberId;
    if (label) names.add(label);
  }
  if (names.size === 0) {
    const displayName = failure?.objectName || fallbackMemberName;
    if (displayName) names.add(displayName);
  }
  if (names.size === 0 && failure?.memberId) names.add(failure.memberId);
  if (names.size === 0) {
    for (const memberId of failure?.memberIds ?? []) {
      if (memberId) names.add(memberId);
    }
  }
  return names.size ? [...names] : ["对象级"];
}

/**
 * Normalize the sanitized failure detail for display.
 * @param failure Durable failure view from the read path.
 * @returns Single-line sanitized detail, or an explicit unavailable marker.
 */
export function attributionFailureDetail(
  failure: AttributionCaseFailure | null | undefined,
): string {
  const detail = (failure?.detail ?? "").replace(/\s+/g, " ").trim();
  return detail || "未提供脱敏详情";
}

/**
 * Render one failure timestamp in the page's compact local format.
 * @param value ISO timestamp returned by the read path.
 * @returns ``YYYY-MM-DD HH:mm:ss`` or an em dash.
 */
export function attributionFailureTime(
  value: string | null | undefined,
): string {
  if (!value) return "—";
  return value.replace("T", " ").slice(0, 19);
}

/**
 * Render one failure duration in seconds.
 * @param durationMs Failure duration in milliseconds.
 * @returns ``1222.0s`` or an em dash.
 */
export function attributionFailureDuration(durationMs: number): string {
  return durationMs > 0 ? `${(durationMs / 1000).toFixed(1)}s` : "—";
}
