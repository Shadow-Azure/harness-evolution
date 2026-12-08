"""Analyze the finite set of workspace cases present when a target was bound."""

import asyncio
import logging
from datetime import datetime, timedelta

from app.db.crud.attributions import AttributionRepository
from app.db.crud.binding_batches import BindingClaim, BindingQueue
from app.db.crud.evolution_targets import EvolutionTargetMemberRecord, EvolutionTargetRecord
from app.errors import AppError, ErrorCode
from app.service.acquisition.bad_case_sync_coordinator import BadCaseRootSyncCoordinator
from app.service.evolution.attribution import (
    AttributionRunner,
    AttributionRunProgress,
    AttributionTarget,
    BindingBatch,
)
from app.service.evolution.candidate_policy import CandidatePolicy
from app.service.evolution.local_attribution import ENGINE, LocalAttribution
from app.service.evolution.potential import (
    MatchCondition,
    MatchTarget,
    PotentialMatcher,
    latest_candidate_reports,
    resolve_policy,
)
from app.service.evolution.target_content import GitDefinitionRef, TargetVersionResolver
from app.service.evolution.template_blocks import blocks_from_json
from app.utils.definition import TemplateBlock
from app.utils.time import SHANGHAI, now_shanghai

logger = logging.getLogger(__name__)


def _resolved_blocks(resolved: object) -> tuple[TemplateBlock, ...] | None:
    """Return the block tuple of a resolver result, tolerating legacy test doubles.

    Args:
        resolved: A :class:`ResolvedTargetVersion` or a test double.

    Returns:
        The frozen block tuple, or ``None`` when the resolver did not provide one.
    """
    blocks = getattr(resolved, "blocks", None)
    return blocks if isinstance(blocks, tuple) else None


def _resolved_has_separator(resolved: object) -> bool:
    """Return the separator flag of a resolver result, tolerating legacy doubles."""
    value = getattr(resolved, "has_separator", False)
    return value if isinstance(value, bool) else False


