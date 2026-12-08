"""Real local-git contracts for preparation, candidate, accept, and reject."""

from __future__ import annotations

import asyncio
import os
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.config import Settings
from app.db.models.evolution import EvolutionRunRecord
from app.main import create_app
from app.service.evolution.git_candidate import (
    CandidateTrace,
    build_accepted_message,
    build_candidate_message,
)
from app.service.evolution.patch_source import PatchBundle
from app.third_party_api.git.workspace import (
    GitOperationError,
    GitProcessResult,
    GitWorkspaceManager,
    Patch,
    _is_scratch_status_line,
    _run_process,
    candidate_local_branch,
    retry_push,
)

NOW = datetime(2026, 10, 28, 9, 30, tzinfo=UTC)


def _git(cwd: Path, *args: str) -> str:
    """Run one deterministic local git command and return stdout."""
    result = subprocess.run(
        ("git", *args),
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


@pytest.fixture
def remote_repo(tmp_path: Path) -> tuple[Path, Path, str]:
    """Create a bare remote with a tagged target directory and one commit."""
    bare = tmp_path / "remote.git"
    seed = tmp_path / "seed"
    _git(tmp_path, "init", "--bare", str(bare))
    _git(tmp_path, "clone", str(bare), str(seed))
    _git(seed, "config", "user.name", "Test User")
    _git(seed, "config", "user.email", "test@example.invalid")
    target = seed / "skills" / "deep-research"
    target.mkdir(parents=True)
    (target / "SKILL.md").write_text("# Deep Research\n", encoding="utf-8")
    agent_file = seed / "agents" / "explore.md"
    agent_file.parent.mkdir(parents=True)
    agent_file.write_text("# Explore\n", encoding="utf-8")
    _git(seed, "add", ".")
    _git(seed, "commit", "-m", "initial target")
    _git(seed, "tag", "v2.0.0")
    _git(seed, "push", "origin", "HEAD:refs/heads/main", "--tags")
    return bare, seed, _git(seed, "rev-parse", "HEAD")


def _run(repo_url: str, base_commit: str) -> EvolutionRunRecord:
    """Build one run snapshot for real local git operations."""
    return EvolutionRunRecord(
        id="run-m5-09",
        title="deep-research evolution",
        mode="full",
        engine_key="full",
        eval_config={"gateway": "fake"},
        target_config_id="target-m5-09",
        target_type="skill",
        target_name="deep-research",
        target_version="v2.0.0",
        repo_url=repo_url,
        sub_dir="skills/deep-research",
        repo_path=None,
        base_ref="v2.0.0",
        base_commit=base_commit,
        branch_name=None,
        workspace_path=None,
        remote_name="origin",
        push_status="pending",
        pushed_at=None,
        push_error=None,
        window_from=None,
        window_to=None,
        models=[],
        status="preparing",
        blocked_stage=None,
        retry_attempts=0,
        next_retry_at=None,
        eval_status="pending",
        error_stage=None,
        error_message=None,
        error_at=None,
        progress_unit=0,
        stats={},
        created_by=None,
        created_at=NOW,
        finished_at=None,
    )


@dataclass(frozen=True, slots=True)
class _StubBundle:
    """Minimal structural bundle for seam-validation tests."""

    files: tuple[Patch, ...]
    sha256: str


def _bundle_message(run_id: str, patch_hash: str, subject: str = "candidate") -> str:
    """Build a minimal message carrying the two candidate trailers."""
    return f"{subject}\n\nHarness-Run-Id: {run_id}\nHarness-Patch-Hash: sha256:{patch_hash}"


async def test_prepare_creates_isolated_workspace_and_run_branch(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
) -> None:
    """Preparation clones the tagged commit and creates a clean run branch."""
    bare, _seed, base_commit = remote_repo
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )

    prepared = await manager.prepare(_run(str(bare), base_commit))

    assert prepared.base_commit == base_commit
    assert prepared.branch == "evo/20261028-run-m5-09"
    assert prepared.path == tmp_path / "workspaces" / "run-m5-09"
    assert prepared.repo_path.parent == tmp_path / "repos" / "target-m5-09"
    assert prepared.cache_hit is False
    assert prepared.clone_seconds >= 0
    assert prepared.path.is_dir()
    assert (prepared.path / "skills" / "deep-research" / "SKILL.md").is_file()
    assert _git(prepared.path, "status", "--porcelain") == ""
    assert _git(prepared.path, "rev-parse", "HEAD") == base_commit
    assert _git(prepared.path, "branch", "--show-current") == prepared.branch


async def test_result_commit_is_empty_pushed_and_reused(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
) -> None:
    """A no-acceptance result commit changes no file and is reused on retry."""
    bare, _seed, base_commit = remote_repo
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )
    prepared = await manager.prepare(_run(str(bare), base_commit))
    message = (
        "evolve(deep-research@v2.0.0): 记录无接纳轮次的终评结论\n\n"
        "Harness-Run-Id: run-m5-09\n"
        "Harness-Verdict: no-acceptance (verdict=false, 0.0 vs 0.0)"
    )

    commit = await manager.ensure_result_commit(
        prepared,
        run_id="run-m5-09",
        message=message,
    )

    assert commit != base_commit
    assert _git(prepared.path, "rev-parse", "HEAD") == commit
    assert _git(prepared.path, "diff", "--name-only", base_commit, commit) == ""
    assert _git(bare, "rev-parse", f"refs/heads/{prepared.branch}") == commit

    replayed = await manager.ensure_result_commit(
        prepared,
        run_id="run-m5-09",
        message="a different message must not create another commit",
    )

    assert replayed == commit
    assert _git(prepared.path, "rev-parse", "HEAD") == commit


async def test_prepare_accepts_agent_definition_file_subdirectory(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
) -> None:
    """An agent subDir naming the .md definition file passes the blob check."""
    bare, _seed, base_commit = remote_repo
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )

    prepared = await manager.prepare(
        replace(_run(str(bare), base_commit), sub_dir="agents/explore.md")
    )

    assert (prepared.path / "agents" / "explore.md").is_file()
    assert _git(prepared.path, "status", "--porcelain") == ""


async def test_prepare_rejects_missing_ref_and_subdirectory(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
) -> None:
    """Invalid refs and target directories fail before any run branch exists."""
    bare, _seed, base_commit = remote_repo
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )

    with pytest.raises(GitOperationError, match="reference"):
        await manager.prepare(
            replace(_run(str(bare), base_commit), target_version="missing-tag"),
        )

    with pytest.raises(GitOperationError, match="subdirectory"):
        await manager.prepare(
            replace(_run(str(bare), base_commit), sub_dir="skills/missing"),
        )


