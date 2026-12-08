"""Traceable candidate messages and git-backed round publication."""

# ruff: noqa: RUF001

from __future__ import annotations

import asyncio
import html
import logging
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, NoReturn
from urllib.parse import urlsplit

from app.db.crud.evolution import EvolutionRepository
from app.db.models.evolution import EvolutionRoundRecord, EvolutionRunRecord
from app.service.evolution.ai_observability import AiAgentCall
from app.service.evolution.backoff import next_retry_at
from app.service.evolution.control import checkpoint
from app.service.evolution.engine.contracts import ConfigError, RunBlocked
from app.service.evolution.events import (
    EvolutionRunEventLevel,
    EvolutionRunEventService,
    EvolutionRunEventStage,
    EvolutionRunEventType,
)
from app.service.evolution.git_failures import classify_git_failure
from app.service.evolution.patch_source import (
    PLACEHOLDER_PATCH_NOTE,
    PatchBundle,
    PatchSource,
    default_patch_source_factory,
)
from app.service.evolution.round_patch import stored_bundle
from app.service.evolution.state import StageConflict
from app.third_party_api.ai_agent.contracts import AgentProviderError
from app.third_party_api.git.workspace import (
    CandidateWorkspace,
    GitOperationError,
    GitWorkspaceManager,
    Patch,
    PreparedWorkspace,
    candidate_branch_ref,
    candidate_local_branch,
    retry_push,
)
from app.utils.redaction import redact_text, sanitize_detail, sanitize_message

_HTML_TAG = re.compile(r"<[^>]+>")
_MAX_SUBJECT = 72
_MAX_ANALYSIS_LINES = 30
_MAX_ANALYSIS_CHARS = 3_000
_MAX_FAILURE_DETAIL_CHARS = 2_000
"""Byte cap for the field-level failure detail kept on the run_failed event."""
logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CandidateSource:
    """One probe and its related bad cases and trace destination."""

    probe_id: str
    bad_case_ids: tuple[str, ...]
    session_id: str | None = None
    description: str = ""
    analysis: str = ""


@dataclass(frozen=True, slots=True)
class CandidateMember:
    """The attribution member that owns one round's patch scope."""

    member_id: str | None
    object_type: str
    object_name: str
    target_version: str
    sub_dir: str


@dataclass(frozen=True, slots=True)
class CandidateTrace:
    """Human-readable facts shared by candidate and accepted messages."""

    cluster_id: str
    cluster_title: str
    probes: tuple[str, ...]
    bad_cases: tuple[str, ...]
    analysis: str
    sources: tuple[CandidateSource, ...] = ()
    patch_file: str = ".harness-evolution.md"
    patch_note: str = PLACEHOLDER_PATCH_NOTE
    member: CandidateMember | None = None
    cross_member: bool = False


def build_candidate_message(
    run: EvolutionRunRecord,
    *,
    round_seq: int,
    trace: CandidateTrace,
    patch_sha256: str,
    created_at: datetime,
    web_base_url: str | None,
) -> str:
    """Build a hypothesis-shaped candidate commit with stable machine trailers."""
    title = _safe_single_line(trace.cluster_title)
    subject = _bounded_subject(
        f"{_commit_scope(run, trace.member)}: 针对「{title}」的候选变更",
    )
    sections = _message_sections(run, trace, web_base_url=web_base_url)
    sections.insert(
        4,
        "## 状态\n\n候选变更，尚未评测；评测完成后本消息会被 amend 改写为终态结论。",
    )
    trailers = _trailers(
        run,
        round_seq=round_seq,
        trace=trace,
        patch_sha256=patch_sha256,
        created_at=created_at,
    )
    return "\n\n".join((subject, *sections, "---\n" + trailers))


def build_accepted_message(
    run: EvolutionRunRecord,
    *,
    round_seq: int,
    trace: CandidateTrace,
    patch_sha256: str,
    created_at: datetime,
    evaluated_commit: str,
    current_score: float,
    candidate_score: float,
    reason: str,
    web_base_url: str | None,
    decision_rule: str = "primary-metric-strict-greater",
) -> str:
    """Build the assertion-shaped accepted message while preserving shared facts."""
    title = _safe_single_line(trace.cluster_title)
    subject = _bounded_subject(
        f"{_commit_scope(run, trace.member)}: 修复{title}",
    )
    sections = _message_sections(run, trace, web_base_url=web_base_url)
    sections.insert(4, f"## 为什么接纳\n\n{_safe_single_line(reason)}")
    delta = candidate_score - current_score
    trailers = _trailers(
        run,
        round_seq=round_seq,
        trace=trace,
        patch_sha256=patch_sha256,
        created_at=created_at,
    )
    trailers = "\n".join(
        (
            trailers,
            f"Harness-Evaluated-Commit: {evaluated_commit}",
            (
                f"Harness-Verdict: accepted "
                f"({candidate_score:.1f} vs {current_score:.1f}, {delta:+.1f})"
            ),
            f"Harness-Decision-Rule: {decision_rule}",
        ),
    )
    return "\n\n".join((subject, *sections, "---\n" + trailers))


