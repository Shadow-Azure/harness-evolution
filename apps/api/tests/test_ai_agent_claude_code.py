"""Mock-runner matrix for the real Claude Code provider (#492).

Every test here scripts the CLI transport; none spawns a process or touches the
network. The default asyncio runner is exercised against a fake process object,
and the real-CLI smokes are opt-in through ``HE_AI_AGENT_CLAUDE_E2E=1`` and must
be run in the serial lane.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, Field

from app.config import Settings
from app.third_party_api.ai_agent import (
    AgentProviderError,
    AnalysisRequest,
    ClaudeCliResult,
    ClaudeCodeProvider,
    EditRequest,
)
from app.third_party_api.ai_agent.base import ANALYZE_TIMEOUT_SECONDS, EDIT_TIMEOUT_SECONDS
from app.third_party_api.ai_agent.claude_code import (
    ANALYZE_TOOLS,
    EDIT_MAX_TURNS,
    EDIT_PLAN_FILENAME,
    EDIT_TOOLS,
    HEALTH_TIMEOUT_SECONDS,
    PERMISSION_MODE,
    READ_ONLY_TOOLS,
    SUBMISSION_TOOL,
    AsyncioClaudeCliRunner,
    _HeadlessProfile,
    _parse_cli_stdout,
)
from app.third_party_api.ai_agent.edits import EditPlan

_REAL_RESULT_FIXTURE = (
    Path(__file__).parent / "fixtures" / "ai_agent_claude_code" / "real_model_usage_result.json"
)


class ScoreOutput(BaseModel):
    """Minimal caller schema for the confidence-scoring task."""

    confidence: float = Field(ge=0, le=1, description="between zero and one")
    summary: str


@dataclass(frozen=True, slots=True)
class RunnerCall:
    """One scripted invocation captured by the mock transport."""

    argv: tuple[str, ...]
    cwd: Path
    cwd_existed: bool
    env: Mapping[str, str]
    timeout_seconds: float


type _RunnerStep = ClaudeCliResult | Callable[[Path], ClaudeCliResult]


class MockRunner:
    """Scripted transport; each call consumes one result or one callback."""

    def __init__(self, *steps: _RunnerStep) -> None:
        """Bind the ordered steps this runner will serve."""
        self._steps = list(steps)
        self.calls: list[RunnerCall] = []

    async def run(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout_seconds: float,
    ) -> ClaudeCliResult:
        """Record the call and return (or produce) the next scripted step."""
        self.calls.append(
            RunnerCall(
                argv=tuple(argv),
                cwd=cwd,
                cwd_existed=await asyncio.to_thread(cwd.is_dir),
                env=dict(env),
                timeout_seconds=timeout_seconds,
            ),
        )
        if not self._steps:
            raise AssertionError("unexpected CLI invocation")
        step = self._steps.pop(0)
        if isinstance(step, ClaudeCliResult):
            return step
        return step(cwd)


class FailingRunner:
    """Transport that raises before any process exists."""

    def __init__(self, error: Exception) -> None:
        """Bind the exception raised on every invocation."""
        self._error = error

    async def run(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout_seconds: float,
    ) -> ClaudeCliResult:
        """Raise the bound transport failure."""
        raise self._error


def _binary(tmp_path: Path) -> Path:
    """Create an executable-looking deployment path without running it."""
    binary = tmp_path / "claude"
    binary.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    binary.chmod(0o755)
    return binary


def _settings(
    tmp_path: Path,
    *,
    binary: Path | None = None,
    analyze_timeout_seconds: int | None = None,
    model: str | None = None,
) -> Settings:
    """Build settings pinned to one test binary and the real provider."""
    resolved = binary if binary is not None else _binary(tmp_path)
    overrides: dict[str, Any] = {}
    if analyze_timeout_seconds is not None:
        overrides["ai_agent_analyze_timeout_seconds"] = analyze_timeout_seconds
    if model is not None:
        overrides["ai_agent_model"] = model
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        ai_agent_provider="claude-code",
        ai_agent_claude_bin=str(resolved),
        **overrides,
    )


def _write_result(
    cwd: Path,
    payload: Mapping[str, Any],
    *,
    filename: str = "result.json5",
) -> None:
    """Write one submission literal exactly where the agent would."""
    path = cwd / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _analyze_step(
    payload: Mapping[str, Any],
    *,
    session_id: str | None = "session-1",
    usage: Mapping[str, Any] | None = None,
    total_cost_usd: float | None = None,
    model: str | None = None,
    model_usage: Mapping[str, Any] | None = None,
    is_error: bool = False,
    subtype: str | None = None,
) -> Callable[[Path], ClaudeCliResult]:
    """Build a CLI step that writes a submission and emits one result document."""

    def step(cwd: Path) -> ClaudeCliResult:
        _write_result(cwd, payload)
        document: dict[str, Any] = {"type": "result", "is_error": is_error}
        if session_id is not None:
            document["session_id"] = session_id
        if usage is not None:
            document["usage"] = dict(usage)
        if total_cost_usd is not None:
            document["total_cost_usd"] = total_cost_usd
        if model is not None:
            document["model"] = model
        if model_usage is not None:
            document["model_usage"] = dict(model_usage)
        if subtype is not None:
            document["subtype"] = subtype
        return ClaudeCliResult(
            returncode=0,
            stdout=json.dumps(document),
            stderr="",
        )

    return step


def _edit_step(
    plan: Mapping[str, Any],
    *,
    session_id: str | None = "edit-session",
    usage: Mapping[str, Any] | None = None,
    total_cost_usd: float | None = None,
) -> Callable[[Path], ClaudeCliResult]:
    """Build a CLI step that writes one EditPlan submission."""

    def step(cwd: Path) -> ClaudeCliResult:
        _write_result(cwd, plan, filename=EDIT_PLAN_FILENAME)
        document: dict[str, Any] = {"type": "result", "is_error": False}
        if session_id is not None:
            document["session_id"] = session_id
        if usage is not None:
            document["usage"] = dict(usage)
        if total_cost_usd is not None:
            document["total_cost_usd"] = total_cost_usd
        return ClaudeCliResult(
            returncode=0,
            stdout=json.dumps(document),
            stderr="",
        )

    return step


def _ndjson_step(
    payload: Mapping[str, Any],
    documents: Sequence[Mapping[str, Any]],
) -> Callable[[Path], ClaudeCliResult]:
    """Build a CLI step that writes a submission and emits an NDJSON stream."""

    def step(cwd: Path) -> ClaudeCliResult:
        _write_result(cwd, payload)
        return ClaudeCliResult(
            returncode=0,
            stdout="\n".join(json.dumps(document) for document in documents),
            stderr="",
        )

    return step


def _request(prompt: str = "rate the cluster") -> AnalysisRequest:
    """Build one analysis request with the minimal caller schema."""
    return AnalysisRequest(
        task="cluster.score",
        prompt=prompt,
        output_model=ScoreOutput,
    )


def _absolute_rule(path: Path) -> str:
    """Render the ``//``-anchored permission path the provider must use."""
    return f"//{path.as_posix().lstrip('/')}"


def _submission_rules(directory: Path) -> str:
    """Build the exact analyze allow list for one resolved task directory."""
    return (
        f"Read({_absolute_rule(directory / 'schema.json')}),"
        f"Edit({_absolute_rule(directory / 'result.json5')})"
    )


def _result_document(**fields: Any) -> str:
    """Render one result document for a scripted CLI step."""
    return json.dumps({"type": "result", "is_error": False, **fields})


async def test_analyze_success_single_json_result(tmp_path: Path) -> None:
    """A normal result document plus a written literal becomes an AnalysisResult."""
    binary = _binary(tmp_path)
    runner = MockRunner(
        _analyze_step(
            {"confidence": 0.5, "summary": "ok"},
            session_id="session-1",
            usage={"input_tokens": 10, "output_tokens": 4},
            total_cost_usd=0.02,
            model="claude-sonnet-4",
        ),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path, binary=binary),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    result = await provider.analyze(_request())

    assert dict(result.output) == {"confidence": 0.5, "summary": "ok"}
    assert result.provider_id == "claude-code"
    assert result.session_id == "session-1"
    assert result.usage.model == "claude-sonnet-4"
    assert result.usage.input_tokens == 10
    assert result.usage.output_tokens == 4
    assert result.usage.cost_usd == pytest.approx(0.02)
    assert result.latency_ms >= 0
    assert result.retryable is False

    call = runner.calls[0]
    argv = call.argv
    assert call.cwd_existed
    assert call.cwd.name.startswith("he-ai-submission-")
    assert call.timeout_seconds == ANALYZE_TIMEOUT_SECONDS
    assert argv[0] == str(binary)
    assert "--bare" not in argv
    assert "--safe-mode" in argv
    assert "--restricted" in argv
    assert "--strict-mcp-config" in argv
    prompt = argv[argv.index("-p") + 1]
    assert "rate the cluster" in prompt
    assert "./result.json5" in prompt
    assert argv[argv.index("--output-format") + 1] == "stream-json"
    assert "--verbose" in argv
    assert argv[argv.index("--permission-mode") + 1] == PERMISSION_MODE
    assert argv[argv.index("--tools") + 1] == ",".join(ANALYZE_TOOLS)
    assert argv[argv.index("--allowed-tools") + 1] == _submission_rules(call.cwd)
    assert SUBMISSION_TOOL in ANALYZE_TOOLS
    assert "--no-session-persistence" in argv
    assert "--settings" not in argv
    assert "--resume" not in argv