async def test_prepare_sanitizes_clone_and_workspace_copy_failures(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
) -> None:
    """Clone/copy failures expose safe stages and leave no partial workspace."""
    bare, _seed, base_commit = remote_repo

    class FailingRunner:
        def __init__(self, marker: str) -> None:
            self.marker = marker

        async def __call__(
            self,
            argv: tuple[str, ...],
            cwd: Path | None,
        ) -> GitProcessResult:
            if self.marker in argv:
                return GitProcessResult(
                    returncode=128,
                    stdout="",
                    stderr=f"fatal: token=secret in {self.marker}",
                )
            return await self._real(argv, cwd)

        async def _real(
            self,
            argv: tuple[str, ...],
            cwd: Path | None,
        ) -> GitProcessResult:
            from app.third_party_api.git.workspace import _run_process

            return await _run_process(argv, cwd)

    clone_manager = GitWorkspaceManager(
        repos_root=tmp_path / "clone-repos",
        workspaces_root=tmp_path / "clone-workspaces",
        runner=FailingRunner("fetch"),
    )
    with pytest.raises(GitOperationError, match="target reference fetch failed") as clone_error:
        await clone_manager.prepare(_run(str(bare), base_commit))
    assert "secret" not in str(clone_error.value)
    assert not list((tmp_path / "clone-repos" / "target-m5-09").glob("*"))

    copy_manager = GitWorkspaceManager(
        repos_root=tmp_path / "copy-repos",
        workspaces_root=tmp_path / "copy-workspaces",
        runner=FailingRunner("--no-checkout"),
    )
    with pytest.raises(GitOperationError, match="workspace clone failed"):
        await copy_manager.prepare(_run(str(bare), base_commit))
    assert not (tmp_path / "copy-workspaces" / "run-m5-09").exists()


async def test_resume_prepares_original_baseline_after_branch_moves(
    tmp_path: Path, remote_repo: tuple[Path, Path, str]
) -> None:
    """The checkout uses the commit frozen alongside the target definition digest."""
    bare, seed, initial = remote_repo
    (seed / "skills/deep-research/SKILL.md").write_text("# Changed", encoding="utf-8")
    _git(seed, "commit", "-am", "branch moved while paused")
    _git(seed, "push", "origin", "HEAD:refs/heads/main")
    run = replace(_run(str(bare), initial), target_version="main", resumed_at=NOW)
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos", workspaces_root=tmp_path / "workspaces", push_enabled=False
    )
    workspace = await manager.prepare(run)
    assert workspace.base_commit == initial
    assert _git(workspace.path, "rev-parse", "HEAD") == initial


async def test_replaying_an_unacknowledged_local_commit_keeps_the_candidate_branch(
    tmp_path: Path, remote_repo: tuple[Path, Path, str]
) -> None:
    from app.third_party_api.git.workspace import _run_process

    bare, _, initial = remote_repo
    fork = tmp_path / "fork.git"
    _git(tmp_path, "clone", "--bare", str(bare), str(fork))
    commits: list[tuple[str, ...]] = []

    async def record(argv: tuple[str, ...], cwd: Path | None) -> GitProcessResult:
        if "commit" in argv and "-m" in argv:
            commits.append(argv)
        return await _run_process(argv, cwd)

    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
        push_enabled=True,
        runner=record,
    )
    run = _run(str(bare), initial)
    prepared = replace(await manager.prepare(run), push_url=str(fork))
    patch = Patch("sample.md", ("retry fixture",))
    trace = CandidateTrace("cluster", "candidate", (), (), "evidence")
    message = build_candidate_message(
        run, round_seq=1, trace=trace, patch_sha256=patch.sha256, created_at=NOW, web_base_url=None
    )
    ref = f"evo-candidate/{prepared.branch.removeprefix('evo/')}-r1"
    candidate = await manager.create_candidate(
        prepared, run_branch=prepared.branch, candidate_ref=ref, patch=patch, message=message
    )
    replay = await manager.create_candidate(
        prepared, run_branch=prepared.branch, candidate_ref=ref, patch=patch, message=message
    )
    assert replay.commit == candidate.commit
    assert len(commits) == 1
    assert replay.push_url == str(fork)
    await manager.push_candidate(replay, expected_remote_commit=None)
    assert _git(fork, "rev-parse", f"refs/heads/{ref}") == candidate.commit
    assert _git(bare, "tag", "--list", ref) == ""


async def test_create_candidate_bundle_commits_stageable_files_and_reuses_the_commit(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
) -> None:
    """A bundle commits every stageable file and replays from the same inputs."""
    bare, _seed, base_commit = remote_repo
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
        push_enabled=False,
    )
    run = _run(str(bare), base_commit)
    prepared = await manager.prepare(run)
    bundle = PatchBundle(
        files=(
            Patch(file="skills/deep-research/a.md", lines=("alpha",), overwrite=True),
            Patch(file="skills/deep-research/b.md", lines=("beta",), overwrite=True),
        ),
        note="two files",
    )
    trace = CandidateTrace("cluster-1", "检索索引读取失败", ("probe-1",), ("case-1",), "分析")
    message = build_candidate_message(
        run,
        round_seq=1,
        trace=trace,
        patch_sha256=bundle.sha256,
        created_at=NOW,
        web_base_url=None,
    )
    ref = f"evo-candidate/{prepared.branch.removeprefix('evo/')}-r1"

    candidate = await manager.create_candidate_bundle(
        prepared,
        run_branch=prepared.branch,
        candidate_ref=ref,
        bundle=bundle,
        message=message,
    )

    committed = set(
        _git(prepared.path, "ls-tree", "-r", "--name-only", candidate.commit).splitlines()
    )
    assert {
        "skills/deep-research/a.md",
        "skills/deep-research/b.md",
    } <= committed
    assert "skills/deep-research/a.md" in candidate.unified_diff
    assert "skills/deep-research/b.md" in candidate.unified_diff
    assert f"Harness-Patch-Hash: sha256:{bundle.sha256}" in (
        await manager._commit_message(prepared.path, candidate.commit)
    )
    assert (prepared.path / "skills" / "deep-research" / "a.md").read_text(
        encoding="utf-8"
    ) == "alpha\n"

    replay = await manager.create_candidate_bundle(
        prepared,
        run_branch=prepared.branch,
        candidate_ref=ref,
        bundle=bundle,
        message=message,
    )

    assert replay.commit == candidate.commit
    assert replay.unified_diff == candidate.unified_diff


@pytest.mark.parametrize(
    ("file", "allow_protected", "message"),
    [
        (".harness-evolution/edits.json5", False, "outside the agent edit scope"),
        (".harness-evolution/edits.json5", True, None),
        (".git/config", False, "never stageable"),
        (".git/config", True, "never stageable"),
    ],
)
def test_candidate_bundle_protected_paths_are_never_silently_dropped(
    file: str,
    allow_protected: bool,
    message: str | None,
) -> None:
    """A requested protected file either stays legacy-allowed or fails loudly."""
    bundle = PatchBundle(files=(Patch(file=file, lines=("x",)),), note="protected")

    if message is None:
        selected = GitWorkspaceManager._stageable_files(
            bundle,
            allow_protected_paths=allow_protected,
        )
        assert [patch.file for patch in selected] == [file]
        return
    with pytest.raises(GitOperationError, match=message) as rejected:
        GitWorkspaceManager._stageable_files(
            bundle,
            allow_protected_paths=allow_protected,
        )
    assert file in str(rejected.value)


