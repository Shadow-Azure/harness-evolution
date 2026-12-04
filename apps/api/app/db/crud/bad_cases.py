"""Read-only persistence for externally owned issue and attribution tables."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, cast

from sqlalchemy import Select, and_, case, select, true
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import DBAPIError, OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import Database
from app.db.crud.read_scope import scoped_case_ids
from app.db.external_contract import (
    classify_external_failure,
    classify_external_read_error,
    read_only_guard,
)
from app.db.models.domain import bad_case_analysis, bad_cases, probe_reports
from app.errors import ErrorCode
from app.utils.time import as_shanghai

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class BadCaseRow:
    """One externally owned issue row at the database boundary.

    ``reason`` maps the renamed ``bad_case_description`` column; the public DTO
    keeps the shorter ``reason`` field name.
    """

    bad_case_id: str
    bad_case_session_id: str
    bad_case_type: str
    object_name: str
    object_type: str
    object_version: str | None
    bad_case_agent_id: str | None
    title: str
    reason: str
    meta_data: object | None
    source: str | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class BadCaseAnalysisRow:
    """One externally owned attribution-state row."""

    bad_case_id: str
    analysis_status: str | None
    probe_id: str | None
    analysis_result: object | None
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class ProbeReportRow:
    """One externally owned root-cause report row."""

    probe_id: str
    session_id: str
    probe_type: str
    probe_object: str
    object_version: str | None
    attribute_type: str | None
    probe_description: str
    probe_analysis: str
    created_at: datetime
    updated_at: datetime
    workspace_id: str = "ws-default"
    conclusion: str = "attributed"
    confidence: float = 0.8
    policy_version: str = "v1"
    attribution_engine: str = "legacy-probe-import"
    cache_key: str | None = None
    reused_count: int = 0


@dataclass(frozen=True, slots=True)
class ProbeSourceCandidate:
    """One reverse probe link with nullable joined identities for validation."""

    case_id: str
    analysis_status: str | None
    case_session_id: str | None
    probe_session_id: str | None
    probe_id: str | None = None


@dataclass(frozen=True, slots=True)
class BadCaseSnapshot:
    """External rows used to construct issue view models from one snapshot."""

    cases: tuple[BadCaseRow, ...]
    analyses: tuple[BadCaseAnalysisRow, ...]
    probes: tuple[ProbeReportRow, ...]


@dataclass(frozen=True, slots=True)
class AnalysisProgress:
    """Aggregate attribution progress over all external bad cases."""

    total: int
    analyzed: int
    pending: int
    issue: int
    non_issue: int


@dataclass(frozen=True, slots=True)
class ProbeSnapshot:
    """One probe and its reverse links from one database snapshot."""

    probe: ProbeReportRow | None
    sources: tuple[ProbeSourceCandidate, ...]


class BadCaseRepositoryProtocol(Protocol):
    """Read-only operations required by the bad-case service."""

    async def list_by_session(self, session_id: str) -> tuple[BadCaseRow, ...]:
        """Return cases for one root session in stable order."""

    async def list_snapshot(self, session_id: str) -> BadCaseSnapshot:
        """Return session cases, analyses, and probes from one snapshot."""

    async def get_case(self, case_id: str) -> BadCaseRow | None:
        """Return one case by stable id."""

    async def get_case_snapshot(self, case_id: str) -> BadCaseSnapshot:
        """Return one case and related rows from one snapshot."""

    async def analyses_by_case_ids(
        self,
        case_ids: tuple[str, ...],
    ) -> tuple[BadCaseAnalysisRow, ...]:
        """Return attribution rows for a batch of cases."""

    async def get_analysis(self, case_id: str) -> BadCaseAnalysisRow | None:
        """Return one attribution row by case id."""

    async def analysis_progress(
        self, workspace_ids: tuple[str, ...] | None = None
    ) -> AnalysisProgress:
        """Return aggregate attribution counts over all cases."""

    async def probes_by_ids(
        self,
        probe_ids: tuple[str, ...],
    ) -> tuple[ProbeReportRow, ...]:
        """Return root-cause reports for a batch of ids."""

    async def get_probe(self, probe_id: str) -> ProbeReportRow | None:
        """Return one root-cause report by id."""

    async def probe_source_candidates(
        self,
        probe_id: str,
    ) -> tuple[ProbeSourceCandidate, ...]:
        """Return reverse-linked source candidates with joined identities."""

    async def get_probe_snapshot(self, probe_id: str) -> ProbeSnapshot:
        """Return one probe and reverse links from one snapshot."""


def _text(value: object) -> str | None:
    """Preserve a non-empty string without coercing arbitrary database values."""
    return value if isinstance(value, str) and value else None


def _float(value: object, fallback: float) -> float:
    """Read a numeric column and degrade absent legacy-column values."""
    return float(value) if isinstance(value, (int, float)) else fallback


def _row_bad_case(mapping: RowMapping) -> BadCaseRow:
    """Convert one selected bad-case mapping into a boundary DTO."""
    return BadCaseRow(
        bad_case_id=mapping["bad_case_id"],
        bad_case_session_id=mapping["bad_case_session_id"],
        bad_case_type=mapping["bad_case_type"],
        object_name=mapping["object_name"],
        object_type=mapping["object_type"],
        object_version=_text(mapping["object_version"]),
        bad_case_agent_id=_text(mapping["bad_case_agent_id"]),
        title=mapping["title"],
        reason=mapping["bad_case_description"],
        meta_data=mapping["meta_data"],
        source=_text(mapping["source"]),
        created_at=as_shanghai(mapping["created_at"]),
        updated_at=as_shanghai(mapping["updated_at"]),
    )


def _row_analysis(mapping: RowMapping) -> BadCaseAnalysisRow:
    """Convert one selected attribution mapping into a boundary DTO."""
    return BadCaseAnalysisRow(
        bad_case_id=mapping["bad_case_id"],
        analysis_status=_text(mapping["analysis_status"]),
        probe_id=_text(mapping["probe_id"]),
        analysis_result=mapping["analysis_result"],
        updated_at=as_shanghai(mapping["updated_at"]),
    )


def _row_probe(mapping: RowMapping) -> ProbeReportRow:
    """Convert one selected root-cause mapping into a boundary DTO."""
    return ProbeReportRow(
        probe_id=mapping["probe_id"],
        session_id=mapping["session_id"],
        probe_type=mapping["probe_type"],
        probe_object=mapping["probe_object"],
        object_version=_text(mapping["object_version"]),
        attribute_type=_text(mapping["attribute_type"]),
        probe_description=mapping["probe_description"],
        probe_analysis=mapping["probe_analysis"],
        created_at=as_shanghai(mapping["created_at"]),
        updated_at=as_shanghai(mapping["updated_at"]),
        workspace_id=_text(mapping.get("workspace_id")) or "ws-default",
        conclusion=_text(mapping.get("conclusion")) or "attributed",
        confidence=_float(mapping.get("confidence"), 0.8),
        policy_version=_text(mapping.get("policy_version")) or "v1",
        attribution_engine=(_text(mapping.get("attribution_engine")) or "legacy-probe-import"),
        cache_key=_text(mapping.get("cache_key")),
        reused_count=int(mapping["reused_count"]) if mapping.get("reused_count") is not None else 0,
    )


class BadCaseRepository:
    """Query external issue-side tables without exposing any write operation."""

    def __init__(self, database: Database) -> None:
        """Bind this read-only repository to one application database."""
        self._database = database

    @read_only_guard("bad_cases")
    async def list_by_session(self, session_id: str) -> tuple[BadCaseRow, ...]:
        """Return a session's cases in deterministic creation order."""
        statement = (
            select(bad_cases)
            .where(bad_cases.c.bad_case_session_id == session_id)
            .order_by(bad_cases.c.created_at, bad_cases.c.bad_case_id)
        )
        async with self._database.session() as session:
            rows = (await session.execute(statement)).mappings().all()
        return tuple(_row_bad_case(row) for row in rows)

    @read_only_guard("bad_cases")
    async def list_snapshot(self, session_id: str) -> BadCaseSnapshot:
        """Read a session's cases and related rows in one database session."""
        case_statement = (
            select(bad_cases)
            .where(bad_cases.c.bad_case_session_id == session_id)
            .order_by(bad_cases.c.created_at, bad_cases.c.bad_case_id)
        )
        async with self._database.session() as session:
            cases = tuple(
                _row_bad_case(row)
                for row in (await session.execute(case_statement)).mappings().all()
            )
            analyses, probes = await self._related_rows(
                session,
                tuple(case.bad_case_id for case in cases),
            )
        return BadCaseSnapshot(cases=cases, analyses=analyses, probes=probes)

    @read_only_guard("bad_cases")
    async def titles_by_ids(self, case_ids: Sequence[str]) -> dict[str, str]:
        """Return the short title of each requested case in one SELECT.

        Args:
            case_ids: Case identifiers referenced by one run's candidates or probes.

        Returns:
            Case-id to short-title map; unknown ids are absent so callers can fall back.
        """
        unique = tuple(dict.fromkeys(case_ids))
        if not unique:
            return {}
        statement = select(bad_cases.c.bad_case_id, bad_cases.c.title).where(
            bad_cases.c.bad_case_id.in_(unique),
        )
        async with self._database.session() as session:
            rows = (await session.execute(statement)).all()
        return {str(row[0]): str(row[1]) for row in rows}

    @read_only_guard("bad_cases")
    async def get_case(self, case_id: str) -> BadCaseRow | None:
        """Return one external issue by its stable id."""
        statement = select(bad_cases).where(bad_cases.c.bad_case_id == case_id)
        async with self._database.session() as session:
            row = (await session.execute(statement)).mappings().one_or_none()
        return _row_bad_case(row) if row is not None else None

    async def analysis_progress(
        self, workspace_ids: tuple[str, ...] | None = None
    ) -> AnalysisProgress:
        """Aggregate attribution states without materializing new columns.

        Cases are filtered by the workspace association boundary, and reports
        are matched to the requested workspaces instead of the case's legacy
        ``workspace_id``: a label-shared public case can be analyzed in any
        workspace that can see it, while its stored owner column stays the
        default space.
        """
        cases = select(bad_cases.c.bad_case_id)
        if workspace_ids is not None:
            cases = cases.where(bad_cases.c.bad_case_id.in_(scoped_case_ids(workspace_ids)))
        scope = cases.subquery()
        report_scope = (
            probe_reports.c.workspace_id.in_(workspace_ids) if workspace_ids is not None else true()
        )
        v2 = probe_reports.c.report_schema_version == "probe-report/v2"
        legacy = bad_case_analysis.c.analysis_status
        verdict = case(
            (
                and_(
                    v2, probe_reports.c.conclusion.in_(("attributed", "non_target", "inconclusive"))
                ),
                probe_reports.c.conclusion,
            ),
            (legacy == "analyzed_issue", "attributed"),
            (legacy == "analyzed_nonissue", "non_target"),
        )
        # Count a case once, using its most recent completed result across objects.
        rows_statement = select(
            scope.c.bad_case_id,
            verdict.label("verdict"),
            bad_case_analysis.c.updated_at,
            bad_case_analysis.c.id,
        ).select_from(
            scope.outerjoin(
                bad_case_analysis, scope.c.bad_case_id == bad_case_analysis.c.bad_case_id
            ).outerjoin(
                probe_reports,
                and_(
                    probe_reports.c.probe_id == bad_case_analysis.c.probe_id,
                    report_scope,
                ),
            )
        )
        try:
            async with self._database.session() as session:
                rows = (await session.execute(rows_statement)).all()
        except (OperationalError, ProgrammingError, DBAPIError) as exc:
            code = classify_external_failure(exc)
            if code is ErrorCode.EXTERNAL_READ_FORBIDDEN:
                raise classify_external_read_error(
                    exc,
                    table="bad_cases,bad_case_analysis",
                    dialect=getattr(self._database, "dialect", "unknown"),
                ) from None
            logger.warning(
                "external problem table analysis progress degraded",
                extra={
                    "event": "external.read_failed",
                    "table": "bad_cases,bad_case_analysis",
                    "dialect": getattr(self._database, "dialect", "unknown"),
                    "error_class": type(exc).__name__,
                    "code": code.value,
                },
            )
            return AnalysisProgress(
                total=0,
                analyzed=0,
                pending=0,
                issue=0,
                non_issue=0,
            )
        best: dict[str, tuple[tuple[bool, float, str], str | None]] = {}
        for case_id, verdict_value, updated_at, analysis_id in rows:
            verdict_text = cast(str | None, verdict_value)
            updated_at_value = cast(datetime | None, updated_at)
            analysis_id_text = cast(str | None, analysis_id)
            updated_rank = (
                updated_at_value.timestamp() if updated_at_value is not None else float("-inf")
            )
            rank = (verdict_text is not None, updated_rank, analysis_id_text or "")
            key = cast(str, case_id)
            current = best.get(key)
            if current is None or rank > current[0]:
                best[key] = (rank, verdict_text)
        counts: dict[str, int] = {}
        for _, verdict_value in best.values():
            status_key = str(verdict_value)
            counts[status_key] = counts.get(status_key, 0) + 1
        issue = counts.get("attributed", 0)
        non_issue = counts.get("non_target", 0)
        total = sum(counts.values())
        analyzed = issue + non_issue + counts.get("inconclusive", 0)
        return AnalysisProgress(
            total=total,
            analyzed=analyzed,
            pending=max(total - analyzed, 0),
            issue=issue,
            non_issue=non_issue,
        )

    @read_only_guard("bad_cases")
    async def get_case_snapshot(self, case_id: str) -> BadCaseSnapshot:
        """Read one case and related rows in one database session."""
        statement = select(bad_cases).where(bad_cases.c.bad_case_id == case_id)
        async with self._database.session() as session:
            row = (await session.execute(statement)).mappings().one_or_none()
            if row is None:
                return BadCaseSnapshot(cases=(), analyses=(), probes=())
            cases = (_row_bad_case(row),)
            analyses, probes = await self._related_rows(session, (case_id,))
        return BadCaseSnapshot(cases=cases, analyses=analyses, probes=probes)

    @read_only_guard("bad_case_analysis")
    async def analyses_by_case_ids(
        self,
        case_ids: tuple[str, ...],
    ) -> tuple[BadCaseAnalysisRow, ...]:
        """Return attribution states for a case batch in one SELECT."""
        if not case_ids:
            return ()
        statement = (
            select(bad_case_analysis)
            .where(bad_case_analysis.c.bad_case_id.in_(case_ids))
            .order_by(
                bad_case_analysis.c.bad_case_id,
                bad_case_analysis.c.updated_at,
                bad_case_analysis.c.id,
            )
        )
        async with self._database.session() as session:
            rows = (await session.execute(statement)).mappings().all()
        return tuple(_row_analysis(row) for row in rows)

    @read_only_guard("bad_case_analysis")
    async def get_analysis(self, case_id: str) -> BadCaseAnalysisRow | None:
        """Return one case's newest attribution row for legacy readers.

        V2 allows several attributions per case, so the legacy single-row read
        selects the latest link deterministically instead of raising
        ``MultipleResultsFound``.
        """
        statement = (
            select(bad_case_analysis)
            .where(bad_case_analysis.c.bad_case_id == case_id)
            .order_by(
                bad_case_analysis.c.updated_at.desc(),
                bad_case_analysis.c.id.desc(),
            )
            .limit(1)
        )
        async with self._database.session() as session:
            row = (await session.execute(statement)).mappings().one_or_none()
        return _row_analysis(row) if row is not None else None

    @read_only_guard("probe_reports")
    async def probes_by_ids(
        self,
        probe_ids: tuple[str, ...],
    ) -> tuple[ProbeReportRow, ...]:
        """Return root-cause reports for a probe batch in one SELECT."""
        if not probe_ids:
            return ()
        statement = (
            select(probe_reports)
            .where(probe_reports.c.probe_id.in_(probe_ids))
            .order_by(probe_reports.c.probe_id)
        )
        async with self._database.session() as session:
            rows = (await session.execute(statement)).mappings().all()
        return tuple(_row_probe(row) for row in rows)

    @read_only_guard("probe_reports")
    async def get_probe(self, probe_id: str) -> ProbeReportRow | None:
        """Return one root-cause report by stable id."""
        statement = select(probe_reports).where(probe_reports.c.probe_id == probe_id)
        async with self._database.session() as session:
            row = (await session.execute(statement)).mappings().one_or_none()
        return _row_probe(row) if row is not None else None

    @read_only_guard("probe_reports,bad_case_analysis")
    async def probe_source_candidates(
        self,
        probe_id: str,
    ) -> tuple[ProbeSourceCandidate, ...]:
        """Return reverse links with joined case and probe identities."""
        statement = self._probe_source_statement(probe_id)
        async with self._database.session() as session:
            rows = (await session.execute(statement)).mappings().all()
        return tuple(
            ProbeSourceCandidate(
                case_id=row["bad_case_id"],
                analysis_status=_text(row["analysis_status"]),
                case_session_id=_text(row["bad_case_session_id"]),
                probe_session_id=_text(row["session_id"]),
            )
            for row in rows
            if _text(row["bad_case_id"]) is not None
        )

    @read_only_guard("probe_reports,bad_case_analysis")
    async def get_probe_snapshot(self, probe_id: str) -> ProbeSnapshot:
        """Read one probe and reverse links in one database session."""
        probe_statement = select(probe_reports).where(
            probe_reports.c.probe_id == probe_id,
        )
        source_statement = self._probe_source_statement(probe_id)
        async with self._database.session() as session:
            probe_row = (await session.execute(probe_statement)).mappings().one_or_none()
            source_rows = (await session.execute(source_statement)).mappings().all()
        return ProbeSnapshot(
            probe=_row_probe(probe_row) if probe_row is not None else None,
            sources=tuple(
                ProbeSourceCandidate(
                    case_id=row["bad_case_id"],
                    analysis_status=_text(row["analysis_status"]),
                    case_session_id=_text(row["bad_case_session_id"]),
                    probe_session_id=_text(row["session_id"]),
                )
                for row in source_rows
                if _text(row["bad_case_id"]) is not None
            ),
        )

    async def _related_rows(
        self,
        session: AsyncSession,
        case_ids: tuple[str, ...],
    ) -> tuple[tuple[BadCaseAnalysisRow, ...], tuple[ProbeReportRow, ...]]:
        """Load analyses and probes without a per-case query loop."""
        if not case_ids:
            return (), ()
        analysis_statement = (
            select(bad_case_analysis)
            .where(bad_case_analysis.c.bad_case_id.in_(case_ids))
            .order_by(
                bad_case_analysis.c.bad_case_id,
                bad_case_analysis.c.updated_at,
                bad_case_analysis.c.id,
            )
        )
        analyses = tuple(
            _row_analysis(row)
            for row in (await session.execute(analysis_statement)).mappings().all()
        )
        probe_ids = tuple(
            sorted(
                {probe_id for row in analyses if (probe_id := _text(row.probe_id)) is not None},
            ),
        )
        if not probe_ids:
            return analyses, ()
        probe_statement = (
            select(probe_reports)
            .where(probe_reports.c.probe_id.in_(probe_ids))
            .order_by(probe_reports.c.probe_id)
        )
        probes = tuple(
            _row_probe(row) for row in (await session.execute(probe_statement)).mappings().all()
        )
        return analyses, probes

    def _probe_source_statement(self, probe_id: str) -> Select[tuple[object, ...]]:
        """Build the reverse-source SELECT used by both read operations."""
        return (
            select(
                bad_case_analysis.c.bad_case_id,
                bad_case_analysis.c.analysis_status,
                bad_cases.c.bad_case_session_id,
                probe_reports.c.session_id,
            )
            .select_from(bad_case_analysis)
            .outerjoin(
                bad_cases,
                bad_cases.c.bad_case_id == bad_case_analysis.c.bad_case_id,
            )
            .outerjoin(
                probe_reports,
                probe_reports.c.probe_id == bad_case_analysis.c.probe_id,
            )
            .where(bad_case_analysis.c.probe_id == probe_id)
            .order_by(bad_case_analysis.c.bad_case_id)
        )
