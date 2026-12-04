"""ai-eval-platform adapter: launch, status, results and error envelopes."""

# ruff: noqa: RUF001

from __future__ import annotations

import dataclasses
from collections.abc import Mapping
from datetime import datetime
from typing import Any, cast
from urllib.parse import quote

from app.service.evolution.engine.contracts import (
    EvalDirection,
    EvalGatewayConfigError,
    EvalMeasurement,
    EvalRequest,
    EvalStatus,
    EvalStatusValue,
    EvalSubmission,
    EvalTarget,
    FrozenValue,
    freeze_json,
)
from app.third_party_api.eval_gateway.base import BaseEvalGateway, EvalGatewayError

PARTIAL_MIN_COMPLETION_PERCENT = 50

# Async launch handles are stored in the durable eval external id so the
# eval_poller, not the finalize job, waits for asset preparation. The prefix
# distinguishes a launch handle from a legacy run id after a restart.
_LAUNCH_ID_PREFIX = "launch:"
_LAUNCH_PHASES = frozenset(
    {
        "accepted",
        "resolving_assets",
        "checking_images",
        "creating_run",
        "done",
        "failed",
    },
)

_STATUS_MAP: dict[str, EvalStatusValue] = {
    "preparing": "queued",
    "queued": "queued",
    "running": "running",
    "finalizing": "running",
    "cancelling": "running",
    "completed": "completed",
    "partial": "completed",
    "failed": "failed",
    "cancelled": "failed",
    "pausing_budget": "failed",
    "paused_budget": "failed",
}