@pytest.mark.parametrize(
    ("file", "message"),
    [
        ("../escape.md", "unsafe"),
        ("/absolute.md", "canonical"),
        ("C:/escape.md", "drive prefix"),
        ("a\\b.md", "POSIX"),
        ("a\x00b.md", "NUL"),
        ("./a.md", "canonical"),
        ("a//b.md", "canonical"),
        (" a.md", "whitespace"),
        (".GIT/config", "never stageable"),
    ],
)
def test_candidate_bundle_paths_are_validated_before_staging(
    file: str,
    message: str,
) -> None:
    """Bundle paths use the same canonical POSIX and protected-path rules."""
    bundle = PatchBundle(files=(Patch(file=file, lines=("x",)),), note="unsafe")

    with pytest.raises(GitOperationError, match=message):
        GitWorkspaceManager._stageable_files(bundle, allow_protected_paths=False)


async def test_legacy_create_candidate_still_rejects_git_paths(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
) -> None:
    """The single-patch legacy path may stage .harness-evolution but never .git."""
    bare, _seed, base_commit = remote_repo
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )
    run = _run(str(bare), base_commit)
    prepared = await manager.prepare(run)
    patch = Patch(file=".git/config", lines=("evil",), overwrite=True)
    message = build_candidate_message(
        run,
        round_seq=1,
        trace=CandidateTrace("cluster-1", "检索索引读取失败", ("probe-1",), ("case-1",), "分析"),
        patch_sha256=patch.sha256,
        created_at=NOW,
        web_base_url=None,
    )

    with pytest.raises(GitOperationError, match="never stageable"):
        await manager.create_candidate(
            prepared,
            run_branch=prepared.branch,
            candidate_ref=f"evo-candidate/{prepared.branch.removeprefix('evo/')}-r1",
            patch=patch,
            message=message,
        )


async def test_create_candidate_still_commits_the_legacy_harness_evolution_patch(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
) -> None:
    """The single-patch path preserves the placeholder's protected document."""
    bare, _seed, base_commit = remote_repo
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )
    run = _run(str(bare), base_commit)
    prepared = await manager.prepare(run)
    patch = Patch(
        file=".harness-evolution/candidate-r1.md",
        lines=("placeholder candidate",),
        overwrite=True,
    )
    message = build_candidate_message(
        run,
        round_seq=1,
        trace=CandidateTrace("cluster-1", "检索索引读取失败", ("probe-1",), ("case-1",), "分析"),
        patch_sha256=patch.sha256,
        created_at=NOW,
        web_base_url=None,
    )

    candidate = await manager.create_candidate(
        prepared,
        run_branch=prepared.branch,
        candidate_ref=f"evo-candidate/{prepared.branch.removeprefix('evo/')}-r1",
        patch=patch,
        message=message,
    )

    committed = set(
        _git(prepared.path, "ls-tree", "-r", "--name-only", candidate.commit).splitlines()
    )
    assert ".harness-evolution/candidate-r1.md" in committed
    assert ".harness-evolution/candidate-r1.md" in candidate.unified_diff


@pytest.mark.parametrize(
    ("line", "ignored"),
    [
        ("?? .harness-evolution/edits.json5", True),
        (" M .harness-evolution/candidate-r1.md", True),
        ("R  .harness-evolution/a.md -> .harness-evolution/b.md", True),
        ("R  .harness-evolution/a.md -> docs/a.md", False),
        ('?? ".harness-evolution/with space.json5"', False),
        (" M skills/deep-research/SKILL.md", False),
        ("?? .git/config", False),
    ],
)
def test_only_scratch_status_lines_are_ignored(line: str, ignored: bool) -> None:
    """Only porcelain entries confined to the agent scratch are ignored."""
    assert _is_scratch_status_line(line) is ignored


async def test_untracked_harness_evolution_scratch_does_not_block_a_candidate(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
) -> None:
    """An untracked edits.json5 under the agent scratch is not a dirty workspace."""
    bare, _seed, base_commit = remote_repo
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )
    run = _run(str(bare), base_commit)
    prepared = await manager.prepare(run)
    scratch = prepared.path / ".harness-evolution" / "edits.json5"
    scratch.parent.mkdir(parents=True)
    scratch.write_text('{"summary": "x", "edits": []}\n', encoding="utf-8")
    patch = Patch(
        file="skills/deep-research/scratch-safe.md",
        lines=("safe",),
        overwrite=True,
    )
    message = build_candidate_message(
        run,
        round_seq=1,
        trace=CandidateTrace("cluster-1", "检索索引读取失败", ("probe-1",), ("case-1",), "分析"),
        patch_sha256=patch.sha256,
        created_at=NOW,
        web_base_url=None,
    )

    candidate = await manager.create_candidate(
        prepared,
        run_branch=prepared.branch,
        candidate_ref=f"evo-candidate/{prepared.branch.removeprefix('evo/')}-r1",
        patch=patch,
        message=message,
    )

    committed = set(
        _git(prepared.path, "ls-tree", "-r", "--name-only", candidate.commit).splitlines()
    )
    assert "skills/deep-research/scratch-safe.md" in committed
    assert ".harness-evolution/edits.json5" not in committed


async def test_modified_tracked_file_still_blocks_a_candidate(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
) -> None:
    """Ignoring the scratch directory does not relax the tracked-file check."""
    bare, _seed, base_commit = remote_repo
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )
    run = _run(str(bare), base_commit)
    prepared = await manager.prepare(run)
    tracked = prepared.path / "skills" / "deep-research" / "SKILL.md"
    tracked.write_text("# Deep Research\nedited\n", encoding="utf-8")
    patch = Patch(file="skills/deep-research/blocked.md", lines=("blocked",), overwrite=True)
    message = build_candidate_message(
        run,
        round_seq=1,
        trace=CandidateTrace("cluster-1", "检索索引读取失败", ("probe-1",), ("case-1",), "分析"),
        patch_sha256=patch.sha256,
        created_at=NOW,
        web_base_url=None,
    )

    with pytest.raises(GitOperationError, match="workspace is not clean"):
        await manager.create_candidate(
            prepared,
            run_branch=prepared.branch,
            candidate_ref=f"evo-candidate/{prepared.branch.removeprefix('evo/')}-r1",
            patch=patch,
            message=message,
        )


