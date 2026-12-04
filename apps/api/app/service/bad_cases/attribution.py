"""Paged attribution reads and one-case deep-link ownership checks."""

from __future__ import annotations

import re
from dataclasses import asdict
from datetime import datetime
from typing import Literal, cast

from app.db.crud.attribution_reviews import AttributionReviewRepository, archived_record
from app.db.crud.attributions import (
    AttributionRecord,
    AttributionRepository,
    CandidateTriggerRecord,
)
from app.db.crud.problems import ProblemRepository
from app.db.crud.read_scope import WorkspaceReadScope
from app.db.crud.report_snapshots import revision_of
from app.errors import AppError, ErrorCode
from app.service.bad_cases.attribution_schemas import (
    AttributionCategory,
    AttributionConclusion,
    AttributionDetail,
    AttributionItem,
    AttributionObjectType,
    AttributionPage,
    AttributionTriggerCompare,
    AttributionWarning,
    VersionState,
)
from app.service.evolution.attribution_confidence import (
    CONFIDENCE_NOT_REPORTED,
    reported_confidence,
)
from app.service.evolution.attribution_contracts import (
    AttributionExecutionManifest,
    AttributionReportV2,
)

TriggerOrder = Literal["before", "after", "same", "unknown"]


class AttributionReadService:
    """Expose one case's several attribution conclusions to the error detail.

    The service owns two rules that the repository must not encode: a case is
    only readable inside the caller's workspace scope, and an attribution id
    must still be linked to the requested case before its detail is returned.
    """

    def __init__(
        self,
        attributions: AttributionRepository,
        problems: ProblemRepository,
        reviews: AttributionReviewRepository | None = None,
    ) -> None:
        """Bind the read service to its attribution and case-visibility reads."""
        self._attributions = attributions
        self._problems = problems
        self._reviews = reviews

    async def page(
        self,
        case_id: str,
        scope: WorkspaceReadScope,
        page: int,
        page_size: int,
    ) -> AttributionPage:
        """Return one newest-first page after validating case ownership."""
        await self._require_case(case_id, scope)
        total = await self._attributions.count_links(case_id, workspace_id=scope.workspace_id)
        rows = await self._attributions.list_attributions(
            case_id,
            offset=(page - 1) * page_size,
            limit=page_size,
            workspace_id=scope.workspace_id,
        )
        return AttributionPage(
            items=[self._item(row) for row in rows],
            total=total,
            page=page,
            page_size=page_size,
        )

    async def detail(
        self,
        case_id: str,
        attribution_id: str,
        scope: WorkspaceReadScope,
        *,
        revision: str | None = None,
        viewer: str | None = None,
    ) -> AttributionDetail:
        """Return one attribution only while it is linked to the requested case."""
        await self._require_case(case_id, scope)
        record = await self._attributions.get_attribution(case_id, attribution_id)
        if record is None or (scope.workspace_id and record.workspace_id != scope.workspace_id):
            raise AppError(
                status_code=404,
                code=ErrorCode.ATTRIBUTION_NOT_FOUND,
                message="attribution not found for this bad case",
            )
        candidate: CandidateTriggerRecord | None
        current = revision_of(asdict(record))
        snapshot = (
            await self._reviews.lookup(record.workspace_id, case_id, attribution_id, revision)
            if revision and self._reviews
            else None
        )
        if revision and revision != current and not snapshot:
            raise AppError(
                status_code=404, code=ErrorCode.ATTRIBUTION_NOT_FOUND, message="报告版本不存在"
            )
        if snapshot is not None and revision:
            record = archived_record(snapshot["record"])
            evidence = snapshot["context"].get("candidate") or {}
            origin = snapshot["context"].get("origin") or {}
            object_time = evidence.get("object_trigger_at") or origin.get("objectTriggerAt")
            case_time = evidence.get("case_trigger_at") or origin.get("caseTriggerAt")
            candidate = CandidateTriggerRecord(
                order_state=evidence.get("order_state") or origin.get("orderState") or "unknown",
                object_trigger_at=datetime.fromisoformat(object_time) if object_time else None,
                case_trigger_at=datetime.fromisoformat(case_time) if case_time else None,
                object_trigger_tree_index=evidence.get("object_tree_index"),
                case_trigger_tree_index=evidence.get("case_tree_index"),
                object_trigger_event_index=evidence.get("object_trigger_event_index"),
                case_trigger_event_index=evidence.get("case_trigger_event_index"),
            )
            current = revision
        else:
            candidate = await self._attributions.latest_candidate_trigger(
                attribution_id, case_id=case_id, workspace_id=record.workspace_id
            )
        detail = self._detail(record, candidate)
        detail.report_revision = current
        if self._reviews and viewer:
            detail.feedback = (await self._reviews.personal(viewer, [current])).get(current)
        return detail

    async def _require_case(self, case_id: str, scope: WorkspaceReadScope) -> None:
        """Reject an unknown or out-of-workspace case before any attribution read."""
        if not await self._problems.case_visible(case_id, scope):
            raise AppError(
                status_code=404,
                code=ErrorCode.BAD_CASE_NOT_FOUND,
                message="bad case not found",
            )

    def _item(self, record: AttributionRecord) -> AttributionItem:
        """Project one joined row into the list contract."""
        return AttributionItem(
            attribution_id=record.probe_id,
            bad_case_id=record.bad_case_id,
            evolution_object_id=record.evolution_object_id,
            member_id=record.member_id,
            evolution_object_name=record.evolution_object_name,
            object_type=cast(AttributionObjectType, record.probe_type),
            object_name=record.probe_object,
            object_version=record.object_version,
            object_ref=_display_ref(record.object_ref),
            object_commit=_short_commit(record.object_commit),
            conclusion=cast(AttributionConclusion, record.conclusion),
            category=cast(AttributionCategory | None, record.attribute_type),
            confidence=reported_confidence(
                record.confidence, (record.report_payload or {}).get("warnings")
            ),
            run_id=record.last_reused_run_id or record.created_run_id,
            is_cached=record.last_reused_run_id is not None,
            reused_count=record.reused_count,
            created_at=record.created_at,
            updated_at=record.updated_at,
        )

    def _detail(
        self,
        record: AttributionRecord,
        candidate: CandidateTriggerRecord | None,
    ) -> AttributionDetail:
        """Project one joined row into the detail contract with trigger evidence."""
        item = self._item(record)
        order = _trigger_order(candidate)
        warnings = _evidence_warnings(record, order)
        if item.confidence is None:
            warnings.append(
                AttributionWarning(code=CONFIDENCE_NOT_REPORTED, message="该报告未提供置信度。")
            )
        version_state: VersionState = "exact" if record.object_version is not None else "unknown"
        return AttributionDetail(
            **item.model_dump(),
            skill_key=record.attribution_skill_name,
            reason=record.probe_description,
            reasoning=record.probe_analysis,
            policy_version=record.policy_version,
            attribution_engine=record.attribution_engine,
            report_schema_version=record.report_schema_version,
            report=(
                AttributionReportV2.model_validate(
                    {**record.report_payload, "confidence": item.confidence}
                )
                if record.report_payload is not None
                else None
            ),
            execution_manifest=(
                AttributionExecutionManifest.model_validate(record.execution_manifest)
                if record.execution_manifest is not None
                else None
            ),
            execution_manifest_hash=record.execution_manifest_hash,
            trigger_compare=AttributionTriggerCompare(
                object_trigger_at=(candidate.object_trigger_at if candidate is not None else None),
                case_trigger_at=(candidate.case_trigger_at if candidate is not None else None),
                order=order,
                version_state=version_state,
            ),
            warnings=warnings,
        )


