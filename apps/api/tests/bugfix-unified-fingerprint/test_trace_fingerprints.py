"""Trace-side prefix fingerprints for Skill injections and Agent definitions (#820).

Every fingerprint here is derived from the same normalized body the sha256
``definition_hash`` uses, so the parser bump only adds the matching structure and
never moves the identity.
"""

from __future__ import annotations

import json
from typing import Literal

from app.service.acquisition.agent_tree import AssembledSessionTree, assemble_agent_trees
from app.service.acquisition.normalize import (
    ParsedEvent,
    ParsedTranscript,
    normalize_payloads,
    normalize_transcript,
)
from app.service.acquisition.parsers import TraceParserFactory, TracePayload
from app.service.acquisition.parsers.claude_code import ClaudeCodeTraceParser
from app.utils.definition import body_fingerprints, definition_hash

ROOT_ID = "82000000-0000-4000-8000-000000000001"
CHILD_ID = "agent-fingerprint-child"
SKILL_PATH = "/workspace/.claude/skills/review"
KNOWLEDGE_ROOT = "/workspace/knowledge"
AgentKind = Literal["main", "subagent"]

TEMPLATE_BODY = (
    "# Synthetic review\n\nReview the change against $ARGUMENTS\n\nOnly inspect synthetic inputs."
)
"""The Skill file as written: the separator sits on the third line."""

INJECTED_BODY = (
    "# Synthetic review\n"
    "\n"
    "Review the change against the login flow\n"
    "and the logout flow\n"
    "\n"
    "Only inspect synthetic inputs."
)
"""The same Skill after the runtime replaced ``$ARGUMENTS`` with two lines."""


def jsonl(*records: object) -> str:
    """Encode deterministic JSONL test input."""
    return "\n".join(json.dumps(record, ensure_ascii=False) for record in records) + "\n"


def user(text: str = "synthetic task", *, agent_id: str = ROOT_ID) -> dict[str, object]:
    """Build one user turn with an explicit timestamp."""
    return {
        "type": "user",
        "sessionId": ROOT_ID,
        "agentId": agent_id,
        "timestamp": "2026-11-16T01:00:00Z",
        "message": {"content": text},
    }


def assistant(
    message_id: str,
    *,
    tools: tuple[tuple[str, str, dict[str, object]], ...] = (),
) -> dict[str, object]:
    """Build one assistant record with optional trigger calls."""
    content: list[dict[str, object]] = [{"type": "text", "text": "synthetic answer"}]
    for tool_id, name, tool_input in tools:
        content.append({"type": "tool_use", "id": tool_id, "name": name, "input": tool_input})
    return {
        "type": "assistant",
        "sessionId": ROOT_ID,
        "timestamp": "2026-11-16T01:01:00Z",
        "message": {
            "id": message_id,
            "model": "model-main",
            "stop_reason": "tool_use",
            "content": content,
            "usage": {"input_tokens": 4, "output_tokens": 2},
        },
    }


def injected_text(body: str) -> str:
    """Return the exact Skill injection text the runtime would emit."""
    return f"Base directory for this skill: {SKILL_PATH}\n\n{body}\n\n## Notes\nsuffix"


def skill_injection(tool_use_id: str, body: str) -> dict[str, object]:
    """Build the isMeta Skill body injection keyed by the Skill call identity."""
    return {
        "type": "user",
        "sessionId": ROOT_ID,
        "timestamp": "2026-11-16T01:02:00Z",
        "isMeta": True,
        "sourceToolUseID": tool_use_id,
        "message": {"content": injected_text(body)},
    }


def prompt_snapshot(body: str, *, agent_id: str = CHILD_ID) -> dict[str, object]:
    """Build one injected child Agent definition."""
    return {
        "type": "prompt_snapshot",
        "sessionId": ROOT_ID,
        "agentId": agent_id,
        "systemPrompt": [body],
    }


def child_meta(*, agent_type: str, tool_use_id: str, is_builtin: bool = False) -> dict[str, object]:
    """Build one closed child metadata shape."""
    return {
        "agentType": agent_type,
        "description": "synthetic child",
        "spawnDepth": 1,
        "toolUseId": tool_use_id,
        "isBuiltIn": is_builtin,
    }


