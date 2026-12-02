"""Trajectory source locators and the on-demand payload refetch contract.

The database stores only index rows and a locator per payload; raw bytes live
upstream. ``SourceLocator`` is the strict discriminator union written next to
every index row, and ``UpstreamPayloadStore`` refetches bytes from the locator,
verifies the sha256 against the row, and updates drifted rows so the existing
replay machinery picks them up again.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal, Protocol, cast
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import or_, select

from app.db.models.domain import bad_case_root_sync, trajectory_payloads
from app.errors import AppError, ErrorCode
from app.service.acquisition.local_sessions import LocalAgentPayload
from app.third_party_api.session_source import SessionInfo, SessionSourceSnapshot
from app.utils.time import now_shanghai

if TYPE_CHECKING:
    from app.db.base import Database
    from app.third_party_api.trajectory.models import TrajectoryPackage, TrajectoryTranscript
    from app.third_party_api.trajectory.source import TrajectorySource

logger = logging.getLogger(__name__)

MAX_LOCATOR_TEMPLATE_LENGTH = 2048
_FORBIDDEN_LOCATOR_FIELDS = frozenset({"token", "authorization", "headers", "signature"})

ROOT_PAYLOAD_RUNTIME_KEY = "claude-code"


def http_origin(value: str) -> str | None:
    """Return the credential-free http(s) origin, or ``None`` when invalid."""
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    if parsed.username is not None or parsed.password is not None:
        return None
    return f"{parsed.scheme}://{parsed.netloc}"


def _is_bare_origin(value: str) -> bool:
    """Return whether the URL already is a bare origin without path or query."""
    parsed = urlsplit(value)
    return (
        parsed.path in {"", "/"}
        and not parsed.query
        and not parsed.fragment
        and value == http_origin(value)
    )


class _StrictLocator(BaseModel):
    """Shared strictness for every locator variant."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    @model_validator(mode="before")
    @classmethod
    def _reject_credential_fields(cls, value: object) -> object:
        """Refuse any locator that smuggles credential or header material."""
        if isinstance(value, dict) and _FORBIDDEN_LOCATOR_FIELDS & value.keys():
            raise ValueError("locators must not carry token, authorization, headers, or signature")
        return value


class LocalFileLocator(_StrictLocator):
    """A raw transcript file on the local development machine."""

    kind: Literal["local_file"] = "local_file"
    path: str = Field(min_length=1, max_length=1024)
    fetched_at: str | None = Field(default=None, alias="fetchedAt")


class TrajectoryApiLocator(_StrictLocator):
    """One transcript inside a root package of the trajectory query API."""

    kind: Literal["trajectory_api"] = "trajectory_api"
    base_url: str = Field(alias="baseUrl")
    session_id: str = Field(min_length=1, max_length=36, alias="sessionId")
    agent_id: str = Field(min_length=1, max_length=64, alias="agentId")

    @model_validator(mode="after")
    def _require_origin(self) -> TrajectoryApiLocator:
        """Keep the base URL a bare credential-free origin."""
        origin = http_origin(self.base_url)
        if origin is None or not _is_bare_origin(self.base_url):
            raise ValueError("baseUrl must be a credential-free http(s) origin")
        self.base_url = origin
        return self


class SessionQueryLocator(_StrictLocator):
    """One agent trajectory from the global session-query service."""

    kind: Literal["session_query"] = "session_query"
    base_url: str = Field(alias="baseUrl")
    session_id: str = Field(min_length=1, max_length=64, alias="sessionId")

    @model_validator(mode="after")
    def _require_origin(self) -> SessionQueryLocator:
        """Keep the base URL a bare credential-free origin."""
        origin = http_origin(self.base_url)
        if origin is None or not _is_bare_origin(self.base_url):
            raise ValueError("baseUrl must be a credential-free http(s) origin")
        self.base_url = origin
        return self