class AiEvalPlatformGateway(BaseEvalGateway):
    """Adapt HE to the ai-eval-platform machine contract.

    The platform returns measurements, never a verdict: the service layer
    compares the measured primary metric with the active baseline.
    """

    provider = "ai-eval-platform"

    async def submit(self, request: EvalRequest) -> EvalSubmission:
        """Launch one validation/test template at the pinned commit."""
        if request.target_type == "knowledge":
            raise EvalGatewayConfigError(
                "ai-eval-platform does not support knowledge targets",
            )
        if request.purpose in {"test_baseline", "test_final"}:
            template_id = request.project_id.strip() or self.config_text(
                "testProjectId",
                required=True,
            )
        else:
            template_id = request.project_id.strip() or self.config_text(
                "validationProjectId",
                required=True,
            )
        sub_dir = request.sub_dir or self.config_text("subDir")
        body: dict[str, Any] = {
            "asset_override": self._asset_override(request, sub_dir),
            "lineage": self._lineage(request),
        }
        payload = await self._request_json(
            "POST",
            f"/api/v1/eval-templates/{quote(template_id, safe='')}/launch",
            context="submission",
            json_body=body,
            extra_headers={
                "Idempotency-Key": request.idempotency_key,
                "Prefer": "respond-async",
            },
        )
        launch_id = _optional_text(payload.get("launch_id"))
        if launch_id is not None:
            phase = _launch_phase(payload)
            if phase == "failed":
                raise _launch_failure(payload, launch_id)
            if phase == "unknown":
                raise EvalGatewayError(
                    f"evaluation platform launch {launch_id} returned an unknown phase",
                )
            # A replayed idempotency key can already carry the terminal view.
            # Use its run id directly; otherwise return the durable handle and
            # let eval_poller wait with the normal poll cadence instead of
            # holding the finalize job.
            run_id = _optional_text(payload.get("run_id"))
            if phase == "done":
                if run_id is None:
                    raise EvalGatewayError(
                        f"evaluation platform launch {launch_id} finished without a run_id",
                    )
                _check_resolved_commit(payload, request.commit)
                return EvalSubmission(
                    eval_id=run_id,
                    warnings=_warnings(payload),
                    launch_id=launch_id,
                )
            return EvalSubmission(
                eval_id=f"{_LAUNCH_ID_PREFIX}{launch_id}",
                warnings=_warnings(payload),
                launch_id=launch_id,
            )
        eval_id = payload.get("run_id") or payload.get("runId")
        if not isinstance(eval_id, str) or not eval_id.strip():
            raise EvalGatewayError(
                "evaluation submission payload has no run_id",
            )
        _check_resolved_commit(payload, request.commit)
        return EvalSubmission(
            eval_id=eval_id.strip(),
            warnings=_warnings(payload),
        )

    async def get_status(self, eval_id: str) -> EvalStatus:
        """Resolve an async launch handle or map the platform's run state."""
        if eval_id.startswith(_LAUNCH_ID_PREFIX):
            return await self._launch_status(eval_id.removeprefix(_LAUNCH_ID_PREFIX))
        return await self._run_status(eval_id)

    async def _launch_status(self, launch_id: str) -> EvalStatus:
        """Map one async launch phase onto the run-level status seam."""
        payload = await self._request_json(
            "GET",
            f"/api/v1/eval-launches/{quote(launch_id, safe='')}",
            context="launch",
        )
        phase = _launch_phase(payload)
        if phase == "failed":
            message, code, retryable = _launch_error_parts(payload)
            suffix = f" [{code}]" if code is not None else ""
            if retryable:
                suffix += " (retryable)"
            return EvalStatus(status="failed", message=f"{message}{suffix}")
        if phase == "unknown":
            raise EvalGatewayError(
                f"evaluation platform launch {launch_id} returned an unknown phase",
            )
        if phase != "done":
            # accepted/resolving_assets/checking_images/creating_run are the
            # platform's preparation phases; the existing queue budget caps it.
            return EvalStatus(status="queued")
        run_id = _optional_text(payload.get("run_id"))
        if run_id is None:
            raise EvalGatewayError(
                f"evaluation platform launch {launch_id} is done without a run_id",
            )
        status = await self._run_status(run_id)
        return dataclasses.replace(status, resolved_eval_id=run_id)

    async def _run_status(self, eval_id: str) -> EvalStatus:
        """Map the platform's 11 run states onto HE's five-state seam."""
        payload = await self._request_json(
            "GET",
            f"/api/v1/eval-runs/{quote(eval_id, safe='')}/status",
            context="status",
        )
        raw = payload.get("status")
        mapped = _STATUS_MAP.get(raw) if isinstance(raw, str) else None
        if mapped is None:
            raise EvalGatewayError(
                f"evaluation platform returned an unknown status: {raw!r}",
            )
        started_at = _started_at(payload)
        percent = _completion_percent(payload)
        if raw == "partial":
            if percent is not None and percent < PARTIAL_MIN_COMPLETION_PERCENT:
                return EvalStatus(
                    status="failed",
                    message=(
                        "评测平台部分完成，完成率 "
                        f"{percent}% 低于最低完成率 {PARTIAL_MIN_COMPLETION_PERCENT}%"
                    ),
                    started_at=started_at,
                    progress_percent=percent,
                )
            return EvalStatus(
                status="completed",
                started_at=started_at,
                progress_percent=percent,
            )
        if raw in {"pausing_budget", "paused_budget"}:
            return EvalStatus(
                status="failed",
                message="评测平台预算暂停，增加预算后请重试该评测",
                started_at=started_at,
                progress_percent=percent,
            )
        if raw == "cancelled":
            return EvalStatus(
                status="failed",
                message="评测平台已取消该评测",
                started_at=started_at,
                progress_percent=percent,
            )
        return EvalStatus(
            status=mapped,
            started_at=started_at,
            progress_percent=percent,
        )

    async def get_result(self, eval_id: str) -> EvalMeasurement:
        """Resolve an async launch handle and read the primary metric."""
        if eval_id.startswith(_LAUNCH_ID_PREFIX):
            launch_id = eval_id.removeprefix(_LAUNCH_ID_PREFIX)
            payload = await self._request_json(
                "GET",
                f"/api/v1/eval-launches/{quote(launch_id, safe='')}",
                context="launch",
            )
            phase = _launch_phase(payload)
            if phase != "done":
                raise EvalGatewayError(
                    f"evaluation platform launch {launch_id} is not complete",
                    retryable=True,
                )
            run_id = _optional_text(payload.get("run_id"))
            if run_id is None:
                raise EvalGatewayError(
                    f"evaluation platform launch {launch_id} is done without a run_id",
                )
            eval_id = run_id
        return await self._run_result(eval_id)

    async def _run_result(self, eval_id: str) -> EvalMeasurement:
        """Read measurement items and extract the configured primary metric."""
        payload = await self._request_json(
            "GET",
            f"/api/v1/eval-runs/{quote(eval_id, safe='')}/results",
            context="result",
        )
        items = payload.get("items")
        if not isinstance(items, list):
            raise EvalGatewayError(
                "evaluation platform results payload has no items",
            )
        primary = self.config_text("primaryMetricKey", required=True)
        for item in items:
            if not isinstance(item, Mapping) or item.get("metric_key") != primary:
                continue
            value = item.get("value")
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise EvalGatewayError(
                    f"evaluation platform primary metric {primary} has no numeric value",
                )
            direction_value = item.get("direction", "higher_is_better")
            if direction_value not in {"higher_is_better", "lower_is_better"}:
                raise EvalGatewayError(
                    f"evaluation platform primary metric {primary} has an invalid direction",
                )
            metrics = tuple(
                cast(Mapping[str, FrozenValue], freeze_json(metric))
                for metric in items
                if isinstance(metric, Mapping)
            )
            return EvalMeasurement(
                candidate_score=float(value),
                primary_metric_key=primary,
                direction=cast(EvalDirection, direction_value),
                metrics=metrics,
            )
        raise EvalGatewayError(
            f"evaluation platform results payload has no primary metric {primary}",
        )

    def _asset_override(self, request: EvalRequest, sub_dir: str) -> dict[str, Any]:
        """Map every HE member onto the platform's built asset paths."""
        override: dict[str, Any] = {
            "ref": request.ref or request.commit,
            "commit": request.commit,
        }
        targets = request.targets or (
            (EvalTarget(request.target_type, request.target_name, sub_dir),) if sub_dir else ()
        )
        paths = [
            _platform_asset_path(item.sub_dir, item.object_type)
            for item in targets
            if item.sub_dir.strip()
        ]
        if paths:
            override["asset_paths"] = [path for path, _ in paths]
            override["asset_types"] = {path: kind for path, kind in paths}
        return override

    @staticmethod
    def _lineage(request: EvalRequest) -> dict[str, Any]:
        """Record caller provenance without making it part of evaluation."""
        lineage: dict[str, Any] = {"evolutionRunId": request.run_id}
        if request.purpose == "candidate" and request.evolution_round_id:
            lineage["evolutionRoundId"] = request.evolution_round_id
        if request.purpose == "candidate" and request.round_seq > 0:
            lineage["roundSeq"] = request.round_seq
        if request.parent_commit:
            lineage["parentCommit"] = request.parent_commit
        return lineage


