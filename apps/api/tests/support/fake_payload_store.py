"""In-memory ``UpstreamPayloadStore`` fake for readers and tests."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from app.service.acquisition.payload_store import SourceLocator

from app.errors import AppError, ErrorCode
from app.service.acquisition.local_sessions import LocalAgentPayload
from app.service.acquisition.payload_store import (
    PayloadIdentity,
    PutResult,
    RootIdentity,
    parse_source_locator,
)
from app.utils.time import now_shanghai


@dataclass
class FakeUpstreamPayloadStore:
    """Serve preset bytes by hash; injectable drift and failure injection."""

    blobs: dict[str, bytes] = field(default_factory=dict)
    index: dict[PayloadIdentity, str] = field(default_factory=dict)
    locators: dict[PayloadIdentity, object] = field(default_factory=dict)
    kinds: dict[PayloadIdentity, str] = field(default_factory=dict)
    metas: dict[PayloadIdentity, dict[str, object] | None] = field(default_factory=dict)
    # When set, ``get`` serves these bytes once instead of the stored blob,
    # simulating an upstream session that kept appending lines.
    drift: bytes | None = None
    # When set, ``get`` fails once with this stable code, simulating a 404.
    failure_code: ErrorCode | None = None
    # Every ``get_root`` identity observed, for streaming-call assertions.
    get_root_calls: list[RootIdentity] = field(default_factory=list)

    async def put(self, content: bytes, *, locator: SourceLocator) -> PutResult:
        """Store the blob and return its hash-only index fields."""
        content_hash = hashlib.sha256(content).hexdigest()
        self.blobs[content_hash] = content
        document = locator.model_dump(mode="json", by_alias=True, exclude_none=True)
        parsed = parse_source_locator(document)
        return PutResult(
            content_hash=content_hash,
            line_count=len(content.decode("utf-8").splitlines()),
            locator=parsed,
        )

    async def get(self, identity: PayloadIdentity) -> str:
        """Return the payload bytes, honouring drift and failure injection."""
        if self.failure_code is not None:
            code, self.failure_code = self.failure_code, None
            raise AppError(
                status_code=404,
                code=code,
                message="injected payload-store failure",
            )
        content_hash = self.index.get(identity)
        if content_hash is None:
            raise AppError(
                status_code=404,
                code=ErrorCode.NOT_FOUND,
                message="fake payload store has no such payload",
            )
        content = self.drift if self.drift is not None else self.blobs[content_hash]
        self.drift = None
        return content.decode("utf-8")

    async def get_root(self, root: RootIdentity) -> tuple[LocalAgentPayload, ...]:
        """Return every preset payload of the root as ``LocalAgentPayload`` rows."""
        self.get_root_calls.append(root)
        matched = sorted(
            (
                (identity, content_hash)
                for identity, content_hash in self.index.items()
                if identity.runtime_key == root.runtime_key
                and identity.root_session_id == root.root_session_id
            ),
            key=lambda item: (item[0].root_session_id, item[0].agent_id),
        )
        results = []
        for identity, content_hash in matched:
            blob = self.blobs[content_hash]
            content = blob.decode("utf-8")
            results.append(
                LocalAgentPayload(
                    root_session_id=identity.root_session_id,
                    agent_id=identity.agent_id,
                    agent_kind=self.kinds.get(identity, "main"),  # type: ignore[arg-type]
                    content=content,
                    content_hash=hashlib.sha256(blob).hexdigest(),
                    line_count=len(content.splitlines()),
                    agent_meta=self.metas.get(identity),
                    source_updated_at=cast(datetime, self.updated_at()),
                    discovered_at=cast(datetime, self.updated_at()),
                    runtime_key=identity.runtime_key,
                ),
            )
        return tuple(results)

    def seed(
        self,
        identity: PayloadIdentity,
        content: bytes,
        *,
        locator: object | None = None,
        agent_kind: str = "main",
        agent_meta: dict[str, object] | None = None,
    ) -> None:
        """Preset one payload and its locator-shaped index entry."""
        content_hash = hashlib.sha256(content).hexdigest()
        self.blobs[content_hash] = content
        self.index[identity] = content_hash
        self.kinds[identity] = agent_kind
        self.metas[identity] = agent_meta
        if locator is not None:
            self.locators[identity] = locator

    def updated_at(self) -> object:
        """Return one deterministic test timestamp."""
        return now_shanghai()


@dataclass
class StubRootPayloadStore:
    """Minimal ``PayloadStore`` serving preset roots and recording reads."""

    roots: dict[RootIdentity, tuple[LocalAgentPayload, ...]] = field(default_factory=dict)
    get_root_calls: list[RootIdentity] = field(default_factory=list)

    async def put(self, content: bytes, *, locator: SourceLocator) -> PutResult:
        """Hash-only ``put`` mirroring the fake store."""
        return await FakeUpstreamPayloadStore().put(content, locator=locator)

    async def get(self, identity: PayloadIdentity) -> str:
        """Serve one preset payload from the roots mapping."""
        for root_payloads in self.roots.values():
            for payload in root_payloads:
                if (
                    payload.runtime_key == identity.runtime_key
                    and payload.root_session_id == identity.root_session_id
                    and payload.agent_id == identity.agent_id
                ):
                    return payload.content
        raise AppError(
            status_code=404,
            code=ErrorCode.NOT_FOUND,
            message="stub payload store has no such payload",
        )

    async def get_root(self, root: RootIdentity) -> tuple[LocalAgentPayload, ...]:
        """Return the preset payloads of one root, recording the read."""
        self.get_root_calls.append(root)
        return self.roots.get(root, ())