class ReportUrlLocator(_StrictLocator):
    """One session trajectory behind a report-supplied URL template."""

    kind: Literal["report_url"] = "report_url"
    template: str = Field(max_length=MAX_LOCATOR_TEMPLATE_LENGTH)
    runtime: str = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def _require_template(self) -> ReportUrlLocator:
        """Keep the template a single-placeholder http(s) URL without userinfo.

        The report's signed query (run/exp/sig) is its authorization, not an
        injected credential; it stays in the template so refetch can reuse it.
        """
        if self.template.count("{sessionId}") != 1:
            raise ValueError("template must contain {sessionId} exactly once")
        rendered = self.template.replace("{sessionId}", "x")
        if http_origin(rendered) is None:
            raise ValueError("template must be an http(s) URL without userinfo")
        return self


class UnresolvedLocator(_StrictLocator):
    """A legacy or derivable-only-later payload with no usable locator yet."""

    kind: Literal["unresolved"] = "unresolved"


SourceLocator = Annotated[
    LocalFileLocator
    | TrajectoryApiLocator
    | SessionQueryLocator
    | ReportUrlLocator
    | UnresolvedLocator,
    Field(discriminator="kind"),
]
_LOCATOR_MODELS: Mapping[str, type[BaseModel]] = {
    "local_file": LocalFileLocator,
    "trajectory_api": TrajectoryApiLocator,
    "session_query": SessionQueryLocator,
    "report_url": ReportUrlLocator,
    "unresolved": UnresolvedLocator,
}


def parse_source_locator(value: object) -> SourceLocator:
    """Validate one persisted locator document strictly."""
    if not isinstance(value, dict) or "kind" not in value:
        raise ValueError("source locator must be an object with a kind discriminator")
    model = _LOCATOR_MODELS.get(value["kind"])
    if model is None:
        raise ValueError(f"unknown source locator kind: {value['kind']!r}")
    return cast(SourceLocator, model.model_validate(value))


@dataclass(frozen=True, slots=True)
class PayloadIdentity:
    """One raw payload row identity."""

    runtime_key: str
    root_session_id: str
    agent_id: str


@dataclass(frozen=True, slots=True)
class RootIdentity:
    """One root session identity across every runtime."""

    runtime_key: str
    root_session_id: str


@dataclass(frozen=True, slots=True)
class PutResult:
    """Hash-only ``put`` outcome; the caller still owns byte persistence."""

    content_hash: str
    line_count: int
    locator: SourceLocator


RootPayload = LocalAgentPayload
"""One refetched raw payload of a root session."""


class PayloadStore(Protocol):
    """Read raw payload bytes from the locator, or hash them for a writer."""

    async def put(self, content: bytes, *, locator: SourceLocator) -> PutResult:
        """Hash one payload and return its index fields without storing bytes."""

    async def get(self, identity: PayloadIdentity) -> str:
        """Return one payload's bytes, refetching and updating drifted rows."""

    async def get_root(self, root: RootIdentity) -> tuple[RootPayload, ...]:
        """Return every payload of one root session, refetched by locator.

        Single-agent refetch failures degrade to a skip; only an all-agent
        failure raises.
        """


class SessionFetcher(Protocol):
    """The bad-case root-sync fetcher contract reused for refetching."""

    async def fetch(
        self,
        *,
        session_id: str,
        expected_parent_id: str | None,
        snapshot: SessionSourceSnapshot,
    ) -> SessionInfo:
        """Return one session projection for the frozen source snapshot."""


def _default_file_reader(path: Path) -> bytes:
    """Read one local transcript file without following a symlink swap."""
    return path.read_bytes()


