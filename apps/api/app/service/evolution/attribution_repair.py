"""Audited repair of legacy first-member attribution pointers.

The pre-object-scope executor silently attributed object-level cases to
``run.targets[0]``. The repair keeps every probe row readable, detaches only the
candidate pointer that makes the wrong member report look like the case's own
conclusion, and immediately re-runs attribution. Since #814 a discovery case
fans out to the Session's members, so the repair normally fills member reports;
``object_level_attributed`` is non-zero only when no member can own the case. A
repeated run finds no fallback pointers and is a no-op.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.db.crud.attributions import (
    AttributionRepository,
    EvolutionRunCandidateRepository,
)
from app.db.crud.evolution import EvolutionRepository
from app.db.models.evolution import EvolutionRunRecord
from app.service.evolution.attribution import AttributionRunner


def _is_joint_report(record: object) -> bool:
    """Return whether one persisted report is a case-level joint conclusion."""
    payload = getattr(record, "report_payload", None) or {}
    if isinstance(payload, dict):
        for key in ("targetScope", "target_scope"):
            if payload.get(key) == "joint":
                return True
    manifest = getattr(record, "execution_manifest", None) or {}
    return isinstance(manifest, dict) and manifest.get("scope") == "joint"


@dataclass(frozen=True, slots=True)
class RepairMatch:
    """One candidate detached from a legacy first-member report."""

    bad_case_id: str
    probe_id: str
    case_object: str


@dataclass(frozen=True, slots=True)
class RepairReport:
    """Auditable outcome of one repair run."""

    run_id: str
    dry_run: bool
    first_member_id: str | None
    matches: tuple[RepairMatch, ...]
    cleaned: int
    created: int
    reused: int
    failed: int
    skipped: int
    object_level_attributed: int
    object_level_skipped: int
    report_ids: tuple[str, ...]
    executor: str

    @property
    def cleaned_case_ids(self) -> tuple[str, ...]:
        """Return the detached bad-case ids in stable order."""
        return tuple(match.bad_case_id for match in self.matches)


class AttributionRepairService:
    """Detach legacy first-member pointers and re-run attribution."""

    def __init__(
        self,
        runs: EvolutionRepository,
        candidates: EvolutionRunCandidateRepository,
        attributions: AttributionRepository,
        runner: AttributionRunner,
    ) -> None:
        """Bind the same persistence and runner the normal attribution step uses."""
        self._runs = runs
        self._candidates = candidates
        self._attributions = attributions
        self._runner = runner

    async def repair(self, run_id: str, *, dry_run: bool = False) -> RepairReport:
        """Identify, optionally clean, and re-attribute legacy fallback pointers.

        Args:
            run_id: Multi-member run to repair.
            dry_run: When true, report matches without writing anything.

        Returns:
            The matched candidate pointers and the attribution counters.

        Raises:
            LookupError: When the run does not exist.
            ValueError: When the run has fewer than two frozen members.
        """
        run = await self._runs.get_run(run_id)
        if run is None:
            raise LookupError(f"run not found: {run_id}")
        targets = run.targets
        if len(targets) <= 1:
            raise ValueError(f"run {run_id} is not multi-member")
        first = targets[0]
        first_member_id = first.member_id
        if first_member_id is None:
            return RepairReport(
                run_id=run_id,
                dry_run=dry_run,
                first_member_id=None,
                matches=(),
                cleaned=0,
                created=0,
                reused=0,
                failed=0,
                skipped=0,
                object_level_attributed=0,
                object_level_skipped=0,
                report_ids=(),
                executor=run.attribution_engine,
            )
        candidates = await self._candidates.list(run.id)
        records = await self._attributions.list_run_attributions(run.id)
        linked = {record.probe_id: record for record in records}
        joint_cases = {record.bad_case_id for record in records if _is_joint_report(record)}
        matches: list[RepairMatch] = []
        for candidate in candidates:
            if candidate.member_id is not None or candidate.probe_id is None:
                continue
            if candidate.bad_case_id in joint_cases:
                # A joint case legitimately points at its first split member row;
                # it is not the legacy first-member fallback.
                continue
            record = linked.get(candidate.probe_id)
            if record is None or record.member_id != first_member_id:
                continue
            if (
                candidate.object_type == first.object_type
                and candidate.object_name == first.object_name
            ):
                continue
            matches.append(
                RepairMatch(
                    bad_case_id=candidate.bad_case_id,
                    probe_id=candidate.probe_id,
                    case_object=candidate.object_name or "unknown",
                ),
            )
        if dry_run:
            return self._report(run, matches, cleaned=len(matches), dry_run=True)
        cleaned = await self._candidates.clear_probe_links(
            run.id,
            [match.bad_case_id for match in matches],
        )
        if not matches:
            return self._report(run, matches, cleaned=0, dry_run=False)
        from app.service.evolution.attribution_jobs import candidate_snapshot

        snapshot = await candidate_snapshot(run, self._candidates, self._attributions)
        summary = await self._runner.run(run, snapshot, run.cache_enabled)
        refreshed = await self._attributions.list_run_attributions(run.id)
        case_ids = set(self._report_case_ids(matches))
        report_ids = tuple(
            record.probe_id for record in refreshed if record.bad_case_id in case_ids
        )
        return RepairReport(
            run_id=run.id,
            dry_run=False,
            first_member_id=first_member_id,
            matches=tuple(matches),
            cleaned=cleaned,
            created=summary.created,
            reused=summary.reused,
            failed=summary.failed,
            skipped=summary.skipped,
            object_level_attributed=summary.object_level_attributed,
            object_level_skipped=summary.object_level_skipped,
            report_ids=report_ids,
            executor=run.attribution_engine,
        )

    @staticmethod
    def _report_case_ids(matches: list[RepairMatch]) -> tuple[str, ...]:
        return tuple(match.bad_case_id for match in matches)

    def _report(
        self,
        run: EvolutionRunRecord,
        matches: list[RepairMatch],
        *,
        cleaned: int,
        dry_run: bool,
    ) -> RepairReport:
        return RepairReport(
            run_id=run.id,
            dry_run=dry_run,
            first_member_id=run.targets[0].member_id if run.targets else None,
            matches=tuple(matches),
            cleaned=cleaned,
            created=0,
            reused=0,
            failed=0,
            skipped=0,
            object_level_attributed=0,
            object_level_skipped=0,
            report_ids=(),
            executor=run.attribution_engine,
        )