async def test_candidate_accept_amends_ffs_run_branch_and_removes_candidate(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
) -> None:
    """Accepted work updates candidate and run refs without rewriting run history."""
    bare, _seed, base_commit = remote_repo
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )
    run = _run(str(bare), base_commit)
    prepared = await manager.prepare(run)
    trace = CandidateTrace(
        cluster_id="cluster-1",
        cluster_title="检索索引读取失败",
        probes=("probe-1",),
        bad_cases=("case-1",),
        analysis="读取快照前缺少字段校验。",
    )
    candidate_message = build_candidate_message(
        run,
        round_seq=1,
        trace=trace,
        patch_sha256="a" * 64,
        created_at=NOW,
        web_base_url="https://harness.example",
    )
    assert "https://harness.example/evolution/runs/run-m5-09?step=iteration" in candidate_message
    assert "https://harness.example/evolution/runs/run-m5-09?step=clusters&cluster=cluster-1" in (
        candidate_message
    )

    candidate = await manager.create_candidate(
        prepared,
        run_branch=prepared.branch,
        candidate_ref=f"evo-candidate/{prepared.branch.removeprefix('evo/')}-r1",
        patch=Patch(
            file="skills/deep-research/EVOLUTION.md",
            lines=("placeholder candidate",),
        ),
        message=candidate_message,
    )
    await manager.push_candidate(candidate, expected_remote_commit=None)
    remote_candidate = _git(bare, "rev-parse", f"refs/heads/{candidate.ref}")
    assert remote_candidate == candidate.commit

    accepted_message = build_accepted_message(
        run,
        round_seq=1,
        trace=trace,
        patch_sha256="a" * 64,
        created_at=NOW,
        evaluated_commit=candidate.commit,
        current_score=80.0,
        candidate_score=85.0,
        reason="候选分 85.0 高于基线 80.0（+5.0），按 external-verdict 规则接纳",
        web_base_url="https://harness.example",
    )
    replay_manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )
    final = await replay_manager.accept_candidate(
        candidate,
        run_branch=prepared.branch,
        message=accepted_message,
    )

    assert final.commit != candidate.commit
    assert _git(bare, "rev-parse", prepared.branch) == final.commit
    run_branch_log = _git(bare, "log", "--format=%s", prepared.branch)
    assert "修复检索索引读取失败" in run_branch_log
    remote_candidate_after = subprocess.run(
        ("git", "ls-remote", "--heads", str(bare), f"refs/heads/{candidate.ref}"),
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert remote_candidate_after == ""


async def test_accept_is_replayable_after_transient_candidate_push_failure(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed amended-candidate push can resume without re-amending from stale state."""
    bare, _seed, base_commit = remote_repo
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )
    run = _run(str(bare), base_commit)
    prepared = await manager.prepare(run)
    trace = CandidateTrace("cluster-1", "检索索引读取失败", ("probe-1",), ("case-1",), "分析")
    candidate = await manager.create_candidate(
        prepared,
        run_branch=prepared.branch,
        candidate_ref=f"evo-candidate/{prepared.branch.removeprefix('evo/')}-r1",
        patch=Patch(file="skills/deep-research/EVOLUTION.md", lines=("candidate",)),
        message=build_candidate_message(
            run,
            round_seq=1,
            trace=trace,
            patch_sha256="a" * 64,
            created_at=NOW,
            web_base_url=None,
        ),
    )
    await manager.push_candidate(candidate, expected_remote_commit=None)
    accepted_message = build_accepted_message(
        run,
        round_seq=1,
        trace=trace,
        patch_sha256="a" * 64,
        created_at=NOW,
        evaluated_commit=candidate.commit,
        current_score=80.0,
        candidate_score=85.0,
        reason="accepted",
        web_base_url=None,
    )
    original_push = manager._push_checked
    candidate_push_count = 0

    async def fail_first_candidate_push(cwd: Path, argv: tuple[str, ...]) -> None:
        nonlocal candidate_push_count
        if any(f"refs/heads/{candidate.ref}" in argument for argument in argv):
            candidate_push_count += 1
            if candidate_push_count == 1:
                raise GitOperationError("candidate push timed out", stage="push", retryable=True)
        await original_push(cwd, argv)

    monkeypatch.setattr(manager, "_push_checked", fail_first_candidate_push)
    with pytest.raises(GitOperationError, match="candidate push timed out"):
        await manager.accept_candidate(
            candidate,
            run_branch=prepared.branch,
            message=accepted_message,
        )

    replay_manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )
    final = await replay_manager.accept_candidate(
        candidate,
        run_branch=prepared.branch,
        message=accepted_message,
    )

    assert final.commit != candidate.commit
    assert _git(bare, "rev-parse", prepared.branch) == final.commit
    assert _git(prepared.path, "rev-parse", "HEAD") == final.commit


async def test_accept_is_replayable_after_run_branch_push_failure(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed run-branch publication resumes from the already amended candidate."""
    bare, _seed, base_commit = remote_repo
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )
    run = _run(str(bare), base_commit)
    prepared = await manager.prepare(run)
    trace = CandidateTrace("cluster-1", "检索索引读取失败", ("probe-1",), ("case-1",), "分析")
    candidate = await manager.create_candidate(
        prepared,
        run_branch=prepared.branch,
        candidate_ref=f"evo-candidate/{prepared.branch.removeprefix('evo/')}-r1",
        patch=Patch(file="skills/deep-research/EVOLUTION.md", lines=("candidate",)),
        message=build_candidate_message(
            run,
            round_seq=1,
            trace=trace,
            patch_sha256="a" * 64,
            created_at=NOW,
            web_base_url=None,
        ),
    )
    await manager.push_candidate(candidate, expected_remote_commit=None)
    accepted_message = build_accepted_message(
        run,
        round_seq=1,
        trace=trace,
        patch_sha256="a" * 64,
        created_at=NOW,
        evaluated_commit=candidate.commit,
        current_score=80.0,
        candidate_score=85.0,
        reason="accepted",
        web_base_url=None,
    )
    original_push_run = manager._push_run_branch
    run_push_count = 0

    async def fail_first_run_push(*_args: object, **_kwargs: object) -> None:
        nonlocal run_push_count
        run_push_count += 1
        if run_push_count == 1:
            raise GitOperationError("run push timed out", stage="push", retryable=True)
        await original_push_run(*_args, **_kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(manager, "_push_run_branch", fail_first_run_push)
    with pytest.raises(GitOperationError, match="run push timed out"):
        await manager.accept_candidate(
            candidate,
            run_branch=prepared.branch,
            message=accepted_message,
        )

    final = await manager.accept_candidate(
        candidate,
        run_branch=prepared.branch,
        message=accepted_message,
    )

    assert _git(bare, "rev-parse", prepared.branch) == final.commit


async def test_accept_cleanup_failures_are_non_blocking_with_warnings(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Remote and local candidate cleanup failures never turn a published accept into blocked."""
    bare, _seed, base_commit = remote_repo
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )
    run = _run(str(bare), base_commit)
    prepared = await manager.prepare(run)
    trace = CandidateTrace("cluster-1", "检索索引读取失败", ("probe-1",), ("case-1",), "分析")
    candidate = await manager.create_candidate(
        prepared,
        run_branch=prepared.branch,
        candidate_ref=f"evo-candidate/{prepared.branch.removeprefix('evo/')}-r1",
        patch=Patch(file="skills/deep-research/EVOLUTION.md", lines=("candidate",)),
        message=build_candidate_message(
            run,
            round_seq=1,
            trace=trace,
            patch_sha256="a" * 64,
            created_at=NOW,
            web_base_url=None,
        ),
    )
    await manager.push_candidate(candidate, expected_remote_commit=None)
    accepted_message = build_accepted_message(
        run,
        round_seq=1,
        trace=trace,
        patch_sha256="a" * 64,
        created_at=NOW,
        evaluated_commit=candidate.commit,
        current_score=80.0,
        candidate_score=85.0,
        reason="accepted",
        web_base_url=None,
    )

    async def fail_delete(*_args: object, **_kwargs: object) -> None:
        raise GitOperationError("delete denied", stage="push")

    monkeypatch.setattr(manager, "_delete_candidate_ref", fail_delete)
    remote_cleanup = await manager.accept_candidate(
        candidate,
        run_branch=prepared.branch,
        message=accepted_message,
    )
    assert remote_cleanup.cleanup_error == "delete denied"
    assert _git(bare, "rev-parse", prepared.branch) == remote_cleanup.commit

    local_manager = GitWorkspaceManager(
        repos_root=tmp_path / "local-repos",
        workspaces_root=tmp_path / "local-workspaces",
    )
    local_prepared = await local_manager.prepare(replace(run, id="run-local-cleanup"))
    local_candidate = await local_manager.create_candidate(
        local_prepared,
        run_branch=local_prepared.branch,
        candidate_ref=f"evo-candidate/{local_prepared.branch.removeprefix('evo/')}-r1",
        patch=Patch(file="skills/deep-research/EVOLUTION.md", lines=("candidate",)),
        message=build_candidate_message(
            replace(run, id="run-local-cleanup"),
            round_seq=1,
            trace=trace,
            patch_sha256="a" * 64,
            created_at=NOW,
            web_base_url=None,
        ),
    )
    await local_manager.push_candidate(local_candidate, expected_remote_commit=None)
    local_message = build_accepted_message(
        replace(run, id="run-local-cleanup"),
        round_seq=1,
        trace=trace,
        patch_sha256="a" * 64,
        created_at=NOW,
        evaluated_commit=local_candidate.commit,
        current_score=80.0,
        candidate_score=85.0,
        reason="accepted",
        web_base_url=None,
    )
    original_checked = local_manager._git_checked

    async def fail_local_branch_delete(
        cwd: Path | None,
        argv: tuple[str, ...],
        **kwargs: object,
    ) -> GitProcessResult:
        if "branch" in argv and "-D" in argv and local_candidate.local_branch in argv:
            raise GitOperationError("local delete denied", stage="workspace")
        return await original_checked(cwd, argv, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(local_manager, "_git_checked", fail_local_branch_delete)
    local_cleanup = await local_manager.accept_candidate(
        local_candidate,
        run_branch=local_prepared.branch,
        message=local_message,
    )
    assert local_cleanup.cleanup_error == "local delete denied"
    assert _git(bare, "rev-parse", local_prepared.branch) == local_cleanup.commit


async def test_accept_does_not_read_commit_message_after_run_branch_publication(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Post-publication bookkeeping cannot turn a landed acceptance into a failure."""
    bare, _seed, base_commit = remote_repo
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )
    run = _run(str(bare), base_commit)
    prepared = await manager.prepare(run)
    trace = CandidateTrace("cluster-1", "检索索引读取失败", ("probe-1",), ("case-1",), "分析")
    candidate = await manager.create_candidate(
        prepared,
        run_branch=prepared.branch,
        candidate_ref=f"evo-candidate/{prepared.branch.removeprefix('evo/')}-r1",
        patch=Patch(file="skills/deep-research/EVOLUTION.md", lines=("candidate",)),
        message=build_candidate_message(
            run,
            round_seq=1,
            trace=trace,
            patch_sha256="a" * 64,
            created_at=NOW,
            web_base_url=None,
        ),
    )
    await manager.push_candidate(candidate, expected_remote_commit=None)
    accepted_message = build_accepted_message(
        run,
        round_seq=1,
        trace=trace,
        patch_sha256="a" * 64,
        created_at=NOW,
        evaluated_commit=candidate.commit,
        current_score=80.0,
        candidate_score=85.0,
        reason="accepted",
        web_base_url=None,
    )
    original_push_run = manager._push_run_branch
    original_message_read = manager._commit_message
    run_branch_published = False

    async def mark_published(*args: object, **kwargs: object) -> None:
        nonlocal run_branch_published
        await original_push_run(*args, **kwargs)  # type: ignore[arg-type]
        run_branch_published = True

    async def fail_post_publication_read(cwd: Path, commit: str) -> str:
        if run_branch_published:
            raise GitOperationError("post-publication read failed", stage="workspace")
        return await original_message_read(cwd, commit)

    monkeypatch.setattr(manager, "_push_run_branch", mark_published)
    monkeypatch.setattr(manager, "_commit_message", fail_post_publication_read)

    accepted = await manager.accept_candidate(
        candidate,
        run_branch=prepared.branch,
        message=accepted_message,
    )

    assert accepted.commit == _git(bare, "rev-parse", prepared.branch)
    assert accepted.message.strip() == accepted_message.strip()


async def test_accept_replay_rejects_amended_tree_with_a_different_parent(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
) -> None:
    """Tree and trailers alone cannot disguise an accepted commit from another history."""
    bare, _seed, base_commit = remote_repo
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )
    run = _run(str(bare), base_commit)
    prepared = await manager.prepare(run)
    trace = CandidateTrace("cluster-1", "检索索引读取失败", ("probe-1",), ("case-1",), "分析")
    candidate = await manager.create_candidate(
        prepared,
        run_branch=prepared.branch,
        candidate_ref=f"evo-candidate/{prepared.branch.removeprefix('evo/')}-r1",
        patch=Patch(file="skills/deep-research/EVOLUTION.md", lines=("candidate",)),
        message=build_candidate_message(
            run,
            round_seq=1,
            trace=trace,
            patch_sha256="a" * 64,
            created_at=NOW,
            web_base_url=None,
        ),
    )
    await manager.push_candidate(candidate, expected_remote_commit=None)
    accepted_message = build_accepted_message(
        run,
        round_seq=1,
        trace=trace,
        patch_sha256="a" * 64,
        created_at=NOW,
        evaluated_commit=candidate.commit,
        current_score=80.0,
        candidate_score=85.0,
        reason="accepted",
        web_base_url=None,
    )
    _git(
        prepared.path,
        "-c",
        "user.name=Test User",
        "-c",
        "user.email=test@example.invalid",
        "switch",
        prepared.branch,
    )
    _git(
        prepared.path,
        "-c",
        "user.name=Test User",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "--allow-empty",
        "-m",
        "rogue parent",
    )
    _git(prepared.path, "checkout", candidate.commit, "--", ".")
    _git(
        prepared.path,
        "-c",
        "user.name=Test User",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        accepted_message,
    )
    rogue = _git(prepared.path, "rev-parse", "HEAD")
    _git(prepared.path, "branch", "-f", candidate.local_branch, rogue)

    with pytest.raises(GitOperationError, match="evaluated parent"):
        await manager.accept_candidate(
            candidate,
            run_branch=prepared.branch,
            message=accepted_message,
        )

    assert _git(bare, "rev-parse", prepared.branch) == base_commit


async def test_reject_deletes_candidate_and_leaves_run_branch_unchanged(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
) -> None:
    """Rejected work removes only the candidate ref and returns to the baseline."""
    bare, _seed, base_commit = remote_repo
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )
    prepared = await manager.prepare(_run(str(bare), base_commit))
    candidate = await manager.create_candidate(
        prepared,
        run_branch=prepared.branch,
        candidate_ref=f"evo-candidate/{prepared.branch.removeprefix('evo/')}-r1",
        patch=Patch(file="skills/deep-research/EVOLUTION.md", lines=("rejected",)),
        message=build_candidate_message(
            _run(str(bare), base_commit),
            round_seq=1,
            trace=CandidateTrace(
                cluster_id="cluster-1",
                cluster_title="检索索引读取失败",
                probes=("probe-1",),
                bad_cases=("case-1",),
                analysis="候选未通过评测。",
            ),
            patch_sha256="a" * 64,
            created_at=NOW,
            web_base_url=None,
        ),
    )
    await manager.push_candidate(candidate, expected_remote_commit=None)

    await manager.reject_candidate(candidate, run_branch=prepared.branch)

    assert _git(bare, "rev-parse", prepared.branch) == base_commit
    assert _git(candidate.workspace_path, "branch", "--show-current") == prepared.branch
    remote_candidate_after = subprocess.run(
        ("git", "ls-remote", "--heads", str(bare), f"refs/heads/{candidate.ref}"),
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert remote_candidate_after == ""


async def test_legacy_tag_candidate_reject_keeps_tag_semantics(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
) -> None:
    """Rounds persisted before the branch migration still resolve and delete tags."""
    bare, _seed, base_commit = remote_repo
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )
    run = _run(str(bare), base_commit)
    prepared = await manager.prepare(run)
    staged = await manager.create_candidate(
        prepared,
        run_branch=prepared.branch,
        candidate_ref=f"evo-candidate/{prepared.branch.removeprefix('evo/')}-r1",
        patch=Patch(file="skills/deep-research/EVOLUTION.md", lines=("legacy",)),
        message=build_candidate_message(
            run,
            round_seq=1,
            trace=CandidateTrace(
                "cluster-1", "检索索引读取失败", ("probe-1",), ("case-1",), "分析"
            ),
            patch_sha256="a" * 64,
            created_at=NOW,
            web_base_url=None,
        ),
    )
    legacy_ref = f"{prepared.branch}/candidate/r1"
    legacy_local = candidate_local_branch(legacy_ref)
    await manager._git_checked(
        staged.workspace_path,
        ("git", "branch", "-m", staged.local_branch, legacy_local),
        stage="workspace",
        failure="legacy branch rename failed",
    )
    await manager._push_checked(
        staged.workspace_path,
        ("git", "push", "origin", f"{staged.commit}:refs/tags/{legacy_ref}"),
    )
    legacy = replace(staged, local_branch=legacy_local, ref=legacy_ref)
    assert _git(bare, "rev-parse", f"refs/tags/{legacy_ref}") == staged.commit

    await manager.reject_candidate(legacy, run_branch=prepared.branch)

    assert _git(bare, "rev-parse", prepared.branch) == base_commit
    remote_tag_after = subprocess.run(
        ("git", "ls-remote", "--tags", str(bare), f"refs/tags/{legacy_ref}"),
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert remote_tag_after == ""
    assert _git(staged.workspace_path, "branch", "--show-current") == prepared.branch


async def test_legacy_tag_candidate_accept_keeps_tag_semantics(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
) -> None:
    """Accepting a legacy round amends, fast-forwards, and deletes only the tag."""
    bare, _seed, base_commit = remote_repo
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )
    run = _run(str(bare), base_commit)
    prepared = await manager.prepare(run)
    trace = CandidateTrace("cluster-1", "检索索引读取失败", ("probe-1",), ("case-1",), "分析")
    staged = await manager.create_candidate(
        prepared,
        run_branch=prepared.branch,
        candidate_ref=f"evo-candidate/{prepared.branch.removeprefix('evo/')}-r1",
        patch=Patch(file="skills/deep-research/EVOLUTION.md", lines=("legacy",)),
        message=build_candidate_message(
            run,
            round_seq=1,
            trace=trace,
            patch_sha256="a" * 64,
            created_at=NOW,
            web_base_url=None,
        ),
    )
    legacy_ref = f"{prepared.branch}/candidate/r1"
    legacy_local = candidate_local_branch(legacy_ref)
    await manager._git_checked(
        staged.workspace_path,
        ("git", "branch", "-m", staged.local_branch, legacy_local),
        stage="workspace",
        failure="legacy branch rename failed",
    )
    await manager._push_checked(
        staged.workspace_path,
        ("git", "push", "origin", f"{staged.commit}:refs/tags/{legacy_ref}"),
    )
    legacy = replace(staged, local_branch=legacy_local, ref=legacy_ref)

    final = await manager.accept_candidate(
        legacy,
        run_branch=prepared.branch,
        message=build_accepted_message(
            run,
            round_seq=1,
            trace=trace,
            patch_sha256="a" * 64,
            created_at=NOW,
            evaluated_commit=staged.commit,
            current_score=80.0,
            candidate_score=85.0,
            reason="候选分高于基线",
            web_base_url=None,
        ),
    )

    assert final.commit != staged.commit
    assert _git(bare, "rev-parse", prepared.branch) == final.commit
    remote_tag_after = subprocess.run(
        ("git", "ls-remote", "--tags", str(bare), f"refs/tags/{legacy_ref}"),
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert remote_tag_after == ""
    remote_heads = subprocess.run(
        ("git", "ls-remote", "--heads", str(bare)),
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert f"refs/heads/{prepared.branch}" in remote_heads
    assert "evo-candidate/" not in remote_heads


async def test_create_candidate_rejects_the_legacy_tag_ref_format(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
) -> None:
    """New rounds can no longer create candidates under the legacy tag-shaped ref."""
    bare, _seed, base_commit = remote_repo
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )
    prepared = await manager.prepare(_run(str(bare), base_commit))

    with pytest.raises(GitOperationError, match="candidate ref does not match the run"):
        await manager.create_candidate(
            prepared,
            run_branch=prepared.branch,
            candidate_ref=f"{prepared.branch}/candidate/r1",
            patch=Patch(file="skills/deep-research/EVOLUTION.md", lines=("x",)),
            message=build_candidate_message(
                _run(str(bare), base_commit),
                round_seq=1,
                trace=CandidateTrace("cluster-1", "检索", (), (), "分析"),
                patch_sha256="a" * 64,
                created_at=NOW,
                web_base_url=None,
            ),
        )


async def test_prepare_rebuilds_a_ref_cache_when_the_target_repo_url_changes(
    tmp_path: Path,
) -> None:
    """One target id must never prepare new content from a stale repository cache."""
    old_bare = tmp_path / "old.git"
    new_bare = tmp_path / "new.git"
    for bare, marker in ((old_bare, "OLD"), (new_bare, "NEW")):
        seed = tmp_path / f"seed-{marker.lower()}"
        _git(tmp_path, "init", "--bare", str(bare))
        _git(tmp_path, "clone", str(bare), str(seed))
        _git(seed, "config", "user.name", "Test User")
        _git(seed, "config", "user.email", "test@example.invalid")
        target = seed / "skills" / "deep-research"
        target.mkdir(parents=True)
        (target / "SKILL.md").write_text(f"# {marker}\n", encoding="utf-8")
        _git(seed, "add", ".")
        _git(seed, "commit", "-m", f"{marker} target")
        _git(seed, "tag", "v2.0.0")
        _git(seed, "push", "origin", "HEAD:refs/heads/main", "--tags")

    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )
    old_commit = _git(old_bare, "rev-parse", "refs/heads/main")
    new_commit = _git(new_bare, "rev-parse", "refs/heads/main")
    await manager.prepare(replace(_run(str(old_bare), old_commit), id="run-old"))

    prepared = await manager.prepare(replace(_run(str(new_bare), new_commit), id="run-new"))

    assert prepared.base_commit == new_commit
    assert (prepared.path / "skills" / "deep-research" / "SKILL.md").read_text() == "# NEW\n"
    assert _git(prepared.repo_path, "remote", "get-url", "origin") == str(new_bare)
    assert prepared.cache_hit is False