class UpstreamPayloadStore:
    """Refetch raw payload bytes from their locators and keep hashes honest."""

    def __init__(
        self,
        database: Database,
        *,
        trajectory_source: TrajectorySource | None = None,
        session_fetcher: SessionFetcher | None = None,
        file_reader: Callable[[Path], bytes] | None = None,
    ) -> None:
        """Bind storage, the trajectory source, and the bad-case fetcher."""
        self._database = database
        self._trajectory_source = trajectory_source
        self._session_fetcher = session_fetcher
        self._file_reader = file_reader if file_reader is not None else _default_file_reader
        self.get_root_calls: list[RootIdentity] = []

    async def put(self, content: bytes, *, locator: SourceLocator) -> PutResult:
        """Hash the payload; byte persistence stays with the column writer."""
        return PutResult(
            content_hash=_sha256(content),
            line_count=len(content.decode("utf-8").splitlines()),
            locator=locator,
        )

    async def get(self, identity: PayloadIdentity) -> str:
        """Return one payload after refetching it from its locator."""
        row = await self._index_row(identity)
        if row is None:
            raise AppError(
                status_code=404,
                code=ErrorCode.NOT_FOUND,
                message="payload index row was not found",
            )
        locator = self._row_locator(row["source_locator"])
        content = await self._refetch(locator, identity)
        content_hash = _sha256(content.encode("utf-8"))
        if str(row["content_hash"]) != content_hash:
            await self._update_row(identity, content_hash, len(content.splitlines()))
        return content

    async def get_root(self, root: RootIdentity) -> tuple[RootPayload, ...]:
        """Refetch every agent transcript of one root session.

        A single agent whose refetch fails is skipped with a
        ``payload.refetch_skip`` warning so one vanished upstream session does
        not sink the whole root; the error is raised only when every agent
        fails.
        """
        self.get_root_calls.append(root)
        async with self._database.session() as session:
            rows = (
                (
                    await session.execute(
                        select(
                            trajectory_payloads.c.runtime_key,
                            trajectory_payloads.c.root_session_id,
                            trajectory_payloads.c.agent_id,
                            trajectory_payloads.c.agent_kind,
                            trajectory_payloads.c.agent_meta,
                            trajectory_payloads.c.content_hash,
                            trajectory_payloads.c.source_locator,
                            trajectory_payloads.c.updated_at,
                        ).where(
                            trajectory_payloads.c.runtime_key == root.runtime_key,
                            trajectory_payloads.c.root_session_id == root.root_session_id,
                        ),
                    )
                )
                .mappings()
                .all()
            )
        payloads: list[RootPayload] = []
        last_error: AppError | None = None
        for row in rows:
            identity = PayloadIdentity(
                runtime_key=str(row["runtime_key"]),
                root_session_id=str(row["root_session_id"]),
                agent_id=str(row["agent_id"]),
            )
            locator = self._row_locator(row["source_locator"])
            try:
                content = await self._refetch(locator, identity)
            except AppError as exc:
                last_error = exc
                logger.warning(
                    "skipping one agent whose payload refetch failed",
                    extra={
                        "event": "payload.refetch_skip",
                        "runtime": identity.runtime_key,
                        "agent": identity.agent_id,
                        "reason": exc.code.value,
                    },
                )
                continue
            content_hash = _sha256(content.encode("utf-8"))
            if str(row["content_hash"]) != content_hash:
                await self._update_row(
                    identity,
                    content_hash,
                    len(content.splitlines()),
                )
            payloads.append(
                RootPayload(
                    root_session_id=identity.root_session_id,
                    agent_id=identity.agent_id,
                    agent_kind=str(row["agent_kind"]),  # type: ignore[arg-type]
                    content=content,
                    content_hash=content_hash,
                    line_count=len(content.splitlines()),
                    agent_meta=row["agent_meta"],
                    source_updated_at=now_shanghai(),
                    discovered_at=row["updated_at"],
                    runtime_key=identity.runtime_key,
                ),
            )
        if rows and not payloads and last_error is not None:
            raise last_error
        payloads.sort(
            key=lambda payload: (
                payload.root_session_id,
                payload.agent_kind != "main",
                payload.agent_id,
            ),
        )
        return tuple(payloads)

    async def _index_row(self, identity: PayloadIdentity) -> Mapping[str, object] | None:
        """Return the index row or ``None`` when the identity is unknown."""
        async with self._database.session() as session:
            row = (
                (
                    await session.execute(
                        select(
                            trajectory_payloads.c.source_locator,
                            trajectory_payloads.c.content_hash,
                        ).where(
                            trajectory_payloads.c.runtime_key == identity.runtime_key,
                            trajectory_payloads.c.root_session_id == identity.root_session_id,
                            trajectory_payloads.c.agent_id == identity.agent_id,
                        ),
                    )
                )
                .mappings()
                .one_or_none()
            )
        return cast(Mapping[str, object] | None, row)

    async def _update_row(
        self,
        identity: PayloadIdentity,
        content_hash: str,
        line_count: int,
    ) -> None:
        """Record drifted content so the replay index falls back to pending."""
        async with self._database.transaction() as session:
            await session.execute(
                trajectory_payloads.update()
                .where(
                    trajectory_payloads.c.runtime_key == identity.runtime_key,
                    trajectory_payloads.c.root_session_id == identity.root_session_id,
                    trajectory_payloads.c.agent_id == identity.agent_id,
                )
                .values(
                    content_hash=content_hash,
                    line_count=line_count,
                    updated_at=now_shanghai(),
                ),
            )

    def _row_locator(self, value: object) -> SourceLocator:
        """Parse the persisted locator or report it as unresolved."""
        if value is None:
            return UnresolvedLocator()
        return parse_source_locator(value)

    async def _refetch(self, locator: SourceLocator, identity: PayloadIdentity) -> str:
        """Route one locator to its upstream reader and return canonical text."""
        if isinstance(locator, UnresolvedLocator):
            raise AppError(
                status_code=409,
                code=ErrorCode.PAYLOAD_LOCATOR_UNRESOLVED,
                message="payload has no resolvable source locator",
            )
        if isinstance(locator, LocalFileLocator):
            content = self._file_reader(Path(locator.path))
            if not isinstance(content, bytes):
                raise AppError(
                    status_code=502,
                    code=ErrorCode.PAYLOAD_LOCATOR_UNRESOLVED,
                    message="local file reader returned no bytes",
                )
            return content.decode("utf-8")
        if isinstance(locator, TrajectoryApiLocator):
            return await self._refetch_trajectory_api(locator)
        return await self._refetch_session(locator, identity)

    async def _refetch_trajectory_api(self, locator: TrajectoryApiLocator) -> str:
        """Fetch the root package and select one transcript by agent id."""
        if self._trajectory_source is None:
            raise AppError(
                status_code=409,
                code=ErrorCode.UPSTREAM_NOT_AVAILABLE,
                message="trajectory query source is not configured",
            )
        package = await self._trajectory_source.fetch(locator.session_id)
        transcript = _select_transcript(package, locator.agent_id)
        if transcript is None:
            raise AppError(
                status_code=502,
                code=ErrorCode.UPSTREAM_INVALID_RESPONSE,
                message="upstream package does not carry the requested transcript",
            )
        return "\n".join(transcript.lines)

    async def _refetch_session(
        self,
        locator: SessionQueryLocator | ReportUrlLocator,
        identity: PayloadIdentity,
    ) -> str:
        """Fetch through the frozen session source, falling back on report loss."""
        if self._session_fetcher is None:
            raise AppError(
                status_code=409,
                code=ErrorCode.SESSION_QUERY_UNAVAILABLE,
                message="session source fetcher is not configured",
            )
        if isinstance(locator, SessionQueryLocator):
            info = await self._session_fetcher.fetch(
                session_id=locator.session_id,
                expected_parent_id=None,
                snapshot=SessionSourceSnapshot(kind="global"),
            )
            return info.trajectory.content
        try:
            info = await self._session_fetcher.fetch(
                session_id=identity.agent_id,
                expected_parent_id=None,
                snapshot=SessionSourceSnapshot(
                    kind="report",
                    runtime=locator.runtime,
                    session_url_template=locator.template,
                ),
            )
        except AppError as exc:
            if exc.code not in {
                ErrorCode.SESSION_SOURCE_REQUEST_FAILED,
                ErrorCode.SESSION_SOURCE_TIMEOUT,
            }:
                raise
            logger.warning(
                "report locator refetch fell back to the session-query source",
                extra={
                    "event": "payload.refetch_fallback",
                    "runtime": locator.runtime,
                    "reason": exc.code.value,
                },
            )
            info = await self._session_fetcher.fetch(
                session_id=identity.agent_id,
                expected_parent_id=None,
                snapshot=SessionSourceSnapshot(kind="global"),
            )
        return info.trajectory.content


