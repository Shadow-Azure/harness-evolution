"""Locate the definition file behind an agent target subdirectory.

An agent definition ships as one Markdown file in practice (a Claude Code
subagent is ``.claude/agents/<name>.md``), so the target ``subDir`` accepts
two forms: a directory that contains ``AGENT.md`` and a ``.md`` path that is
the definition itself. This module owns that distinction for validation,
content resolution, freeze, and patch confinement.
"""

from __future__ import annotations

from pathlib import PurePosixPath

DEFINITION_FILE_SUFFIX = ".md"
"""Suffix (compared case-insensitively) that marks the file form."""


def split_definition_file_path(sub_dir: str) -> tuple[str, str] | None:
    """Split a target subdirectory that names a Markdown definition file.

    Args:
        sub_dir: Repository-relative target path in POSIX form.

    Returns:
        ``(parent_dir, file_name)`` when the path ends in ``.md``
        (case-insensitive), so the definition is that file itself; ``None``
        when the path is the directory form and the caller must look up
        ``AGENT.md`` inside it.
    """
    path = PurePosixPath(sub_dir.strip())
    if path.suffix.lower() != DEFINITION_FILE_SUFFIX:
        return None
    return (path.parent.as_posix(), path.name)
