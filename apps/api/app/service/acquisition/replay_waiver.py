"""Bounded parser-version replay: keep the newest roots and waive the rest."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from app.config import Settings
from app.db.base import Database
from app.db.crud.acquisition_replay import (
    WorkspaceBadCaseRoot,
    bad_cases_table_present,
    clear_source_parser_versions,
    list_unnormalized_workspace_bad_case_roots,
    list_workspace_bad_case_roots,
    read_parser_version_state,
    root_requires_unwaive,
    unwaive_roots,
    waive_stale_source_records,
    write_parser_version_state,
)
from app.service.acquisition.parsers import TraceParserFactory

logger = logging.getLogger(__name__)

ReplayScope = Literal["recent", "all", "none"]


@dataclass(frozen=True, slots=True)
class WaiverReport:
    """One runtime version bump and the rows it exempted."""

    runtime_key: str
    version: int
    eligible_roots: int
    waived_roots: int
    scope: ReplayScope


class ReplayWaiverService:
    """Apply the per-workspace replay frontier when a parser version rises.

    A bump is detected by comparing the registered parser versions with the
    durable ``parser_version_state`` row, so a restart that sees the same
    version does not waive anything again. Waiving writes ``version_waived``
    only: the cursor keeps its old ``parser_version`` so a later touch can
    still replay that root.
    """

    def __init__(self, database: Database, settings: Settings) -> None:
        """Bind the storage boundary and the configured replay bounds."""
        self.database = database
        self.settings = settings

    async def detect_and_apply(self) -> tuple[WaiverReport, ...]:
        """Waive stale rows for every runtime whose version just rose."""
        versions = TraceParserFactory.versions()
        state = await read_parser_version_state(self.database)
        reports: list[WaiverReport] = []
        for runtime_key in sorted(versions):
            version = versions[runtime_key]
            last_version = state.get(runtime_key)
            if last_version is None:
                # First observation records the baseline; there is no older
                # version to compare against, so nothing is waived.
                await write_parser_version_state(self.database, {runtime_key: version})
                continue
            if version <= last_version:
                if version < last_version:
                    # A downgrade must not waive rows; record it so the next
                    # rise is still detected relative to what actually ran.
                    await write_parser_version_state(self.database, {runtime_key: version})
                continue
            scope = TraceParserFactory.replay_scope(runtime_key)
            eligible: set[str] = set()
            if scope == "recent":
                eligible = await self.eligible_roots(
                    runtime_key,
                    per_workspace=self.settings.replay_waiver_per_workspace,
                    global_cap=self.settings.replay_waiver_global_cap,
                )
            waived = 0
            if scope != "all":
                waived = await self.waive(runtime_key, version, sorted(eligible))
            await write_parser_version_state(self.database, {runtime_key: version})
            report = WaiverReport(
                runtime_key=runtime_key,
                version=version,
                eligible_roots=len(eligible),
                waived_roots=waived,
                scope=scope,
            )
            logger.info(
                "replay version waiver applied",
                extra={
                    "event": "replay.waived",
                    "runtime": runtime_key,
                    "version": version,
                    "eligible_roots": len(eligible),
                    "waived_roots": waived,
                    "scope": scope,
                },
            )
            reports.append(report)
        return tuple(reports)

    async def eligible_roots(
        self,
        runtime_key: str,
        *,
        per_workspace: int,
        global_cap: int,
    ) -> set[str]:
        """Return the newest reported roots admitted to this replay frontier.

        Each workspace contributes its newest ``per_workspace`` bad-case roots;
        their union is then truncated to the newest ``global_cap``. Roots
        without a bad case never enter the frontier.
        """
        rows = await list_workspace_bad_case_roots(
            self.database,
            runtime_key=runtime_key,
        )
        return set(
            _bounded_frontier(rows, per_workspace=per_workspace, global_cap=global_cap),
        )

    async def waive(
        self,
        runtime_key: str,
        new_version: int,
        eligible: Sequence[str],
    ) -> int:
        """Mark stale rows outside the frontier as waived for one runtime."""
        return await waive_stale_source_records(
            self.database,
            runtime_key=runtime_key,
            version=new_version,
            eligible_roots=eligible,
        )

    async def unwaive(self, root_ids: Sequence[str]) -> int:
        """Clear the waiver marker so the next replay evaluates those roots."""
        return await unwaive_roots(self.database, root_ids)

    async def unwaive_workspace(self, workspace_id: str) -> list[str]:
        """Clear the waiver of every reported root in one workspace.

        Args:
            workspace_id: The workspace whose reported (bad-case) roots are
                unwaived. Roots the workspace does not report stay untouched.

        Returns:
            The sorted, deduplicated root ids the workspace reports; the caller
            limits the replay to exactly these roots.
        """
        rows = await list_workspace_bad_case_roots(self.database, workspace_id=workspace_id)
        roots = sorted({row.root_session_id for row in rows})
        await self.unwaive(roots)
        return roots

    async def root_waived(self, root_id: str) -> bool:
        """Return whether one root is currently waived for its runtime version."""
        return await root_requires_unwaive(
            self.database,
            root_id,
            TraceParserFactory.versions(),
        )

    async def bound_workspace(self, workspace_id: str) -> tuple[int, int]:
        """Apply D3: clear the workspace frontier and waive the rest.

        Changing knowledge roots invalidates parser output for the whole
        workspace. Only the newest ``per_workspace`` reported roots are replayed;
        the older stale roots keep their cursor and record the new version in
        ``version_waived``. Returns ``(cleared_cursors, waived_rows)``.
        """
        if not await bad_cases_table_present(self.database):
            return 0, 0
        rows = await list_workspace_bad_case_roots(
            self.database,
            workspace_id=workspace_id,
        )
        per_workspace = self.settings.replay_waiver_per_workspace
        unnormalized = set(
            await list_unnormalized_workspace_bad_case_roots(
                self.database,
                workspace_id,
            ),
        )
        eligible = sorted(
            set(
                _bounded_frontier(
                    rows,
                    per_workspace=per_workspace,
                    global_cap=per_workspace,
                ),
            )
            | unnormalized,
        )
        reported = sorted({row.root_session_id for row in rows} | unnormalized)
        cleared = await clear_source_parser_versions(self.database, eligible)
        waived = 0
        versions = TraceParserFactory.versions()
        for runtime_key in sorted(versions):
            version = versions[runtime_key]
            waived += await waive_stale_source_records(
                self.database,
                runtime_key=runtime_key,
                version=version,
                eligible_roots=eligible,
                restrict_roots=reported,
            )
        logger.info(
            "workspace knowledge roots changed",
            extra={
                "event": "replay.workspace_waived",
                "workspace_id": workspace_id,
                "eligible_roots": len(eligible),
                "waived_roots": waived,
                "cleared_cursors": cleared,
            },
        )
        return cleared, waived


def _bounded_frontier(
    rows: Sequence[WorkspaceBadCaseRoot],
    *,
    per_workspace: int,
    global_cap: int,
) -> tuple[str, ...]:
    """Apply the per-workspace and global caps to newest-first root rows.

    ``list_workspace_bad_case_roots`` orders rows newest-first within each
    workspace, so slicing each workspace group yields its frontier. The union
    is deduplicated by root and truncated globally by start time.
    """
    by_workspace: dict[str, list[WorkspaceBadCaseRoot]] = defaultdict(list)
    for row in rows:
        by_workspace[row.workspace_id].append(row)
    newest: dict[str, datetime] = {}
    for workspace_rows in by_workspace.values():
        for row in workspace_rows[: max(1, per_workspace)]:
            newest.setdefault(row.root_session_id, row.started_at)
    ordered = sorted(
        newest.items(),
        key=lambda item: (item[1], item[0]),
        reverse=True,
    )[: max(1, global_cap)]
    return tuple(root_id for root_id, _started_at in ordered)