def _select_transcript(
    package: TrajectoryPackage,
    agent_id: str,
) -> TrajectoryTranscript | None:
    """Pick the transcript whose identity matches the locator's agent id."""
    for transcript in package.transcripts:
        if transcript.kind == "main":
            if agent_id == package.session_id:
                return transcript
        elif transcript.agent_id == agent_id:
            return transcript
    return None


def _sha256(content: bytes) -> str:
    """Return the payload content hash used by every index row."""
    return hashlib.sha256(content).hexdigest()


@dataclass(frozen=True, slots=True)
class BackfillResult:
    """Aggregate outcome of one idempotent locator backfill pass."""

    updated: int
    unresolved: int
    skipped: int


def _locator_for_backfill(
    *,
    source_type: str,
    agent_id: str,
    snapshot: object,
    session_query_base_url: str | None,
) -> SourceLocator | None:
    """Derive one locator from the frozen source snapshot, or ``None``."""
    if source_type == "script":
        return UnresolvedLocator()
    if source_type != "http_api":
        return None
    origin = http_origin(session_query_base_url) if session_query_base_url else None
    if isinstance(snapshot, dict) and snapshot.get("kind") == "report":
        template = snapshot.get("session_url_template") or snapshot.get("sessionUrlTemplate")
        runtime = snapshot.get("runtime")
        if isinstance(template, str) and isinstance(runtime, str):
            try:
                return ReportUrlLocator(template=template, runtime=runtime)
            except ValueError:
                pass
    if origin is not None:
        try:
            return SessionQueryLocator(baseUrl=origin, sessionId=agent_id)
        except ValueError:
            pass
    return UnresolvedLocator()