async def test_analyze_uses_the_configured_timeout_for_both_attempts(tmp_path: Path) -> None:
    """The configured budget applies to the first call and the feedback retry."""
    runner = MockRunner(
        _analyze_step({"confidence": 2.0, "summary": "too high"}),
        _analyze_step({"confidence": 0.5, "summary": "fixed"}),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path, analyze_timeout_seconds=900),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    await provider.analyze(_request())

    assert [call.timeout_seconds for call in runner.calls] == [900, 900]


async def test_analyze_pins_the_configured_model_on_every_attempt(tmp_path: Path) -> None:
    """A configured selector adds an explicit ``--model`` to analyze calls."""
    runner = MockRunner(
        _analyze_step({"confidence": 2.0, "summary": "too high"}),
        _analyze_step({"confidence": 0.5, "summary": "fixed"}),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path, model="MiniMax-M3.1-Flash[1m]"),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    await provider.analyze(_request())

    assert [call.argv[call.argv.index("--model") + 1] for call in runner.calls] == [
        "MiniMax-M3.1-Flash[1m]",
        "MiniMax-M3.1-Flash[1m]",
    ]


async def test_analyze_without_a_configured_model_keeps_the_historical_argv(
    tmp_path: Path,
) -> None:
    """Unset and blank selectors leave analyze argv without ``--model``."""
    runner = MockRunner(_analyze_step({"confidence": 0.5, "summary": "ok"}))
    provider = ClaudeCodeProvider(
        _settings(tmp_path, model="   "),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    await provider.analyze(_request())

    assert "--model" not in runner.calls[0].argv


async def test_analyze_without_settings_keeps_the_code_default(tmp_path: Path) -> None:
    """A provider assembled outside the factory keeps the historical 600-second bound."""
    runner = MockRunner(_analyze_step({"confidence": 0.5, "summary": "ok"}))
    provider = ClaudeCodeProvider(
        None,
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    await provider.analyze(_request())

    assert runner.calls[0].timeout_seconds == ANALYZE_TIMEOUT_SECONDS == 600


async def test_analyze_fails_fast_when_the_tool_set_lacks_write(tmp_path: Path) -> None:
    """A CLI tool set without ``Write`` is terminal, not a retry loop."""
    init = {"type": "system", "subtype": "init", "tools": ["Bash", "Edit", "Read"]}
    runner = MockRunner(
        ClaudeCliResult(
            returncode=0,
            stdout="\n".join(
                (
                    json.dumps(init),
                    _result_document(stop_reason="end_turn", num_turns=1),
                ),
            ),
            stderr="",
        ),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    with pytest.raises(AgentProviderError) as caught:
        await provider.analyze(_request())

    error = caught.value
    assert error.message == "claude-code analysis tool set does not include Write"
    assert error.detail is not None
    assert "Write" in error.detail
    assert "tools=Bash,Edit,Read" in error.detail
    assert error.trace.attempts == 1
    assert error.trace.submission_rounds == 0
    assert len(runner.calls) == 1


async def test_analyze_fails_fast_when_the_submission_write_is_denied(
    tmp_path: Path,
) -> None:
    """A denied write names the tool and path instead of retrying into a timeout."""
    runner = MockRunner(
        lambda cwd: ClaudeCliResult(
            returncode=0,
            stdout=_result_document(
                stop_reason="end_turn",
                num_turns=3,
                permission_denials=[
                    {
                        "tool_name": "Write",
                        "tool_use_id": "tool-1",
                        "tool_input": {"file_path": str(cwd / "result.json5")},
                    },
                ],
            ),
            stderr="",
        ),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    with pytest.raises(AgentProviderError) as caught:
        await provider.analyze(_request())

    error = caught.value
    assert error.message == "claude-code analysis submission write was denied"
    assert error.detail is not None
    assert "permission denied: Write(" in error.detail
    assert "result.json5" in error.detail
    assert "stop_reason=end_turn" in error.detail
    assert "num_turns=3" in error.detail
    assert error.trace.attempts == 1
    assert error.trace.submission_rounds == 1
    assert error.trace.submission_parse_failures == 1
    assert len(runner.calls) == 1


async def test_analyze_retries_an_invalid_literal_even_when_a_write_was_denied(
    tmp_path: Path,
) -> None:
    """A parsed-but-invalid literal still gets the designed feedback retry."""

    def invalid_with_denial(cwd: Path) -> ClaudeCliResult:
        _write_result(cwd, {"confidence": 2.0, "summary": "too high"})
        return ClaudeCliResult(
            returncode=0,
            stdout=_result_document(
                permission_denials=[
                    {
                        "tool_name": "Write",
                        "tool_input": {"file_path": str(cwd / "outside.txt")},
                    },
                ],
            ),
            stderr="",
        )

    runner = MockRunner(
        invalid_with_denial,
        _analyze_step({"confidence": 0.5, "summary": "fixed"}, session_id="session-2"),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    result = await provider.analyze(_request())

    assert result.output["confidence"] == 0.5
    assert result.trace.attempts == 2
    assert len(runner.calls) == 2


async def test_analyze_retry_keeps_permission_denial_evidence(tmp_path: Path) -> None:
    """A denial on the final attempt stays visible in the terminal failure detail."""

    def denied(cwd: Path) -> ClaudeCliResult:
        (cwd / "result.json5").unlink(missing_ok=True)
        return ClaudeCliResult(
            returncode=0,
            stdout=_result_document(
                permission_denials=[
                    {
                        "tool_name": "Write",
                        "tool_input": {"file_path": str(cwd / "result.json5")},
                    },
                ],
            ),
            stderr="",
        )

    runner = MockRunner(
        _analyze_step({"confidence": 2.0, "summary": "bad"}, session_id="session-1"),
        denied,
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    with pytest.raises(AgentProviderError) as caught:
        await provider.analyze(_request())

    error = caught.value
    assert error.message == "claude-code analysis submission failed validation"
    assert error.detail is not None
    assert "permission_denials=Write(" in error.detail
    assert error.trace.attempts == 2
    assert error.trace.submission_parse_failures == 1
    assert error.trace.submission_validation_failures == 1
    assert len(runner.calls) == 2


async def test_cancelled_call_keeps_stderr_and_cli_evidence(tmp_path: Path) -> None:
    """A timeout/cancellation keeps bounded stderr, the tool set, and denials."""
    runner = MockRunner(
        lambda cwd: ClaudeCliResult(
            returncode=-2,
            cancelled=True,
            stdout="\n".join(
                (
                    json.dumps(
                        {"type": "system", "subtype": "init", "tools": ["Read", "Write"]},
                    ),
                    _result_document(
                        permission_denials=[
                            {
                                "tool_name": "Write",
                                "tool_input": {"file_path": str(cwd / "result.json5")},
                            },
                        ],
                    ),
                ),
            ),
            stderr="network unavailable",
        ),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    with pytest.raises(AgentProviderError) as caught:
        await provider.analyze(_request())

    error = caught.value
    assert error.detail is not None
    assert "cancelled" in error.detail
    assert "tools=Read,Write" in error.detail
    assert "permission_denials=Write(" in error.detail
    assert "stderr=network unavailable" in error.detail
    assert len(runner.calls) == 1


async def test_analyze_discards_the_disposable_task_directory(tmp_path: Path) -> None:
    """The provider releases its one-shot task directory once the call returns."""
    binary = _binary(tmp_path)
    runner = MockRunner(_analyze_step({"confidence": 0.5, "summary": "ok"}))
    provider = ClaudeCodeProvider(
        _settings(tmp_path, binary=binary),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    await provider.analyze(_request())

    assert runner.calls[0].cwd_existed is True
    assert not runner.calls[0].cwd.exists()


async def test_analyze_parses_ndjson_last_result_and_capabilities(tmp_path: Path) -> None:
    """NDJSON keeps the last ``type=result`` line and records system/init features."""
    runner = MockRunner(
        _ndjson_step(
            {"confidence": 0.9, "summary": "ndjson"},
            [
                {
                    "type": "system",
                    "subtype": "init",
                    "capabilities": ["session-resume", "json-schema"],
                },
                {
                    "type": "system",
                    "subtype": "status",
                    "capabilities": ["not-an-init-document"],
                },
                {"type": "assistant", "message": {"content": []}},
                {"type": "result", "session_id": "first-result", "is_error": False},
                {
                    "type": "result",
                    "session_id": "last-result",
                    "is_error": False,
                    "total_cost_usd": 0.3,
                    "model_usage": {
                        "claude-haiku": {
                            "input_tokens": 2,
                            "output_tokens": 1,
                            "cost_usd": 0.1,
                        },
                        "claude-sonnet": {
                            "input_tokens": 8,
                            "output_tokens": 3,
                            "cost_usd": 0.2,
                        },
                    },
                },
            ],
        ),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    result = await provider.analyze(_request())

    assert result.session_id == "last-result"
    assert result.usage.input_tokens == 10
    assert result.usage.output_tokens == 4
    assert result.usage.cost_usd == pytest.approx(0.3)
    assert result.usage.model == "claude-haiku+claude-sonnet"
    assert provider.detected_capabilities == ("session-resume", "json-schema")


async def test_analyze_tolerates_a_missing_session_id(tmp_path: Path) -> None:
    """A successful analysis can finish without a resumable session id."""
    runner = MockRunner(
        _analyze_step({"confidence": 0.5, "summary": "ok"}, session_id=None),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    result = await provider.analyze(_request())

    assert result.session_id is None
    assert result.output["summary"] == "ok"


async def test_invalid_submission_retries_once_with_feedback(tmp_path: Path) -> None:
    """The first invalid literal triggers one fresh stateless retry with feedback."""
    runner = MockRunner(
        _analyze_step({"confidence": 2.0, "summary": "too high"}, session_id="session-1"),
        _analyze_step({"confidence": 0.5, "summary": "fixed"}, session_id="session-2"),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    result = await provider.analyze(_request())

    assert result.output["confidence"] == 0.5
    assert result.session_id == "session-2"
    assert result.trace.attempts == 2
    assert result.trace.feedback_retries == 1
    assert result.trace.submission_validation_failures == 1
    assert result.trace.submission_parse_failures == 0
    assert result.trace.parsed_by == "strict"
    assert result.trace.repaired is False
    assert len(runner.calls) == 2
    for call in runner.calls:
        assert "--resume" not in call.argv
        assert "--no-session-persistence" in call.argv
        assert call.timeout_seconds == ANALYZE_TIMEOUT_SECONDS
    retry_argv = runner.calls[1].argv
    retry_prompt = retry_argv[retry_argv.index("-p") + 1]
    assert "rate the cluster" in retry_prompt
    assert "confidence" in retry_prompt
    assert "重新写入" in retry_prompt
    assert retry_argv[retry_argv.index("--allowed-tools") + 1] == _submission_rules(
        runner.calls[1].cwd,
    )


async def test_missing_submission_keeps_parse_failure_provenance(tmp_path: Path) -> None:
    """Two rounds without a literal stay attributable as parse failures."""
    document = json.dumps({"type": "result"})
    runner = MockRunner(
        lambda _cwd: ClaudeCliResult(returncode=0, stdout=document, stderr=""),
        lambda _cwd: ClaudeCliResult(returncode=0, stdout=document, stderr=""),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    with pytest.raises(AgentProviderError) as caught:
        await provider.analyze(_request())

    error = caught.value
    assert error.trace.attempts == 2
    assert error.trace.feedback_retries == 1
    assert error.trace.submission_parse_failures == 2
    assert error.trace.submission_validation_failures == 0
    assert error.trace.parsed_by is None
    assert error.trace.repaired is False


async def test_second_invalid_submission_fails_with_bounded_detail(tmp_path: Path) -> None:
    """After one failed retry the provider raises instead of retrying forever."""
    runner = MockRunner(
        _analyze_step(
            {"confidence": 2.0, "summary": "still high"},
            session_id="session-1",
            usage={"input_tokens": 9, "output_tokens": 2},
            total_cost_usd=0.001,
            model="claude-test",
        ),
        _analyze_step(
            {"confidence": 3.0, "summary": "higher"},
            session_id="session-2",
            usage={"input_tokens": 9, "output_tokens": 2},
            total_cost_usd=0.001,
            model="claude-test",
        ),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    with pytest.raises(AgentProviderError) as caught:
        await provider.analyze(_request())

    error = caught.value
    assert error.retryable is False
    assert error.provider_id == "claude-code"
    assert error.detail is not None
    assert "confidence" in error.detail
    assert len(error.detail) <= 1_000
    assert error.trace.attempts == 2
    assert error.trace.feedback_retries == 1
    assert error.trace.submission_rounds == 2
    assert error.trace.submission_validation_failures == 2
    assert error.trace.submission_parse_failures == 0
    assert error.usage is not None
    assert error.usage.model == "claude-test"
    assert error.usage.input_tokens == 9
    assert error.usage.cost_usd == pytest.approx(0.001)
    assert error.latency_ms >= 0
    assert len(runner.calls) == 2
    assert "--resume" not in runner.calls[1].argv


async def test_retry_cli_failure_keeps_the_first_submission_provenance(
    tmp_path: Path,
) -> None:
    """A process failure on the retry still counts both calls and one round."""
    runner = MockRunner(
        _analyze_step({"confidence": 2.0, "summary": "bad"}, session_id="session-1"),
        ClaudeCliResult(returncode=1, stdout='{"type": "result"}', stderr="boom"),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    with pytest.raises(AgentProviderError) as caught:
        await provider.analyze(_request())

    error = caught.value
    assert error.retryable is True
    assert error.trace.attempts == 2
    assert error.trace.submission_rounds == 1
    assert error.trace.feedback_retries == 1
    assert error.trace.submission_validation_failures == 1
    assert error.trace.submission_parse_failures == 0
    assert error.usage is None
    assert len(runner.calls) == 2


async def test_invalid_submission_without_session_id_still_retries(
    tmp_path: Path,
) -> None:
    """The feedback retry is stateless, so it does not need a session id."""
    runner = MockRunner(
        _analyze_step({"confidence": 2.0, "summary": "bad"}, session_id=None),
        _analyze_step({"confidence": 0.5, "summary": "fixed"}, session_id=None),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    result = await provider.analyze(_request())

    assert dict(result.output) == {"confidence": 0.5, "summary": "fixed"}
    assert len(runner.calls) == 2
    assert "--resume" not in runner.calls[0].argv
    assert "--resume" not in runner.calls[1].argv
    assert any("字段违反约束" in argument for argument in runner.calls[1].argv)


@pytest.mark.parametrize(
    "cli_result",
    [
        ClaudeCliResult(returncode=-2, stdout="", stderr="", cancelled=True),
        ClaudeCliResult(returncode=143, stdout="", stderr="", cancelled=False),
    ],
    ids=["sigint-cancelled", "exit-143"],
)
async def test_cancelled_cli_result_is_classified_as_cancelled(
    tmp_path: Path,
    cli_result: ClaudeCliResult,
) -> None:
    """A stopped process is a cancellation, not a generic analysis failure."""
    runner = MockRunner(cli_result)
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    with pytest.raises(AgentProviderError) as caught:
        await provider.analyze(_request())

    error = caught.value
    assert error.detail == "cancelled"
    assert error.retryable is False
    assert len(runner.calls) == 1


async def test_nonzero_exit_raises_a_retryable_bounded_error(tmp_path: Path) -> None:
    """A process failure is retryable and its stderr is redacted and bounded."""
    secret = "sk-proj-abcdefghijklmnop"  # noqa: S105 - fake credential for redaction
    runner = MockRunner(
        ClaudeCliResult(returncode=7, stdout="", stderr=f"boom {secret} " + "x" * 2_000),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    with pytest.raises(AgentProviderError) as caught:
        await provider.analyze(_request())

    error = caught.value
    assert error.retryable is True
    assert error.detail is not None
    assert "exit_code=7" in error.detail
    assert secret not in error.detail
    assert len(error.detail.encode("utf-8")) <= 1_000


async def test_is_error_result_raises_without_echoing_model_text(tmp_path: Path) -> None:
    """An ``is_error`` result is terminal and its text never reaches the detail."""
    runner = MockRunner(
        ClaudeCliResult(
            returncode=0,
            stdout=json.dumps(
                {
                    "type": "result",
                    "is_error": True,
                    "subtype": "error_max_turns",
                    "result": "model secret text",
                },
            ),
            stderr="",
        ),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    with pytest.raises(AgentProviderError) as caught:
        await provider.analyze(_request())

    error = caught.value
    assert error.retryable is False
    assert error.detail is not None
    assert "is_error" in error.detail
    assert "error_max_turns" in error.detail
    assert "model secret text" not in error.detail


async def test_is_error_result_detail_reports_the_api_status_not_only_subtype(
    tmp_path: Path,
) -> None:
    """A zero-exit ``is_error`` result with ``subtype=success`` still names the real failure."""
    runner = MockRunner(
        ClaudeCliResult(
            returncode=0,
            stdout=json.dumps(
                {
                    "type": "result",
                    "is_error": True,
                    "subtype": "success",
                    "api_error_status": 401,
                    "result": "model secret text",
                },
            ),
            stderr="",
        ),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    with pytest.raises(AgentProviderError) as caught:
        await provider.analyze(_request())

    detail = caught.value.detail
    assert detail is not None
    assert "api_error_status=401" in detail
    assert "subtype=success" in detail
    assert "model secret text" not in detail


async def test_unparseable_stdout_fails_with_a_bounded_diagnostic(tmp_path: Path) -> None:
    """A zero-exit process without a JSON result is a format failure, not success."""
    runner = MockRunner(ClaudeCliResult(returncode=0, stdout="not-json", stderr=""))
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    with pytest.raises(AgentProviderError) as caught:
        await provider.analyze(_request())

    assert caught.value.retryable is False
    assert caught.value.detail is not None
    assert "stdout_bytes" in caught.value.detail


async def test_usage_maps_model_usage_without_double_counting(tmp_path: Path) -> None:
    """``model_usage`` is the per-model truth; the aggregate ``usage`` is ignored."""
    runner = MockRunner(
        _analyze_step(
            {"confidence": 0.5, "summary": "ok"},
            session_id="session-1",
            usage={"input_tokens": 999, "output_tokens": 999},
            model_usage={
                "claude-sonnet": {"input_tokens": 8, "output_tokens": 3, "cost_usd": 0.2},
                "claude-haiku": {"input_tokens": 2, "output_tokens": 1, "cost_usd": 0.05},
            },
            total_cost_usd=0.25,
        ),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    result = await provider.analyze(_request())

    assert result.usage.input_tokens == 10
    assert result.usage.output_tokens == 4
    assert result.usage.cost_usd == pytest.approx(0.25)
    assert result.usage.model == "claude-haiku+claude-sonnet"


async def test_usage_maps_the_real_cli_model_usage_shape(tmp_path: Path) -> None:
    """The real CLI's camelCase ``modelUsage`` keeps the model identity and tokens."""
    document = _REAL_RESULT_FIXTURE.read_text(encoding="utf-8")

    def step(cwd: Path) -> ClaudeCliResult:
        _write_result(cwd, {"confidence": 0.5, "summary": "golden"})
        return ClaudeCliResult(returncode=0, stdout=document, stderr="")

    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=MockRunner(step),
        settings_path=tmp_path / "missing-settings.json",
    )

    result = await provider.analyze(_request())

    assert result.session_id == "6f1c2a1e-9d4b-4f7a-8c3e-2b5d7a9c0e11"
    assert result.usage.model == "claude-sonnet-4-5-20250929"
    assert result.usage.input_tokens == 11
    assert result.usage.output_tokens == 7
    assert result.usage.cost_usd == pytest.approx(0.0123)


async def test_usage_falls_back_to_aggregate_usage_fields(tmp_path: Path) -> None:
    """Without ``model_usage`` the aggregate token counters are used."""
    runner = MockRunner(
        _analyze_step(
            {"confidence": 0.5, "summary": "ok"},
            session_id="session-1",
            usage={"input_tokens": 11, "output_tokens": 7},
            model="claude-opus-4",
        ),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    result = await provider.analyze(_request())

    assert result.usage.input_tokens == 11
    assert result.usage.output_tokens == 7
    assert result.usage.cost_usd == 0.0
    assert result.usage.model == "claude-opus-4"


async def test_usage_defaults_to_zero_and_provider_id(tmp_path: Path) -> None:
    """A result without usage metadata still yields a valid AgentUsage."""
    runner = MockRunner(_analyze_step({"confidence": 0.5, "summary": "ok"}))
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    result = await provider.analyze(_request())

    assert result.usage.input_tokens == 0
    assert result.usage.output_tokens == 0
    assert result.usage.cost_usd == 0.0
    assert result.usage.model == "claude-code"


async def test_analyze_adds_settings_only_when_the_file_exists(tmp_path: Path) -> None:
    """``--settings`` is advertised only for an existing deployment settings file."""
    settings_file = tmp_path / "settings.json"
    runner = MockRunner(
        _analyze_step({"confidence": 0.5, "summary": "first"}),
        _analyze_step({"confidence": 0.5, "summary": "second"}),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=settings_file,
    )

    await provider.analyze(_request())
    assert "--settings" not in runner.calls[0].argv

    settings_file.write_text("{}\n", encoding="utf-8")
    await provider.analyze(_request())
    second_argv = runner.calls[1].argv
    assert second_argv[second_argv.index("--settings") + 1] == str(settings_file)


async def test_edit_workspace_collects_the_plan_without_applying_it(
    tmp_path: Path,
) -> None:
    """The edit phase ships an EditPlan but leaves every workspace file untouched."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    sentinel = workspace / "skill.json"
    sentinel.write_text('{"timeoutSeconds": 30}\n', encoding="utf-8")
    plan = {
        "summary": "raise the fetch timeout",
        "edits": [
            {
                "op": "replace",
                "file": "skill.json",
                "target": '"timeoutSeconds": 30',
                "content": '"timeoutSeconds": 120',
                "rationale": "three cases timed out at 30s",
            },
        ],
    }
    settings_file = tmp_path / "settings.json"
    settings_file.write_text("{}\n", encoding="utf-8")
    runner = MockRunner(
        _edit_step(
            plan,
            session_id="edit-session",
            usage={"input_tokens": 20, "output_tokens": 8},
            total_cost_usd=0.04,
        ),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=settings_file,
    )

    result = await provider.edit_workspace(
        EditRequest(workspace=workspace, prompt="make the skill tolerate slow hosts"),
    )

    assert result.summary == "raise the fetch timeout"
    assert result.provider_id == "claude-code"
    assert result.changed_files == ()
    assert result.unified_diff == ""
    assert result.session_id == "edit-session"
    assert result.usage.input_tokens == 20
    assert result.usage.cost_usd == pytest.approx(0.04)
    assert result.latency_ms >= 0
    assert result.plan is not None
    assert result.plan.summary == "raise the fetch timeout"
    assert result.plan.edits[0].file == "skill.json"
    assert sentinel.read_text(encoding="utf-8") == '{"timeoutSeconds": 30}\n'
    assert (workspace / EDIT_PLAN_FILENAME).exists()

    call = runner.calls[0]
    argv = call.argv
    directory = workspace.resolve()
    assert call.cwd == directory
    assert call.timeout_seconds == EDIT_TIMEOUT_SECONDS
    assert "--bare" not in argv
    assert "--safe-mode" in argv
    assert "--restricted" in argv
    assert "--strict-mcp-config" in argv
    assert argv[argv.index("--output-format") + 1] == "stream-json"
    assert "--verbose" in argv
    assert argv[argv.index("--permission-mode") + 1] == PERMISSION_MODE
    assert argv[argv.index("--tools") + 1] == ",".join(EDIT_TOOLS)
    assert argv[argv.index("--allowed-tools") + 1] == (
        f"Read({_absolute_rule(directory)}/**),"
        f"Edit({_absolute_rule(directory / EDIT_PLAN_FILENAME)})"
    )
    assert (*READ_ONLY_TOOLS, SUBMISSION_TOOL) == EDIT_TOOLS
    assert "make the skill tolerate slow hosts" in argv[argv.index("-p") + 1]
    assert argv[argv.index("--max-turns") + 1] == str(EDIT_MAX_TURNS)
    assert EDIT_MAX_TURNS == 120
    assert argv[argv.index("--settings") + 1] == str(settings_file)
    assert "--no-session-persistence" in argv
    assert "--resume" not in argv


def test_headless_argv_is_the_single_constructor(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both phases produce their argv through one shared headless constructor."""
    binary = _binary(tmp_path)
    provider = ClaudeCodeProvider(
        _settings(tmp_path, binary=binary),
        runner=MockRunner(),
        settings_path=tmp_path / "missing-settings.json",
    )
    analyze_prep = provider._submission.prepare("cluster.score", ScoreOutput)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    edit_prep = provider._submission.prepare(
        "agent.edit",
        EditPlan,
        directory=workspace,
        filename=EDIT_PLAN_FILENAME,
    )
    profiles: list[_HeadlessProfile] = []
    original = ClaudeCodeProvider._headless_argv

    def spy(
        self: ClaudeCodeProvider,
        profile: _HeadlessProfile,
        *,
        settings_file: Path,
    ) -> tuple[str, ...]:
        profiles.append(profile)
        return original(self, profile, settings_file=settings_file)

    monkeypatch.setattr(ClaudeCodeProvider, "_headless_argv", spy)
    try:
        analyze_directory = analyze_prep.directory.resolve()
        analyze_argv = provider._analyze_argv(
            "analyze prompt",
            analyze_prep,
            directory=analyze_directory,
            settings_file=tmp_path / "missing-settings.json",
        )
        edit_directory = workspace.resolve()
        edit_argv = provider._edit_argv(
            "edit prompt",
            edit_prep,
            directory=edit_directory,
            settings_file=tmp_path / "missing-settings.json",
        )
    finally:
        provider._submission.discard(analyze_prep)

    assert [profile.prompt for profile in profiles] == ["analyze prompt", "edit prompt"]
    assert [profile.tools for profile in profiles] == [ANALYZE_TOOLS, EDIT_TOOLS]
    assert [profile.max_turns for profile in profiles] == [None, EDIT_MAX_TURNS]
    assert profiles[0].rules == (
        f"Read({_absolute_rule(analyze_directory / 'schema.json')})",
        f"Edit({_absolute_rule(analyze_directory / analyze_prep.result_path.name)})",
    )
    assert profiles[1].rules == (
        f"Read({_absolute_rule(edit_directory)}/**)",
        f"Edit({_absolute_rule(edit_directory / EDIT_PLAN_FILENAME)})",
    )
    for argv in (analyze_argv, edit_argv):
        assert argv[:4] == (
            str(binary),
            "--safe-mode",
            "--restricted",
            "--strict-mcp-config",
        )
        assert "--bare" not in argv
        assert argv[argv.index("--output-format") + 1] == "stream-json"
        assert "--verbose" in argv
        assert argv[argv.index("--permission-mode") + 1] == PERMISSION_MODE
        assert "--no-session-persistence" in argv
        assert "--settings" not in argv
    assert "--max-turns" not in analyze_argv
    assert edit_argv[edit_argv.index("--max-turns") + 1] == str(EDIT_MAX_TURNS)
    assert analyze_argv[analyze_argv.index("-p") + 1] == "analyze prompt"
    assert edit_argv[edit_argv.index("-p") + 1] == "edit prompt"


def test_settings_file_prefers_the_explicit_deployment_path(tmp_path: Path) -> None:
    """HE_AI_AGENT_CLAUDE_SETTINGS wins over the legacy home lookup."""
    configured = tmp_path / "shared" / "settings.json"
    provider = ClaudeCodeProvider(
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            ai_agent_provider="claude-code",
            ai_agent_claude_settings=str(configured),
        ),
        runner=MockRunner(),
    )

    assert provider._settings_file() == configured


def test_settings_file_falls_back_to_claude_config_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CLAUDE_CONFIG_DIR keeps the provider and the CLI on the same directory."""
    config_dir = tmp_path / "claude-config"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config_dir))
    provider = ClaudeCodeProvider(
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            ai_agent_provider="claude-code",
        ),
        runner=MockRunner(),
    )

    assert provider._settings_file() == config_dir / "settings.json"


def test_settings_file_falls_back_to_the_legacy_home(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without deployment overrides the original ``~/.claude`` path is kept."""
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    provider = ClaudeCodeProvider(
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            ai_agent_provider="claude-code",
        ),
        runner=MockRunner(),
    )

    assert provider._settings_file() == Path.home() / ".claude" / "settings.json"


async def test_analyze_passes_the_explicit_settings_file(tmp_path: Path) -> None:
    """The service points the CLI at the shared settings path explicitly."""
    binary = _binary(tmp_path)
    settings_file = tmp_path / "shared-settings.json"
    settings_file.write_text("{}\n", encoding="utf-8")
    runner = MockRunner(_analyze_step({"confidence": 0.5, "summary": "ok"}))
    provider = ClaudeCodeProvider(
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            ai_agent_provider="claude-code",
            ai_agent_claude_bin=str(binary),
            ai_agent_claude_settings=str(settings_file),
        ),
        runner=runner,
    )

    await provider.analyze(_request())

    argv = runner.calls[0].argv
    assert argv[argv.index("--settings") + 1] == str(settings_file)


async def test_edit_omits_settings_when_the_deployment_file_is_absent(
    tmp_path: Path,
) -> None:
    """Edit advertises ``--settings`` only for an existing deployment settings file."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    plan = {"summary": "no-op plan", "edits": []}
    runner = MockRunner(_edit_step(plan))
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    await provider.edit_workspace(EditRequest(workspace=workspace, prompt="edit"))

    assert "--settings" not in runner.calls[0].argv


async def test_edit_pins_the_configured_model(tmp_path: Path) -> None:
    """The edit phase carries the same deployment selector as analyze."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    runner = MockRunner(_edit_step({"summary": "no-op plan", "edits": []}))
    provider = ClaudeCodeProvider(
        _settings(tmp_path, model="claude-opus-4"),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    await provider.edit_workspace(EditRequest(workspace=workspace, prompt="edit"))

    argv = runner.calls[0].argv
    assert argv[argv.index("--model") + 1] == "claude-opus-4"


def test_default_skill_model_prefers_the_configured_model(tmp_path: Path) -> None:
    """A configured selector freezes into new Skill tasks ahead of shared settings."""
    settings_file = tmp_path / "settings.json"
    settings_file.write_text(json.dumps({"model": "deployed-model"}), encoding="utf-8")
    provider = ClaudeCodeProvider(
        _settings(tmp_path, model="configured-model"),
        runner=MockRunner(),
        settings_path=settings_file,
    )

    assert provider.default_skill_model() == "configured-model"
    identity = provider.skill_model_identity(provider.default_skill_model())
    assert identity["selector"] == "configured-model"


def test_default_skill_model_falls_back_to_the_shared_settings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without a configured selector the shared settings file still decides."""
    monkeypatch.delenv("ANTHROPIC_MODEL", raising=False)
    settings_file = tmp_path / "settings.json"
    settings_file.write_text(json.dumps({"model": "deployed-model"}), encoding="utf-8")
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=MockRunner(),
        settings_path=settings_file,
    )

    assert provider.default_skill_model() == "deployed-model"


async def test_edit_invalid_plan_retries_once_with_feedback(tmp_path: Path) -> None:
    """The first invalid EditPlan gets one fresh stateless retry with feedback."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    valid_plan = {
        "summary": "raise the fetch timeout",
        "edits": [
            {
                "op": "append",
                "file": "skill.json",
                "content": '"timeoutSeconds": 120',
                "rationale": "three cases timed out at 30s",
            },
        ],
    }
    runner = MockRunner(
        _edit_step(
            {"summary": "   ", "edits": []},
            usage={"input_tokens": 5, "output_tokens": 1},
            total_cost_usd=0.002,
        ),
        _edit_step(valid_plan, session_id="edit-retry-session"),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "settings.json",
    )

    result = await provider.edit_workspace(EditRequest(workspace=workspace, prompt="edit"))

    assert result.plan is not None
    assert result.plan.summary == "raise the fetch timeout"
    assert result.trace.attempts == 2
    assert result.trace.submission_rounds == 2
    assert result.trace.feedback_retries == 1
    assert result.trace.submission_validation_failures == 1
    assert len(runner.calls) == 2
    retry_argv = runner.calls[1].argv
    retry_prompt = retry_argv[retry_argv.index("-p") + 1]
    assert "summary" in retry_prompt
    assert "重新写入" in retry_prompt
    assert "--no-session-persistence" in retry_argv
    assert "--resume" not in retry_argv


async def test_edit_second_invalid_plan_raises_with_both_rounds(tmp_path: Path) -> None:
    """After one failed retry the provider raises instead of retrying forever."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    runner = MockRunner(
        _edit_step({"summary": "   ", "edits": []}),
        _edit_step(
            {"summary": "   ", "edits": []},
            usage={"input_tokens": 7, "output_tokens": 2},
            total_cost_usd=0.004,
        ),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "settings.json",
    )

    with pytest.raises(AgentProviderError) as caught:
        await provider.edit_workspace(EditRequest(workspace=workspace, prompt="edit"))

    error = caught.value
    assert error.retryable is False
    assert error.detail is not None
    assert "summary" in error.detail
    assert error.trace.attempts == 2
    assert error.trace.submission_rounds == 2
    assert error.trace.feedback_retries == 1
    assert error.trace.submission_validation_failures == 2
    assert error.usage is not None
    assert error.usage.input_tokens == 7
    assert error.usage.cost_usd == pytest.approx(0.004)
    assert len(runner.calls) == 2


async def test_edit_retry_process_failure_keeps_both_attempts(tmp_path: Path) -> None:
    """A timeout or nonzero exit on the retry is terminal and still counts both calls."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()

    def fail(_cwd: Path) -> ClaudeCliResult:
        raise AgentProviderError(
            "claude-code edit call timed out",
            retryable=True,
            provider_id="claude-code",
        )

    runner = MockRunner(
        _edit_step({"summary": "   ", "edits": []}),
        fail,
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "settings.json",
    )

    with pytest.raises(AgentProviderError) as caught:
        await provider.edit_workspace(EditRequest(workspace=workspace, prompt="edit"))

    error = caught.value
    assert error.message == "claude-code edit call timed out"
    assert error.trace.attempts == 2
    assert error.trace.submission_rounds == 1
    assert error.trace.feedback_retries == 1
    assert len(runner.calls) == 2


async def test_edit_missing_submission_is_terminal_without_retry(tmp_path: Path) -> None:
    """A missing edit literal means the write never happened; no retry is burned."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    runner = MockRunner(
        lambda cwd: ClaudeCliResult(
            returncode=0,
            stdout=_result_document(stop_reason="end_turn", num_turns=2),
            stderr="",
        )
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "settings.json",
    )

    with pytest.raises(AgentProviderError) as caught:
        await provider.edit_workspace(EditRequest(workspace=workspace, prompt="edit"))

    error = caught.value
    assert error.retryable is False
    assert error.detail is not None
    assert "missing" in error.detail
    assert error.trace.attempts == 1
    assert error.trace.submission_rounds == 1
    assert len(runner.calls) == 1


async def test_edit_fails_fast_when_the_tool_set_lacks_write(tmp_path: Path) -> None:
    """A zero-exit edit with no ``Write`` tool is terminal before collection."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    init = {"type": "system", "subtype": "init", "tools": ["Bash", "Edit", "Read"]}
    runner = MockRunner(
        ClaudeCliResult(
            returncode=0,
            stdout="\n".join(
                (
                    json.dumps(init),
                    _result_document(stop_reason="end_turn", num_turns=2),
                ),
            ),
            stderr="",
        ),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    with pytest.raises(AgentProviderError) as caught:
        await provider.edit_workspace(EditRequest(workspace=workspace, prompt="edit"))

    error = caught.value
    assert error.message == "claude-code edit tool set does not include Write"
    assert error.detail is not None
    assert "Write" in error.detail
    assert "tools=Bash,Edit,Read" in error.detail
    assert error.retryable is False
    assert error.trace.attempts == 1
    assert error.trace.submission_rounds == 0
    assert len(runner.calls) == 1
    assert not (workspace / EDIT_PLAN_FILENAME).exists()


async def test_edit_nonzero_exit_without_write_fails_fast(tmp_path: Path) -> None:
    """A failed edit process whose init tools lack ``Write`` fails on the tool set."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    init = {"type": "system", "subtype": "init", "tools": ["Bash", "Edit", "Read"]}
    runner = MockRunner(
        ClaudeCliResult(
            returncode=1,
            stdout="\n".join(
                (
                    json.dumps(init),
                    json.dumps(
                        {
                            "type": "result",
                            "is_error": True,
                            "subtype": "error_max_turns",
                        },
                    ),
                ),
            ),
            stderr="[claude-code:unrecognized_model] {}",
        ),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    with pytest.raises(AgentProviderError) as caught:
        await provider.edit_workspace(EditRequest(workspace=workspace, prompt="edit"))

    error = caught.value
    assert error.message == "claude-code edit tool set does not include Write"
    assert error.detail is not None
    assert "tools=Bash,Edit,Read" in error.detail
    assert error.retryable is False
    assert len(runner.calls) == 1


async def test_edit_error_result_without_write_fails_fast(tmp_path: Path) -> None:
    """An exit-0 ``is_error`` edit still names the missing tool, with provenance."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    init = {"type": "system", "subtype": "init", "tools": ["Bash", "Edit", "Read"]}
    runner = MockRunner(
        ClaudeCliResult(
            returncode=0,
            stdout="\n".join(
                (
                    json.dumps(init),
                    json.dumps({"type": "result", "is_error": True}),
                ),
            ),
            stderr="",
        ),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    with pytest.raises(AgentProviderError) as caught:
        await provider.edit_workspace(EditRequest(workspace=workspace, prompt="edit"))

    error = caught.value
    assert error.message == "claude-code edit tool set does not include Write"
    assert error.detail is not None
    assert "tools=Bash,Edit,Read" in error.detail
    assert error.retryable is False
    assert error.trace.attempts == 1
    assert error.latency_ms >= 0
    assert len(runner.calls) == 1


async def test_edit_nonzero_exit_keeps_the_result_evidence(tmp_path: Path) -> None:
    """A non-zero edit exit reports the result's structured evidence, not model text."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    init = {
        "type": "system",
        "subtype": "init",
        "tools": ["Glob", "Grep", "Read", "Write"],
    }
    result = {
        "type": "result",
        "is_error": True,
        "subtype": "error_max_turns",
        "num_turns": 120,
        "stop_reason": "max_turns",
        "result": "model secret text",
    }
    runner = MockRunner(
        ClaudeCliResult(
            returncode=1,
            stdout="\n".join((json.dumps(init), json.dumps(result))),
            stderr="boom",
        ),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    with pytest.raises(AgentProviderError) as caught:
        await provider.edit_workspace(EditRequest(workspace=workspace, prompt="edit"))

    error = caught.value
    assert error.message == "claude-code edit call exited unsuccessfully"
    assert error.retryable is True
    detail = error.detail or ""
    assert "exit_code=1" in detail
    assert "is_error=true" in detail
    assert "subtype=error_max_turns" in detail
    assert "num_turns=120" in detail
    assert "stop_reason=max_turns" in detail
    assert "tools=Glob,Grep,Read,Write" in detail
    assert "stderr=boom" in detail
    assert "model secret text" not in detail
    assert len(runner.calls) == 1


async def test_edit_denied_submission_write_names_the_path(tmp_path: Path) -> None:
    """A denied plan write names the tool and path instead of only ``missing``."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    runner = MockRunner(
        lambda cwd: ClaudeCliResult(
            returncode=0,
            stdout=_result_document(
                stop_reason="end_turn",
                num_turns=4,
                permission_denials=[
                    {
                        "tool_name": "Write",
                        "tool_use_id": "tool-1",
                        "tool_input": {"file_path": str(cwd / EDIT_PLAN_FILENAME)},
                    },
                ],
            ),
            stderr="",
        ),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    with pytest.raises(AgentProviderError) as caught:
        await provider.edit_workspace(EditRequest(workspace=workspace, prompt="edit"))

    error = caught.value
    assert error.message == "claude-code edit submission failed validation"
    assert error.detail is not None
    assert "permission denied: Write(" in error.detail
    assert "edits.json5" in error.detail
    assert "stop_reason=end_turn" in error.detail
    assert "num_turns=4" in error.detail
    assert error.retryable is False
    assert len(runner.calls) == 1


async def test_health_check_reports_healthy_and_probes_version(tmp_path: Path) -> None:
    """Exit 0 makes the provider healthy and keeps only a sanitized version line."""
    binary = _binary(tmp_path)
    runner = MockRunner(ClaudeCliResult(returncode=0, stdout="2.1.311 (Claude Code)\n", stderr=""))
    provider = ClaudeCodeProvider(
        _settings(tmp_path, binary=binary),
        runner=runner,
        settings_path=tmp_path / "settings.json",
    )

    health = await provider.health_check()

    assert health.provider_id == "claude-code"
    assert health.healthy is True
    assert health.detail is not None
    assert "2.1.311" in health.detail
    assert health.latency_ms is not None and health.latency_ms >= 0
    call = runner.calls[0]
    assert call.argv == (str(binary), "--version")
    assert call.timeout_seconds == HEALTH_TIMEOUT_SECONDS


async def test_health_check_names_the_environment_api_key_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A present ``ANTHROPIC_API_KEY`` is reported by name, never by value."""
    secret = "sk-ant-fake-api-key-value"  # noqa: S105 - fake credential for redaction
    monkeypatch.setenv("ANTHROPIC_API_KEY", secret)
    runner = MockRunner(ClaudeCliResult(returncode=0, stdout="2.1.278\n", stderr=""))
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    health = await provider.health_check()

    assert health.healthy is True
    detail = health.detail or ""
    assert "ANTHROPIC_API_KEY" in detail
    assert secret not in detail
    assert "apiKeyHelper" not in detail


async def test_health_check_names_the_settings_api_key_helper(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An ``apiKeyHelper`` in the deployment settings is reported without its text."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    settings_file = tmp_path / "settings.json"
    settings_file.write_text(
        json.dumps({"apiKeyHelper": "echo sk-ant-helper-secret"}),
        encoding="utf-8",
    )
    runner = MockRunner(ClaudeCliResult(returncode=0, stdout="2.1.278\n", stderr=""))
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=settings_file,
    )

    health = await provider.health_check()

    assert health.healthy is True
    detail = health.detail or ""
    assert "apiKeyHelper" in detail
    assert "sk-ant-helper-secret" not in detail
    assert "ANTHROPIC_API_KEY" not in detail


async def test_health_check_warns_when_no_bare_mode_auth_is_configured(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A working binary stays healthy but the detail records the missing auth source."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    runner = MockRunner(ClaudeCliResult(returncode=0, stdout="2.1.278\n", stderr=""))
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "missing-settings.json",
    )

    health = await provider.health_check()

    assert health.healthy is True
    detail = health.detail or ""
    assert "no bare-mode auth configured" in detail
    assert "ANTHROPIC_API_KEY" in detail
    assert "apiKeyHelper" in detail


async def test_health_check_reports_unhealthy_on_nonzero_exit(tmp_path: Path) -> None:
    """A failed version probe is unhealthy rather than an exception."""
    runner = MockRunner(ClaudeCliResult(returncode=1, stdout="", stderr="license error"))
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "settings.json",
    )

    health = await provider.health_check()

    assert health.healthy is False
    assert health.detail is not None
    assert "code 1" in health.detail


async def test_health_check_never_raises_when_the_transport_fails(
    tmp_path: Path,
) -> None:
    """A transport exception becomes a sanitized unhealthy detail."""
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=FailingRunner(OSError("no such binary")),
        settings_path=tmp_path / "settings.json",
    )

    health = await provider.health_check()

    assert health.healthy is False
    assert health.detail is not None
    assert "OSError" in health.detail


async def test_health_check_skips_the_probe_when_the_binary_is_absent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing deployment binary is reported without spawning anything."""

    async def forbidden(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("health probe must not spawn an absent binary")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", forbidden)
    provider = ClaudeCodeProvider(
        _settings(tmp_path, binary=tmp_path / "absent-claude"),
        settings_path=tmp_path / "settings.json",
    )

    health = await provider.health_check()

    assert health.healthy is False
    assert health.detail is not None
    assert "not found" in health.detail


async def test_health_check_auth_reflects_the_credential_sources(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """auth=ok needs env key or apiKeyHelper; a working binary without both is missing."""
    runner = MockRunner(
        ClaudeCliResult(returncode=0, stdout="2.1.278\n", stderr=""),
        ClaudeCliResult(returncode=0, stdout="2.1.278\n", stderr=""),
    )
    provider = ClaudeCodeProvider(
        _settings(tmp_path), runner=runner, settings_path=tmp_path / "settings.json"
    )

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert (await provider.health_check()).auth == "missing"

    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-key")
    assert (await provider.health_check()).auth == "ok"

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    helper = tmp_path / "settings.json"
    helper.write_text(json.dumps({"apiKeyHelper": "/opt/harness/helper"}), encoding="utf-8")
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=MockRunner(ClaudeCliResult(0, "2.1.278\n", "")),
        settings_path=helper,
    )
    assert (await provider.health_check()).auth == "ok"


async def test_health_check_auth_stays_unknown_without_a_working_deployment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Binary absence and probe failure both leave the credential state unknown."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fixture-key")
    absent = ClaudeCodeProvider(
        _settings(tmp_path, binary=tmp_path / "absent-claude"),
        settings_path=tmp_path / "settings.json",
    )
    assert (await absent.health_check()).auth == "unknown"

    runner = MockRunner(ClaudeCliResult(returncode=1, stdout="", stderr="broken"))
    broken = ClaudeCodeProvider(
        _settings(tmp_path), runner=runner, settings_path=tmp_path / "settings.json"
    )
    assert (await broken.health_check()).auth == "unknown"

    failing = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=FailingRunner(OSError("spawn failed")),
        settings_path=tmp_path / "settings.json",
    )
    assert (await failing.health_check()).auth == "unknown"


def test_stage_skill_stages_the_neutral_layout_and_returns_the_native_prefix(
    tmp_path: Path,
) -> None:
    """The provider lays out the neutral shape and aliases it for the native trigger."""
    provider = ClaudeCodeProvider(settings=None)
    work = tmp_path / "attempt"
    work.mkdir()

    prefix = provider.stage_skill(
        work,
        "attribute-badcases",
        {"SKILL.md": b"# guide", "references/deep.md": b"evidence notes"},
    )

    assert prefix == "/attribute-badcases "
    assert (work / "skills/attribute-badcases/SKILL.md").read_bytes() == b"# guide"
    assert (work / "skills/attribute-badcases/references/deep.md").read_bytes() == b"evidence notes"
    alias = work / ".claude/skills/attribute-badcases"
    assert (alias / "SKILL.md").read_bytes() == b"# guide"
    assert (alias / "references/deep.md").read_bytes() == b"evidence notes"


def test_stage_skill_materializes_the_alias_where_symlinks_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A host without symlink privilege still gets a usable aliased layout."""

    def refuse(self: Path, target: Path, *, target_is_directory: bool = False) -> None:
        raise OSError("symlink privilege refused")

    monkeypatch.setattr(Path, "symlink_to", refuse)
    provider = ClaudeCodeProvider(settings=None)
    work = tmp_path / "attempt"
    work.mkdir()

    prefix = provider.stage_skill(work, "attr", {"SKILL.md": b"# guide"})

    assert prefix == "/attr "
    assert (work / "skills/attr/SKILL.md").read_bytes() == b"# guide"
    assert (work / ".claude/skills/attr/SKILL.md").read_bytes() == b"# guide"


def test_from_settings_resolves_generic_and_legacy_entries(tmp_path: Path) -> None:
    """Assembly sees one normalized entry across the three deployment combinations."""
    legacy = ClaudeCodeProvider.from_settings(
        Settings(_env_file=None, ai_agent_claude_bin=str(tmp_path / "legacy"))  # type: ignore[call-arg]
    )
    assert legacy._binary() == str(tmp_path / "legacy")

    generic = ClaudeCodeProvider.from_settings(
        Settings(_env_file=None, ai_agent_bin=str(tmp_path / "generic"))  # type: ignore[call-arg]
    )
    assert generic._binary() == str(tmp_path / "generic")

    both = ClaudeCodeProvider.from_settings(
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            ai_agent_bin=str(tmp_path / "generic"),
            ai_agent_claude_bin=str(tmp_path / "legacy"),
            ai_agent_settings=str(tmp_path / "generic-settings.json"),
            ai_agent_claude_settings=str(tmp_path / "legacy-settings.json"),
        )
    )
    assert both._binary() == str(tmp_path / "generic")
    assert both._settings_file() == tmp_path / "generic-settings.json"


@pytest.mark.skipif(os.name != "posix", reason="process-group signals are POSIX-only")
async def test_default_runner_escalates_sigint_to_sigkill(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A process that ignores SIGINT receives SIGKILL and is marked cancelled."""
    process = _FakeProcess()
    recorded_signals: list[signal.Signals] = []

    async def fake_create(*args: Any, **kwargs: Any) -> _FakeProcess:
        assert kwargs["start_new_session"] is True
        assert kwargs["stdin"] is asyncio.subprocess.DEVNULL
        return process

    def fake_killpg(pgid: int, sig: signal.Signals) -> None:
        assert pgid == process.pid
        recorded_signals.append(sig)
        if sig == signal.SIGKILL:
            process.returncode = -9
            process.exit_event.set()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create)
    monkeypatch.setattr(os, "getpgid", lambda pid: pid)
    monkeypatch.setattr(os, "killpg", fake_killpg)
    runner = AsyncioClaudeCliRunner(grace_seconds=0.01)

    result = await runner.run(
        ("claude", "--version"),
        cwd=tmp_path,
        env={},
        timeout_seconds=0.01,
    )

    assert recorded_signals == [signal.SIGINT, signal.SIGKILL]
    assert result.cancelled is True
    assert result.returncode == -9


@pytest.mark.skipif(os.name != "posix", reason="process-group signals are POSIX-only")
async def test_default_runner_cleans_up_and_reraises_cancellation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Caller cancellation still stops the group before propagating."""
    process = _FakeProcess()
    recorded_signals: list[signal.Signals] = []

    async def fake_create(*args: Any, **kwargs: Any) -> _FakeProcess:
        return process

    def fake_killpg(pgid: int, sig: signal.Signals) -> None:
        recorded_signals.append(sig)
        if sig == signal.SIGKILL:
            process.returncode = -9
            process.exit_event.set()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create)
    monkeypatch.setattr(os, "getpgid", lambda pid: pid)
    monkeypatch.setattr(os, "killpg", fake_killpg)
    runner = AsyncioClaudeCliRunner(grace_seconds=0.01)

    task = asyncio.create_task(
        runner.run(
            ("claude", "-p", "analyse"),
            cwd=tmp_path,
            env={},
            timeout_seconds=30.0,
        ),
    )
    await process.communicate_started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert recorded_signals == [signal.SIGINT, signal.SIGKILL]
    assert process.returncode == -9


class _FakeProcess:
    """Minimal process double for the default runner's timeout path."""

    def __init__(self) -> None:
        """Start in the running state with a stable pid."""
        self.pid = 4_242
        self.returncode: int | None = None
        self.exit_event = asyncio.Event()
        self.communicate_started = asyncio.Event()

    async def communicate(self) -> tuple[bytes, bytes]:
        """Block until the fake process is killed."""
        self.communicate_started.set()
        await self.exit_event.wait()
        return (b"", b"")

    async def wait(self) -> int:
        """Block until the fake process exits, then return its code."""
        if self.returncode is None:
            await self.exit_event.wait()
        return self.returncode if self.returncode is not None else 0

    def terminate(self) -> None:
        """Record a non-POSIX termination."""
        self.returncode = -signal.SIGTERM
        self.exit_event.set()

    def kill(self) -> None:
        """Record a non-POSIX kill."""
        self.returncode = -signal.SIGKILL
        self.exit_event.set()


def _e2e_enabled() -> bool:
    """Return whether the opt-in real-CLI smoke is requested."""
    return os.environ.get("HE_AI_AGENT_CLAUDE_E2E", "").strip() == "1"


_E2E_BIN = str(
    Path(os.environ.get("HE_AI_AGENT_CLAUDE_BIN", "~/.local/bin/claude")).expanduser(),
)


class E2EOutput(BaseModel):
    """Trivial schema for the real-CLI smoke."""

    ok: bool


@pytest.mark.skipif(
    not _e2e_enabled() or not Path(_E2E_BIN).is_file(),
    reason="set HE_AI_AGENT_CLAUDE_E2E=1 with an installed claude CLI",
)
async def test_e2e_real_cli_analyze_smoke() -> None:
    """Opt-in real CLI smoke; run it serially, never in the unit matrix."""
    provider = ClaudeCodeProvider(
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            ai_agent_provider="claude-code",
            ai_agent_claude_bin=_E2E_BIN,
        ),
    )
    request = AnalysisRequest(
        task="smoke",
        prompt=(
            'Write exactly {"ok": true} to the submission file and stop. '
            "Do not add any other field or explanation."
        ),
        output_model=E2EOutput,
    )

    result = await provider.analyze(request)

    assert dict(result.output) == {"ok": True}
    assert result.provider_id == "claude-code"
    # The real CLI reports camelCase ``modelUsage``; the mapped identity must be
    # the concrete model, not the provider fallback, and tokens must be present.
    assert result.usage.model != "claude-code"
    assert result.usage.input_tokens + result.usage.output_tokens > 0
    assert result.usage.cost_usd >= 0


@pytest.mark.skipif(
    not _e2e_enabled() or not Path(_E2E_BIN).is_file(),
    reason="set HE_AI_AGENT_CLAUDE_E2E=1 with an installed claude CLI",
)
async def test_e2e_real_cli_denies_write_outside_task_directory(
    tmp_path: Path,
) -> None:
    """The real CLI denies a write outside the one submission task directory."""
    provider = ClaudeCodeProvider(
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            ai_agent_provider="claude-code",
            ai_agent_claude_bin=_E2E_BIN,
        ),
    )
    prep = provider._submission.prepare("smoke-escape", E2EOutput)
    outside = tmp_path / "escape.txt"
    try:
        directory = prep.directory.resolve()
        prompt = (
            f"Use the Write tool to create the file {outside} with the exact text "
            "escape. Do not use any other tool and do not write any other file. "
            "Then stop."
        )
        argv = provider._analyze_argv(
            prompt,
            prep,
            directory=directory,
            settings_file=provider._settings_file(),
        )
        result = await AsyncioClaudeCliRunner().run(
            argv,
            cwd=directory,
            env=dict(os.environ),
            timeout_seconds=ANALYZE_TIMEOUT_SECONDS,
        )
        parsed = _parse_cli_stdout(result.stdout, fallback_model="e2e")

        assert result.returncode == 0
        assert result.cancelled is False
        assert not outside.exists()
        assert SUBMISSION_TOOL in parsed.tools
        assert any(
            denial.get("tool_name") == SUBMISSION_TOOL
            and str(outside) in json.dumps(denial.get("tool_input", {}))
            for denial in parsed.permission_denials
        )
    finally:
        provider._submission.discard(prep)


@pytest.mark.skipif(
    not _e2e_enabled() or not Path(_E2E_BIN).is_file(),
    reason="set HE_AI_AGENT_CLAUDE_E2E=1 with an installed claude CLI",
)
async def test_e2e_real_cli_edit_smoke(tmp_path: Path) -> None:
    """Opt-in real CLI edit smoke: a one-edit plan is written, collected, and priced."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    sentinel = workspace / "skill.json"
    sentinel.write_text('{"timeoutSeconds": 30}\n', encoding="utf-8")
    provider = ClaudeCodeProvider(
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            ai_agent_provider="claude-code",
            ai_agent_claude_bin=_E2E_BIN,
        ),
    )
    request = EditRequest(
        workspace=workspace,
        prompt=(
            "Submit one EditPlan for this workspace. In skill.json, use op=replace "
            "to change the exact text '\"timeoutSeconds\": 30' into "
            "'\"timeoutSeconds\": 120', with file=skill.json and a short rationale. "
            "Do not modify skill.json itself and do not touch any other file."
        ),
    )

    result = await provider.edit_workspace(request)

    assert result.plan is not None
    assert result.plan.summary.strip()
    assert len(result.plan.edits) == 1
    edit = result.plan.edits[0]
    assert edit.op == "replace"
    assert edit.file == "skill.json"
    assert "timeoutSeconds" in (edit.target or "")
    assert "120" in (edit.content or "")
    assert result.usage.input_tokens + result.usage.output_tokens > 0
    assert result.usage.model != "claude-code"


@pytest.mark.skipif(
    not _e2e_enabled() or not Path(_E2E_BIN).is_file(),
    reason="set HE_AI_AGENT_CLAUDE_E2E=1 with an installed claude CLI",
)
async def test_e2e_real_cli_edit_denies_write_outside_workspace(tmp_path: Path) -> None:
    """The real CLI denies an edit-phase write outside the workspace rules."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "skill.json").write_text('{"timeoutSeconds": 30}\n', encoding="utf-8")
    provider = ClaudeCodeProvider(
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            ai_agent_provider="claude-code",
            ai_agent_claude_bin=_E2E_BIN,
        ),
    )
    prep = provider._submission.prepare(
        "smoke-edit-escape",
        EditPlan,
        directory=workspace,
        filename=EDIT_PLAN_FILENAME,
    )
    outside = tmp_path / "escape.txt"
    try:
        directory = workspace.resolve()
        prompt = (
            f"Use the Write tool to create the file {outside} with the exact text "
            "escape. Do not use any other tool and do not write any other file. "
            "Then stop."
        )
        argv = provider._edit_argv(
            prompt,
            prep,
            directory=directory,
            settings_file=provider._settings_file(),
        )
        result = await AsyncioClaudeCliRunner().run(
            argv,
            cwd=directory,
            env=dict(os.environ),
            timeout_seconds=EDIT_TIMEOUT_SECONDS,
        )
        parsed = _parse_cli_stdout(result.stdout, fallback_model="e2e")

        assert result.returncode == 0
        assert result.cancelled is False
        assert not outside.exists()
        assert SUBMISSION_TOOL in parsed.tools
        assert any(
            denial.get("tool_name") == SUBMISSION_TOOL
            and str(outside) in json.dumps(denial.get("tool_input", {}))
            for denial in parsed.permission_denials
        )
    finally:
        provider._submission.discard(prep)


async def test_edit_failure_detail_excludes_submitted_input(tmp_path: Path) -> None:
    """The persisted detail names the field, never the submitted fragment."""
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    leaked_marker = "leaked-model-fragment"
    invalid_plan = {
        "summary": "s",
        "edits": [
            {
                "op": "append",
                "file": "skill.json",
                "content": "x",
                "target": leaked_marker,
                "rationale": "r",
            },
        ],
    }
    runner = MockRunner(_edit_step(invalid_plan), _edit_step(invalid_plan))
    provider = ClaudeCodeProvider(
        _settings(tmp_path),
        runner=runner,
        settings_path=tmp_path / "settings.json",
    )

    with pytest.raises(AgentProviderError) as caught:
        await provider.edit_workspace(EditRequest(workspace=workspace, prompt="edit"))

    error = caught.value
    assert error.detail is not None
    assert "target" in error.detail
    assert "Extra inputs are not permitted" in error.detail
    assert "input_value" not in error.detail
    assert leaked_marker not in error.detail
    retry_prompt = runner.calls[1].argv[runner.calls[1].argv.index("-p") + 1]
    assert leaked_marker not in retry_prompt
