"""Two-layer prefix fingerprints and ordered template-block matching (#820).

Every numeric expectation below is the value the issue documented for the real
``pr-review`` Skill and the fictional multi-separator checklist; they were
recomputed independently before the implementation was written.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.service.evolution.template_blocks import (
    event_matches_template,
    match_blocks,
    split_template,
)
from app.utils.definition import (
    FINGERPRINT_MODULUS,
    TemplateBlock,
    body_fingerprints,
    fingerprint_range,
    line_fingerprint,
    normalize_definition_body,
    parse_fingerprints,
    strip_definition_frontmatter,
    template_blocks_from_json,
)

REPO_ROOT = Path(__file__).resolve().parents[4]
PR_REVIEW_SKILL = REPO_ROOT / ".agents" / "skills" / "pr-review" / "SKILL.md"
SEPARATOR = "$ARGUMENTS"

CHECKLIST_TEMPLATE = """# 发布前检查清单

对版本 **$ARGUMENTS** 执行发布前检查。逐项确认并在结束时输出结论。

## 检查项

- 变更日志已更新，且包含 $ARGUMENTS 相关条目
- 测试全部通过（验证 / 测试两套工程）
- 归因报告无未处理讨论点

## 输出

结论写入发布工单，并 @ 值班 reviewers。"""

CHECKLIST_TRACE = """# 发布前检查清单

对版本 **v2.4.0
rc.1** 执行发布前检查。逐项确认并在结束时输出结论。

## 检查项

- 变更日志已更新，且包含 变更日志补充
迁移说明待补 相关条目
- 测试全部通过（验证 / 测试两套工程）
- 归因报告无未处理讨论点

## 输出

