"""Authenticated acquisition status and administrator sync trigger."""

from datetime import datetime
from typing import Annotated, Literal, cast

from fastapi import APIRouter, Query, Request, Response, Security
from pydantic import Field, model_validator

from app.api.deps import authorize_workspace, visible_workspace_ids
from app.api.security import BEARER_AUTH
from app.config import Settings
from app.db.crud.bad_cases import AnalysisProgress
from app.errors import AppError, ErrorCode, ErrorResponse
from app.service.acquisition.bad_case_catalog_sync_coordinator import (
    BadCaseCatalogSyncCoordinator,
    CatalogSyncStatus,
)
from app.service.acquisition.bad_case_sync_coordinator import (
    BadCaseRootSyncCoordinator,
    BadCaseSyncStatus,
)
from app.service.acquisition.payload_store import backfill_source_locators
from app.service.acquisition.sync import SyncCoordinator, SyncStatus, SyncTriggerResult
from app.service.acquisition.upstream_pull import PullJobPayload, UpstreamPullService
from app.service.identity.schemas import IdentityModel
from app.service.problems.service import ProblemService

router = APIRouter(prefix="/api/acquisition", tags=["acquisition"])

_SYNC_ERROR_MESSAGES: dict[str, str] = {
    "INVALID_JSONL_LINE": "JSONL line could not be parsed",
    "INVALID_TRANSCRIPT_RECORD": "Transcript record was invalid",
    "MISSING_USER_TURN_TIMESTAMP": "User turn timestamp was missing",
    "MISSING_PARENT_TOOL_USE_ID": "Parent tool use id was missing",
    "AMBIGUOUS_PARENT_TOOL_USE_ID": "Parent tool use id was ambiguous",
    "MISSING_MAIN_AGENT": "Main Agent was missing",
    "MISSING_FORKED_SKILL_PARENT": "Forked skill parent was missing",
    "AMBIGUOUS_WORKFLOW_PARENT": "Workflow parent was ambiguous",
    "MISSING_SESSION_TIMESTAMP": "Session timestamp was missing",
    "INVALID_ROOT_SESSION_ID": "Root session id was invalid",
    "MISSING_PAYLOAD_SOURCE": "Source payload was missing",
    "UNSUPPORTED_RUNTIME": "Trace payload runtime is not supported",
    "MIXED_TRACE_RUNTIME": "Root session mixes multiple trace runtimes",
    "SYNC_PROGRESS_FAILED": "Sync progress reporting failed",
    "SYNC_JOB_FAILED": "Sync job failed",
    "SYNC_JOB_INTERRUPTED": "Sync job was interrupted",
    "UPSTREAM_REQUEST_FAILED": "Upstream trajectory request failed",
    "UPSTREAM_INVALID_RESPONSE": "Upstream trajectory response was invalid",
    "UPSTREAM_VERSION_INCOMPATIBLE": "Upstream trajectory API version is incompatible",
}


class SyncStatusError(IdentityModel):
    """Sanitized issue summary retained from the latest replay batch."""

    session_id: str | None = None
    agent_id: str | None = None
    line_no: int | None = None
    code: str
    message: str


class BadCaseSyncSummary(IdentityModel):
    """Read-only bad-case root-sync counters for the top-nav popover."""

    total: int
    synced: int
    unsynced: int
    syncing: int
    failed: int
    status: Literal["unavailable", "idle", "queued", "running", "failed"]
    last_run_at: datetime | None
    last_error: str | None


class BadCaseCatalogSyncSummary(IdentityModel):
    """Read-only catalog-sync counters for the top-nav popover."""

    synced: int
    unsynced: int
    assigned: int
    unassigned: int
    invalid_label: int
    last_bad_case_id: int
    status: Literal["unavailable", "idle", "queued", "running", "failed"]
    last_run_at: datetime | None
    last_error: str | None


class BadCaseAnalysisSummary(IdentityModel):
    """Read-only attribution progress for the top-nav popover."""

    total: int
    analyzed: int
    pending: int
    issue: int
    non_issue: int


class AcquisitionStatusResponse(IdentityModel):
    """Current acquisition counts and durable latest-run metadata."""

    active_job_id: str | None
    status: Literal["idle", "queued", "running", "completed", "failed", "interrupted"]
    payload_table: str = Field(
        default="trajectory_payloads",
        description="索引表名；原文按定位符从上游重拉，不在此表",  # noqa: RUF001
    )
    pending: int
    processed: int
    waived: int
    parser_versions: dict[str, int]
    imported: int
    skipped: int
    last_run_at: datetime | None
    next_run_at: datetime | None
    errors: list[SyncStatusError]
    bad_case_sync: BadCaseSyncSummary
    bad_case_catalog_sync: BadCaseCatalogSyncSummary
    bad_case_analysis: BadCaseAnalysisSummary


class SyncTriggerResponse(IdentityModel):
    """Queued/reused job identity, or an explicit successful no-work result."""

    job_id: str | None
    status: Literal["queued", "reused", "idle"]
    reused: bool