def read_round_trip(*, tool_id: str, path: str, content: str) -> tuple[dict[str, object], ...]:
    """Build a Read call and its complete file result."""
    call: dict[str, object] = {
        "type": "assistant",
        "sessionId": ROOT_ID,
        "timestamp": "2026-11-16T01:03:00Z",
        "message": {
            "id": f"message-{tool_id}",
            "model": "model-main",
            "stop_reason": "tool_use",
            "content": [
                {"type": "tool_use", "id": tool_id, "name": "Read", "input": {"file_path": path}}
            ],
            "usage": {"input_tokens": 3, "output_tokens": 2},
        },
    }
    result: dict[str, object] = {
        "type": "user",
        "sessionId": ROOT_ID,
        "timestamp": "2026-11-16T01:04:00Z",
        "message": {
            "content": [{"type": "tool_result", "tool_use_id": tool_id, "content": "read"}]
        },
        "toolUseResult": {
            "type": "text",
            "file": {
                "filePath": path,
                "content": content,
                "startLine": 1,
                "numLines": 1,
                "totalLines": 1,
            },
        },
    }
    return call, result


def parse(
    records: tuple[object, ...],
    *,
    agent_id: str = ROOT_ID,
    agent_kind: AgentKind = "main",
    meta: dict[str, object] | None = None,
    knowledge_roots: tuple[str, ...] = (),
) -> ParsedTranscript:
    """Normalize one deterministic transcript through the parser registry."""
    return normalize_transcript(
        jsonl(*records),
        root_session_id=ROOT_ID,
        agent_id=agent_id,
        agent_kind=agent_kind,
        agent_meta=meta,
        knowledge_roots=knowledge_roots,
    )


def parse_session(
    *payloads: tuple[str, str, AgentKind, dict[str, object] | None],
) -> tuple[ParsedTranscript, ...]:
    """Normalize every payload of one root together, exactly like replay does."""
    return normalize_payloads(
        tuple(
            TracePayload(
                content=content,
                root_session_id=ROOT_ID,
                agent_id=agent_id,
                agent_kind=agent_kind,
                agent_meta=meta,
            )
            for content, agent_id, agent_kind, meta in payloads
        )
    ).transcripts


def spawn_event(tree: AssembledSessionTree, child_id: str) -> ParsedEvent:
    """Return the parent's ``kind=agent`` event that spawned one child node."""
    parent = next(node for node in tree.nodes if node.kind == "main")
    child = next(node for node in tree.nodes if node.id == child_id)
    return next(item for item in parent.events if item.tool_use_id == child.tool_use_id)


def test_skill_event_carries_injected_body_fingerprints() -> None:
    """The Skill event's fingerprints come from the injected body, not the file."""
    # The parser strips the "base directory" marker line and the runtime suffix
    # before hashing, so the body it fingerprints is exactly INJECTED_BODY.
    expected = body_fingerprints(INJECTED_BODY)
    assert expected is not None

    parsed = parse(
        (
            user(),
            assistant("message-1", tools=(("tool-skill", "Skill", {"skill": "review"}),)),
            skill_injection("tool-skill", INJECTED_BODY),
        )
    )

    event = parsed.events[0]
    assert event.kind == "skill"
    assert event.body_fingerprints == expected
    assert event.body_fingerprints is not None
    assert len(event.body_fingerprints) == INJECTED_BODY.count("\n") + 1
    assert event.definition_hash == definition_hash(INJECTED_BODY)
    assert event.object_revision == f"digest:{event.definition_hash}"
    evidence = [item for item in parsed.evidence if item.kind == "skill_definition"]
    assert len(evidence) == 1
    assert evidence[0].body_fingerprints == event.body_fingerprints
    # Fingerprints are a structure, never the text: the replaced argument stays out.
    assert "login flow" not in repr(parsed)


def test_injected_fingerprints_share_the_template_head_and_diverge_at_the_separator() -> None:
    """Lines before ``$ARGUMENTS`` hash identically; the replaced gap differs."""
    template = body_fingerprints(TEMPLATE_BODY)
    injected = body_fingerprints(INJECTED_BODY)

    assert template is not None
    assert injected is not None
    assert len(template) == TEMPLATE_BODY.count("\n") + 1
    assert len(injected) == INJECTED_BODY.count("\n") + 1
    assert template[:2] == injected[:2]
    assert template[2:] != injected[2:]


