"""Workspace-scoped queries over canonical bad cases and their assignments."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import and_, case, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import Database
from app.db.crud.name_match import binary_key, name_equals
from app.db.crud.read_scope import WorkspaceReadScope
from app.db.models.domain import bad_cases
from app.errors import AppError, ErrorCode
from app.utils.time import as_shanghai


def _mysql(session: AsyncSession) -> bool:
    """Whether the bound session runs on MySQL."""
    return session.get_bind().dialect.name == "mysql"


def report_label_expression(session: AsyncSession) -> Any:
    """Catalog routing owns catalog_label; direct reports may supply metaData.label."""
    c = bad_cases.c
    raw = c.meta_data["label"].as_string()
    length: Callable[[Any], Any]
    if session.get_bind().dialect.name == "mysql":
        is_text = func.json_type(func.json_extract(c.meta_data, "$.label")) == "STRING"
        length = func.char_length
    else:
        is_text = func.json_type(c.meta_data, "$.label") == "text"
        length = func.length
    valid = and_(
        c.origin == "report",
        is_text,
        length(raw).between(1, 128),
        length(raw) == length(func.trim(raw)),
    )
    return func.coalesce(c.catalog_label, case((valid, raw)))


def _scope(workspace: str) -> Any:
    c = bad_cases.c
    return and_(
        WorkspaceReadScope.for_workspace(workspace).case_condition(),
        c.object_type.in_(("skill", "agent")),
        c.object_name != "",
        c.bad_case_type.in_(("self", "discovery")),
    )


@dataclass(frozen=True)
class ReportSourceFilter:
    """Exact reporting identity and optional label selection shared by both report lists."""

    kind: str | None
    name: str | None
    labels: tuple[str, ...] = ()
    unlabelled: bool = False

    def condition(self, session: AsyncSession, *, with_labels: bool = True) -> Any:
        identity = (
            and_(
                bad_cases.c.object_type == self.kind,
                name_equals(bad_cases.c.object_name, self.name or "", mysql=_mysql(session)),
            )
            if self.kind is not None
            else true()
        )
        if not with_labels or not (self.labels or self.unlabelled):
            return identity
        label = report_label_expression(session)
        selected = label.in_(self.labels)
        if self.unlabelled:
            selected = or_(selected, label.is_(None))
        return and_(identity, selected)


def _label_sort_key(label: str | None) -> tuple[bool, str]:
    """Sort real labels alphabetically and put the unlabelled bucket last."""
    return (label is None, label or "")


def normalize_sources(policy: dict[str, Any]) -> dict[str, Any]:
    """Keep the first rule for each source, report-type set, relation and labels."""
    seen = set()
    rules = []
    for rule in policy["rules"]:
        types = tuple(kind for kind in ("self", "discovery") if kind in rule["types"])
        raw_labels = rule.get("labels")
        labels = tuple(raw_labels) if raw_labels is not None else None
        key = (rule["kind"], rule["name"], types, rule["relation"], labels)
        if key not in seen:
            seen.add(key)
            rules.append({**rule, "types": list(types)})
    return {**policy, "rules": rules}


async def validate_sources(session: AsyncSession, workspace: str, policy: dict[str, Any]) -> None:
    required = {(rule["kind"], rule["name"]) for rule in policy["rules"]}
    if not required:
        return
    c = bad_cases.c
    mysql = _mysql(session)
    if mysql:
        # Grouping by the byte expression keeps names that differ only in case,
        # accent or trailing spaces apart on every MySQL character set.
        statement = (
            select(c.object_type, func.min(c.object_name).label("name"))
            .where(_scope(workspace))
            .group_by(c.object_type, binary_key(c.object_name, mysql=True))
        )
    else:
        statement = (
            select(c.object_type, c.object_name.label("name")).where(_scope(workspace)).distinct()
        )
    found = {(str(kind), str(name)) for kind, name in (await session.execute(statement)).all()}
    if required.difference(found):
        raise AppError(
            status_code=422,
            code=ErrorCode.POLICY_INVALID,
            message="来源对象必须在当前工作区有上报记录",
        )


class CandidateSourcesRepository:
    def __init__(self, database: Database):
        self.database = database

    async def counts(self, workspace: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
        c = bad_cases.c
        window = and_(c.created_at >= start, c.created_at < end)
        async with self.database.session() as session:
            mysql = _mysql(session)
            name = func.min(c.object_name).label("name") if mysql else c.object_name.label("name")
            key = binary_key(c.object_name, mysql=mysql)

            def count(kind: str) -> Any:
                return func.sum(case((and_(window, c.bad_case_type == kind), 1), else_=0))

            query = (
                select(
                    c.object_type.label("kind"),
                    name,
                    count("self").label("self_count"),
                    count("discovery").label("discovery_count"),
                )
                .where(_scope(workspace))
                .group_by(c.object_type, key)
                .order_by(c.object_type, key)
            )
            return [dict(row) for row in (await session.execute(query)).mappings()]

    async def reports(
        self,
        workspace: str,
        start: datetime,
        end: datetime,
        *,
        kind: str,
        name: str,
        types: Sequence[str],
        labels: Sequence[str],
        unlabelled: bool,
        filter_type: str | None,
        page: int,
        page_size: int,
    ) -> dict[str, Any]:
        c = bad_cases.c
        async with self.database.session() as session:
            source = ReportSourceFilter(kind, name, tuple(labels), unlabelled)
            scope = and_(
                _scope(workspace),
                c.bad_case_type.in_(types),
                c.created_at >= start,
                c.created_at < end,
            )
            label_expr = report_label_expression(session)
            count_rows = (
                await session.execute(
                    select(label_expr, func.count())
                    .where(scope, source.condition(session, with_labels=False))
                    .group_by(label_expr)
                    .order_by(label_expr)
                )
            ).all()
            counts = sorted(count_rows, key=lambda row: _label_sort_key(row[0]))
            filtered = and_(scope, source.condition(session))
            if filter_type:
                filtered = and_(filtered, c.bad_case_type == filter_type)
            total = (
                await session.execute(select(func.count()).select_from(bad_cases).where(filtered))
            ).scalar_one()
            query = (
                select(
                    c.bad_case_id.label("id"),
                    c.title,
                    c.bad_case_type.label("report_type"),
                    label_expr.label("label"),
                    c.created_at,
                )
                .where(filtered)
                .order_by(c.created_at.desc(), c.bad_case_id)
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
            rows = (await session.execute(query)).mappings()
            return dict(
                items=[{**row, "created_at": as_shanghai(row["created_at"])} for row in rows],
                labels=[label for label, _ in counts],
                label_counts=[{"label": label, "count": count} for label, count in counts],
                source_total=sum(count for _, count in counts),
                total=total,
            )