async def test_disabled_push_performs_no_remote_mutation_for_any_candidate_stage(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
) -> None:
    """Local-only mode must suppress prepare, candidate, accept, reject, and deletion writes."""
    bare, _seed, base_commit = remote_repo
    run = _run(str(bare), base_commit)
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
        push_enabled=False,
    )
    baseline_refs = set(_git(bare, "for-each-ref", "--format=%(refname)").splitlines())
    prepared = await manager.prepare(run)
    assert set(_git(bare, "for-each-ref", "--format=%(refname)").splitlines()) == baseline_refs

    trace = CandidateTrace(
        cluster_id="cluster-1",
        cluster_title="检索索引读取失败",
        probes=("probe-1",),
        bad_cases=("case-1",),
        analysis="本地模式。",
    )
    first = await manager.create_candidate(
        prepared,
        run_branch=prepared.branch,
        candidate_ref=f"evo-candidate/{prepared.branch.removeprefix('evo/')}-r1",
        patch=Patch(file="skills/deep-research/EVOLUTION.md", lines=("local accepted",)),
        message=build_candidate_message(
            run,
            round_seq=1,
            trace=trace,
            patch_sha256="a" * 64,
            created_at=NOW,
            web_base_url=None,
        ),
    )
    await manager.push_candidate(first, expected_remote_commit=None)
    await manager.accept_candidate(
        first,
        run_branch=prepared.branch,
        message=build_accepted_message(
            run,
            round_seq=1,
            trace=trace,
            patch_sha256="a" * 64,
            created_at=NOW,
            evaluated_commit=first.commit,
            current_score=80.0,
            candidate_score=85.0,
            reason="local accepted",
            web_base_url=None,
        ),
    )
    assert set(_git(bare, "for-each-ref", "--format=%(refname)").splitlines()) == baseline_refs

    second = await manager.create_candidate(
        prepared,
        run_branch=prepared.branch,
        candidate_ref=f"evo-candidate/{prepared.branch.removeprefix('evo/')}-r2",
        patch=Patch(file="skills/deep-research/EVOLUTION.md", lines=("local rejected",)),
        message=build_candidate_message(
            run,
            round_seq=2,
            trace=trace,
            patch_sha256="b" * 64,
            created_at=NOW,
            web_base_url=None,
        ),
    )
    await manager.push_candidate(second, expected_remote_commit=None)
    cleanup_warning = await manager.reject_candidate(second, run_branch=prepared.branch)

    assert cleanup_warning is None
    assert set(_git(bare, "for-each-ref", "--format=%(refname)").splitlines()) == baseline_refs