def test_agent_definition_fingerprints_reach_the_parent_agent_event() -> None:
    """A child prompt snapshot supplies fingerprints to the parent ``agent`` event."""
    transcripts = parse_session(
        (
            jsonl(
                user(),
                assistant(
                    "message-main",
                    tools=(("tool-agent", "Agent", {"subagent_type": "reviewer"}),),
                ),
            ),
            ROOT_ID,
            "main",
            None,
        ),
        (
            jsonl(prompt_snapshot(INJECTED_BODY), user("review this", agent_id=CHILD_ID)),
            CHILD_ID,
            "subagent",
            child_meta(agent_type="reviewer", tool_use_id="tool-agent"),
        ),
    )
    main, child = transcripts
    expected = body_fingerprints(INJECTED_BODY)
    assert expected is not None

    assert child.agent_body_fingerprints == expected
    assert child.agent_definition_hash == definition_hash(INJECTED_BODY)
    evidence = [item for item in child.evidence if item.kind == "agent_definition"]
    assert len(evidence) == 1
    assert evidence[0].body_fingerprints == expected
    # The parent transcript itself knows nothing about the child's body.
    assert main.agent_body_fingerprints is None

    tree = assemble_agent_trees(transcripts).trees[0]
    event = spawn_event(tree, CHILD_ID)

    assert event.kind == "agent"
    assert event.body_fingerprints == expected
    assert event.definition_hash == child.agent_definition_hash
    assert event.body_fingerprints != body_fingerprints(TEMPLATE_BODY)
    assert "login flow" not in repr(tree)


def test_builtin_agent_has_no_body_fingerprints() -> None:
    """A built-in child has no definition body, so the parent event gets none."""
    transcripts = parse_session(
        (
            jsonl(
                user(),
                assistant(
                    "message-main",
                    tools=(("tool-agent", "Agent", {"subagent_type": "Explore"}),),
                ),
            ),
            ROOT_ID,
            "main",
            None,
        ),
        (
            jsonl(prompt_snapshot(INJECTED_BODY), user("explore this", agent_id=CHILD_ID)),
            CHILD_ID,
            "subagent",
            child_meta(agent_type="Explore", tool_use_id="tool-agent", is_builtin=True),
        ),
    )
    child = transcripts[1]

    assert child.definition_source == "builtin"
    assert child.agent_body_fingerprints is None
    event = spawn_event(assemble_agent_trees(transcripts).trees[0], CHILD_ID)
    assert event.body_fingerprints is None


def test_knowledge_events_have_no_body_fingerprints() -> None:
    """A complete knowledge read keeps its digest identity without fingerprints."""
    call, result = read_round_trip(
        tool_id="tool-read",
        path=f"{KNOWLEDGE_ROOT}/runbook.md",
        content="Runbook\nbody\n",
    )

    parsed = parse((user(), call, result), knowledge_roots=(KNOWLEDGE_ROOT,))

    knowledge = [event for event in parsed.events if event.kind == "knowledge"]
    assert len(knowledge) == 1
    event = knowledge[0]
    assert event.definition_hash == definition_hash("Runbook\nbody\n")
    assert event.body_fingerprints is None
    assert [item for item in parsed.evidence if item.kind == "file_read"]
    assert all(item.body_fingerprints is None for item in parsed.evidence)


def test_claude_code_parser_bumps_to_version_nine_and_replays_everything() -> None:
    """v9 derives the fingerprint column, so the bump waives no stale root."""
    assert ClaudeCodeTraceParser.parser_version == 9
    assert ClaudeCodeTraceParser.replay_scope == "all"
    assert TraceParserFactory.replay_scope("claude-code") == "all"
    assert TraceParserFactory.version("claude-code") == 9


def test_trace_evidence_and_event_expose_the_fingerprint_fields() -> None:
    """The shared parser value objects carry the optional field with a safe default."""
    parsed = parse((user(), assistant("message-1")))
    assert parsed.events == ()
    assert parsed.agent_body_fingerprints is None
