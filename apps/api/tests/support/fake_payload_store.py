"""In-memory ``UpstreamPayloadStore`` fake for readers and tests."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.service.acquisition.payload_store import SourceLocator

from app.errors import AppError, ErrorCode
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
    # When set, ``get`` serves these bytes once instead of the stored blob,
    # simulating an upstream session that kept appending lines.
    drift: bytes | None = None
    # When set, ``get`` fails once with this stable code, simulating a 404.
    failure_code: ErrorCode | None = None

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

    async def get_root(self, root: RootIdentity) -> tuple[object, ...]:
        """Return every preset payload whose root matches the identity."""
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
            content = self.blobs[content_hash].decode("utf-8")
            results.append(
                {
                    "identity": identity,
                    "content": content,
                    "contentHash": hashlib.sha256(self.blobs[content_hash]).hexdigest(),
                    "lineCount": len(content.splitlines()),
                },
            )
        return tuple(results)

    def seed(
        self,
        identity: PayloadIdentity,
        content: bytes,
        *,
        locator: object | None = None,
    ) -> None:
        """Preset one payload and its locator-shaped index entry."""
        content_hash = hashlib.sha256(content).hexdigest()
        self.blobs[content_hash] = content
        self.index[identity] = content_hash
        if locator is not None:
            self.locators[identity] = locator

    def updated_at(self) -> object:
        """Return one deterministic test timestamp."""
        return now_shanghai()