async def test_candidate_publication_rejects_dirty_missing_trailer_and_divergent_history(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
) -> None:
    """Publication validates the actual commit rather than trusting caller fields."""
    bare, _seed, base_commit = remote_repo
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )
    run = _run(str(bare), base_commit)
    prepared = await manager.prepare(run)
    (prepared.path / "dirty.txt").write_text("dirty\n", encoding="utf-8")
    with pytest.raises(GitOperationError, match="clean"):
        await manager.create_candidate(
            prepared,
            run_branch=prepared.branch,
            candidate_ref=f"evo-candidate/{prepared.branch.removeprefix('evo/')}-r1",
            patch=Patch(file="skills/deep-research/EVOLUTION.md", lines=("x",)),
            message="candidate",
        )
    (prepared.path / "dirty.txt").unlink()

    with pytest.raises(GitOperationError, match="Harness-Run-Id"):
        await manager.create_candidate(
            prepared,
            run_branch=prepared.branch,
            candidate_ref=f"evo-candidate/{prepared.branch.removeprefix('evo/')}-r1",
            patch=Patch(file="skills/deep-research/EVOLUTION.md", lines=("x",)),
            message="candidate",
        )

    _git(prepared.path, "switch", "--orphan", "rogue")
    (prepared.path / "rogue.txt").write_text("rogue\n", encoding="utf-8")
    _git(prepared.path, "add", "rogue.txt")
    _git(
        prepared.path,
        "-c",
        "user.name=Test User",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "rogue\n\nHarness-Run-Id: run-m5-09",
    )
    from app.third_party_api.git.workspace import CandidateWorkspace, candidate_local_branch

    candidate_ref = f"evo-candidate/{prepared.branch.removeprefix('evo/')}-r1"
    local_branch = candidate_local_branch(candidate_ref)
    _git(prepared.path, "branch", "-m", local_branch)

    rogue = CandidateWorkspace(
        workspace_path=prepared.path,
        run_branch=prepared.branch,
        local_branch=local_branch,
        ref=candidate_ref,
        commit=_git(prepared.path, "rev-parse", "HEAD"),
        message="rogue\n\nHarness-Run-Id: run-m5-09",
        run_id="run-m5-09",
        base_commit=base_commit,
    )
    with pytest.raises(GitOperationError, match=r"ancestry|descend|base"):
        await manager.push_candidate(rogue, expected_remote_commit=None)