结论写入发布工单，并 @ 值班 reviewers。"""

CHECKLIST_TRACE_PREFIXES = (
    "0d2f8c47ccafd6ec",
    "0dd137dd7f486165",
    "0bacddd0100a9a8f",
    "0dff699746e979d9",
    "12eeca8de442828a",
    "1255a4ec38c237d2",
    "0ac663d6328f7e1c",
    "15d4bc98712341be",
    "1485ee8ebda774bd",
    "00bdadd5ea40009b",
    "0569a7de096a972e",
    "1df0bac8cd9401cf",
    "0a80dabc115fd2af",
    "0922c05098ab43fd",
    "1add49f203a974f1",
)


def _hex(value: int) -> str:
    return format(value, "016x")


def _ints(values: tuple[str, ...] | None) -> tuple[int, ...]:
    """Return the full prefix list (leading ``0``) of one fingerprint tuple."""
    assert values is not None
    return (0, *(int(item, 16) for item in values))


def _prefix(text: str) -> tuple[int, ...]:
    return _ints(body_fingerprints(text))


def _template(body: str) -> tuple[TemplateBlock, ...]:
    normalized = normalize_definition_body(body)
    assert normalized is not None
    return split_template(normalized, SEPARATOR).blocks


def test_scenario_three_prefix_values_match_the_issue_table() -> None:
    trace = body_fingerprints(CHECKLIST_TRACE)
    assert trace == CHECKLIST_TRACE_PREFIXES
    normalized = normalize_definition_body(CHECKLIST_TEMPLATE)
    assert normalized is not None
    template = split_template(normalized, SEPARATOR)
    assert template.separator_lines == (2, 6)
    assert template.has_separator
    assert not template.edge
    assert template.empty_blocks == 0
    assert [_hex(block.fingerprint) for block in template.blocks] == [
        "0dd137dd7f486165",
        "0b915dcbffacd170",
        "0609b52a1f129830",
    ]
    assert [block.line_count for block in template.blocks] == [2, 3, 6]
    prefix = _ints(trace)
    assert _hex(fingerprint_range(prefix, 4, 7)) == "0b915dcbffacd170"
    assert _hex(fingerprint_range(prefix, 9, 15)) == "0609b52a1f129830"


def test_scenario_three_aligns_and_rejects_tampering() -> None:
    blocks = _template(CHECKLIST_TEMPLATE)
    assert match_blocks(_prefix(CHECKLIST_TRACE), blocks)

    tampered = CHECKLIST_TRACE.replace("测试全部通过", "测试全部失败")
    assert not match_blocks(_prefix(tampered), blocks)

    swapped = CHECKLIST_TRACE.replace(
        "- 测试全部通过（验证 / 测试两套工程）\n- 归因报告无未处理讨论点",
        "- 归因报告无未处理讨论点\n- 测试全部通过（验证 / 测试两套工程）",
    )
    assert not match_blocks(_prefix(swapped), blocks)

    missing_tail = CHECKLIST_TRACE.replace("\n结论写入发布工单，并 @ 值班 reviewers。", "")
    assert not match_blocks(_prefix(missing_tail), blocks)


def test_scenario_one_real_pr_review_skill() -> None:
    body = normalize_definition_body(
        strip_definition_frontmatter(PR_REVIEW_SKILL.read_text("utf-8"))
    )
    assert body is not None
    template = split_template(body, SEPARATOR)
    assert len(body.split("\n")) == 58
    assert template.separator_lines == (2,)
    assert [_hex(block.fingerprint) for block in template.blocks] == [
        "1e6956cae581bd4c",
        "17348cb6fe40a240",
    ]

    trace_body = body.replace(SEPARATOR, "1234\nfix/auth-retry-loop\n重点检查超时重试与幂等")
    trace = body_fingerprints(trace_body)
    assert trace is not None
    assert len(trace) == 60
    assert trace[0] == "0027a3fbe6098c74"
    assert trace[1] == "1e6956cae581bd4c"
    assert trace[2] == "15357e534a55c7d7"
    prefix = _ints(trace)
    assert _hex(fingerprint_range(prefix, 5, 60)) == "17348cb6fe40a240"
    assert match_blocks(prefix, template.blocks)

    lines = trace_body.split("\n")
    lines[40] = lines[40] + "（被篡改）"
    assert not match_blocks(_prefix("\n".join(lines)), template.blocks)


def test_scenario_two_single_line_is_exact_match() -> None:
    body = "使用subagent修改当前PR中还未修复的检视意见。"
    normalized = normalize_definition_body(body)
    assert normalized is not None
    template = split_template(normalized, SEPARATOR)
    assert not template.has_separator
    assert template.blocks == (
        TemplateBlock(line_count=1, fingerprint=line_fingerprint(body + "\n")),
    )
    fingerprints = body_fingerprints(body)
    assert fingerprints is not None
    assert fingerprints[0] == _hex(line_fingerprint(body + "\n"))
    assert match_blocks(_ints(fingerprints), template.blocks, whole_body=True)
    changed = body_fingerprints(body.replace("修改", "修订"))
    assert changed is not None
    assert not match_blocks(_ints(changed), template.blocks, whole_body=True)
    extended = body_fingerprints(body + "\n多出来的一行")
    assert extended is not None
    assert not match_blocks(_ints(extended), template.blocks, whole_body=True)


def test_edge_separators_and_empty_blocks_are_diagnosed() -> None:
    leading = split_template("对 $ARGUMENTS 执行\n第二行\n第三行", SEPARATOR)
    assert leading.edge
    assert leading.separator_lines == (0,)
    assert [block.line_count for block in leading.blocks] == [2]
    assert leading.empty_blocks == 0

    trailing = split_template("第一行\n第二行\n对 $ARGUMENTS 执行", SEPARATOR)
    assert trailing.edge
    assert trailing.separator_lines == (2,)
    assert [block.line_count for block in trailing.blocks] == [2]

    adjacent = split_template("a\n$ARGUMENTS\n$ARGUMENTS\nb", SEPARATOR)
    assert adjacent.empty_blocks == 1
    assert [block.line_count for block in adjacent.blocks] == [1, 1]

    both = split_template("$ARGUMENTS\n中间\n$ARGUMENTS", SEPARATOR)
    assert both.edge
    assert [block.line_count for block in both.blocks] == [1]

    with pytest.raises(ValueError):
        split_template("body", "")
    with pytest.raises(ValueError):
        split_template("", SEPARATOR)


def test_single_block_with_edge_separator_anchors_head_or_tail() -> None:
    head_blocks = _template("第一行\n第二行\n含 $ARGUMENTS 的行")
    head_trace = body_fingerprints("第一行\n第二行\n含 多行\n实参 的行")
    assert head_trace is not None
    assert match_blocks(_ints(head_trace), head_blocks)
    assert not match_blocks(_ints(head_trace), head_blocks, whole_body=True)

    tail_blocks = _template("含 $ARGUMENTS 的行\n倒数第二行\n最后一行")
    tail_trace = body_fingerprints("含 多行\n实参 的行\n倒数第二行\n最后一行")
    assert tail_trace is not None
    assert match_blocks(_ints(tail_trace), tail_blocks)
    unrelated = body_fingerprints("别的\n无关的第二行\n无关的最后一行")
    assert unrelated is not None
    assert not match_blocks(_ints(unrelated), tail_blocks)
    # The gap after a trailing separator is unrestricted, so only the anchored
    # block decides; a trace that diverges inside the block is rejected.
    diverged_head = body_fingerprints("第一行\n改过的第二行\n完全不同")
    assert diverged_head is not None
    assert not match_blocks(_ints(diverged_head), head_blocks)


def test_fingerprint_range_validation_and_modulus() -> None:
    prefix = _prefix("a\nb\nc")
    assert FINGERPRINT_MODULUS == (1 << 61) - 1
    with pytest.raises(ValueError):
        fingerprint_range(prefix, 2, 1)
    with pytest.raises(ValueError):
        fingerprint_range(prefix, 0, 0)
    with pytest.raises(ValueError):
        fingerprint_range(prefix, 0, 4)
    with pytest.raises(ValueError):
        fingerprint_range(prefix, -1, 1)
    assert not match_blocks(prefix, ())


def test_json_round_trip_and_malformed_storage_values() -> None:
    block = TemplateBlock(line_count=3, fingerprint=0x0B915DCBFFACD170)
    assert block.to_json() == {"lineCount": 3, "fingerprint": "0b915dcbffacd170"}
    assert TemplateBlock.from_json(block.to_json()) == block
    assert template_blocks_from_json(
        [block.to_json(), {"lineCount": 1, "fingerprint": "0d2f8c47ccafd6ec"}]
    ) == (
        block,
        TemplateBlock(1, 0x0D2F8C47CCAFD6EC),
    )
    for malformed in (
        None,
        [],
        "blocks",
        [{"lineCount": 0, "fingerprint": "00"}],
        [{"lineCount": True, "fingerprint": "00"}],
        [{"lineCount": 1, "fingerprint": "zz"}],
        [{"lineCount": 1}],
        ["x"],
    ):
        assert template_blocks_from_json(malformed) is None
        assert TemplateBlock.from_json(malformed) is None


def test_parse_fingerprints_round_trip_and_rejects_garbage() -> None:
    stored = body_fingerprints("a\nb")
    assert stored is not None
    assert parse_fingerprints(list(stored)) == (int(stored[0], 16), int(stored[1], 16))
    for malformed in (None, [], "abc", ["zz"], [1], [""], ["0" * 17], {"a": 1}):
        assert parse_fingerprints(malformed) is None


def test_normalization_and_line_endings_are_shared() -> None:
    assert body_fingerprints("") is None
    assert body_fingerprints("   \n\n") is None
    assert body_fingerprints("a\r\nb\r\n") == body_fingerprints("a\nb\n")
    assert body_fingerprints("a\nb") == body_fingerprints("a\nb")
    assert body_fingerprints("a\nb\n\n\n") == body_fingerprints("a\nb")


def test_event_matches_template_short_circuit_and_degradation() -> None:
    blocks = _template("含 $ARGUMENTS 的行\n尾巴")
    digest = "0" * 64
    assert event_matches_template(
        definition_hash=digest,
        body_fingerprints=None,
        blocks=blocks,
        target_revision=f"digest:{digest}",
    )
    assert not event_matches_template(
        definition_hash=digest,
        body_fingerprints=None,
        blocks=blocks,
        target_revision=f"digest:{'1' * 64}",
    )
    trace = body_fingerprints("含 实参一\n实参二 的行\n尾巴")
    assert trace is not None
    assert event_matches_template(
        definition_hash="2" * 64,
        body_fingerprints=_ints(trace),
        blocks=blocks,
        target_revision=f"digest:{'3' * 64}",
    )
    unrelated = body_fingerprints("无关\n内容")
    assert unrelated is not None
    assert not event_matches_template(
        definition_hash="2" * 64,
        body_fingerprints=_ints(unrelated),
        blocks=blocks,
        target_revision=f"digest:{'3' * 64}",
    )