def build_no_acceptance_message(
    run: EvolutionRunRecord,
    rounds: Sequence[EvolutionRoundRecord],
    *,
    init_score: float,
    best_score: float,
    direction: str,
    metrics: Sequence[Mapping[str, Any]],
) -> str:
    """Build the empty result commit that closes a run without accepted rounds.

    The message records the facts known before the held-out test-set final is
    submitted: the no-acceptance verdict, the validation scores and per-round
    decisions. The test-set baseline/final comparison lands in
    ``evolution_finals`` once both evaluations complete.
    """
    subject = _bounded_subject(f"{_commit_scope(run)}: 记录无接纳轮次的终评结论")
    target = f"{_safe_single_line(run.target_name)}@{_safe_single_line(run.target_version)}"
    decisions = "\n".join(_round_decision_lines(rounds)) or "- 本次运行没有可记录的轮次。"
    metric_lines = "\n".join(_metric_lines(metrics)) or "- 暂无可记录的指标。"
    baseline = run.base_commit or ""
    sections = [
        (
            "## 结论\n\n"
            "本次运行没有接纳任何候选轮次，被进化的 skill 与初始版本保持一致。"
            "测试集基线与测试集终评在终评环节提交，两者的对比写入 evolution_finals。"
        ),
        (
            "## 分数（验证集）\n\n"
            f"- 初始分数：{init_score:.1f}\n"
            f"- 候选最佳分：{best_score:.1f}\n"
            f"- 指标方向：{_safe_single_line(direction)}"
        ),
        f"## 指标\n\n{metric_lines}",
        f"## 各轮决策\n\n{decisions}",
        (
            "## 追溯\n\n"
            f"- 自进化运行：{run.id}\n"
            f"- 目标：{target}\n"
            f"- 基线：`{baseline}`（{_safe_single_line(run.base_ref or run.target_version)}）"
        ),
    ]
    trailers = "\n".join(
        (
            f"Harness-Run-Id: {run.id}",
            (
                "Harness-Verdict: no-acceptance "
                f"(verdict=false, validation {init_score:.1f} vs {best_score:.1f})"
            ),
            f"Harness-Validation-Init-Score: {init_score:.1f}",
            f"Harness-Validation-Best-Score: {best_score:.1f}",
            f"Harness-Metric-Direction: {direction}",
            "Harness-Decision-Rule: no-accepted-rounds",
            f"Harness-Base-Commit: {baseline}",
        ),
    )
    return "\n\n".join((subject, *sections, "---\n" + trailers))


def _round_decision_lines(rounds: Sequence[EvolutionRoundRecord]) -> list[str]:
    """Render one human-readable decision line per terminal round."""
    lines: list[str] = []
    for round_ in rounds:
        current, candidate = _eval_scores(round_.eval_result)
        label = {
            "accepted": "已接纳",
            "rejected": "已拒绝",
            "skipped": "已跳过",
            "failed": "已失败",
        }.get(round_.status, round_.status)
        if current is None or candidate is None:
            lines.append(f"- 第 {round_.seq} 轮：{label}（无评测分数）")
            continue
        lines.append(
            f"- 第 {round_.seq} 轮：{label}；候选分 {candidate:.1f} vs 基线 "
            f"{current:.1f}（{candidate - current:+.1f}）",
        )
    return lines


def _metric_lines(metrics: Sequence[Mapping[str, Any]]) -> list[str]:
    """Render the persisted final metric rows without reinterpreting them."""
    lines: list[str] = []
    for metric in metrics:
        name = metric.get("name")
        init = metric.get("init")
        best = metric.get("best")
        if (
            isinstance(name, str)
            and isinstance(init, (int, float))
            and isinstance(best, (int, float))
        ):
            lines.append(f"- {name}: {float(init):.1f} → {float(best):.1f}")
    return lines


def _eval_scores(payload: Mapping[str, Any] | None) -> tuple[float | None, float | None]:
    """Read the baseline and candidate scores from one persisted round result."""
    if payload is None:
        return None, None
    current = payload.get("currentScore")
    candidate = payload.get("candidateScore")
    if (
        isinstance(current, bool)
        or not isinstance(current, (int, float))
        or isinstance(candidate, bool)
        or not isinstance(candidate, (int, float))
    ):
        return None, None
    return float(current), float(candidate)


def extract_trailer(message: str, name: str) -> str | None:
    """Read one exact machine trailer from a commit message."""
    prefix = f"{name}: "
    for line in reversed(message.splitlines()):
        if line.startswith(prefix):
            return line[len(prefix) :].strip()
    return None


def _candidate_created_at(
    round_: EvolutionRoundRecord,
    fallback: datetime,
) -> datetime:
    """Reuse the evaluated candidate timestamp so accepted retries rebuild identically."""
    raw = extract_trailer(round_.candidate_message or "", "Harness-Created-At")
    if raw is None:
        return fallback
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return fallback