class BindingWorker:
    def __init__(
        self,
        queue: BindingQueue,
        acquisition: BadCaseRootSyncCoordinator,
        runtime: LocalAttribution,
        resolver: TargetVersionResolver,
        matcher: PotentialMatcher,
        reports: AttributionRepository,
        runner: AttributionRunner,
    ):
        self.queue = queue
        self.acquisition = acquisition
        self.runtime = runtime
        self.resolver = resolver
        self.matcher = matcher
        self.reports = reports
        self.runner = runner
        self.task: asyncio.Task[None] | None = None

    async def _frozen_blocks(
        self,
        target: EvolutionTargetRecord,
        member: EvolutionTargetMemberRecord,
        *,
        commit: str,
        revision: str,
    ) -> tuple[tuple[TemplateBlock, ...] | None, bool]:
        """Return the blocks of a frozen definition read again at its commit.

        Args:
            target: The configuration owning the member.
            member: The member whose definition was frozen.
            commit: The commit the definition was read from; empty skips the read.
            revision: The frozen ``digest:`` revision the blocks must reproduce.

        Returns:
            ``(blocks, has_separator)``; ``(None, False)`` when the commit cannot
            be re-read or resolves to a different revision.
        """
        if not commit:
            return None, False
        try:
            frozen = await self.resolver.resolve(
                object_type=member.object_type,
                repo_url=target.repo_url,
                sub_dir=member.sub_dir,
                version=commit,
            )
        except AppError:
            return None, False
        if frozen.target_revision != revision:
            return None, False
        return _resolved_blocks(frozen), _resolved_has_separator(frozen)

    def start(self) -> None:
        self.task = asyncio.create_task(self.loop(), name="bound-skill-attribution")

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None

    async def loop(self) -> None:
        while True:
            try:
                if await self.tick():
                    continue
            except Exception:
                logger.exception("Target attribution queue unavailable")
            await asyncio.sleep(2)

    async def tick(self) -> bool:
        claim = await self.queue.claim(self.runtime.settings.attribution_timeout_seconds + 180)
        if claim is None:
            return False
        try:
            waiting = await self.analyze(claim)
        except asyncio.CancelledError:
            await self.queue.update_claim(
                claim, attribution_owner=None, attribution_due=now_shanghai()
            )
            raise
        except Exception as exc:
            logger.exception("Target attribution batch failed", extra={"target_id": claim.target})
            reason = "analysis_failed"
            if isinstance(exc, AppError) and exc.code == ErrorCode.TARGET_CONTENT_UNRESOLVED:
                reason = "target_unavailable"
            elif isinstance(exc, ValueError):
                reason = "invalid_input_or_report"
            await self.queue.fail(claim, reason)
        else:
            await self.queue.complete(claim, waiting_for_traces=waiting)
        return True

    async def analyze(self, claim: BindingClaim) -> bool:
        workspace = claim.workspace
        target = await self.runtime.targets.get(claim.target, workspace_ids=(workspace,))
        if (
            target is None
            or not target.enabled
            or not target.attribution_package_id
            or target.attribution_generation != claim.generation
        ):
            return False
        snapshot = dict(target.attribution_snapshot or {})
        if target.candidate_policy:
            snapshot["candidatePolicy"] = target.candidate_policy
        definition = snapshot.get("definition")
        if "skill" not in snapshot:
            skill = await self.runtime.resolve_bound_skill(target)
            snapshot.update(
                skill=skill.skill_key, skillRevision=skill.revision, hash=skill.content_hash
            )
        members = target.member_objects
        stored_members = snapshot.get("members")
        stored_by_key = (
            {
                (item.get("object_type"), item.get("object_name")): item
                for item in stored_members
                if isinstance(item, dict)
            }
            if isinstance(stored_members, list)
            else {}
        )
        member_snapshots: list[dict[str, object]] = []
        changed = False
        for member in members:
            stored = stored_by_key.get((member.object_type, member.object_name))
            member_definition = member.definition or (definition if member is members[0] else None)
            if stored is not None and stored.get("revision"):
                member_snapshot = {
                    **stored,
                    "match_by_name": member.match_by_name,
                    "member_id": member.id or None,
                }
                if bool(stored.get("match_by_name", False)) != member.match_by_name:
                    changed = True
                if "blocks" not in stored and member.object_type != "knowledge":
                    # Snapshots frozen before the fingerprint split carry no
                    # blocks; re-resolve once (cached) so the matcher can align.
                    blocks, has_separator = await self._frozen_blocks(
                        target,
                        member,
                        commit=str(stored.get("version") or target.default_ref),
                        revision=str(stored["revision"]),
                    )
                    member_snapshot["blocks"] = (
                        [block.to_json() for block in blocks] if blocks is not None else None
                    )
                    member_snapshot["has_separator"] = has_separator
                    changed = True
                member_snapshots.append(member_snapshot)
                continue
            if member_definition and member_definition.get("revision"):
                version, revision = target.default_ref, str(member_definition["revision"])
                # The frozen definition keeps the commit it was read from; the
                # same commit yields the blocks without trusting a moved ref.
                blocks, has_separator = await self._frozen_blocks(
                    target,
                    member,
                    commit=str(member_definition.get("commit") or ""),
                    revision=revision,
                )
            else:
                resolved = await self.resolver.resolve(
                    object_type=member.object_type,
                    repo_url=target.repo_url,
                    sub_dir=member.sub_dir,
                    version=target.default_ref,
                )
                version, revision = resolved.target_version, resolved.target_revision
                blocks = _resolved_blocks(resolved)
                has_separator = _resolved_has_separator(resolved)
            member_snapshots.append(
                {
                    "object_type": member.object_type,
                    "object_name": member.object_name,
                    "sub_dir": member.sub_dir,
                    "version": version,
                    "revision": revision,
                    "match_by_name": member.match_by_name,
                    "member_id": member.id or None,
                    "definition": member_definition,
                    "blocks": [block.to_json() for block in blocks] if blocks is not None else None,
                    "has_separator": has_separator,
                },
            )
            changed = True
        first_snapshot = member_snapshots[0]
        if changed or "revision" not in snapshot or snapshot.get("members") != member_snapshots:
            snapshot.update(
                version=first_snapshot["version"],
                revision=first_snapshot["revision"],
                members=member_snapshots,
            )
            if not await self.queue.update_claim(claim, attribution_snapshot=snapshot):
                return False
        targets = tuple(
            MatchTarget(
                object_type=member.object_type,
                object_name=member.object_name,
                target_version=str(item["version"]),
                target_revision=str(item["revision"]),
                match_by_name=member.match_by_name,
                member_id=member.id or None,
                blocks=blocks_from_json(item.get("blocks")),
                has_separator=bool(item.get("has_separator", False)),
                sub_dir=member.sub_dir,
            )
            for member, item in zip(members, member_snapshots, strict=True)
        )
        condition = MatchCondition(
            workspace,
            target.object_type,
            target.object_name,
            str(first_snapshot["version"]),
            str(first_snapshot["revision"]),
            datetime(1970, 1, 1, tzinfo=SHANGHAI),
            claim.cutoff,
            targets=targets,
            candidate_policy=CandidatePolicy.model_validate(target.candidate_policy or {}),
            evolution_object_id=target.id,
        )
        association = await self.matcher.associated_sessions(condition)
        if association.pending:
            await self.acquisition.trigger("target_binding")
        match = await self.matcher.potential_cases(condition, association, resolve_policy(None))
        # Completion is judged here under the attribution identity of every
        # included case: single-member conditions look up each owning member,
        # multi-member conditions look up the evolution-object joint row. Only
        # the cases the lookup cannot complete are handed to the runner, whose
        # generation-scoped cache-key upserts keep a re-run idempotent.
        completed = await latest_candidate_reports(
            self.reports, condition, match.included, generation=claim.generation
        )
        pending = [c for c in match.included if c.bad_case_id not in completed]
        if not pending:
            return association.pending > 0
        batch = BindingBatch(
            claim.generation,
            claim.owner,
            workspace,
            target.object_type,
            target.object_name,
            str(first_snapshot["version"]),
            str(first_snapshot["revision"]),
            target.repo_url,
            target.sub_dir,
            ENGINE,
            snapshot["skill"],
            snapshot["skillRevision"],
            snapshot["hash"],
            candidate_policy=condition.candidate_policy,
            definition=GitDefinitionRef(definition["key"], definition["commit"], definition["path"])
            if definition
            else None,
            targets=tuple(
                AttributionTarget(
                    object_type=member.object_type,
                    object_name=member.object_name,
                    target_version=str(item["version"]),
                    target_revision=str(item["revision"]),
                    sub_dir=member.sub_dir,
                    definition=_definition_ref(item.get("definition")),
                    member_id=member.id or None,
                )
                for member, item in zip(members, member_snapshots, strict=True)
            ),
            evolution_object_id=target.id,
        )

        async def renew(_: AttributionRunProgress) -> None:
            due = now_shanghai() + timedelta(
                seconds=self.runtime.settings.attribution_timeout_seconds + 180
            )
            if not await self.queue.update_claim(claim, attribution_due=due):
                raise LookupError("target attribution claim was superseded")

        await self.runner.run(batch, pending, False, on_progress=renew)
        return association.pending > 0


def _definition_ref(value: object) -> GitDefinitionRef | None:
    """Map one stored member definition to the immutable source reference."""
    if not isinstance(value, dict):
        return None
    key = value.get("key")
    commit = value.get("commit")
    path = value.get("path")
    if not isinstance(key, str) or not isinstance(commit, str) or not isinstance(path, str):
        return None
    return GitDefinitionRef(key, commit, path)