_COMMIT_RE = re.compile(r"^[0-9a-f]{7,40}$", re.IGNORECASE)


def _display_ref(value: str | None) -> str | None:
    """Return a human-readable ref, or null when the value is a content key."""
    if value is None:
        return None
    trimmed = value.strip()
    if not trimmed or trimmed.startswith(("digest:", "provider:")):
        return None
    if _COMMIT_RE.fullmatch(trimmed):
        return None
    return trimmed


def _short_commit(value: str | None) -> str | None:
    """Return the seven-character commit prefix the V2 label renders."""
    if value is None:
        return None
    trimmed = value.strip()
    return trimmed[:7] if len(trimmed) >= 7 else None


def _evidence_warnings(
    record: AttributionRecord,
    order: TriggerOrder,
) -> list[AttributionWarning]:
    """Return fixed, non-sensitive evidence gaps a client can display.

    The messages never interpolate external fields, so a drifted row cannot
    leak content through the warning channel.
    """
    warnings: list[AttributionWarning] = []
    if record.object_version is None:
        warnings.append(
            AttributionWarning(
                code="ATTRIBUTION_VERSION_UNKNOWN",
                message="The attribution has no pinned object version.",
            ),
        )
    if order == "unknown":
        warnings.append(
            AttributionWarning(
                code="ATTRIBUTION_TRIGGER_UNKNOWN",
                message="The two trigger points cannot be compared.",
            ),
        )
    if record.attribution_engine == "legacy-probe-import":
        warnings.append(
            AttributionWarning(
                code="ATTRIBUTION_LEGACY_IMPORT",
                message="The attribution was imported from a legacy probe.",
            ),
        )
    if record.last_reused_run_id is None and record.created_run_id is None:
        warnings.append(
            AttributionWarning(
                code="ATTRIBUTION_RUN_UNKNOWN",
                message="No evolution run is recorded for this attribution.",
            ),
        )
    return warnings


def _trigger_order(candidate: CandidateTriggerRecord | None) -> TriggerOrder:
    """Compare the case trigger against the object entry point.

    Wall-clock timestamps win when both sides carry one; otherwise the
    ``(tree_index, event_index)`` lexicographic order is used. A candidate that
    prepare already marked incomparable, or one whose coordinates are
    incomplete, stays ``unknown`` and never claims "after".
    """
    if candidate is None or candidate.order_state != "comparable":
        return "unknown"
    object_at = candidate.object_trigger_at
    case_at = candidate.case_trigger_at
    if object_at is not None and case_at is not None:
        if case_at < object_at:
            return "before"
        if case_at == object_at:
            return "same"
        return "after"
    object_tree = candidate.object_trigger_tree_index
    object_event = candidate.object_trigger_event_index
    case_tree = candidate.case_trigger_tree_index
    case_event = candidate.case_trigger_event_index
    if None in (object_tree, object_event, case_tree, case_event):
        return "unknown"
    object_key = (object_tree, object_event)
    case_key = (case_tree, case_event)
    if case_key < object_key:
        return "before"
    if case_key == object_key:
        return "same"
    return "after"