class EvolutionCandidateService:
    """Publish, accept, and reject one durable candidate round."""

    def __init__(
        self,
        runs: EvolutionRepository,
        workspaces: GitWorkspaceManager,
        *,
        events: EvolutionRunEventService | None = None,
        web_base_url: str | None = None,
        push_interval_seconds: float = 5.0,
        push_attempts: int = 3,
        sleep: Callable[[float], Awaitable[None]] | None = None,
        now: Callable[[], datetime] | None = None,
        patch_source_factory: Callable[[EvolutionRunRecord], PatchSource] | None = None,
    ) -> None:
        """Bind durable state, git operations, timing, trace links, and patch seam."""
        self._runs = runs
        self._workspaces = workspaces
        self._events = events
        self._web_base_url = web_base_url
        self._push_interval_seconds = push_interval_seconds
        self._push_attempts = push_attempts
        self._sleep = sleep
        self._now = now or (lambda: datetime.now().astimezone())
        self._patch_source_factory = patch_source_factory or default_patch_source_factory

    @property
    def patch_source_factory(self) -> Callable[[EvolutionRunRecord], PatchSource]:
        """Expose the bound patch seam for composition-root diagnostics."""
        return self._patch_source_factory

    async def publish(
        self,
        run: EvolutionRunRecord,
        round_: EvolutionRoundRecord,
        trace: CandidateTrace,
        *,
        job_id: str | None = None,
        resume: bool = False,
    ) -> EvolutionRoundRecord:
        """Create, commit, and push one candidate with bounded immediate retries."""
        if round_.status in {"evaluating", "deciding", "accepted", "rejected", "skipped"}:
            return round_
        await checkpoint(self._runs, run.id)
        if round_.candidate_commit:
            return await self.repush_existing(run, round_, job_id=job_id)
        prepared = _prepared_workspace(run)
        current = await self._runs.mark_round_patching(
            round_.id,
            started_at=round_.started_at or self._now(),
        )
        saved = current.patch
        bundle = stored_bundle(saved)
        if bundle is None:
            patch_source = self._patch_source_factory(run)
            try:
                bundle = await patch_source.build_bundle(run, current.seq, trace)
            except AgentProviderError as exc:
                await self._record_ai_call(
                    run.id,
                    current.id,
                    _last_ai_call(patch_source),
                    job_id=job_id,
                )
                await self._handle_provider_failure(run, current.id, exc, job_id=job_id)
            except ConfigError as exc:
                await self._record_ai_call(
                    run.id,
                    current.id,
                    _last_ai_call(patch_source),
                    job_id=job_id,
                )
                await self._fail_patch_generation(run, current.id, exc, job_id=job_id)
            else:
                await self._record_ai_call(
                    run.id,
                    current.id,
                    _last_ai_call(patch_source),
                    job_id=job_id,
                )
            saved = _stored_patch(bundle)
            await self._runs.save_round_patch(current.id, saved)
        if bundle is None:
            raise ConfigError("patch generation produced no candidate bundle")
        if saved is None:
            raise ConfigError("patch generation produced no stored patch payload")
        await self._record_patch_generated(run.id, current, bundle, job_id=job_id)
        await checkpoint(self._runs, run.id)
        candidate_ref = candidate_branch_ref(prepared.branch, current.seq)
        files = tuple(patch.file for patch in bundle.files)
        message = build_candidate_message(
            run,
            round_seq=current.seq,
            trace=_with_patch_file(trace, ", ".join(files), bundle.note),
            patch_sha256=bundle.sha256,
            created_at=current.started_at or self._now(),
            web_base_url=self._web_base_url,
        )
        try:
            candidate = await self._workspaces.create_candidate_bundle(
                prepared,
                run_branch=prepared.branch,
                candidate_ref=candidate_ref,
                bundle=bundle,
                message=message,
                expected_run_id=run.id,
                reset_workspace=resume,
                # The legacy placeholder commits its document under
                # .harness-evolution/; an audited agent plan must never stage it.
                allow_protected_paths=bundle.intent is None,
            )
        except GitOperationError as exc:
            await self._handle_git_failure(
                run.id,
                exc,
                job_id=job_id,
            )
        saved = _with_candidate_diff(saved, candidate.unified_diff)
        current = await self._runs.mark_round_candidate(
            current.id,
            candidate_ref=candidate.ref,
            candidate_commit=candidate.commit,
            candidate_message=candidate.message,
            patch=saved,
        )
        await self._record(
            run.id,
            "candidate_committed",
            stage="candidate",
            message=f"候选提交已创建：第 {current.seq} 轮",
            round_id=current.id,
            job_id=job_id,
            payload=_audit_payload(bundle, files=files, unified_diff=candidate.unified_diff),
        )

        await checkpoint(self._runs, run.id)
        if not self._workspaces.push_enabled:
            return await self._runs.mark_round_and_run_push_skipped(
                run.id,
                current.id,
            )

        attempt_counter = 0

        async def attempt_push() -> None:
            nonlocal attempt_counter
            await checkpoint(self._runs, run.id)
            attempt_counter += 1
            await self._runs.mark_round_pushing(
                current.id,
                attempt=attempt_counter,
            )
            await self._record(
                run.id,
                "push_started",
                stage="push",
                message=f"候选推送第 {attempt_counter} 次",
                round_id=current.id,
                job_id=job_id,
                payload={"attempt": attempt_counter},
            )
            await self._workspaces.push_candidate(
                candidate,
                expected_remote_commit=None,
            )

        try:
            attempts = await retry_push(
                attempt_push,
                sleep=self._sleep or _default_sleep,
                on_retry=lambda attempt, _error: self._record(
                    run.id,
                    "push_retry_scheduled",
                    stage="push",
                    message=f"候选推送将在 {self._push_interval_seconds:g} 秒后重试",
                    round_id=current.id,
                    job_id=job_id,
                    payload={"attempt": attempt},
                ),
                interval_seconds=self._push_interval_seconds,
                attempts=self._push_attempts,
            )
        except GitOperationError as exc:
            await self._runs.mark_round_push_failed(
                run.id,
                current.id,
                attempts=attempt_counter,
                error=sanitize_message(str(exc), limit=2_000),
            )
            await self._record(
                run.id,
                "push_failed",
                stage="push",
                message="候选推送失败",
                round_id=current.id,
                job_id=job_id,
                level="error",
                payload={
                    "attempts": attempt_counter,
                    "ref": current.candidate_ref,
                },
                error=exc,
            )
            retry_at = next_retry_at(self._now(), 0) if exc.retryable else None
            await self._runs.mark_blocked(
                run.id,
                stage="push",
                message="candidate push failed",
                next_retry_at=retry_at,
                retry_attempts=0,
            )
            raise RunBlocked(
                "candidate push failed",
                stage="push",
                next_retry_at=retry_at,
                retry_attempts=0,
                retryable=exc.retryable,
                detail=exc.detail,
            ) from None

        pushed = await self._runs.mark_round_push_succeeded(
            run.id,
            current.id,
            pushed_at=self._now(),
            attempts=attempts,
        )
        await self._record(
            run.id,
            "candidate_pushed",
            stage="push",
            message="候选已推送，等待评测",
            round_id=pushed.id,
            job_id=job_id,
            payload={"ref": pushed.candidate_ref, "attempts": attempts},
        )
        await self._record(
            run.id,
            "push_succeeded",
            stage="push",
            message="候选推送成功",
            round_id=pushed.id,
            job_id=job_id,
        )
        return await self._runs.mark_round_evaluating(pushed.id)

    async def repush_existing(
        self,
        run: EvolutionRunRecord,
        round_: EvolutionRoundRecord,
        *,
        job_id: str | None = None,
        retry_attempts: int = 0,
    ) -> EvolutionRoundRecord:
        """Push one already-committed candidate exactly once and re-enter evaluation."""
        if round_.push_status == "succeeded":
            return await self._runs.mark_round_evaluating(round_.id)
        if not self._workspaces.push_enabled:
            return await self._runs.mark_round_and_run_push_skipped(run.id, round_.id)
        if (
            round_.candidate_ref is None
            or round_.candidate_commit is None
            or not round_.candidate_message
        ):
            raise ValueError("candidate push retry requires a persisted candidate")
        prepared = _prepared_workspace(run)
        candidate = CandidateWorkspace(
            workspace_path=prepared.path,
            run_branch=prepared.branch,
            local_branch=candidate_local_branch(round_.candidate_ref),
            ref=round_.candidate_ref,
            commit=round_.candidate_commit,
            message=round_.candidate_message,
            run_id=run.id,
            base_commit=prepared.base_commit,
            push_url=prepared.push_url,
        )
        await checkpoint(self._runs, run.id)
        attempt = round_.push_attempts + 1
        pushing = await self._runs.mark_round_pushing(round_.id, attempt=attempt)
        await self._record(
            run.id,
            "push_started",
            stage="push",
            message=f"候选推送第 {attempt} 次",
            round_id=pushing.id,
            job_id=job_id,
            payload={"attempt": attempt},
        )
        try:
            await self._workspaces.push_candidate(
                candidate,
                expected_remote_commit=None,
            )
        except GitOperationError as exc:
            await self._runs.mark_round_push_failed(
                run.id,
                pushing.id,
                attempts=attempt,
                error=sanitize_message(str(exc), limit=2_000),
            )
            await self._record(
                run.id,
                "push_failed",
                stage="push",
                message="候选推送失败",
                round_id=pushing.id,
                job_id=job_id,
                level="error",
                payload={"attempts": attempt, "ref": pushing.candidate_ref},
                error=exc,
            )
            await self._handle_git_failure(
                run.id,
                exc,
                job_id=job_id,
                retry_attempts=retry_attempts,
            )
        pushed = await self._runs.mark_round_push_succeeded(
            run.id,
            pushing.id,
            pushed_at=self._now(),
            attempts=attempt,
        )
        await self._record(
            run.id,
            "candidate_pushed",
            stage="push",
            message="候选已推送，等待评测",
            round_id=pushed.id,
            job_id=job_id,
            payload={"ref": pushed.candidate_ref, "attempts": attempt},
        )
        await self._record(
            run.id,
            "push_succeeded",
            stage="push",
            message="候选推送成功",
            round_id=pushed.id,
            job_id=job_id,
        )
        return await self._runs.mark_round_evaluating(pushed.id)

    async def accept(
        self,
        run: EvolutionRunRecord,
        round_: EvolutionRoundRecord,
        trace: CandidateTrace,
        *,
        current_score: float,
        candidate_score: float,
        reason: str,
        job_id: str | None = None,
        retry_attempts: int = 0,
        eval_result: Mapping[str, Any] | None = None,
    ) -> EvolutionRoundRecord:
        """Amend accepted metadata, fast-forward the run branch, and persist it."""
        if round_.status == "accepted":
            return round_
        if round_.status not in {"evaluating", "deciding"}:
            raise StageConflict(
                status_code=409,
                current=0,
                target=1,
                reason="accepted rounds must be decided from the deciding state",
            )
        if round_.candidate_ref is None or round_.candidate_commit is None:
            raise ValueError("accepted rounds require a pushed candidate")
        evaluated_commit = round_.candidate_commit
        deciding = await self._runs.mark_round_deciding(round_.id)
        prepared = _prepared_workspace(run)
        candidate = CandidateWorkspace(
            workspace_path=prepared.path,
            run_branch=prepared.branch,
            local_branch=candidate_local_branch(deciding.candidate_ref or ""),
            ref=deciding.candidate_ref or "",
            commit=evaluated_commit,
            message=deciding.candidate_message or "",
            run_id=run.id,
            base_commit=prepared.base_commit,
            push_url=prepared.push_url,
        )
        patch_hash = _patch_hash(deciding)
        message = build_accepted_message(
            run,
            round_seq=deciding.seq,
            trace=_with_patch_file(
                trace,
                _patch_file(deciding),
                _patch_note(deciding),
            ),
            patch_sha256=patch_hash,
            created_at=_candidate_created_at(deciding, self._now()),
            evaluated_commit=evaluated_commit,
            current_score=current_score,
            candidate_score=candidate_score,
            reason=reason,
            web_base_url=self._web_base_url,
        )
        try:
            final = await self._workspaces.accept_candidate(
                candidate,
                run_branch=prepared.branch,
                message=message,
            )
        except GitOperationError as exc:
            await self._handle_git_failure(
                run.id,
                exc,
                job_id=job_id,
                retry_attempts=retry_attempts,
            )
        accepted = await self._runs.accept_round(
            deciding.id,
            final_commit=final.commit,
            final_message=final.message,
            finished_at=self._now(),
            eval_result=eval_result,
        )
        await self._record(
            run.id,
            "cluster_accepted",
            stage="apply",
            message=reason,
            cluster_id=trace.cluster_id,
            round_id=accepted.id,
            job_id=job_id,
            payload={
                "reason": reason,
                "finalCommit": final.commit,
                "cleanupError": final.cleanup_error,
            },
        )
        return accepted

    async def reject(
        self,
        run: EvolutionRunRecord,
        round_: EvolutionRoundRecord,
        *,
        reason: str,
        job_id: str | None = None,
        eval_result: Mapping[str, Any] | None = None,
    ) -> EvolutionRoundRecord:
        """Delete rejected candidate refs and retain the run branch unchanged."""
        if round_.status == "rejected":
            return round_
        if round_.status not in {"evaluating", "deciding"}:
            raise StageConflict(
                status_code=409,
                current=0,
                target=1,
                reason="rejected rounds must be decided from the deciding state",
            )
        if round_.candidate_ref is None or round_.candidate_commit is None:
            raise ValueError("rejected rounds require a pushed candidate")
        deciding = await self._runs.mark_round_deciding(round_.id)
        prepared = _prepared_workspace(run)
        candidate = CandidateWorkspace(
            workspace_path=prepared.path,
            run_branch=prepared.branch,
            local_branch=candidate_local_branch(deciding.candidate_ref or ""),
            ref=deciding.candidate_ref or "",
            commit=deciding.candidate_commit or "",
            message=deciding.candidate_message or "",
            run_id=run.id,
            base_commit=prepared.base_commit,
            push_url=prepared.push_url,
        )
        cleanup_error = await self._workspaces.reject_candidate(
            candidate,
            run_branch=prepared.branch,
        )
        rejected = await self._runs.reject_round(
            deciding.id,
            finished_at=self._now(),
            eval_result=eval_result,
        )
        await self._record(
            run.id,
            "cluster_rejected",
            stage="apply",
            message=reason,
            round_id=rejected.id,
            job_id=job_id,
            payload={"reason": reason, "cleanupError": cleanup_error},
        )
        return rejected

    async def _fail_patch_generation(
        self,
        run: EvolutionRunRecord,
        round_id: str,
        error: ConfigError,
        *,
        job_id: str | None,
        message: str | None = None,
        error_detail: str | None = None,
    ) -> NoReturn:
        """Fail the round and run terminally for unrecoverable patch generation.

        ``message`` stays the generic, human-facing reason (``str(error)`` by
        default), while ``error_detail`` carries the bounded field-level cause
        (for example the rejected ``edits[i]`` constraint) into the
        ``run_failed`` event. The raised ``ConfigError`` is the object the job
        runner persists as the job error, so callers that have a detail append
        it to ``str(error)`` before calling this helper.
        """
        resolved_message = sanitize_message(
            message if message is not None else str(error),
            limit=2_000,
        )
        resolved_detail = (
            sanitize_detail(error_detail, limit=_MAX_FAILURE_DETAIL_CHARS) if error_detail else None
        )
        try:
            await self._runs.mark_round_failed(
                run.id,
                round_id,
                stage="patch",
                message=resolved_message,
            )
        except StageConflict:
            # The round already left patching: the first writer owns the terminal
            # state, so do not record a duplicate run_failed event (which would
            # let the JobRunner's generic failure drift error_stage from "patch"
            # to "step") — only the root-cause error propagates, aligned with the
            # round side's explicit conflict semantics.
            logger.warning(
                "patch generation failure arrived after the round left patching",
                extra={"run_id": run.id, "round_id": round_id},
            )
            raise error from None
        await self._record(
            run.id,
            "run_failed",
            stage="candidate",
            message=resolved_message,
            round_id=round_id,
            job_id=job_id,
            level="error",
            error=error,
            error_detail=resolved_detail,
        )
        raise error from None

    async def _record(
        self,
        run_id: str,
        event_type: EvolutionRunEventType,
        *,
        stage: EvolutionRunEventStage,
        message: str,
        round_id: str,
        job_id: str | None,
        cluster_id: str | None = None,
        step_index: int | None = None,
        level: EvolutionRunEventLevel = "info",
        payload: Mapping[str, object] | None = None,
        error: BaseException | None = None,
        error_detail: str | None = None,
    ) -> None:
        """Record a best-effort event without masking the git transaction."""
        if self._events is None:
            return
        try:
            await self._events.record(
                run_id,
                event_type,
                level=level,
                stage=stage,
                cluster_id=cluster_id,
                step_index=step_index,
                round_id=round_id,
                job_id=job_id,
                message=message,
                payload=payload,
                error=error,
                error_detail=error_detail,
            )
        except Exception:
            logger.exception(
                "failed to record candidate event",
                extra={"run_id": run_id, "event_type": event_type},
            )

    async def _record_ai_call(
        self,
        run_id: str,
        round_id: str,
        call: AiAgentCall | None,
        *,
        job_id: str | None,
    ) -> None:
        """Record one provider call in the iteration step, when one happened."""
        if call is None:
            return
        await self._record(
            run_id,
            "ai_agent_call",
            stage="candidate",
            step_index=5,
            round_id=round_id,
            job_id=job_id,
            message=f"AI 调用：{call.task}（{call.outcome}）",
            payload=call.payload(),
        )

    async def _record_patch_generated(
        self,
        run_id: str,
        round_: EvolutionRoundRecord,
        bundle: PatchBundle,
        *,
        job_id: str | None,
    ) -> None:
        """Announce that this round's patch is persisted and readable.

        Step 6 only needs a reason to re-read ``steps/iteration``; the patch
        body stays in the round row, so the event carries just the audit shape.
        Recording it here, after ``save_round_patch`` and before the candidate
        commit, closes the window where the patch is readable but the page has
        no notification that it can be fetched.
        """
        files = tuple(patch.file for patch in bundle.files)
        await self._record(
            run_id,
            "patch_generated",
            stage="candidate",
            message=f"patch 已生成：第 {round_.seq} 轮（{len(files)} 个文件）",
            round_id=round_.id,
            job_id=job_id,
            payload={
                "seq": round_.seq,
                "files": list(files),
                "hasNote": bool(bundle.note.strip()),
                "hasIntent": bundle.intent is not None,
            },
        )

    async def _handle_provider_failure(
        self,
        run: EvolutionRunRecord,
        round_id: str,
        error: AgentProviderError,
        *,
        job_id: str | None,
    ) -> NoReturn:
        """Fail terminally or pause for retry when the agent backend fails."""
        if not error.retryable:
            message = sanitize_message(str(error), limit=2_000)
            detail = (
                sanitize_detail(error.detail, limit=_MAX_FAILURE_DETAIL_CHARS)
                if error.detail
                else None
            )
            # The job runner persists ``str(exc)`` as the job error, so the
            # detail has to be part of the raised ConfigError text; the
            # run_failed event keeps the generic message plus a structured
            # ``error_detail`` instead of a single concatenated string.
            failure = ConfigError(f"{message}: {detail}" if detail else message)
            await self._fail_patch_generation(
                run,
                round_id,
                failure,
                job_id=job_id,
                message=message,
                error_detail=detail,
            )
        message = sanitize_message(str(error), limit=2_000)
        await self._runs.mark_blocked(
            run.id,
            stage="patch",
            message=message,
            error_stage="patch",
            next_retry_at=None,
            retry_attempts=0,
        )
        await self._record(
            run.id,
            "run_blocked",
            stage="candidate",
            message="AI 编辑失败，patch 生成暂停",
            round_id=round_id,
            job_id=job_id,
            level="warn",
            payload={"provider": error.provider_id, "retryable": True},
            error=error,
        )
        raise RunBlocked(
            message,
            stage="patch",
            error_stage="patch",
            next_retry_at=None,
            retry_attempts=0,
            retryable=True,
            detail=error.detail,
        ) from None

    async def _handle_git_failure(
        self,
        run_id: str,
        error: GitOperationError,
        *,
        job_id: str | None,
        retry_attempts: int = 0,
    ) -> NoReturn:
        """Apply the shared Git disposition and raise only when it is retryable."""
        disposition = classify_git_failure(error)
        if disposition.action != "blocked" or disposition.blocked_stage is None:
            raise error from None
        message = sanitize_message(str(error), limit=2_000)
        retry_at = (
            next_retry_at(self._now(), retry_attempts)
            if disposition.blocked_stage == "push" and error.retryable
            else None
        )
        await self._runs.mark_blocked(
            run_id,
            stage=disposition.blocked_stage,
            message=message,
            error_stage=disposition.error_stage,
            next_retry_at=retry_at,
            retry_attempts=retry_attempts,
        )
        del job_id
        raise RunBlocked(
            message,
            stage=disposition.blocked_stage,
            error_stage=disposition.error_stage,
            next_retry_at=retry_at,
            retry_attempts=retry_attempts,
            retryable=error.retryable,
            detail=error.detail,
        ) from None