async def backfill_source_locators(
    database: Database,
    *,
    session_query_base_url: str | None = None,
) -> BackfillResult:
    """Fill ``source_locator`` on legacy rows; running twice changes nothing.

    The selection covers rows whose locator is missing and ``http_api`` rows
    whose stored locator is unresolved or incomplete (for example a
    ``session_query`` locator written before ``session_query_base_url`` was
    configured), so a later rerun after configuration catches up. Rows whose
    stored locator already matches the derivation are left untouched.
    """
    updated = 0
    unresolved = 0
    skipped = 0
    async with database.transaction() as session:
        rows = (
            (
                await session.execute(
                    select(
                        trajectory_payloads.c.runtime_key,
                        trajectory_payloads.c.root_session_id,
                        trajectory_payloads.c.agent_id,
                        trajectory_payloads.c.source_type,
                        trajectory_payloads.c.source_locator,
                    ).where(
                        or_(
                            trajectory_payloads.c.source_locator.is_(None),
                            trajectory_payloads.c.source_type == "http_api",
                        )
                    ),
                )
            )
            .mappings()
            .all()
        )
        snapshots = {
            str(row[0]): row[1]
            for row in (
                await session.execute(
                    bad_case_root_sync.select().with_only_columns(
                        bad_case_root_sync.c.root_session_id,
                        bad_case_root_sync.c.source_snapshot,
                    ),
                )
            ).all()
        }
        now = now_shanghai()
        for row in rows:
            source_type = str(row["source_type"])
            agent_id = str(row["agent_id"])
            snapshot = snapshots.get(str(row["root_session_id"]))
            locator = _locator_for_backfill(
                source_type=source_type,
                agent_id=agent_id,
                snapshot=snapshot,
                session_query_base_url=session_query_base_url,
            )
            if locator is None:
                skipped += 1
                continue
            document = locator.model_dump(mode="json", by_alias=True, exclude_none=True)
            if row["source_locator"] == document:
                skipped += 1
                continue
            await session.execute(
                trajectory_payloads.update()
                .where(
                    trajectory_payloads.c.runtime_key == row["runtime_key"],
                    trajectory_payloads.c.root_session_id == row["root_session_id"],
                    trajectory_payloads.c.agent_id == agent_id,
                )
                .values(source_locator=document, updated_at=now),
            )
            updated += 1
            if isinstance(locator, UnresolvedLocator):
                unresolved += 1
    return BackfillResult(updated=updated, unresolved=unresolved, skipped=skipped)


def locator_document(locator: SourceLocator) -> dict[str, object]:
    """Return the JSON document persisted in the ``source_locator`` column."""
    return dict(locator.model_dump(mode="json", by_alias=True, exclude_none=True))


def local_file_locator(path: Path, *, fetched_at: datetime | None = None) -> LocalFileLocator:
    """Build the local-file locator recorded by development imports."""
    return LocalFileLocator(
        path=str(path),
        fetchedAt=fetched_at.isoformat() if fetched_at is not None else None,
    )