def _optional_text(value: Any) -> str | None:
    """Return one non-empty trimmed string without coercing other values."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None


def _launch_phase(payload: Mapping[str, Any]) -> str:
    """Read a known async launch phase, tolerating the legacy status field."""
    raw = _optional_text(payload.get("phase")) or _optional_text(payload.get("status"))
    return raw if raw in _LAUNCH_PHASES else "unknown"


def _warnings(payload: Mapping[str, Any]) -> tuple[str, ...]:
    """Read the platform's optional non-fatal warning strings."""
    raw = payload.get("warnings")
    return tuple(str(item) for item in raw if str(item).strip()) if isinstance(raw, list) else ()


def _launch_error_parts(payload: Mapping[str, Any]) -> tuple[str, str | None, bool]:
    """Read the failed launch message, code and retryability without the body."""
    error = payload.get("error")
    if not isinstance(error, Mapping):
        return "evaluation platform launch failed", None, False
    message = _optional_text(error.get("message")) or "evaluation platform launch failed"
    return message, _optional_text(error.get("code")), bool(error.get("retryable"))


def _launch_failure(payload: Mapping[str, Any], launch_id: str) -> EvalGatewayError:
    """Raise one terminal async launch failure with its platform code."""
    message, code, retryable = _launch_error_parts(payload)
    return EvalGatewayError(
        f"evaluation platform launch {launch_id} failed: {message}",
        retryable=retryable,
        platform_code=code,
    )


def _check_resolved_commit(payload: Mapping[str, Any], commit: str) -> None:
    """Fail closed when the platform echoes a different resolved commit."""
    asset = payload.get("asset")
    resolved = asset.get("resolved_commit") if isinstance(asset, Mapping) else None
    if isinstance(resolved, str) and resolved.strip() != commit:
        raise EvalGatewayError(
            "evaluation platform resolved a different candidate commit",
        )


def _platform_asset_path(sub_dir: str, target_type: str) -> tuple[str, str]:
    """Translate a source-tree target directory to the platform's built asset path.

    OpenSpec snapshots keep the source tree at ``skills/``/``agents/``/
    ``commands/`` while the platform's runtime ``codespec init`` publishes the
    agent-visible assets under ``.claude/``. The launch override must name the
    built path, otherwise the platform cannot infer the asset type or collides
    the source and generated file maps.
    """

    path = sub_dir.strip().strip("/")
    if path.startswith(".claude/"):
        return path, _asset_type_for(target_type)
    if path.startswith("skills/"):
        return f".claude/{path}", "skill"
    if path.startswith("commands/"):
        return f".claude/{path}", "command"
    if path.startswith("agents/"):
        name = path.removeprefix("agents/")
        if name.endswith("/AGENT.md"):
            name = name[: -len("/AGENT.md")]
        elif name.endswith(".md"):
            name = name[: -len(".md")]
        return f".claude/agents/{name}.md", "subagent"
    return path, _asset_type_for(target_type)


def _asset_type_for(target_type: str) -> str:
    return "subagent" if target_type == "agent" else "skill"


def _completion_percent(payload: Mapping[str, Any]) -> float | None:
    """Read the platform progress percentage without inventing one."""
    progress = payload.get("progress")
    if not isinstance(progress, Mapping):
        return None
    percent = progress.get("percent")
    if isinstance(percent, bool) or not isinstance(percent, (int, float)):
        return None
    return float(percent)


def _started_at(payload: Mapping[str, Any]) -> datetime | None:
    """Read the platform's execution start, tolerating missing or invalid values.

    The platform contract declares ``started_at`` as a timezone-aware ISO-8601
    timestamp. A missing, naive, or malformed value must not fail the status
    mapping: the poller falls back to HE's submission time instead.
    """
    value = payload.get("started_at")
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


__all__ = [
    "PARTIAL_MIN_COMPLETION_PERCENT",
    "AiEvalPlatformGateway",
]