def _message_sections(
    run: EvolutionRunRecord,
    trace: CandidateTrace,
    *,
    web_base_url: str | None,
) -> list[str]:
    """Build the common issue, analysis, change, and trace sections."""
    title = _safe_single_line(trace.cluster_title)
    case_list = ", ".join(_unique(trace.bad_cases)) or "未关联"
    analysis = _bounded_analysis(trace)
    modified = PurePosixPath(trace.patch_file).as_posix()
    return [
        (
            "## 问题\n\n"
            + (
                f"{trace.member.object_name}@{trace.member.target_version}"
                if trace.member is not None
                else f"{run.target_name}@{run.target_version}"
            )
            + f" 的聚类「{title}」包含需要处理的来源问题：{case_list}。"
        ),
        f"## 分析\n\n{analysis}",
        f"## 改动\n\n- {modified}（{trace.patch_note}）",
        "## 追溯\n\n" + _trace_lines(run, trace, web_base_url=web_base_url),
    ]


def _trace_lines(
    run: EvolutionRunRecord,
    trace: CandidateTrace,
    *,
    web_base_url: str | None,
) -> str:
    """Render run, cluster, probe, and bad-case identities without secret material."""
    base = _safe_base_url(web_base_url)
    run_link = f"{base}/evolution/runs/{run.id}?step=iteration" if base else run.id
    cluster_link = (
        f"{base}/evolution/runs/{run.id}?step=clusters&cluster={trace.cluster_id}"
        if base
        else trace.cluster_id
    )
    lines = [f"- 自进化运行：{run_link}", f"- 问题簇：{cluster_link}"]
    source_by_probe = {source.probe_id: source for source in trace.sources}
    for probe_id in _unique(trace.probes):
        source = source_by_probe.get(probe_id)
        if source is None:
            lines.append(f"    - 根因归因：{probe_id}")
            continue
        if base and source.session_id and source.bad_case_ids:
            probe_link = (
                f"{base}/sessions/{source.session_id}/errors?case={source.bad_case_ids[0]}&tab=attr"
            )
        else:
            probe_link = probe_id
        lines.append(
            f"    - 根因归因：{probe_link}（{_safe_single_line(source.description)}）",
        )
    for bad_case_id in _unique(trace.bad_cases):
        session_id = next(
            (
                source.session_id
                for source in trace.sources
                if bad_case_id in source.bad_case_ids and source.session_id
            ),
            None,
        )
        case_link = (
            f"{base}/sessions/{session_id}/errors?case={bad_case_id}&tab=desc"
            if base and session_id
            else bad_case_id
        )
        lines.append(f"    - 来源问题：{case_link}")
    if run.base_commit:
        lines.append(f"- 基线：`{run.base_commit}`（{run.target_version}）")
    return "\n".join(lines)


