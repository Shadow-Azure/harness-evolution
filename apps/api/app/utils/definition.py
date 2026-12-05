"""Shared definition-body normalization, identity hashing, and prefix fingerprints.

The trace parser and the target content resolver must use one implementation:
the same body extraction and normalization has to produce the same digest on
both sides of the attribution. ``normalize_definition_body`` strips
runtime-added suffixes and line-ending noise; ``definition_hash`` hashes only
the normalized body, so a provider source path can never change the identity.

``body_fingerprints`` turns the same normalized body into a list of 61-bit
polynomial prefix fingerprints so a template that carries an argument
placeholder can still be aligned with the text a runtime injected: every line
of a contiguous block has to match, while the gap between blocks may be any
number of lines. The sha256 identity above stays the content identity; the
fingerprints are only a matching structure.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

_COMMON_DEFINITION_SUFFIX = re.compile(
    r"^\s*(?:#{1,6}\s*)?"
    r"(?:subagent\s+permissions?|permission\s+notes?|agent\s+notes?|notes|token\s+budget)\b",
    re.IGNORECASE,
)

FINGERPRINT_MODULUS: Final[int] = (1 << 61) - 1
"""Mersenne prime that keeps every fingerprint inside 61 bits."""

LINE_BASE: Final[int] = 333331
"""Multiplier of the per-line rolling hash over UTF-8 bytes."""

PREFIX_BASE: Final[int] = 1000003
"""Multiplier of the polynomial prefix sum over line fingerprints."""

_FINGERPRINT_HEX_WIDTH: Final[int] = 16


def normalize_definition_body(text: str) -> str | None:
    """Strip runtime-added common suffixes before hashing a definition body."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    lines = normalized.split("\n")
    cut = len(lines)
    for index, line in enumerate(lines):
        if _COMMON_DEFINITION_SUFFIX.match(line):
            cut = index
            break
    body = "\n".join(lines[:cut]).rstrip()
    return body or None


def definition_hash(text: str) -> str | None:
    """Hash a normalized definition body without retaining its source text."""
    body = normalize_definition_body(text)
    if body is None:
        return None
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def line_fingerprint(line: str) -> int:
    """Return the 61-bit rolling hash of one line including its trailing newline.

    Args:
        line: The logical line with its trailing ``"\\n"`` already appended.

    Returns:
        The polynomial hash of the line's UTF-8 bytes modulo
        ``FINGERPRINT_MODULUS``.
    """
    value = 0
    for byte in line.encode("utf-8"):
        value = (value * LINE_BASE + byte) % FINGERPRINT_MODULUS
    return value


def fingerprint_range(prefix: Sequence[int], start: int, end: int) -> int:
    """Return the block fingerprint of the half-open line range ``[start, end)``.

    Args:
        prefix: Full prefix list whose first element is ``0`` (length = lines + 1).
        start: Zero-based first line of the range.
        end: Zero-based exclusive end of the range.

    Returns:
        The fingerprint every trace produces for exactly these lines.

    Raises:
        ValueError: When the range is empty, inverted, or beyond the list.
    """
    if start < 0 or end <= start or end > len(prefix) - 1:
        raise ValueError("fingerprint range must satisfy 0 <= start < end <= lines")
    return (prefix[end] - prefix[start] * pow(PREFIX_BASE, end - start, FINGERPRINT_MODULUS)) % (
        FINGERPRINT_MODULUS
    )


