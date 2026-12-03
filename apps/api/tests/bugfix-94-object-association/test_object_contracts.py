"""Object identity input aliases and response fields stay in sync with the schema."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.db.crud.attributions import AttributionRecord
from app.service.bad_cases.attribution import AttributionReadService
from app.service.evolution.potential import AttributionPreviewRequest, PreviewCondition
from app.service.evolution.probe_query import ProbeQueryRequest

NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)


def test_probe_query_accepts_both_object_id_names() -> None:
    """The new evolutionObjectId and the deprecated targetId alias both resolve."""
    assert ProbeQueryRequest.model_validate({"evolutionObjectId": "obj-1"}).object_id == "obj-1"
    assert ProbeQueryRequest.model_validate({"targetId": "obj-1"}).object_id == "obj-1"


def test_conflicting_object_ids_are_rejected() -> None:
    """Two different non-null ids are ambiguous input and fail validation."""
    with pytest.raises(ValidationError):
        ProbeQueryRequest.model_validate(
            {"evolutionObjectId": "obj-1", "targetId": "obj-2"},
        )


def test_preview_condition_accepts_both_object_id_names() -> None:
    """Preview requests inherit the same alias and conflict rules."""
    assert PreviewCondition.model_validate({"evolutionObjectId": "obj-1"}).object_id == "obj-1"
    assert AttributionPreviewRequest.model_validate({"targetId": "obj-1"}).object_id == "obj-1"

    with pytest.raises(ValidationError):
        AttributionPreviewRequest.model_validate(
            {"evolutionObjectId": "obj-1", "targetId": "obj-2"},
        )


def test_attribution_item_exposes_object_and_member() -> None:
    """An attribution row carries the evolution object identity and member."""
    record = AttributionRecord(
        bad_case_id="case-1",
        probe_id="probe-1",
        workspace_id="ws-default",
        session_id="session-1",
        probe_type="skill",
        probe_object="code-review",
        object_version="v1",
        object_ref=None,
        object_commit=None,
        attribute_type="prompt",
        conclusion="attributed",
        confidence=0.8,
        probe_description="description",
        probe_analysis="analysis",
        policy_version="v1",
        attribution_engine="rule",
        cache_key="cache-1",
        report_schema_version=None,
        report_payload=None,
        execution_manifest=None,
        execution_manifest_hash=None,
        created_run_id="run-1",
        last_reused_run_id=None,
        reused_count=0,
        analysis_status="analyzed_issue",
        analysis_result=None,
        created_at=NOW,
        updated_at=NOW,
        evolution_object_id="obj-1",
        member_id="member-1",
        evolution_object_name="deep-research",
    )

    item = AttributionReadService.__new__(AttributionReadService)._item(record)

    assert item.evolution_object_id == "obj-1"
    assert item.member_id == "member-1"
    assert item.evolution_object_name == "deep-research"