def _trailers(
    run: EvolutionRunRecord,
    *,
    round_seq: int,
    trace: CandidateTrace,
    patch_sha256: str,
    created_at: datetime,
) -> str:
    """Render the fixed final trailer block used by push validation and traceability."""
    probe_ids = ", ".join(_unique(trace.probes)) or "none"
    bad_case_ids = ", ".join(_unique(trace.bad_cases)) or "none"
    return "\n".join(
        (
            f"Harness-Run-Id: {run.id}",
            f"Harness-Cluster-Id: {trace.cluster_id}",
            f"Harness-Round: {round_seq}",
            f"Harness-Probes: {probe_ids}",
            f"Harness-Bad-Cases: {bad_case_ids}",
            f"Harness-Base-Commit: {run.base_commit or ''}",
            f"Harness-Patch-Hash: sha256:{patch_sha256}",
            f"Harness-Created-At: {created_at.isoformat()}",
        ),
    )


def _bounded_analysis(trace: CandidateTrace) -> str:
    """Strip active HTML and cap analysis by both line and character budgets."""
    raw = trace.analysis
    if not raw and trace.sources:
        raw = "\n\n".join(source.analysis for source in trace.sources if source.analysis.strip())
    normalized = _HTML_TAG.sub("", html.unescape(raw)).replace("\r\n", "\n").replace("\r", "\n")
    normalized = redact_text(normalized).strip()
    lines = normalized.splitlines()
    truncated = len(lines) > _MAX_ANALYSIS_LINES or len(normalized) > _MAX_ANALYSIS_CHARS
    if len(lines) > _MAX_ANALYSIS_LINES:
        normalized = "\n".join(lines[:_MAX_ANALYSIS_LINES])
    if len(normalized) > _MAX_ANALYSIS_CHARS:
        normalized = normalized[:_MAX_ANALYSIS_CHARS]
    if not normalized:
        normalized = "V1 使用占位分析，详细推导见来源问题与运行详情。"
    if truncated:
        normalized += "\n\n…完整推导见归因链接。"
    return normalized