class ReplayTriggerRequest(IdentityModel):
    """Administrator-selected root sessions that must leave the waiver set.

    Exactly one selector is required: ``rootIds`` replays the named roots and
    ``workspaceId`` first unwaives every reported root of that workspace, then
    limits the replay to those roots.
    """

    root_ids: list[Annotated[str, Field(min_length=1, max_length=36)]] = Field(
        default_factory=list,
        max_length=100,
        description="Root session ids to unwaive before the next replay batch.",
    )
    workspace_id: Annotated[str | None, Field(alias="workspaceId", min_length=1, max_length=36)] = (
        None
    )

    @model_validator(mode="after")
    def validate_selector(self) -> "ReplayTriggerRequest":
        """Require exactly one of ``rootIds`` or ``workspaceId``."""
        if bool(self.root_ids) == (self.workspace_id is not None):
            raise ValueError("exactly one of rootIds or workspaceId is required")
        return self


class PullResponse(IdentityModel):
    """Queued pull job identity."""

    job_id: str


class BackfillLocatorsResponse(IdentityModel):
    """Counters from one idempotent source-locator backfill pass."""

    updated: int
    unresolved: int
    skipped: int


def sync_from(request: Request) -> SyncCoordinator:
    """Return the application-scoped acquisition coordinator."""
    return cast(SyncCoordinator, request.app.state.sync)


def pull_from(request: Request) -> UpstreamPullService:
    """Return the application-scoped upstream pull service."""
    return cast(UpstreamPullService, request.app.state.upstream_pull)


def bad_case_sync_from(request: Request) -> BadCaseRootSyncCoordinator:
    """Return the application-scoped bad-case root sync coordinator."""
    return cast(BadCaseRootSyncCoordinator, request.app.state.bad_case_sync)


def catalog_sync_from(request: Request) -> BadCaseCatalogSyncCoordinator:
    """Return the application-scoped catalog sync coordinator."""
    return cast(
        BadCaseCatalogSyncCoordinator,
        request.app.state.bad_case_catalog_sync,
    )


def problems_from(request: Request) -> ProblemService:
    """Return the application-scoped problem read service."""
    return cast(ProblemService, request.app.state.problems)


def _status_response(
    status: SyncStatus,
    bad_case_sync: BadCaseSyncStatus,
    catalog_sync: CatalogSyncStatus,
    analysis: AnalysisProgress,
) -> AcquisitionStatusResponse:
    errors: list[SyncStatusError] = []
    for issue in status.errors:
        code = issue.get("code")
        if not isinstance(code, str):
            continue
        safe_code = code if code in _SYNC_ERROR_MESSAGES else "SYNC_ISSUE"
        line_no = issue.get("lineNo")
        errors.append(
            SyncStatusError(
                session_id=_optional_str(issue.get("sessionId")),
                agent_id=_optional_str(issue.get("agentId")),
                line_no=int(line_no) if isinstance(line_no, int) else None,
                code=safe_code,
                message=_SYNC_ERROR_MESSAGES.get(safe_code, "Sync issue was reported"),
            ),
        )
    return AcquisitionStatusResponse(
        active_job_id=status.active_job_id,
        status=cast(
            Literal["idle", "queued", "running", "completed", "failed", "interrupted"],
            status.status,
        ),
        pending=status.pending,
        processed=status.processed,
        waived=status.waived,
        parser_versions=status.parser_versions,
        imported=status.imported,
        skipped=status.skipped,
        last_run_at=status.last_run_at,
        next_run_at=status.next_run_at,
        errors=errors,
        bad_case_sync=BadCaseSyncSummary(
            total=bad_case_sync.total,
            synced=bad_case_sync.synced,
            unsynced=bad_case_sync.unsynced,
            syncing=bad_case_sync.syncing,
            failed=bad_case_sync.failed,
            status=bad_case_sync.status,
            last_run_at=bad_case_sync.last_run_at,
            last_error=bad_case_sync.last_error,
        ),
        bad_case_catalog_sync=BadCaseCatalogSyncSummary(
            synced=catalog_sync.synced,
            unsynced=catalog_sync.unsynced,
            assigned=catalog_sync.assigned,
            unassigned=catalog_sync.unassigned,
            invalid_label=catalog_sync.invalid_label,
            last_bad_case_id=catalog_sync.last_bad_case_id,
            status=catalog_sync.status,
            last_run_at=catalog_sync.last_run_at,
            last_error=catalog_sync.last_error,
        ),
        bad_case_analysis=BadCaseAnalysisSummary(
            total=analysis.total,
            analyzed=analysis.analyzed,
            pending=analysis.pending,
            issue=analysis.issue,
            non_issue=analysis.non_issue,
        ),
    )


def _optional_str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _trigger_response(result: SyncTriggerResult) -> SyncTriggerResponse:
    return SyncTriggerResponse(
        job_id=result.job_id,
        status=result.status,
        reused=result.reused,
    )