def body_fingerprints(text: str) -> tuple[str, ...] | None:
    """Return the per-line prefix fingerprints of one normalized definition body.

    Every logical line keeps a trailing newline (the last one too), so the
    number of fingerprints equals the number of lines and a range fingerprint
    is ``(prefix[j] - prefix[i] * BASE^(j-i)) mod M``.

    Args:
        text: Raw definition text; normalized with :func:`normalize_definition_body`.

    Returns:
        ``prefix[1..L]`` as 16-char lowercase hex strings, or ``None`` when the
        normalized body is empty.
    """
    body = normalize_definition_body(text)
    if body is None:
        return None
    fingerprints: list[str] = []
    accumulator = 0
    for line in body.split("\n"):
        accumulator = (
            accumulator * PREFIX_BASE + line_fingerprint(line + "\n")
        ) % FINGERPRINT_MODULUS
        fingerprints.append(format(accumulator, f"0{_FINGERPRINT_HEX_WIDTH}x"))
    return tuple(fingerprints)


def parse_fingerprints(value: object) -> tuple[int, ...] | None:
    """Return the integer prefix list stored by :func:`body_fingerprints`.

    Args:
        value: JSON-decoded storage value or an already-normalized tuple; a
            non-empty sequence of 16-char hex strings.

    Returns:
        The integers without the implicit leading ``0``, or ``None`` when the
        value is missing or malformed (legacy rows, corrupt writes).
    """
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or not value:
        return None
    parsed: list[int] = []
    for item in value:
        if not isinstance(item, str) or not item or len(item) > _FINGERPRINT_HEX_WIDTH:
            return None
        try:
            parsed.append(int(item, 16))
        except ValueError:
            return None
    return tuple(parsed)


@dataclass(frozen=True, slots=True)
class TemplateBlock:
    """One contiguous block of template lines frozen with a run member."""

    line_count: int
    fingerprint: int

    def to_json(self) -> dict[str, object]:
        """Return the JSON-safe projection persisted in run member snapshots."""
        return {"lineCount": self.line_count, "fingerprint": format(self.fingerprint, "016x")}

    @classmethod
    def from_json(cls, value: object) -> TemplateBlock | None:
        """Rebuild one block from its persisted projection, or ``None`` when malformed."""
        if not isinstance(value, dict):
            return None
        line_count = value.get("lineCount")
        fingerprint = value.get("fingerprint")
        if not isinstance(line_count, int) or isinstance(line_count, bool) or line_count <= 0:
            return None
        if not isinstance(fingerprint, str) or not 0 < len(fingerprint) <= _FINGERPRINT_HEX_WIDTH:
            return None
        try:
            digest = int(fingerprint, 16)
        except ValueError:
            return None
        return cls(line_count=line_count, fingerprint=digest)


def template_blocks_from_json(value: object) -> tuple[TemplateBlock, ...] | None:
    """Rebuild a frozen block list, or ``None`` when absent or malformed.

    Args:
        value: JSON-decoded ``blocks`` column or launch payload entry.

    Returns:
        The parsed blocks, or ``None`` for a missing, empty, or malformed list.
    """
    if not isinstance(value, list) or not value:
        return None
    blocks: list[TemplateBlock] = []
    for item in value:
        block = TemplateBlock.from_json(item)
        if block is None:
            return None
        blocks.append(block)
    return tuple(blocks)


def strip_definition_frontmatter(text: str) -> str:
    """Remove one leading YAML frontmatter block from a definition file.

    Skill and Agent definition files carry provider metadata before the body.
    The trace parser receives the already-extracted body, so target-side file
    reads must drop the same block before normalization or the two hashes can
    never agree. A file without a complete leading ``---`` block is returned
    unchanged rather than being truncated.
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if not normalized.startswith("---\n"):
        return text
    closing = normalized.find("\n---\n", 4)
    if closing != -1:
        return normalized[closing + len("\n---\n") :]
    if normalized.endswith("\n---"):
        return normalized[: -len("\n---")]
    return text


def definition_file_hash(text: str) -> str | None:
    """Hash the body of a definition file after frontmatter extraction."""
    return definition_hash(strip_definition_frontmatter(text))


def digest_revision(text: str) -> str | None:
    """Return the normalized ``digest:`` revision for one definition body."""
    digest = definition_hash(text)
    return None if digest is None else f"digest:{digest}"