async def test_publication_validator_checks_clean_ancestry_and_trailer(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
) -> None:
    """The named push boundary rejects every unsafe snapshot before publication."""
    bare, _seed, base_commit = remote_repo
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )
    run = _run(str(bare), base_commit)
    prepared = await manager.prepare(run)

    (prepared.path / "dirty.txt").write_text("dirty\n", encoding="utf-8")
    with pytest.raises(GitOperationError, match="clean"):
        await manager.validate_for_push(prepared, run)
    (prepared.path / "dirty.txt").unlink()

    with pytest.raises(GitOperationError, match="Harness-Run-Id"):
        await manager.validate_for_push(
            prepared,
            run,
            expected_run_id=run.id,
            require_trailer=True,
        )

    _git(prepared.path, "switch", "--orphan", "divergent")
    (prepared.path / "divergent.txt").write_text("divergent\n", encoding="utf-8")
    _git(prepared.path, "add", "divergent.txt")
    _git(
        prepared.path,
        "-c",
        "user.name=Test User",
        "-c",
        "user.email=test@example.invalid",
        "commit",
        "-m",
        "divergent\n\nHarness-Run-Id: run-m5-09",
    )
    _git(prepared.path, "branch", "-f", prepared.branch, "divergent")
    _git(prepared.path, "switch", prepared.branch)
    with pytest.raises(GitOperationError, match=r"ancestry|descend|base"):
        await manager.validate_for_push(prepared, run)


