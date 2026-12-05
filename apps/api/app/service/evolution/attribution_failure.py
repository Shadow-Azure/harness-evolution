"""Durable, bounded per-case attribution failure contracts.

A member-level attribution failure is a fact about one bad case, not about the
whole batch. This module owns the closed reason vocabulary, the sanitized
boundary view shared by the run/step/job read paths, and the JSON shape stored
on ``evolution_run_candidates.attribution_failure``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from app.service.identity.schemas import IdentityModel
from app.utils.redaction import sanitize_message

AttributionFailureReason = Literal[
    "timeout",
    "provider_error",
    "report_invalid",
    "evidence_unavailable",
    "unknown",
]

ATTRIBUTION_FAILURE_REASONS: tuple[AttributionFailureReason, ...] = (
    "timeout",
    "provider_error",
    "report_invalid",
    "evidence_unavailable",
    "unknown",
)

FAILURE_CASE_LIMIT = 20
"""Maximum number of failure rows one job observation or step summary exposes."""

FAILURE_DETAIL_LIMIT = 200
"""Maximum persisted detail length; stack traces and raw evidence never fit."""


def bounded_failure_detail(value: object) -> str:
    """Redact and bound one human-readable failure summary."""
    text = value if isinstance(value, str) else str(value)
    return sanitize_message(text, limit=FAILURE_DETAIL_LIMIT)


@dataclass(frozen=True, slots=True)
class AttributionCaseFailure:
    """One failed attribution attempt for one bad case (and member when scoped).

    ``member_ids`` carries a joint-attribution member set; the current
    per-member fan-out normally leaves it empty and sets ``member_id`` instead.
    ``job_id``/``attempt`` are filled by the durable job once it knows them.
    """

    bad_case_id: str
    reason: AttributionFailureReason
    error_type: str
    detail: str
    started_at: datetime
    finished_at: datetime
    duration_ms: int
    member_id: str | None = None
    member_ids: tuple[str, ...] = ()
    object_name: str | None = None
    attempt: int = 1
    job_id: str | None = None

    def all_member_ids(self) -> tuple[str, ...]:
        """Return the joint member set or the single member identity."""
        if self.member_ids:
            return self.member_ids
        return (self.member_id,) if self.member_id else ()


class AttributionFailureMember(IdentityModel):
    """One member named by a joint attribution failure."""

    member_id: str | None = Field(default=None, max_length=36)
    object_name: str | None = Field(default=None, max_length=128)


class AttributionCaseFailureView(IdentityModel):
    """Public, sanitized view of one durable attribution failure."""

    bad_case_id: str = Field(max_length=64)
    member_id: str | None = Field(default=None, max_length=36)
    member_ids: list[str] = Field(default_factory=list)
    members: list[AttributionFailureMember] = Field(default_factory=list)
    object_name: str | None = Field(default=None, max_length=128)
    reason: AttributionFailureReason = "unknown"
    error_type: str = Field(default="Exception", max_length=128)
    detail: str = Field(default="", max_length=FAILURE_DETAIL_LIMIT)
    attempt: int = Field(default=1, ge=1)
    started_at: datetime
    finished_at: datetime
    duration_ms: int = Field(default=0, ge=0)
    job_id: str | None = Field(default=None, max_length=36)

    @field_validator("reason", mode="before")
    @classmethod
    def _known_reason(cls, value: object) -> AttributionFailureReason:
        """Keep unknown persisted reasons readable instead of failing the page."""
        if value in ATTRIBUTION_FAILURE_REASONS:
            return value
        return "unknown"

    @field_validator("detail", mode="before")
    @classmethod
    def _bounded_detail(cls, value: object) -> str:
        """Never surface an unbounded stack or raw prompt through the read path."""
        return bounded_failure_detail(value or "")

    @model_validator(mode="after")
    def _fill_member_ids(self) -> AttributionCaseFailureView:
        """Derive the flat member-id list from the joint member rows."""
        if not self.member_ids:
            derived = [item.member_id for item in self.members if item.member_id is not None]
            if not derived and self.member_id is not None:
                derived = [self.member_id]
            if derived:
                self.member_ids = derived
        return self


def failure_view(
    failure: AttributionCaseFailure, *, job_id: str | None = None
) -> AttributionCaseFailureView:
    """Project one internal failure into the shared boundary view."""
    member_ids = list(failure.all_member_ids())
    members = [
        AttributionFailureMember(
            member_id=member_id,
            object_name=failure.object_name if member_id == failure.member_id else None,
        )
        for member_id in member_ids
    ]
    return AttributionCaseFailureView(
        bad_case_id=failure.bad_case_id,
        member_id=failure.member_id,
        member_ids=member_ids,
        members=members if len(members) > 1 else [],
        object_name=failure.object_name,
        reason=failure.reason,
        error_type=failure.error_type,
        detail=failure.detail,
        attempt=failure.attempt,
        started_at=failure.started_at,
        finished_at=failure.finished_at,
        duration_ms=failure.duration_ms,
        job_id=job_id if job_id is not None else failure.job_id,
    )


def failure_view_from_mapping(value: Any) -> AttributionCaseFailureView | None:
    """Validate one persisted JSON value or API mapping; ``None`` means no failure."""
    if not isinstance(value, dict) or not value:
        return None
    return AttributionCaseFailureView.model_validate(value)


def failure_views(failures: Sequence[AttributionCaseFailure]) -> list[AttributionCaseFailureView]:
    """Project and deterministically order every failure in one batch."""
    return [
        failure_view(item)
        for item in sorted(
            failures,
            key=lambda item: (item.bad_case_id, item.member_id or "", item.started_at),
        )
    ]


def bounded_failure_views(
    failures: Sequence[AttributionCaseFailure],
    *,
    limit: int = FAILURE_CASE_LIMIT,
) -> tuple[list[AttributionCaseFailureView], int]:
    """Return at most ``limit`` views plus the number hidden by the cap."""
    views = failure_views(failures)
    return views[:limit], max(0, len(views) - limit)


def failure_reason_counts(failures: Sequence[AttributionCaseFailure]) -> dict[str, int]:
    """Count every failure by its closed reason."""
    counts: dict[str, int] = {}
    for item in failures:
        counts[item.reason] = counts.get(item.reason, 0) + 1
    return counts


def persisted_failure_payloads(
    failures: Sequence[AttributionCaseFailure],
) -> dict[str, dict[str, Any]]:
    """Group failures into one camelCase JSON object per run candidate.

    A single failed member keeps the documented flat ``memberId`` shape. A case
    with several failed members keeps the latest reason/detail and lists every
    member under ``members`` so the read path never invents a joint report.
    """
    grouped: dict[str, list[AttributionCaseFailure]] = {}
    for item in failures:
        grouped.setdefault(item.bad_case_id, []).append(item)
    payloads: dict[str, dict[str, Any]] = {}
    for case_id, items in grouped.items():
        ordered = sorted(items, key=lambda item: (item.finished_at, item.member_id or ""))
        latest = ordered[-1]
        if len(ordered) == 1:
            view = failure_view(latest)
        else:
            member_ids = list(
                dict.fromkeys(member_id for item in ordered for member_id in item.all_member_ids())
            )
            members = [
                AttributionFailureMember(
                    member_id=item.member_id,
                    object_name=item.object_name,
                )
                for item in ordered
                if item.member_id is not None
            ]
            same_reason = len({item.reason for item in ordered}) == 1
            view = failure_view(latest).model_copy(
                update={
                    "member_id": None,
                    "member_ids": member_ids,
                    "members": members,
                    "reason": latest.reason if same_reason else "unknown",
                },
            )
        payloads[case_id] = view.model_dump(mode="json", by_alias=True, exclude_none=False)
    return payloads


def failure_from_exception(
    *,
    bad_case_id: str,
    exc: BaseException,
    reason: AttributionFailureReason,
    started_at: datetime,
    finished_at: datetime,
    duration_ms: int,
    member_id: str | None = None,
    object_name: str | None = None,
) -> AttributionCaseFailure:
    """Build one durable failure from a caught per-case exception."""
    return AttributionCaseFailure(
        bad_case_id=bad_case_id,
        reason=reason,
        error_type=type(exc).__name__,
        detail=bounded_failure_detail(f"{type(exc).__name__}: {exc}"),
        started_at=started_at,
        finished_at=finished_at,
        duration_ms=max(0, duration_ms),
        member_id=member_id,
        object_name=object_name,
    )


__all__ = [
    "ATTRIBUTION_FAILURE_REASONS",
    "FAILURE_CASE_LIMIT",
    "FAILURE_DETAIL_LIMIT",
    "AttributionCaseFailure",
    "AttributionCaseFailureView",
    "AttributionFailureMember",
    "AttributionFailureReason",
    "bounded_failure_detail",
    "bounded_failure_views",
    "failure_from_exception",
    "failure_reason_counts",
    "failure_view",
    "failure_view_from_mapping",
    "failure_views",
    "persisted_failure_payloads",
]
