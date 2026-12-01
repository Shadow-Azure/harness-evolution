"""Database-seeded variant of ``FakeUpstreamPayloadStore`` for readers."""

from __future__ import annotations

from app.db.base import Database
from app.service.acquisition.local_sessions import LocalAgentPayload
from app.service.acquisition.payload_store import PayloadIdentity, RootIdentity
from tests.support.fake_payload_store import FakeUpstreamPayloadStore
from tests.support.root_payloads import list_root_payloads


class DbSeededFakeStore(FakeUpstreamPayloadStore):
    """Fake store whose index is seeded lazily from persisted payload rows.

    Test-only convenience: production replay never passes this store, and the
    seeding read resolves ``local_file`` locators back to raw bytes by
    definition, so it must never be wired into ``app.main``.
    """

    def __init__(self, database: Database) -> None:
        """Bind the database the index rows are seeded from."""
        super().__init__()
        self.database = database

    async def get_root(self, root: RootIdentity) -> tuple[LocalAgentPayload, ...]:
        """Seed the root's persisted rows, then serve them like the fake does."""
        rows = await list_root_payloads(self.database, root.runtime_key, root.root_session_id)
        for row in rows:
            identity = PayloadIdentity(
                runtime_key=row.runtime_key,
                root_session_id=row.root_session_id,
                agent_id=row.agent_id,
            )
            if identity in self.index:
                continue
            self.seed(
                identity,
                row.payload.encode(),
                agent_kind=row.agent_kind,
                agent_meta=row.agent_meta,
            )
        return await super().get_root(root)