async def test_reject_returns_cleanup_warning_only_for_candidate_deletion_failure(
    tmp_path: Path,
    remote_repo: tuple[Path, Path, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Branch restoration is required while remote candidate deletion is best effort."""
    bare, _seed, base_commit = remote_repo
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )
    run = _run(str(bare), base_commit)
    prepared = await manager.prepare(run)
    candidate = await manager.create_candidate(
        prepared,
        run_branch=prepared.branch,
        candidate_ref=f"evo-candidate/{prepared.branch.removeprefix('evo/')}-r1",
        patch=Patch(file="skills/deep-research/EVOLUTION.md", lines=("reject",)),
        message=build_candidate_message(
            run,
            round_seq=1,
            trace=CandidateTrace("c", "title", ("p",), ("b",), "analysis"),
            patch_sha256="a" * 64,
            created_at=NOW,
            web_base_url=None,
        ),
    )
    await manager.push_candidate(candidate, expected_remote_commit=None)

    async def fail_delete(*_args: object, **_kwargs: object) -> None:
        raise GitOperationError("delete denied", stage="push")

    monkeypatch.setattr(manager, "_delete_candidate_ref", fail_delete)
    warning = await manager.reject_candidate(candidate, run_branch=prepared.branch)

    assert warning == "delete denied"
    assert _git(prepared.path, "branch", "--show-current") == prepared.branch


def test_commit_messages_are_traceable_and_probe_analysis_is_truncated(
    remote_repo: tuple[Path, Path, str],
) -> None:
    """Messages retain IDs and trailers while bounded probe analysis stays readable."""
    bare, _seed, base_commit = remote_repo
    run = _run(str(bare), base_commit)
    trace = CandidateTrace(
        cluster_id="cluster-1",
        cluster_title="检索索引读取失败",
        probes=("probe-1",),
        bad_cases=("case-1",),
        analysis="\n".join(f"line {index}" for index in range(40)),
    )

    candidate = build_candidate_message(
        run,
        round_seq=2,
        trace=trace,
        patch_sha256="b" * 64,
        created_at=NOW,
        web_base_url=None,
    )
    accepted = build_accepted_message(
        run,
        round_seq=2,
        trace=trace,
        patch_sha256="b" * 64,
        created_at=NOW,
        evaluated_commit="c" * 40,
        current_score=70.0,
        candidate_score=79.0,
        reason="候选分 79.0 高于基线 70.0（+9.0），按 external-verdict 规则接纳",
        web_base_url=None,
    )

    assert candidate.splitlines()[0].endswith("候选变更")
    assert "Harness-Run-Id: run-m5-09" in candidate
    assert "Harness-Cluster-Id: cluster-1" in candidate
    assert "完整推导见归因链接" in candidate
    assert "line 30" not in candidate
    assert "https://" not in candidate
    assert "Harness-Evaluated-Commit: " + ("c" * 40) in accepted
    assert "为什么接纳" in accepted


def test_documented_git_push_environment_variable_disables_publication(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The documented HE_GIT_PUSH switch must fail closed for all remote writes."""
    monkeypatch.setenv("HE_GIT_PUSH", "false")
    monkeypatch.setenv("HE_JWT_SECRET", "test-signing-secret")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    app = create_app(settings)

    assert settings.git_push is False
    assert app.state.git_workspaces._push_enabled is False
    assert app.state.evolution_candidates._workspaces._push_enabled is False


async def test_git_timeout_terminates_the_process_group_before_returning(
    tmp_path: Path,
) -> None:
    """A timed-out command cannot keep producing side effects during a later retry."""
    started = tmp_path / "process-started"
    marker = tmp_path / "late-side-effect"
    script = tmp_path / "slow-git"
    script.write_text(
        (
            "#!/bin/sh\n"
            f'echo $$ > "{started}"\n'
            "trap '' HUP PIPE TERM\n"
            f'(sleep 3; touch "{marker}") &\n'
            "wait\n"
        ),
        encoding="utf-8",
    )
    script.chmod(0o755)

    async def runner(_argv: Sequence[str], cwd: Path | None) -> GitProcessResult:
        return await _run_process((str(script),), cwd)

    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
        runner=runner,
        timeout_seconds=2.0,
    )
    loop = asyncio.get_running_loop()
    command = asyncio.create_task(
        manager._git(tmp_path, ("git", "delayed"), stage="workspace"),
    )
    try:
        # Poll for readiness instead of sleeping a fixed interval: under a loaded
        # xdist worker the shell may start later than the 2 s command timeout.
        deadline = loop.time() + 10.0
        while not started.exists():
            assert loop.time() < deadline, "the timed-out command never started"
            await asyncio.sleep(0.01)
        ready_at = loop.time()

        with pytest.raises(GitOperationError, match="workspace operation failed"):
            await command
    finally:
        if not command.done():
            command.cancel()

    process_group = int(started.read_text(encoding="utf-8").strip())

    # Timeout returns only after the whole process group is gone, so the
    # background `sleep 3` child of the script cannot touch the marker.
    deadline = loop.time() + 5.0
    while True:
        try:
            os.killpg(process_group, 0)
        except ProcessLookupError:
            break
        assert loop.time() < deadline, "timed-out process group survived before returning"
        await asyncio.sleep(0.01)
    # The side effect was due 3 s after the script started; observe that full
    # window so a surviving child would be caught, not just the return moment.
    while loop.time() < ready_at + 3.5:
        assert not marker.exists(), "a timed-out command kept producing side effects"
        await asyncio.sleep(0.02)
    assert not marker.exists()


async def test_candidate_accept_returns_cleanup_result_type() -> None:
    """The acceptance boundary exposes cleanup warnings without another exception channel."""
    from app.third_party_api.git.workspace import CandidateAcceptance

    assert CandidateAcceptance.__name__ == "CandidateAcceptance"


async def test_immediate_push_retry_stops_on_success_and_never_retries_permanent_errors() -> None:
    """Only transient failures retry, with two five-second waits before success."""
    attempts = 0
    sleeps: list[float] = []

    async def flaky_push() -> None:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise GitOperationError("temporary", stage="push", retryable=True)

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    completed = await retry_push(flaky_push, sleep=sleep)
    assert completed == 3
    assert sleeps == [5.0, 5.0]

    permanent_attempts = 0

    async def permanent_push() -> None:
        nonlocal permanent_attempts
        permanent_attempts += 1
        raise GitOperationError("denied", stage="push", retryable=False)

    with pytest.raises(GitOperationError, match="denied"):
        await retry_push(permanent_push, sleep=sleep)
    assert permanent_attempts == 1


def test_workspace_cleanup_keeps_active_and_newest_inactive_runs(tmp_path: Path) -> None:
    """Retention removes old inactive workspaces but never an active run."""
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos",
        workspaces_root=tmp_path / "workspaces",
    )
    manager.workspaces_root.mkdir(parents=True)
    created: list[Path] = []
    for index in range(23):
        path = manager.workspaces_root / f"run-{index:02d}"
        path.mkdir()
        (path / "marker").touch(exist_ok=False)
        created.append(path)
    active = created[0]

    removed = manager.cleanup_workspaces(active_run_ids={active.name}, keep=20)

    assert active.exists()
    assert len(removed) == 2
    assert created[1] in removed
    assert created[2] in removed


async def test_resume_without_a_frozen_baseline_does_not_fetch_a_moving_ref(tmp_path: Path) -> None:
    """A historical run must fail explicitly instead of silently selecting a new baseline."""
    manager = GitWorkspaceManager(
        repos_root=tmp_path / "repos", workspaces_root=tmp_path / "workspaces"
    )
    run = replace(
        _run("https://example.invalid/unreachable.git", "a" * 40),
        base_commit=None,
        target_revision="digest:" + "b" * 64,
        resumed_at=NOW,
    )
    with pytest.raises(GitOperationError, match="frozen baseline") as failure:
        await manager.prepare(run)
    assert failure.value.stage == "reference"
    assert not manager.repos_root.exists()