@router.get(
    "/status",
    dependencies=[Security(BEARER_AUTH)],
    responses={
        401: {"model": ErrorResponse, "description": "Authentication is required"},
        403: {"model": ErrorResponse, "description": "Password change is required"},
    },
)
async def acquisition_status(
    request: Request,
    workspace_id: Annotated[
        str | None, Query(alias="workspaceId", min_length=1, max_length=36)
    ] = None,
) -> AcquisitionStatusResponse:
    """Return platform counters and scoped trace and attribution progress."""
    if workspace_id is not None:
        await authorize_workspace(request, workspace_id, "viewer")
        workspace_ids: tuple[str, ...] | None = (workspace_id,)
    else:
        workspace_ids = await visible_workspace_ids(request)
    return _status_response(
        await sync_from(request).status(),
        await bad_case_sync_from(request).status(workspace_ids),
        await catalog_sync_from(request).status(),
        await problems_from(request).analysis_progress(workspace_ids),
    )


@router.post(
    "/sync",
    status_code=202,
    dependencies=[Security(BEARER_AUTH)],
    responses={
        200: {
            "model": SyncTriggerResponse,
            "description": "No pending payloads; no job was created",
        },
        202: {
            "model": SyncTriggerResponse,
            "description": "A sync job was queued or an active job was reused",
        },
        401: {"model": ErrorResponse, "description": "Authentication is required"},
        403: {"model": ErrorResponse, "description": "Admin role is required"},
    },
)
async def trigger_sync(request: Request, response: Response) -> SyncTriggerResponse:
    """Queue one administrator-triggered sync or return explicit no-work."""
    principal = request.state.principal
    result = await sync_from(request).trigger(
        "manual",
        created_by=principal.user_id,
    )
    if result.status == "idle":
        response.status_code = 200
    return _trigger_response(result)


@router.post(
    "/replay",
    status_code=202,
    dependencies=[Security(BEARER_AUTH)],
    responses={
        200: {
            "model": SyncTriggerResponse,
            "description": "The requested roots have no pending payloads",
        },
        202: {
            "model": SyncTriggerResponse,
            "description": "A sync job was queued or an active job was reused",
        },
        401: {"model": ErrorResponse, "description": "Authentication is required"},
        403: {"model": ErrorResponse, "description": "Admin role is required"},
        422: {"model": ErrorResponse, "description": "Root id validation failed"},
    },
)
async def trigger_replay(
    request: Request,
    response: Response,
    body: ReplayTriggerRequest,
) -> SyncTriggerResponse:
    """Unwaive explicit roots (or one workspace) and queue a replay limited to them.

    The manual sync endpoint intentionally does not unwaive anything; this
    administrator path is the explicit escape hatch for an old root that was
    skipped by a parser version bump, and the way to backfill a whole
    workspace after a parser bump that derives a new column.
    """
    principal = request.state.principal
    coordinator = sync_from(request)
    root_ids = list(body.root_ids)
    if body.workspace_id is not None:
        root_ids = await coordinator.waiver.unwaive_workspace(body.workspace_id)
    else:
        await coordinator.waiver.unwaive(root_ids)
    result = await coordinator.trigger(
        "manual",
        created_by=principal.user_id,
        # An empty workspace selection is an empty replay, not a global one:
        # `trigger` counts zero pending roots and stays idle.
        root_ids=root_ids,
    )
    if result.status == "idle":
        response.status_code = 200
    return _trigger_response(result)


@router.post(
    "/pull",
    status_code=202,
    dependencies=[Security(BEARER_AUTH)],
    responses={
        401: {"model": ErrorResponse, "description": "Authentication is required"},
        403: {"model": ErrorResponse, "description": "Admin role is required"},
        409: {"model": ErrorResponse, "description": "Upstream is not configured"},
        422: {"model": ErrorResponse, "description": "Selector validation failed"},
    },
)
async def trigger_pull(request: Request, body: PullJobPayload) -> PullResponse:
    """Queue one administrator pull from the configured upstream source."""
    pull = pull_from(request)
    if not pull.available:
        raise AppError(
            status_code=409,
            code=ErrorCode.UPSTREAM_NOT_AVAILABLE,
            message="upstream trajectory query is not configured",
        )
    payload = body
    principal = request.state.principal
    submitted = await request.app.state.jobs.submit(
        kind="pull",
        payload=payload.model_dump(by_alias=True, mode="json"),
        ref_id=None,
        created_by=principal.user_id,
    )
    return PullResponse(job_id=submitted.job.id)


@router.post(
    "/backfill-locators",
    dependencies=[Security(BEARER_AUTH)],
    responses={
        401: {"model": ErrorResponse, "description": "Authentication is required"},
        403: {"model": ErrorResponse, "description": "Admin role is required"},
    },
)
async def trigger_backfill_locators(request: Request) -> BackfillLocatorsResponse:
    """Derive source locators for every legacy payload row still missing one."""
    settings: Settings = request.app.state.settings
    result = await backfill_source_locators(
        request.app.state.database,
        session_query_base_url=settings.session_query_base_url,
    )
    return BackfillLocatorsResponse(
        updated=result.updated,
        unresolved=result.unresolved,
        skipped=result.skipped,
    )