def _bounded_subject(subject: str) -> str:
    """Bound one subject to the commit convention's 72-character budget."""
    normalized = _safe_single_line(subject)
    if len(normalized) <= _MAX_SUBJECT:
        return normalized
    return normalized[: _MAX_SUBJECT - 1].rstrip() + "…"


def _safe_single_line(value: str) -> str:
    """Redact controls from externally sourced commit-message fragments."""
    return redact_text(" ".join(value.split()))


def _safe_base_url(value: str | None) -> str | None:
    """Accept only credential-free HTTP(S) base URLs for trace markdown."""
    if not value:
        return None
    normalized = value.rstrip("/")
    parsed = urlsplit(normalized)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        return None
    return normalized


def _unique(values: tuple[str, ...]) -> tuple[str, ...]:
    """Preserve first occurrence while removing duplicate trace identifiers."""
    return tuple(dict.fromkeys(value for value in values if value))


def _prepared_workspace(run: EvolutionRunRecord) -> PreparedWorkspace:
    """Reconstruct immutable workspace facts persisted during prepare."""
    if (
        run.workspace_path is None
        or run.repo_path is None
        or run.branch_name is None
        or run.base_commit is None
    ):
        raise ValueError("run has no prepared workspace")
    return PreparedWorkspace(
        repo_path=Path(run.repo_path),
        path=Path(run.workspace_path),
        ref=run.base_ref or run.target_version,
        base_commit=run.base_commit,
        branch=run.branch_name,
        push_url=(run.push_repo_url or None),
    )


