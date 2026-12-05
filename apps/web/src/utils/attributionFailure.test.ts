import type { AttributionCaseFailure } from "@harness/contracts";
import { describe, expect, it } from "vitest";

import {
  ATTRIBUTION_FAILURE_REASON_COPY,
  attributionFailureDetail,
  attributionFailureDuration,
  attributionFailureMemberNames,
  attributionFailureReasonLabel,
  attributionFailureTime,
} from "./attributionFailure";

const failure: AttributionCaseFailure = {
  badCaseId: "case-1",
  memberId: "member-code-review",
  memberIds: ["member-code-review"],
  objectName: "code-review",
  reason: "timeout",
  errorType: "TimeoutError",
  detail: "  归因 Skill   运行超过 1200 秒上限后被中止。 ",
  attempt: 2,
  durationMs: 1_222_000,
  startedAt: "2026-12-05T23:03:20+08:00",
  finishedAt: "2026-12-05T23:23:42+08:00",
  jobId: "job-01M9298056Q3HMDW37Z6HCCPKD",
};

describe("attribution failure presentation", () => {
  it("maps every closed reason to the fixed Chinese copy", () => {
    expect(ATTRIBUTION_FAILURE_REASON_COPY).toEqual({
      timeout: "归因执行超时（上限 1200 秒）",
      provider_error: "Provider 调用失败",
      report_invalid: "归因报告校验失败",
      evidence_unavailable: "案例证据不可用",
      unknown: "归因执行失败",
    });
    expect(attributionFailureReasonLabel("timeout")).toBe(
      "归因执行超时（上限 1200 秒）",
    );
    expect(attributionFailureReasonLabel("provider_error")).toBe(
      "Provider 调用失败",
    );
    expect(attributionFailureReasonLabel("report_invalid")).toBe(
      "归因报告校验失败",
    );
    expect(attributionFailureReasonLabel("evidence_unavailable")).toBe(
      "案例证据不可用",
    );
    expect(attributionFailureReasonLabel("unknown")).toBe("归因执行失败");
  });

  it("keeps unknown and missing reasons readable instead of leaking raw values", () => {
    expect(attributionFailureReasonLabel("future_reason")).toBe(
      "归因执行失败",
    );
    expect(attributionFailureReasonLabel("toString")).toBe("归因执行失败");
    expect(attributionFailureReasonLabel(null)).toBe("归因执行失败");
  });

  it("derives member labels and normalizes the sanitized detail", () => {
    expect(attributionFailureMemberNames(failure)).toEqual(["code-review"]);
    expect(
      attributionFailureMemberNames(failure, "fallback-member"),
    ).toEqual(["code-review"]);
    expect(
      attributionFailureMemberNames(
        {
          ...failure,
          objectName: null,
          memberId: null,
          memberIds: [],
        },
        "fallback-member",
      ),
    ).toEqual(["fallback-member"]);
    expect(attributionFailureMemberNames(null)).toEqual(["对象级"]);
    expect(
      attributionFailureMemberNames({
        ...failure,
        memberId: "m1",
        memberIds: ["m1", "m2"],
        members: [
          { memberId: "m1", objectName: "alpha" },
          { memberId: "m2", objectName: null },
        ],
      }),
    ).toEqual(["alpha", "m2"]);
    expect(attributionFailureDetail(failure)).toBe(
      "归因 Skill 运行超过 1200 秒上限后被中止。",
    );
    expect(attributionFailureDetail(null)).toBe("未提供脱敏详情");
  });

  it("formats failure times and durations without a second locale", () => {
    expect(attributionFailureTime(failure.startedAt)).toBe(
      "2026-12-05 23:03:20",
    );
    expect(attributionFailureTime(null)).toBe("—");
    expect(attributionFailureDuration(failure.durationMs)).toBe("1222.0s");
    expect(attributionFailureDuration(0)).toBe("—");
  });
});
