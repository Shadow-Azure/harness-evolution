"""Resolve a selected target version into the normalized body-hash revision.

The wizard stores a tag (or a knowledge document revision) as the version a
human selected. Session association and cache keys need the *content* identity:
``sha256(normalize_definition_body(body))`` computed with the same normalizer the
trace parser uses. This module owns that resolution and its bounded cache.

For Skill and Agent templates the same content read also yields the ordered
block list cut at the configured separator lines; the blocks are frozen with
the run member snapshot so the matcher can align runtime injections whose
placeholder was replaced by arguments of unknown length.
"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable
from dataclasses import dataclass, replace
from typing import Literal, Protocol, runtime_checkable

from app.db.crud.evolution_targets import EvolutionTargetRecord
from app.errors import AppError, ErrorCode
from app.service.evolution.definition_path import split_definition_file_path
from app.service.evolution.template_blocks import TemplateStructure, split_template
from app.third_party_api.git.content import GitContentUnavailable
from app.utils.definition import (
    TemplateBlock,
    definition_file_hash,
    definition_hash,
    normalize_definition_body,
    strip_definition_frontmatter,
)

TargetObjectType = Literal["skill", "agent", "knowledge"]

DEFAULT_TEMPLATE_SEPARATOR = "$ARGUMENTS"
"""Placeholder Claude Code substitutes with the Skill invocation arguments."""

TARGET_FILE_NAMES: dict[str, tuple[str, ...]] = {
    "skill": ("SKILL.md",),
    "agent": ("AGENT.md", "agent.md"),
}
"""Repository-relative definition files; agent.md is accepted for mixed-case repos."""


DEFAULT_CACHE_SIZE = 256
"""Bounded in-process cache of resolved digests."""

DEFAULT_TIMEOUT_SECONDS = 20.0
"""Upper bound for one content read, independent of the git process timeout."""


@dataclass(frozen=True, slots=True)
class GitDefinitionRef:
    """Immutable original file used by one binding batch."""

    key: str
    commit: str
    path: str


@dataclass(frozen=True, slots=True)
class ResolvedTargetVersion:
    """The user-facing version and the body-hash revision derived from it.

    ``blocks`` is the template split into ordered blocks at the configured
    separator lines (``None`` when no content was read: prefixed inputs and
    knowledge targets). ``has_separator`` reports whether the template carried
    the placeholder; a member without it is matched by exact body hash.
    """

    target_version: str
    target_revision: str
    base_commit: str | None = None
    blocks: tuple[TemplateBlock, ...] | None = None
    has_separator: bool = False
    separator_edge: bool = False
    empty_blocks: int = 0


@runtime_checkable
class CommitContentSource(Protocol):
    async def read_file_at_commit(
        self, *, repo_url: str, sub_dir: str, ref: str, file_name: str
    ) -> tuple[str, str]:
        """Return a definition body and the exact Git commit read."""


class TargetContentSource(Protocol):
    """Read-only git content seam used for skill and agent definitions."""

    async def read_file(
        self,
        *,
        repo_url: str,
        sub_dir: str,
        ref: str,
        file_name: str,
    ) -> str:
        """Return one file body at ``ref`` or raise a classified failure."""


class KnowledgeContentSource(Protocol):
    """Read-only document seam used for bare knowledge revisions."""

    async def read_document(
        self,
        *,
        repo_url: str,
        sub_dir: str,
        revision: str,
    ) -> str | None:
        """Return the document body for one revision, or ``None`` when absent."""


class TargetVersionResolver(Protocol):
    """Resolve one selected version into its persisted revision identity."""

    async def resolve(
        self,
        *,
        object_type: str,
        repo_url: str,
        sub_dir: str,
        version: str,
    ) -> ResolvedTargetVersion:
        """Return the version and the body-hash revision for a target."""
        ...


async def resolve_target_members(
    resolver: TargetVersionResolver,
    version: str,
    config: EvolutionTargetRecord,
) -> tuple[ResolvedTargetVersion, ...]:
    """Resolve the shared version into one body-hash revision per member."""
    resolved: list[ResolvedTargetVersion] = []
    for member in config.member_objects:
        item = await resolver.resolve(
            object_type=member.object_type,
            repo_url=config.repo_url,
            sub_dir=member.sub_dir,
            version=version,
        )
        if item.base_commit is None and resolved and resolved[0].base_commit is not None:
            item = replace(item, base_commit=resolved[0].base_commit)
        resolved.append(item)
    return tuple(resolved)


def target_content_unresolved(
    *,
    object_type: str,
    reason: str,
) -> AppError:
    """Return the stable 422 for target content that cannot be read as-is."""
    return AppError(
        status_code=422,
        code=ErrorCode.TARGET_CONTENT_UNRESOLVED,
        message="target content could not be resolved to a body hash",
        details={"targetType": object_type, "reason": reason},
    )


def prefixed_revision(value: str) -> bool:
    """Return whether a value already carries a normalized revision prefix."""
    return value.startswith(("tag:", "digest:", "provider:"))


def _unsafe_ref(value: str) -> bool:
    """Reject a git ref that could be parsed as an option or spans lines."""
    return value.startswith("-") or any(
        character.isspace() or ord(character) < 0x20 for character in value
    )


class TargetContentResolver:
    """Resolve skill/agent/knowledge targets through cached content reads."""

    def __init__(
        self,
        content: TargetContentSource | CommitContentSource,
        *,
        knowledge: KnowledgeContentSource | None = None,
        cache_size: int = DEFAULT_CACHE_SIZE,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        separator: str = DEFAULT_TEMPLATE_SEPARATOR,
    ) -> None:
        """Bind the content seams, cache bound, read timeout, and template separator."""
        if cache_size < 0:
            raise ValueError("cache_size cannot be negative")
        if not separator:
            raise ValueError("separator must not be empty")
        self._content = content
        self._knowledge = knowledge
        self._cache_size = cache_size
        self._timeout_seconds = timeout_seconds
        self._separator = separator
        self._cache: OrderedDict[tuple[str, str, str, str], ResolvedTargetVersion] = OrderedDict()

    async def resolve(
        self,
        *,
        object_type: str,
        repo_url: str,
        sub_dir: str,
        version: str,
    ) -> ResolvedTargetVersion:
        """Resolve one target version, using content only for bare versions.

        A value already carrying ``tag:`` / ``digest:`` / ``provider:`` keeps
        its documented revision semantics and is never re-read. Bare skill and
        agent tags are content sources; a bare knowledge revision is read
        through the configured document seam.
        """
        value = version.strip()
        if not value:
            raise AppError(
                status_code=422,
                code=ErrorCode.VALIDATION_INVALID,
                message="target version is required",
            )
        if prefixed_revision(value):
            return ResolvedTargetVersion(value, value)
        key = (object_type, repo_url, sub_dir, value)
        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            return cached
        resolved = await self._resolve_content(
            object_type=object_type,
            repo_url=repo_url,
            sub_dir=sub_dir,
            version=value,
        )
        self._remember(key, resolved)
        return resolved

    async def _resolve_content(
        self,
        *,
        object_type: str,
        repo_url: str,
        sub_dir: str,
        version: str,
    ) -> ResolvedTargetVersion:
        """Read the configured content and derive its normalized digest."""
        if object_type == "knowledge":
            if self._knowledge is None:
                raise target_content_unresolved(
                    object_type=object_type,
                    reason="knowledge_content_source_unavailable",
                )
            content = await self._bounded(
                self._knowledge.read_document(
                    repo_url=repo_url,
                    sub_dir=sub_dir,
                    revision=version,
                ),
                object_type=object_type,
            )
            if content is None:
                raise target_content_unresolved(
                    object_type=object_type,
                    reason="content_not_found",
                )
            digest = definition_hash(content)
            if digest is None:
                raise target_content_unresolved(
                    object_type=object_type,
                    reason="empty_definition_body",
                )
            return ResolvedTargetVersion(version, f"digest:{digest}")

        # An agent subDir may name the definition file itself; the file form
        # reads that path directly instead of AGENT.md inside a directory.
        file_pair = split_definition_file_path(sub_dir) if object_type == "agent" else None
        file_names: tuple[str, ...] | None
        if file_pair is not None:
            sub_dir, single_file = file_pair
            file_names = (single_file,)
        else:
            file_names = TARGET_FILE_NAMES.get(object_type)
        if not file_names:
            raise target_content_unresolved(
                object_type=object_type,
                reason="unsupported_object_type",
            )
        if _unsafe_ref(version):
            raise target_content_unresolved(
                object_type=object_type,
                reason="ref_invalid",
            )
        file_content: str | None = None
        base_commit = None
        for file_name in file_names:
            try:
                if isinstance(self._content, CommitContentSource):
                    file_content, base_commit = await self._bounded(
                        self._content.read_file_at_commit(
                            repo_url=repo_url, sub_dir=sub_dir, ref=version, file_name=file_name
                        ),
                        object_type=object_type,
                    )
                else:
                    file_content = await self._bounded(
                        self._content.read_file(
                            repo_url=repo_url,
                            sub_dir=sub_dir,
                            ref=version,
                            file_name=file_name,
                        ),
                        object_type=object_type,
                    )
                break
            except AppError as error:
                # Only try the next casing for a genuinely missing file.
                if (
                    len(file_names) > 1
                    and file_name != file_names[-1]
                    and error.details.get("reason") == "file_not_found"
                ):
                    continue
                raise
        if file_content is None:
            raise target_content_unresolved(
                object_type=object_type,
                reason="content_not_found",
            )
        # Skill/Agent files carry YAML frontmatter that the trace never sees.
        digest = definition_file_hash(file_content)
        if digest is None:
            raise target_content_unresolved(
                object_type=object_type,
                reason="empty_definition_body",
            )
        structure = self._template_structure(file_content)
        return ResolvedTargetVersion(
            version,
            f"digest:{digest}",
            base_commit,
            blocks=structure.blocks if structure is not None else None,
            has_separator=structure.has_separator if structure is not None else False,
            separator_edge=structure.edge if structure is not None else False,
            empty_blocks=structure.empty_blocks if structure is not None else 0,
        )

    def _template_structure(self, file_content: str) -> TemplateStructure | None:
        """Split one definition file into ordered blocks at separator lines.

        Args:
            file_content: Raw ``SKILL.md`` / ``AGENT.md`` content with frontmatter.

        Returns:
            The block structure of the normalized body, or ``None`` when the
            normalized body is empty (the caller reports that as an error).
        """
        body = normalize_definition_body(strip_definition_frontmatter(file_content))
        if body is None:
            return None
        return split_template(body, self._separator)

    async def _bounded[T](
        self,
        operation: Awaitable[T],
        *,
        object_type: str,
    ) -> T:
        """Await one content read under a timeout and stable failure mapping."""
        try:
            return await asyncio.wait_for(operation, timeout=self._timeout_seconds)
        except TimeoutError:
            raise target_content_unresolved(
                object_type=object_type,
                reason="content_timeout",
            ) from None
        except AppError:
            raise
        except GitContentUnavailable as error:
            raise target_content_unresolved(
                object_type=object_type,
                reason=error.reason,
            ) from None
        except (OSError, RuntimeError):
            raise target_content_unresolved(
                object_type=object_type,
                reason="content_unavailable",
            ) from None
        except Exception:
            raise target_content_unresolved(
                object_type=object_type,
                reason="content_read_failed",
            ) from None

    def _remember(
        self,
        key: tuple[str, str, str, str],
        resolved: ResolvedTargetVersion,
    ) -> None:
        """Store one successful resolution inside the bounded cache."""
        if self._cache_size == 0:
            return
        self._cache[key] = resolved
        self._cache.move_to_end(key)
        while len(self._cache) > self._cache_size:
            self._cache.popitem(last=False)

    def clear_cache(self) -> None:
        """Drop every cached resolution; used by tests and configuration changes."""
        self._cache.clear()


def resolve_legacy_target_version(value: str) -> ResolvedTargetVersion:
    """Resolve a prefixed digest/tag/provider value without a content read.

    Historical runs and tests that predate the content resolver keep their
    stored identity: a prefixed value is used as-is, and a bare value is treated
    as a git tag revision. New launches must call
    :class:`TargetContentResolver` instead so skill/agent tags become body hashes.
    """
    normalized = value.strip()
    if prefixed_revision(normalized):
        return ResolvedTargetVersion(normalized, normalized)
    return ResolvedTargetVersion(normalized, f"tag:{normalized}")