def _with_patch_file(
    trace: CandidateTrace,
    file: str,
    note: str | None = None,
) -> CandidateTrace:
    """Return the trace with its actual applied patch destination and note."""
    return CandidateTrace(
        cluster_id=trace.cluster_id,
        cluster_title=trace.cluster_title,
        probes=trace.probes,
        bad_cases=trace.bad_cases,
        analysis=trace.analysis,
        sources=trace.sources,
        patch_file=file,
        patch_note=note or trace.patch_note,
        member=trace.member,
        cross_member=trace.cross_member,
    )


def _patch_file(round_: EvolutionRoundRecord) -> str:
    """Read the applied file (or comma-joined files) from one stored patch."""
    bundle = stored_bundle(round_.patch)
    if bundle is None:
        return ".harness-evolution.md"
    return ", ".join(patch.file for patch in bundle.files)


def _patch_note(round_: EvolutionRoundRecord) -> str:
    """Read the stored change description for accepted-message reproduction."""
    bundle = stored_bundle(round_.patch)
    return bundle.note if bundle is not None else PLACEHOLDER_PATCH_NOTE


def _patch_hash(round_: EvolutionRoundRecord) -> str:
    """Recompute the stored bundle digest for accepted-message reproduction."""
    bundle = stored_bundle(round_.patch)
    if bundle is None:
        return Patch(file=_patch_file(round_), lines=()).sha256
    return bundle.sha256


