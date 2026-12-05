"""Split a target template into ordered blocks and match a trace against them.

A Skill or Agent body that contains the configured separator (``$ARGUMENTS`` by
default) cannot be compared with a runtime injection by a whole-body hash: the
runtime replaced the placeholder with arguments whose length is unknown. The
target side therefore cuts the normalized body at every separator line into
contiguous blocks and freezes ``{lineCount, fingerprint}`` per block; the trace
side persists one prefix fingerprint per injected line. Alignment succeeds only
when every block is found in order: the first block anchors the trace head, the
last block anchors the trace tail, and the gaps between blocks may be any
number of lines. A body without a separator becomes one block that covers the
whole body, which is semantically the old exact-hash match.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.utils.definition import (
    FINGERPRINT_MODULUS,
    PREFIX_BASE,
    TemplateBlock,
    fingerprint_range,
    line_fingerprint,
    template_blocks_from_json,
)

__all__ = [
    "TemplateStructure",
    "blocks_from_json",
    "event_matches_template",
    "match_blocks",
    "split_template",
]


@dataclass(frozen=True, slots=True)
class TemplateStructure:
    """The block list of one template plus the diagnostics of its split."""

    blocks: tuple[TemplateBlock, ...]
    separator_lines: tuple[int, ...]
    edge: bool
    empty_blocks: int

    @property
    def has_separator(self) -> bool:
        """Return whether the template carried at least one separator line."""
        return bool(self.separator_lines)


def _prefix_of(body: str) -> list[int]:
    """Return the full prefix list (leading ``0``) of an already normalized body."""
    prefix = [0]
    accumulator = 0
    for line in body.split("\n"):
        line_value = line_fingerprint(line + "\n")
        accumulator = (accumulator * PREFIX_BASE + line_value) % FINGERPRINT_MODULUS
        prefix.append(accumulator)
    return prefix


def split_template(body: str, separator: str) -> TemplateStructure:
    """Cut one normalized template body into ordered blocks at separator lines.

    Args:
        body: Output of ``normalize_definition_body`` (no trailing newline).
        separator: Non-empty placeholder string; a line containing it is a
            separator line and belongs to no block.

    Returns:
        The blocks (line count + range fingerprint), the 0-based separator line
        indexes, whether a separator sits on the first or last line, and how
        many empty blocks adjacent separators produced.

    Raises:
        ValueError: When ``separator`` or ``body`` is empty.
    """
    if not separator:
        raise ValueError("separator must not be empty")
    if not body:
        raise ValueError("template body must not be empty")
    lines = body.split("\n")
    prefix = _prefix_of(body)
    separator_lines = tuple(index for index, line in enumerate(lines) if separator in line)
    blocks: list[TemplateBlock] = []
    empty_blocks = 0
    start = 0
    previous: int | None = None
    for index in separator_lines:
        if previous is not None and index == previous + 1:
            empty_blocks += 1
        if index > start:
            blocks.append(
                TemplateBlock(
                    line_count=index - start,
                    fingerprint=fingerprint_range(prefix, start, index),
                )
            )
        start = index + 1
        previous = index
    if start < len(lines):
        blocks.append(
            TemplateBlock(
                line_count=len(lines) - start,
                fingerprint=fingerprint_range(prefix, start, len(lines)),
            )
        )
    edge = bool(separator_lines) and (
        separator_lines[0] == 0 or separator_lines[-1] == len(lines) - 1
    )
    return TemplateStructure(
        blocks=tuple(blocks),
        separator_lines=separator_lines,
        edge=edge,
        empty_blocks=empty_blocks,
    )


def blocks_from_json(value: object) -> tuple[TemplateBlock, ...] | None:
    """Return the frozen block list of a run member snapshot, or ``None``."""
    return template_blocks_from_json(value)


def match_blocks(
    prefix: Sequence[int], blocks: Sequence[TemplateBlock], *, whole_body: bool = False
) -> bool:
    """Return whether every template block is found in order inside one trace.

    Args:
        prefix: Trace-side prefix list with ``prefix[0] == 0`` (``len == lines + 1``).
        blocks: Target-side blocks in template order; must be non-empty.
        whole_body: The template carried no separator, so its single block must
            cover the whole trace (the old exact body-hash match).

    Returns:
        ``True`` only when the first block anchors the trace head, every middle
        block is found at its earliest position after the previous block, and
        the last block anchors the trace tail. The gaps carry no length limit.
        A single block with separators may anchor the head or the tail because
        the separator can sit at either edge of the template.
    """
    if not blocks:
        return False
    total = len(prefix) - 1
    first = blocks[0]
    if total < first.line_count:
        return False
    if len(blocks) == 1:
        if whole_body:
            return (
                total == first.line_count
                and fingerprint_range(prefix, 0, total) == first.fingerprint
            )
        head = fingerprint_range(prefix, 0, first.line_count) == first.fingerprint
        tail = fingerprint_range(prefix, total - first.line_count, total) == first.fingerprint
        return head or tail
    if fingerprint_range(prefix, 0, first.line_count) != first.fingerprint:
        return False
    cursor = first.line_count
    remaining = sum(block.line_count for block in blocks[1:])
    for position, block in enumerate(blocks[1:], start=1):
        if position == len(blocks) - 1:
            start = total - block.line_count
            if start < cursor:
                return False
            return fingerprint_range(prefix, start, total) == block.fingerprint
        found: int | None = None
        for candidate in range(cursor, total - remaining + 1):
            if (
                fingerprint_range(prefix, candidate, candidate + block.line_count)
                == block.fingerprint
            ):
                found = candidate
                break
        if found is None:
            return False
        cursor = found + block.line_count
        remaining -= block.line_count
    return True


def event_matches_template(
    *,
    definition_hash: str | None,
    body_fingerprints: Sequence[int] | None,
    blocks: Sequence[TemplateBlock],
    target_revision: str,
    whole_body: bool = False,
) -> bool:
    """Return whether one trace event aligns with one frozen template.

    A whole-body sha256 equality is the semantic short-circuit of a single
    block; otherwise the event's prefix fingerprints must satisfy every block.

    Args:
        definition_hash: The event's normalized body hash (bare hex).
        body_fingerprints: The event's prefix fingerprints, or ``None`` when the
            row predates the fingerprint backfill.
        blocks: The template's frozen blocks.
        target_revision: The template's ``digest:`` revision.
        whole_body: The template carried no separator (exact match semantics).

    Returns:
        ``True`` when the event is the template version.
    """
    if definition_hash is not None and f"digest:{definition_hash}" == target_revision:
        return True
    if body_fingerprints is None:
        return False
    return match_blocks(body_fingerprints, blocks, whole_body=whole_body)
