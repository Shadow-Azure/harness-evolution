"""Agent definition file paths: subDir form split, validation, and freeze (#125)."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.errors import AppError
from app.service.evolution.definition_path import split_definition_file_path
from app.service.evolution.target_definition import TargetDefinitions
from app.third_party_api.git.content import GitContentUnavailable

AGENT_FILE_BODY = "---\nname: explore\n---\n\n# Explore\n\nRead-only explorer.\n"
COMMIT = "a" * 40


class FakeCommitSource:
    """Serve canned definition bodies per (repo, sub_dir, ref, file_name)."""

    def __init__(self, files: dict[tuple[str, str, str, str], str]) -> None:
        """Bind the file table used by every read."""
        self._files = files
        self.calls: list[tuple[str, str, str, str]] = []

    async def read_file_at_commit(
        self,
        *,
        repo_url: str,
        sub_dir: str,
        ref: str,
        file_name: str,
    ) -> tuple[str, str]:
        """Return one canned body plus commit and record the read."""
        self.calls.append((repo_url, sub_dir, ref, file_name))
        body = self._files.get((repo_url, sub_dir, ref, file_name))
        if body is None:
            raise GitContentUnavailable("file_not_found")
        return body, COMMIT


def test_directory_form_is_not_split() -> None:
    """A plain directory path keeps the AGENT.md lookup convention."""
    assert split_definition_file_path("agents/explore") is None
    assert split_definition_file_path(".") is None


def test_file_form_splits_into_parent_and_file_name() -> None:
    """A .md path is the definition itself, split into parent plus name."""
    assert split_definition_file_path("agents/explore.md") == ("agents", "explore.md")
    assert split_definition_file_path("explore.md") == (".", "explore.md")
    assert split_definition_file_path("Agents/Explore.MD") == ("Agents", "Explore.MD")


async def test_freeze_reads_the_agent_file_form_directly(tmp_path: Path) -> None:
    """Freezing a file-form agent member reads that path, not AGENT.md."""
    source = FakeCommitSource({("repo", "agents", "v1", "explore.md"): AGENT_FILE_BODY})
    definitions = TargetDefinitions(source, tmp_path)  # type: ignore[arg-type]

    frozen = await definitions.freeze("ws", "agent", "repo", "agents/explore.md", "v1")

    assert frozen["path"] == "agents/explore.md"
    assert frozen["revision"].startswith("digest:")
    assert frozen["commit"] == COMMIT
    assert source.calls == [("repo", "agents", "v1", "explore.md")]


async def test_freeze_file_form_still_reports_a_missing_file(tmp_path: Path) -> None:
    """A missing file-form definition stays the stable file_not_found error."""
    source = FakeCommitSource({})
    definitions = TargetDefinitions(source, tmp_path)  # type: ignore[arg-type]

    with pytest.raises(AppError) as error:
        await definitions.freeze("ws", "agent", "repo", "agents/missing.md", "v1")

    assert error.value.details["reason"] == "file_not_found"
    assert source.calls == [("repo", "agents", "v1", "missing.md")]


async def test_freeze_directory_form_is_unchanged(tmp_path: Path) -> None:
    """Directory members keep the AGENT.md lookup with case fallback."""
    source = FakeCommitSource({("repo", "agents/reviewer", "v1", "AGENT.md"): "# R\n"})
    definitions = TargetDefinitions(source, tmp_path)  # type: ignore[arg-type]

    frozen = await definitions.freeze("ws", "agent", "repo", "agents/reviewer", "v1")

    assert frozen["path"] == "agents/reviewer/AGENT.md"
    assert source.calls == [("repo", "agents/reviewer", "v1", "AGENT.md")]