def _last_ai_call(source: PatchSource) -> AiAgentCall | None:
    """Return the optional call record a patch source attached to its last build.

    Only the agent-edit source performs a provider call, so the absence of the
    attribute means the patch generation was deterministic and no AI event is
    owed. ``isinstance`` keeps duck-typed test sources from smuggling a wrong
    shape into the event payload.
    """
    call = getattr(source, "last_ai_call", None)
    return call if isinstance(call, AiAgentCall) else None


def _stored_patch(bundle: PatchBundle) -> dict[str, object]:
    """Serialize one bundle into the durable round patch payload."""
    files = [
        {"file": patch.file, "lines": list(patch.lines), "overwrite": patch.overwrite}
        for patch in bundle.files
    ]
    saved: dict[str, object] = {
        "files": files,
        "note": bundle.note,
        "intent": bundle.intent.model_dump(mode="json") if bundle.intent is not None else None,
        "report": [asdict(status) for status in bundle.report],
    }
    if bundle.unified_diff:
        # The writer only fills this after the commit succeeds; keeping it in
        # the durable payload lets step 6 render the real diff instead of
        # interpreting whole-file lines as removals.
        saved["diff"] = bundle.unified_diff
    if bundle.member is not None:
        member = bundle.member
        saved["member"] = {
            "member_id": getattr(member, "member_id", None),
            "object_type": getattr(member, "object_type", ""),
            "object_name": getattr(member, "object_name", ""),
            "member_name": getattr(member, "object_name", ""),
            "target_version": getattr(member, "target_version", ""),
            "sub_dir": getattr(member, "sub_dir", ""),
        }
        saved["scope"] = "member"
    else:
        saved["scope"] = "object"
    if len(bundle.files) == 1:
        # Keep the legacy single-file keys so old readers and existing runs
        # resolve the same file, lines, and note without a migration.
        saved.update(files[0])
    return saved


def _with_candidate_diff(
    saved: dict[str, object],
    unified_diff: str,
) -> dict[str, object]:
    """Attach the committed candidate's real diff to the durable patch payload.

    The patch bundle is prepared before the commit, so the git-produced diff
    only exists afterwards. Persisting it with ``mark_round_candidate`` keeps
    the write-once patch bytes while adding the audit surface step 6 needs.
    """
    if not unified_diff.strip():
        return saved
    return {**saved, "diff": unified_diff}


_MAX_EVENT_DIFF_CHARS = 20_000


def _audit_payload(
    bundle: PatchBundle,
    *,
    files: tuple[str, ...],
    unified_diff: str,
) -> dict[str, object]:
    """Build the candidate_committed payload, including agent intent and diff."""
    payload: dict[str, object] = {
        "files": list(files),
        "patchHash": f"sha256:{bundle.sha256}",
    }
    if bundle.intent is None:
        return payload
    diff = unified_diff
    if len(diff) > _MAX_EVENT_DIFF_CHARS:
        diff = diff[:_MAX_EVENT_DIFF_CHARS].rstrip() + "\n…（diff 已截断）"
    payload.update(
        {
            "intent": bundle.intent.model_dump(mode="json"),
            "report": [asdict(status) for status in bundle.report],
            "unifiedDiff": diff,
        },
    )
    return payload


async def _default_sleep(seconds: float) -> None:
    """Wait between immediate push attempts."""
    await asyncio.sleep(seconds)


def _commit_scope(run: EvolutionRunRecord, member: object | None = None) -> str:
    """Return the candidate commit scope, member-scoped when one owns the round."""
    if member is not None:
        name = getattr(member, "object_name", "") or run.target_name
        version = getattr(member, "target_version", "") or run.target_version
        return f"evolve({name}@{version})"
    members = run.targets
    if not members:
        return f"evolve({run.target_name}@{run.target_version})"
    names = "、".join(item.object_name for item in members)
    return f"evolve({names}@{run.target_version})"
