"""Isolated git workspaces for candidate creation and publication."""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shutil
import signal
import sys
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal, Protocol

from app.db.models.evolution import EvolutionRunRecord
from app.third_party_api.git.cache import (
    cache_flock,
    clean_git_locks,
    has_git_locks,
    is_lock_conflict,
    log_stale_lock,
    mark_complete,
    mark_incomplete,
    matches,
    read_state,
    remove_state,
)
from app.third_party_api.git.provider import (
    GitPushProvider,
    GitPushProviderError,
)
from app.utils.redaction import sanitize_message

GitStage = Literal[
    "workspace",
    "clone",
    "reference",
    "subdirectory",
    "patch",
    "commit",
    "push",
]


class GitOperationError(RuntimeError):
    """A sanitized git failure carrying a stage and retry classification."""

    def __init__(
        self,
        message: str,
        *,
        stage: GitStage,
        retryable: bool = False,
        detail: str | None = None,
    ) -> None:
        """Store safe diagnostics without retaining credential-bearing output."""
        super().__init__(message)
        self.stage = stage
        self.retryable = retryable
        self.detail = detail


@dataclass(frozen=True, slots=True)
class GitProcessResult:
    """Captured output from one argument-array git process."""

    returncode: int
    stdout: str
    stderr: str


type GitRunner = Callable[[tuple[str, ...], Path | None], Awaitable[GitProcessResult]]


@dataclass(frozen=True, slots=True)
class PreparedWorkspace:
    """Paths and immutable refs created for one evolution run."""

    repo_path: Path
    path: Path
    ref: str
    base_commit: str
    branch: str
    cache_hit: bool = False
    clone_seconds: float = 0.0
    push_url: str | None = None


@dataclass(frozen=True, slots=True)
class Patch:
    """One deterministic patch applied inside an isolated workspace.

    Append mode (default) keeps the V1 documentation-patch behavior.
    ``overwrite=True`` replaces the destination with exactly these lines, which
    is what real config-file changes need.
    """

    file: str
    lines: tuple[str, ...]
    overwrite: bool = False

    @property
    def sha256(self) -> str:
        """Return the stable digest recorded in candidate trailers."""
        body = "\n".join(self.lines)
        return hashlib.sha256(
            f"{self.file}\0{body}".encode(),
        ).hexdigest()


@dataclass(frozen=True, slots=True)
class CandidateWorkspace:
    """A committed candidate branch ready to push.

    ``unified_diff`` is the real ``git diff`` of the candidate commit against
    its parent, collected after the commit; an empty string means the caller
    did not ask for it (older constructions keep working).
    """

    workspace_path: Path
    run_branch: str
    local_branch: str
    ref: str
    commit: str
    message: str
    run_id: str
    base_commit: str
    push_url: str | None = None
    unified_diff: str = ""


class CandidateBundle(Protocol):
    """Structural view of one multi-file candidate bundle.

    The service layer owns the concrete bundle type; this seam only needs the
    file patches and the stable hash recorded in the candidate trailer.
    """

    @property
    def files(self) -> tuple[Patch, ...]:
        """Return the file patches owned by this bundle."""
        ...

    @property
    def sha256(self) -> str:
        """Return the digest written into the ``Harness-Patch-Hash`` trailer."""
        ...


@dataclass(frozen=True, slots=True)
class _SinglePatchBundle:
    """Legacy ``create_candidate`` adapter: one patch, one file, same hash."""

    patch: Patch

    @property
    def files(self) -> tuple[Patch, ...]:
        """Expose the single patch as a bundle file list."""
        return (self.patch,)

    @property
    def sha256(self) -> str:
        """Delegate to the patch digest so existing trailers stay identical."""
        return self.patch.sha256


@dataclass(frozen=True, slots=True)
class CandidateAcceptance:
    """Published accepted commit plus non-blocking candidate cleanup warnings."""

    commit: str
    message: str
    cleanup_error: str | None = None


class GitWorkspaceManager:
    """Own repository caches, isolated workspaces, and candidate refs."""

    supports_candidate_lifecycle = True

    @property
    def push_enabled(self) -> bool:
        """Return whether composition permits remote Git mutations."""
        return self._push_enabled

    _RUN_BRANCH = re.compile(r"^evo/\d{8}-.+$")
    _TRANSIENT_MARKERS = (
        "could not resolve host",
        "connection timed out",
        "connection reset",
        "failed to connect",
        "operation timed out",
        "remote end hung up",
        "temporarily unavailable",
        "timed out",
    )
    _MISSING_REF_MARKERS = (
        "couldn't find remote ref",
        "could not find remote ref",
        "not found in upstream",
        "not our ref",
    )

    def __init__(
        self,
        *,
        repos_root: Path,
        workspaces_root: Path,
        runner: GitRunner | None = None,
        timeout_seconds: float = 60.0,
        push_enabled: bool = True,
        push_url: str | None = None,
        provider: GitPushProvider | None = None,
    ) -> None:
        """Bind roots, the sanitized process seam, and one push provider."""
        self.repos_root = repos_root
        self.workspaces_root = workspaces_root
        self._runner = runner
        self._timeout_seconds = timeout_seconds
        self._push_enabled = push_enabled
        self._provider = provider
        self._fallback_push_url = (push_url or "").strip() or None
        self._auth_environment = dict(provider.auth_environment()) if provider is not None else {}
        self._cache_locks: dict[str, asyncio.Lock] = {}

    async def prepare(self, run: EvolutionRunRecord) -> PreparedWorkspace:
        """Fetch one target ref into a cache and create the uniquely named run branch."""
        return await self.prepare_with_checkpoint(run)

    async def prepare_with_checkpoint(
        self,
        run: EvolutionRunRecord,
        *,
        checkpoint: Callable[[PreparedWorkspace], Awaitable[None]] | None = None,
    ) -> PreparedWorkspace:
        """Prepare the workspace and publish its durable checkpoint before push."""
        if run.resumed_at and not run.base_commit and run.target_type in {"skill", "agent"}:
            raise GitOperationError(
                "cannot safely resume without a frozen baseline commit",
                stage="reference",
            )
        self.repos_root.mkdir(parents=True, exist_ok=True)
        self.workspaces_root.mkdir(parents=True, exist_ok=True)
        ref = _checked_ref(run.target_version)
        cache_path = self._ref_cache_path(run.evolution_object_id or run.id, ref)
        workspace_path = self.workspaces_root / _safe_component(run.id)
        branch = f"evo/{run.created_at:%Y%m%d}-{run.id}"

        push_url = await self._resolve_push_url(run)

        clone_started = time.monotonic()
        frozen_ref = (
            run.base_commit if run.workspace_path or run.resumed_at or run.target_revision else None
        )
        # The cache path is keyed by target_version even when a frozen commit
        # is fetched into it; the lifecycle marker must follow the cache key,
        # not the effective commit, or a resumed run would rebuild a cache a
        # previous run already completed.
        base_commit, cache_hit = await self._ensure_ref_cache(
            cache_path, run.repo_url, frozen_ref or ref, cache_ref=ref
        )
        clone_seconds = time.monotonic() - clone_started

        sub_dirs = _run_sub_dirs(run)
        for sub_dir in sub_dirs:
            if sub_dir == ".":
                continue
            object_type = await self._git_checked(
                cache_path,
                ("git", "cat-file", "-t", f"{base_commit}:{sub_dir}"),
                stage="subdirectory",
                failure="target subdirectory is missing",
            )
            # An agent subDir may name the definition file itself; the file
            # form resolves to a blob instead of a directory tree.
            expected = "blob" if _is_definition_file_path(sub_dir) else "tree"
            if object_type.stdout.strip() != expected:
                raise GitOperationError(
                    "target subdirectory is not a directory",
                    stage="subdirectory",
                )

        if workspace_path.exists():
            await self._reuse_or_reject(
                workspace_path,
                branch,
                run.repo_url,
                run.remote_name,
                base_commit,
                push_url,
            )
        else:
            try:
                await self._git_checked(
                    None,
                    ("git", "clone", "--no-checkout", "--", str(cache_path), str(workspace_path)),
                    stage="workspace",
                    failure="workspace clone failed",
                )
            except Exception:
                shutil.rmtree(workspace_path, ignore_errors=True)
                raise
            await self._git_checked(
                workspace_path,
                ("git", "remote", "set-url", run.remote_name, run.repo_url),
                stage="workspace",
                failure="workspace remote setup failed",
            )
            await self._ensure_push_remote(workspace_path, push_url)
            await self._select_or_create_run_branch(
                workspace_path,
                branch,
                run.remote_name,
                base_commit,
            )

        prepared = PreparedWorkspace(
            repo_path=cache_path,
            path=workspace_path,
            ref=ref,
            base_commit=base_commit,
            branch=branch,
            cache_hit=cache_hit,
            clone_seconds=clone_seconds,
            push_url=push_url,
        )
        await self.validate_for_push(prepared, run)
        if checkpoint is not None:
            await checkpoint(prepared)
        if self._push_enabled:
            await self._push_run_branch(workspace_path, branch, push_url=push_url)
        return prepared

    async def create_candidate(
        self,
        prepared: PreparedWorkspace,
        *,
        run_branch: str,
        candidate_ref: str,
        patch: Patch,
        message: str,
        expected_run_id: str | None = None,
        reset_workspace: bool = False,
    ) -> CandidateWorkspace:
        """Create one candidate commit from a single patch.

        Delegates to :meth:`create_candidate_bundle` with a one-file bundle so
        the multi-file and single-file paths share commit, trailer, reuse, and
        diff logic. Only ``.harness-evolution/**`` stays stageable here because
        the legacy placeholder source intentionally commits a document under
        that directory; ``.git/**`` is never stageable, even on this path.
        """
        return await self.create_candidate_bundle(
            prepared,
            run_branch=run_branch,
            candidate_ref=candidate_ref,
            bundle=_SinglePatchBundle(patch),
            message=message,
            expected_run_id=expected_run_id,
            reset_workspace=reset_workspace,
            allow_protected_paths=True,
        )

    async def create_candidate_bundle(
        self,
        prepared: PreparedWorkspace,
        *,
        run_branch: str,
        candidate_ref: str,
        bundle: CandidateBundle,
        message: str,
        expected_run_id: str | None = None,
        reset_workspace: bool = False,
        allow_protected_paths: bool = False,
    ) -> CandidateWorkspace:
        """Create one candidate commit from a multi-file bundle.

        Every stageable bundle file is written and passed to one
        ``git add -- <path> ...`` invocation. ``.git/**`` is never stageable.
        ``.harness-evolution/**`` is stageable only when
        ``allow_protected_paths`` is set for the legacy single-patch path; a
        non-legacy bundle that contains it raises instead of silently dropping
        a requested file. The commit records
        ``Harness-Patch-Hash: sha256:<bundle.sha256>`` and a replay from the
        same base, message, and hash reuses the existing commit. The returned
        snapshot carries the real ``git diff`` of the commit against its
        parent.
        """
        if reset_workspace:
            await self._reset_candidate_workspace(prepared.path, run_branch)
        await self._require_clean(prepared.path)
        await self._git_checked(
            prepared.path,
            ("git", "switch", run_branch),
            stage="workspace",
            failure="run branch could not be selected",
        )
        if not re.fullmatch(
            rf"evo-candidate/{re.escape(run_branch.removeprefix('evo/'))}-r[1-9]\d*",
            candidate_ref,
        ):
            raise GitOperationError("candidate ref does not match the run", stage="workspace")
        run_id = expected_run_id or _required_trailer(message, "Harness-Run-Id")
        if not _has_trailer(message, "Harness-Run-Id", run_id):
            raise GitOperationError(
                "candidate commit is missing the Harness-Run-Id trailer",
                stage="workspace",
            )
        await self._require_ancestry(prepared.path, prepared.base_commit)
        patch_hash = bundle.sha256
        if not _FULL_DIGEST.fullmatch(patch_hash):
            raise GitOperationError("candidate bundle hash is invalid", stage="patch")
        files = self._stageable_files(bundle, allow_protected_paths=allow_protected_paths)
        local_branch = candidate_local_branch(candidate_ref)
        existing_candidate = await self._optional_ref(
            prepared.path,
            ("git", "rev-parse", "--verify", f"refs/heads/{local_branch}"),
        )
        if existing_candidate is not None:
            # A worker can restart after commit succeeds and before its response
            # reaches the DB. Only reuse a commit from this exact base and bundle.
            parent = await self._optional_ref(
                prepared.path, ("git", "rev-parse", f"{existing_candidate}^")
            )
            head = await self._optional_ref(prepared.path, ("git", "rev-parse", "HEAD"))
            if (
                parent == head
                and (await self._commit_message(prepared.path, existing_candidate)).strip()
                == message.strip()
                and _has_trailer(message, "Harness-Patch-Hash", f"sha256:{patch_hash}")
            ):
                await self._git_checked(
                    prepared.path,
                    ("git", "switch", local_branch),
                    stage="workspace",
                    failure="recovered candidate branch could not be selected",
                )
                return CandidateWorkspace(
                    workspace_path=prepared.path,
                    run_branch=run_branch,
                    local_branch=local_branch,
                    ref=candidate_ref,
                    commit=existing_candidate,
                    message=message,
                    run_id=run_id,
                    base_commit=prepared.base_commit,
                    push_url=prepared.push_url,
                    unified_diff=await self._candidate_diff(
                        prepared.path,
                        existing_candidate,
                    ),
                )
            await self._git_checked(
                prepared.path,
                ("git", "branch", "-D", local_branch),
                stage="workspace",
                failure="stale local candidate branch could not be removed",
            )
        await self._git_checked(
            prepared.path,
            ("git", "switch", "-c", local_branch, run_branch),
            stage="workspace",
            failure="candidate branch creation failed",
        )
        for patch in files:
            self._write_patch(prepared.path, patch)
        await self._git_checked(
            prepared.path,
            ("git", "add", "--", *(patch.file for patch in files)),
            stage="patch",
            failure="candidate bundle could not be staged",
        )
        await self._git_checked(
            prepared.path,
            (
                "git",
                "-c",
                "user.name=Harness Evolution",
                "-c",
                "user.email=harness-evolution@localhost",
                "commit",
                "-m",
                message,
            ),
            stage="commit",
            failure="candidate commit failed",
        )
        commit = (
            await self._git_checked(
                prepared.path,
                ("git", "rev-parse", "HEAD"),
                stage="commit",
                failure="candidate commit could not be resolved",
            )
        ).stdout.strip()
        return CandidateWorkspace(
            workspace_path=prepared.path,
            run_branch=run_branch,
            local_branch=local_branch,
            ref=candidate_ref,
            commit=commit,
            message=message,
            run_id=run_id,
            base_commit=prepared.base_commit,
            push_url=prepared.push_url,
            unified_diff=await self._candidate_diff(prepared.path, commit),
        )

    @staticmethod
    def _stageable_files(
        bundle: CandidateBundle,
        *,
        allow_protected_paths: bool,
    ) -> tuple[Patch, ...]:
        """Return the deterministic, deduplicated set of files to stage.

        ``allow_protected_paths`` only relaxes the ``.harness-evolution``
        exclusion for the legacy placeholder; ``.git`` is rejected regardless.
        A requested protected file is an error rather than a silent drop, so a
        caller never believes a file was committed when git never saw it.
        """
        files = tuple(sorted(bundle.files, key=lambda patch: patch.file))
        if not files:
            raise GitOperationError("candidate bundle is empty", stage="patch")
        seen: set[str] = set()
        selected: list[Patch] = []
        for patch in files:
            if patch.file in seen:
                raise GitOperationError("candidate bundle repeats a file", stage="patch")
            seen.add(patch.file)
            _validated_patch_path(patch.file)
            if _is_harness_evolution_path(patch.file) and not allow_protected_paths:
                raise GitOperationError(
                    f"candidate bundle path {patch.file!r} is outside the agent edit scope; "
                    ".harness-evolution is only stageable for the legacy placeholder",
                    stage="patch",
                )
            selected.append(patch)
        if not selected:
            raise GitOperationError("candidate bundle has no stageable files", stage="patch")
        return tuple(selected)

    async def _candidate_diff(self, workspace_path: Path, commit: str) -> str:
        """Collect one candidate commit's real unified diff straight from git."""
        return (
            await self._git_checked(
                workspace_path,
                (
                    "git",
                    "diff",
                    "--no-color",
                    "--no-ext-diff",
                    "--src-prefix=a/",
                    "--dst-prefix=b/",
                    f"{commit}^",
                    commit,
                ),
                stage="commit",
                failure="candidate diff could not be collected",
            )
        ).stdout

    async def _reset_candidate_workspace(
        self,
        workspace_path: Path,
        run_branch: str,
    ) -> None:
        """Discard a half-finished candidate attempt before regenerating it."""
        await self._git_checked(
            workspace_path,
            ("git", "switch", "--force", run_branch),
            stage="workspace",
            failure="stale candidate worktree could not return to the run branch",
        )
        await self._git_checked(
            workspace_path,
            ("git", "clean", "-fd"),
            stage="workspace",
            failure="stale candidate worktree could not be cleaned",
        )

    async def push_candidate(
        self,
        candidate: CandidateWorkspace,
        *,
        expected_remote_commit: str | None,
    ) -> None:
        """Push an initial candidate or replace its own prior commit with a lease."""
        await self._validate_candidate(candidate)
        if not self._push_enabled:
            return
        remote = await self._ensure_push_remote(candidate.workspace_path, candidate.push_url)
        remote_commit = await self.remote_candidate_commit(
            candidate.workspace_path,
            remote,
            candidate.ref,
        )
        if remote_commit == candidate.commit:
            return
        legacy_tag = is_legacy_candidate_ref(candidate.ref)
        full_ref = f"refs/tags/{candidate.ref}" if legacy_tag else f"refs/heads/{candidate.ref}"
        if expected_remote_commit is None:
            if remote_commit is not None and remote_commit != candidate.commit:
                raise GitOperationError(
                    "candidate reference already exists",
                    stage="push",
                )
            args: tuple[str, ...] = (
                "git",
                "push",
                remote,
                f"{candidate.commit}:{full_ref}",
            )
        else:
            if remote_commit != expected_remote_commit:
                raise GitOperationError(
                    "candidate reference lease no longer matches",
                    stage="push",
                )
            args = (
                "git",
                "push",
                f"--force-with-lease={full_ref}:{expected_remote_commit}",
                remote,
                f"{candidate.commit}:{full_ref}",
            )
        try:
            await self._push_checked(candidate.workspace_path, args)
        except GitOperationError as exc:
            try:
                reconciled = (
                    await self.remote_candidate_commit(
                        candidate.workspace_path,
                        remote,
                        candidate.ref,
                    )
                    == candidate.commit
                )
            except GitOperationError:
                reconciled = False
            if reconciled:
                return
            raise exc

    async def accept_candidate(
        self,
        candidate: CandidateWorkspace,
        *,
        run_branch: str,
        message: str,
    ) -> CandidateAcceptance:
        """Idempotently amend and publish acceptance, then clean up best effort."""
        local_candidate = await self._optional_ref(
            candidate.workspace_path,
            ("git", "rev-parse", "--verify", f"refs/heads/{candidate.local_branch}"),
        )
        current_branch = (
            await self._git_checked(
                candidate.workspace_path,
                ("git", "branch", "--show-current"),
                stage="workspace",
                failure="workspace branch could not be resolved",
            )
        ).stdout.strip()

        if local_candidate is not None:
            if current_branch != candidate.local_branch:
                await self._git_checked(
                    candidate.workspace_path,
                    ("git", "switch", candidate.local_branch),
                    stage="workspace",
                    failure="candidate branch could not be selected for acceptance",
                )
            head = (
                await self._git_checked(
                    candidate.workspace_path,
                    ("git", "rev-parse", "HEAD"),
                    stage="commit",
                    failure="accepted candidate commit could not be resolved",
                )
            ).stdout.strip()
            if head == candidate.commit:
                await self._validate_candidate(candidate)
                final_message = message
                await self._git_checked(
                    candidate.workspace_path,
                    (
                        "git",
                        "-c",
                        "user.name=Harness Evolution",
                        "-c",
                        "user.email=harness-evolution@localhost",
                        "commit",
                        "--amend",
                        "-m",
                        message,
                    ),
                    stage="commit",
                    failure="accepted candidate amend failed",
                )
                head = (
                    await self._git_checked(
                        candidate.workspace_path,
                        ("git", "rev-parse", "HEAD"),
                        stage="commit",
                        failure="accepted candidate commit could not be resolved",
                    )
                ).stdout.strip()
            else:
                await self._validate_accepted_replay(
                    candidate.workspace_path,
                    evaluated_commit=candidate.commit,
                    accepted_commit=head,
                    run_id=candidate.run_id,
                    base_commit=candidate.base_commit,
                )
                final_message = await self._commit_message(
                    candidate.workspace_path,
                    head,
                )
            final_commit = head
            final_candidate = CandidateWorkspace(
                workspace_path=candidate.workspace_path,
                run_branch=run_branch,
                local_branch=candidate.local_branch,
                ref=candidate.ref,
                commit=final_commit,
                message=message,
                run_id=candidate.run_id,
                base_commit=candidate.base_commit,
                push_url=candidate.push_url,
            )
            remote_commit = await self.remote_candidate_commit(
                candidate.workspace_path,
                await self._ensure_push_remote(
                    candidate.workspace_path,
                    candidate.push_url,
                ),
                candidate.ref,
            )
            if remote_commit not in {None, candidate.commit, final_commit}:
                raise GitOperationError(
                    "candidate reference lease no longer matches",
                    stage="push",
                )
            await self.push_candidate(
                final_candidate,
                expected_remote_commit=candidate.commit if remote_commit is not None else None,
            )
        else:
            run_commit = (
                await self._git_checked(
                    candidate.workspace_path,
                    ("git", "rev-parse", f"refs/heads/{run_branch}"),
                    stage="workspace",
                    failure="accepted run branch could not be resolved",
                )
            ).stdout.strip()
            await self._validate_accepted_replay(
                candidate.workspace_path,
                evaluated_commit=candidate.commit,
                accepted_commit=run_commit,
                run_id=candidate.run_id,
                base_commit=candidate.base_commit,
            )
            final_commit = run_commit
            final_message = await self._commit_message(
                candidate.workspace_path,
                run_commit,
            )

        await self._git_checked(
            candidate.workspace_path,
            ("git", "switch", run_branch),
            stage="workspace",
            failure="run branch could not be selected after acceptance",
        )
        await self._git_checked(
            candidate.workspace_path,
            ("git", "merge", "--ff-only", final_commit),
            stage="workspace",
            failure="run branch is not a fast-forward",
        )
        await self._push_run_branch(
            candidate.workspace_path,
            run_branch,
            expected_run_id=candidate.run_id,
            base_commit=candidate.base_commit,
            require_trailer=True,
            push_url=candidate.push_url,
        )

        cleanup_errors: list[str] = []
        try:
            await self._delete_candidate_ref(
                candidate.workspace_path,
                candidate.ref,
                push_url=candidate.push_url,
            )
        except GitOperationError as exc:
            cleanup_errors.append(str(exc))
        if local_candidate is not None:
            try:
                await self._git_checked(
                    candidate.workspace_path,
                    ("git", "branch", "-D", candidate.local_branch),
                    stage="workspace",
                    failure="accepted local candidate branch could not be removed",
                )
            except GitOperationError as exc:
                cleanup_errors.append(str(exc))
        return CandidateAcceptance(
            commit=final_commit,
            message=final_message,
            cleanup_error="; ".join(dict.fromkeys(cleanup_errors)) or None,
        )

    async def reject_candidate(
        self,
        candidate: CandidateWorkspace,
        *,
        run_branch: str,
    ) -> str | None:
        """Delete rejected candidate refs without changing the run branch."""
        await self._git_checked(
            candidate.workspace_path,
            ("git", "switch", run_branch),
            stage="workspace",
            failure="run branch could not be selected after rejection",
        )
        cleanup_errors: list[str] = []
        try:
            await self._delete_candidate_ref(
                candidate.workspace_path,
                candidate.ref,
                push_url=candidate.push_url,
            )
        except GitOperationError as exc:
            cleanup_errors.append(str(exc))
        try:
            await self._git_checked(
                candidate.workspace_path,
                ("git", "branch", "-D", candidate.local_branch),
                stage="workspace",
                failure="rejected local candidate branch could not be removed",
            )
        except GitOperationError as exc:
            cleanup_errors.append(str(exc))
        return "; ".join(dict.fromkeys(cleanup_errors)) or None

    async def remote_ref_commit(
        self,
        workspace_path: Path,
        remote: str,
        ref: str,
    ) -> str | None:
        """Resolve one remote branch without fetching unrelated objects."""
        result = await self._git(
            workspace_path,
            ("git", "ls-remote", "--heads", remote, f"refs/heads/{ref}"),
            stage="push",
        )
        if result.returncode != 0:
            raise self._error_from_result(
                result,
                stage="push",
                failure="remote reference lookup failed",
            )
        for line in result.stdout.splitlines():
            commit, separator, found = line.partition("\t")
            if separator and found == f"refs/heads/{ref}":
                return commit
        return None

    async def remote_candidate_commit(
        self,
        workspace_path: Path,
        remote: str,
        ref: str,
    ) -> str | None:
        """Resolve one remote candidate ref without treating it as a run branch."""
        if is_legacy_candidate_ref(ref):
            result = await self._git(
                workspace_path,
                ("git", "ls-remote", "--tags", remote, f"refs/tags/{ref}"),
                stage="push",
            )
            if result.returncode != 0:
                raise self._error_from_result(
                    result,
                    stage="push",
                    failure="remote candidate lookup failed",
                )
            for line in result.stdout.splitlines():
                commit, separator, found = line.partition("\t")
                if separator and found == f"refs/tags/{ref}":
                    return commit
            return None
        return await self.remote_ref_commit(workspace_path, remote, ref)

    async def validate_for_push(
        self,
        prepared: PreparedWorkspace,
        run: EvolutionRunRecord,
        *,
        expected_run_id: str | None = None,
        require_trailer: bool = False,
    ) -> None:
        """Validate the complete run-branch snapshot before publication."""
        if not self._RUN_BRANCH.fullmatch(prepared.branch) or prepared.branch in {"main", "master"}:
            raise GitOperationError("run branch name is unsafe", stage="workspace")
        if not re.fullmatch(r"[0-9a-f]{40}", prepared.base_commit):
            raise GitOperationError("base commit is invalid", stage="reference")
        if prepared.branch != f"evo/{run.created_at:%Y%m%d}-{run.id}":
            raise GitOperationError("run branch does not match the run", stage="workspace")
        await self._validate_publication_state(
            prepared.path,
            branch=prepared.branch,
            base_commit=prepared.base_commit,
            expected_run_id=expected_run_id,
            require_trailer=require_trailer,
        )

    async def ensure_result_commit(
        self,
        prepared: PreparedWorkspace,
        *,
        run_id: str,
        message: str,
    ) -> str:
        """Create or reuse the empty no-acceptance result commit and publish it.

        The commit deliberately changes no tracked file: it records the run's
        terminal metadata so the held-out test-set final can target a commit
        that differs from ``base_commit`` without altering the evolved skill.
        """
        if not self._RUN_BRANCH.fullmatch(prepared.branch) or prepared.branch in {"main", "master"}:
            raise GitOperationError("run branch name is unsafe", stage="workspace")
        current_branch = (
            await self._git_checked(
                prepared.path,
                ("git", "branch", "--show-current"),
                stage="workspace",
                failure="workspace branch could not be resolved",
            )
        ).stdout.strip()
        if current_branch != prepared.branch:
            await self._git_checked(
                prepared.path,
                ("git", "switch", prepared.branch),
                stage="workspace",
                failure="run branch could not be selected for the result commit",
            )
        await self._require_clean(prepared.path)
        head = (
            await self._git_checked(
                prepared.path,
                ("git", "rev-parse", "HEAD"),
                stage="workspace",
                failure="run branch commit could not be resolved",
            )
        ).stdout.strip()
        head_message = await self._commit_message(prepared.path, head)
        if self._is_result_commit(head_message, run_id):
            commit = head
        else:
            await self._git_checked(
                prepared.path,
                (
                    "git",
                    "-c",
                    "user.name=Harness Evolution",
                    "-c",
                    "user.email=harness-evolution@localhost",
                    "commit",
                    "--allow-empty",
                    "-m",
                    message,
                ),
                stage="commit",
                failure="result commit could not be created",
            )
            commit = (
                await self._git_checked(
                    prepared.path,
                    ("git", "rev-parse", "HEAD"),
                    stage="workspace",
                    failure="result commit could not be resolved",
                )
            ).stdout.strip()
            created = await self._commit_message(prepared.path, commit)
            if not self._is_result_commit(created, run_id):
                raise GitOperationError(
                    "result commit is missing the run or verdict trailer",
                    stage="commit",
                )
        await self._push_run_branch(
            prepared.path,
            prepared.branch,
            expected_run_id=run_id,
            base_commit=prepared.base_commit,
            require_trailer=True,
            push_url=prepared.push_url,
        )
        return commit

    @staticmethod
    def _is_result_commit(message: str, run_id: str) -> bool:
        """Return whether a commit is this run's no-acceptance result marker."""
        if not _has_trailer(message, "Harness-Run-Id", run_id):
            return False
        return any(
            line.startswith("Harness-Verdict: no-acceptance ") for line in message.splitlines()
        )

    async def publish_run_branch(
        self,
        prepared: PreparedWorkspace,
        run: EvolutionRunRecord,
        *,
        expected_run_id: str | None = None,
        require_trailer: bool = False,
    ) -> None:
        """Validate and publish only the fast-forward run branch."""
        await self.validate_for_push(
            prepared,
            run,
            expected_run_id=expected_run_id or run.id,
            require_trailer=require_trailer,
        )
        await self._push_run_branch(
            prepared.path,
            prepared.branch,
            expected_run_id=expected_run_id or run.id,
            base_commit=prepared.base_commit,
            require_trailer=require_trailer,
            push_url=prepared.push_url,
        )

    def cleanup_workspaces(
        self,
        *,
        active_run_ids: set[str],
        keep: int = 20,
    ) -> tuple[Path, ...]:
        """Delete only inactive workspaces beyond the newest retention window."""
        if keep < 0:
            raise ValueError("workspace retention cannot be negative")
        if not self.workspaces_root.exists():
            return ()
        candidates = sorted(
            (
                path
                for path in self.workspaces_root.iterdir()
                if path.is_dir() and path.name not in active_run_ids
            ),
            key=lambda path: (path.stat().st_mtime, path.name),
            reverse=True,
        )
        removable = candidates[keep:]
        for path in removable:
            path.resolve().relative_to(self.workspaces_root.resolve())
            shutil.rmtree(path)
        return tuple(removable)

    async def _push_run_branch(
        self,
        workspace_path: Path,
        branch: str,
        *,
        expected_run_id: str | None = None,
        base_commit: str | None = None,
        require_trailer: bool = False,
        push_url: str | None = None,
    ) -> None:
        """Publish only a fast-forward run branch and never force it."""
        await self._validate_publication_state(
            workspace_path,
            branch=branch,
            base_commit=base_commit,
            expected_run_id=expected_run_id,
            require_trailer=require_trailer,
        )
        if not self._push_enabled:
            return
        remote = await self._ensure_push_remote(workspace_path, push_url)
        remote_commit = await self.remote_ref_commit(workspace_path, remote, branch)
        head = (
            await self._git_checked(
                workspace_path,
                ("git", "rev-parse", "HEAD"),
                stage="push",
                failure="run branch commit could not be resolved",
            )
        ).stdout.strip()
        if remote_commit == head:
            # The ref already matches the checkpoint. This is the normal
            # recovery path after a previous push wrote the remote ref but the
            # client was killed before it could report success.
            return
        if remote_commit is not None and remote_commit != head:
            if not await self._commit_present(workspace_path, remote_commit):
                # The single-ref cache does not carry the run branch, so fetch
                # the remote commit before asking whether it is an ancestor.
                await self._fetch_remote_branch(workspace_path, remote, branch)
                if not await self._commit_present(workspace_path, remote_commit):
                    raise GitOperationError(
                        "run branch remote commit could not be fetched",
                        stage="push",
                        retryable=True,
                    )
            ancestor = await self._git(
                workspace_path,
                ("git", "merge-base", "--is-ancestor", remote_commit, head),
                stage="push",
            )
            if ancestor.returncode != 0:
                raise GitOperationError(
                    "run branch update is not a fast-forward",
                    stage="push",
                )
        try:
            await self._push_checked(
                workspace_path,
                ("git", "push", remote, f"{head}:refs/heads/{branch}"),
            )
        except GitOperationError as exc:
            # A killed client can exit non-zero after the server accepted the
            # ref update. Reconcile once before classifying a real failure.
            if await self._remote_branch_matches(workspace_path, remote, branch, head):
                return
            raise exc

    async def _remote_branch_matches(
        self,
        workspace_path: Path,
        remote: str,
        branch: str,
        commit: str,
    ) -> bool:
        """Return whether one remote branch already points at the commit."""
        try:
            return await self.remote_ref_commit(workspace_path, remote, branch) == commit
        except GitOperationError:
            return False

    async def _delete_candidate_ref(
        self,
        workspace_path: Path,
        ref: str,
        *,
        push_url: str | None = None,
    ) -> None:
        """Delete a transient candidate ref, treating absence as success."""
        if not self._push_enabled:
            return
        remote = await self._ensure_push_remote(workspace_path, push_url)
        if await self.remote_candidate_commit(workspace_path, remote, ref) is None:
            return
        full_ref = f"refs/tags/{ref}" if is_legacy_candidate_ref(ref) else f"refs/heads/{ref}"
        await self._push_checked(
            workspace_path,
            ("git", "push", remote, f":{full_ref}"),
        )

    async def _reuse_or_reject(
        self,
        workspace_path: Path,
        branch: str,
        expected_repo_url: str,
        remote_name: str,
        base_commit: str,
        push_url: str | None,
    ) -> None:
        """Resume an existing safe run workspace without resetting its branch."""
        if not (workspace_path / ".git").is_dir():
            raise GitOperationError("workspace path exists without git metadata", stage="workspace")
        current_url = await self._git(
            workspace_path,
            ("git", "remote", "get-url", "origin"),
            stage="workspace",
        )
        if current_url.returncode != 0 or current_url.stdout.strip() != expected_repo_url:
            raise GitOperationError("workspace remote does not match the run", stage="workspace")
        await self._ensure_push_remote(workspace_path, push_url)
        current_branch = await self._git(
            workspace_path,
            ("git", "branch", "--show-current"),
            stage="workspace",
        )
        if current_branch.stdout.strip() != branch:
            local_branch = await self._optional_ref(
                workspace_path,
                ("git", "rev-parse", "--verify", f"refs/heads/{branch}"),
            )
            if local_branch is not None:
                await self._git_checked(
                    workspace_path,
                    ("git", "switch", branch),
                    stage="workspace",
                    failure="existing run workspace cannot switch branches",
                )
            else:
                remote_branch = await self.remote_ref_commit(
                    workspace_path,
                    remote_name,
                    branch,
                )
                if remote_branch is None:
                    await self._git_checked(
                        workspace_path,
                        ("git", "switch", "-c", branch, base_commit),
                        stage="workspace",
                        failure="existing run branch could not be recreated",
                    )
                else:
                    await self._fetch_remote_branch(workspace_path, remote_name, branch)
                    await self._git_checked(
                        workspace_path,
                        ("git", "switch", "-c", branch, "--track", f"{remote_name}/{branch}"),
                        stage="workspace",
                        failure="existing run branch could not be resumed",
                    )
        await self._require_clean(workspace_path)

    async def _select_or_create_run_branch(
        self,
        workspace_path: Path,
        branch: str,
        remote_name: str,
        base_commit: str,
    ) -> None:
        """Select a local run branch, resume its remote copy, or create it at the base."""
        local_branch = await self._optional_ref(
            workspace_path,
            ("git", "rev-parse", "--verify", f"refs/heads/{branch}"),
        )
        if local_branch is not None:
            await self._git_checked(
                workspace_path,
                ("git", "switch", branch),
                stage="workspace",
                failure="existing local run branch could not be resumed",
            )
            return
        remote_branch = await self.remote_ref_commit(
            workspace_path,
            remote_name,
            branch,
        )
        if remote_branch is None:
            await self._git_checked(
                workspace_path,
                ("git", "switch", "-c", branch, base_commit),
                stage="workspace",
                failure="run branch creation failed",
            )
            return
        # The single-ref cache never carries the run branch, so resume it
        # explicitly instead of relying on the cache's remote-tracking refs.
        await self._fetch_remote_branch(workspace_path, remote_name, branch)
        await self._git_checked(
            workspace_path,
            ("git", "switch", "-c", branch, "--track", f"{remote_name}/{branch}"),
            stage="workspace",
            failure="existing run branch could not be resumed",
        )

    async def _fetch_remote_branch(
        self,
        workspace_path: Path,
        remote_name: str,
        branch: str,
    ) -> None:
        """Fetch one remote branch explicitly before tracking or ancestry checks."""
        await self._git_checked(
            workspace_path,
            (
                "git",
                "fetch",
                "--no-tags",
                remote_name,
                f"+refs/heads/{branch}:refs/remotes/{remote_name}/{branch}",
            ),
            stage="workspace",
            failure="run branch fetch failed",
            retryable=True,
        )

    async def _require_clean(self, workspace_path: Path) -> None:
        """Require no tracked or untracked change before ref-changing operations.

        ``.harness-evolution/**`` entries are agent scratch: the agent writes
        its plan there while the edit is still being composed,
        ``create_candidate_bundle`` never stages that directory for a non-legacy
        bundle, and the scratch is not part of the tree the candidate is
        compared against. Ignoring those entries keeps ref-changing operations
        usable during the edit phase; every other dirty path still raises.
        """
        result = await self._git_checked(
            workspace_path,
            ("git", "status", "--porcelain", "--untracked-files=all"),
            stage="workspace",
            failure="workspace status check failed",
        )
        dirty = [line for line in result.stdout.splitlines() if not _is_scratch_status_line(line)]
        if dirty:
            raise GitOperationError("workspace is not clean", stage="workspace")

    def _ref_cache_path(self, target_key: str, ref: str) -> Path:
        """Return the one cache directory for a target identifier and normalized ref."""
        ref_key = hashlib.sha256(ref.encode("utf-8")).hexdigest()[:16]
        return self.repos_root / _safe_component(target_key) / ref_key

    def _cache_lock(self, cache_path: Path) -> asyncio.Lock:
        """Return the process-local lock serializing one target/ref cache."""
        key = str(cache_path)
        lock = self._cache_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._cache_locks[key] = lock
        return lock

    async def _ensure_ref_cache(
        self,
        cache_path: Path,
        repo_url: str,
        ref: str,
        *,
        cache_ref: str | None = None,
    ) -> tuple[str, bool]:
        """Fetch only ``ref`` into a bare cache and return its commit and hit flag."""
        # The flock serializes clone, fetch, reset, and rebuild for one
        # target/ref across processes; the kernel releases it on SIGKILL.
        async with self._cache_lock(cache_path), cache_flock(self.repos_root, cache_path):
            return await self._ensure_ref_cache_locked(cache_path, repo_url, ref, cache_ref or ref)

    async def _ensure_ref_cache_locked(
        self,
        cache_path: Path,
        repo_url: str,
        ref: str,
        cache_ref: str,
    ) -> tuple[str, bool]:
        """Apply cache lifecycle rules while the cross-process lock is held."""
        state = read_state(cache_path)
        reusable = self._cache_usable(cache_path) and (
            matches(state, repo_url=repo_url, ref=cache_ref)
            or (state is None and not has_git_locks(cache_path))
        )
        if reusable:
            current = await self._git(
                cache_path,
                ("git", "remote", "get-url", "origin"),
                stage="clone",
            )
            if current.returncode != 0 or current.stdout.strip() != repo_url:
                reusable = False
        if reusable:
            # No other service git process can own a lock file inside a cache
            # covered by the held flock, so leftovers are provably stale.
            clean_git_locks(cache_path)
            previous = await self._current_ref_commit(cache_path, ref)
            mark_incomplete(cache_path, repo_url=repo_url, ref=cache_ref)
            try:
                commit = await self._fetch_ref(cache_path, repo_url, ref)
            except asyncio.CancelledError:
                # The killed git process group cannot clean its lock; the
                # incomplete marker plus one rebuild is the recovery path.
                clean_git_locks(cache_path)
                raise
            except GitOperationError:
                if has_git_locks(cache_path):
                    # An interrupted fetch may leave a partial object store;
                    # the next prepare rebuilds instead of reusing it.
                    clean_git_locks(cache_path)
                    raise
                # A graceful git failure leaves complete objects in place; keep
                # the cache reusable so a later retry does not rebuild it.
                mark_complete(
                    cache_path,
                    repo_url=repo_url,
                    ref=cache_ref,
                    commit=previous,
                )
                raise
            mark_complete(cache_path, repo_url=repo_url, ref=cache_ref, commit=commit)
            return commit, True

        self._remove_cache(cache_path)
        try:
            await self._build_ref_cache(cache_path, repo_url, cache_ref)
            commit = await self._fetch_ref(cache_path, repo_url, ref)
        except Exception:
            self._remove_cache(cache_path)
            raise
        mark_complete(cache_path, repo_url=repo_url, ref=cache_ref, commit=commit)
        return commit, False

    async def _current_ref_commit(self, cache_path: Path, ref: str) -> str | None:
        """Return the commit a reusable cache currently exposes, when known."""
        if _FULL_COMMIT.fullmatch(ref):
            return ref if await self._commit_present(cache_path, ref) else None
        result = await self._git(
            cache_path,
            ("git", "rev-parse", "--verify", f"refs/heads/{_SYNTHETIC_REF}^{{commit}}"),
            stage="clone",
        )
        commit = result.stdout.strip()
        return commit if result.returncode == 0 and commit else None

    async def _build_ref_cache(self, cache_path: Path, repo_url: str, cache_ref: str) -> None:
        """Initialize an empty bare cache; remove it entirely when setup fails."""
        try:
            if cache_path.exists():  # noqa: ASYNC240
                self._remove_cache(cache_path)
            # Record the mutation before git creates anything so a SIGKILL
            # between init and fetch leaves a cache that is rebuilt, not reused.
            mark_incomplete(cache_path, repo_url=repo_url, ref=cache_ref)
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            await self._git_checked(
                None,
                ("git", "init", "--bare", "--", str(cache_path)),
                stage="clone",
                failure="repository cache initialization failed",
            )
            await self._git_checked(
                cache_path,
                ("git", "remote", "add", "origin", repo_url),
                stage="clone",
                failure="repository cache remote setup failed",
            )
        except Exception:
            self._remove_cache(cache_path)
            raise

    async def _fetch_ref(self, cache_path: Path, repo_url: str, ref: str) -> str:
        """Fetch exactly the requested ref (or full commit) and resolve its commit."""
        if _FULL_COMMIT.fullmatch(ref):
            if not await self._commit_present(cache_path, ref):
                result = await self._fetch_with_lock_retry(
                    cache_path,
                    ("git", "fetch", "--depth", "1", "--no-tags", "origin", ref),
                )
                if result.returncode != 0:
                    raise self._fetch_error(
                        cache_path,
                        repo_url,
                        ref,
                        result,
                        failure="target commit could not be fetched",
                    )
            commit = await self._resolve_commit(cache_path, ref, stage="reference")
        else:
            result = await self._fetch_with_lock_retry(
                cache_path,
                ("git", "fetch", "--no-tags", "origin", _fetch_source(ref)),
            )
            if result.returncode != 0:
                if _missing_ref(result.stderr):
                    raise GitOperationError(
                        "target reference was not found",
                        stage="reference",
                    )
                raise self._fetch_error(
                    cache_path,
                    repo_url,
                    ref,
                    result,
                    failure="target reference fetch failed",
                )
            commit = await self._resolve_commit(cache_path, "FETCH_HEAD", stage="reference")
        # A clone from the cache only copies advertised refs, so expose the
        # fetched commit through one synthetic branch on every prepare.
        await self._git_checked(
            cache_path,
            ("git", "update-ref", f"refs/heads/{_SYNTHETIC_REF}", commit),
            stage="clone",
            failure="target commit reference could not be created",
        )
        return commit

    async def _fetch_with_lock_retry(
        self,
        cache_path: Path,
        argv: tuple[str, ...],
    ) -> GitProcessResult:
        """Run one fetch and retry once after cleaning a stale git lock."""
        result = await self._git(cache_path, argv, stage="clone")
        if result.returncode == 0 or not is_lock_conflict(result.stderr):
            return result
        clean_git_locks(cache_path)
        return await self._git(cache_path, argv, stage="clone")

    def _fetch_error(
        self,
        cache_path: Path,
        repo_url: str,
        ref: str,
        result: GitProcessResult,
        *,
        failure: str,
    ) -> GitOperationError:
        """Classify one failed fetch and log a stale lock without raw output."""
        if is_lock_conflict(result.stderr):
            log_stale_lock(self.repos_root, cache_path, repo_url=repo_url, ref=ref)
        return self._error_from_result(
            result,
            stage="clone",
            failure=failure,
            retryable=True,
        )

    async def _resolve_commit(self, repository: Path, name: str, *, stage: GitStage) -> str:
        """Resolve one local name to a full commit id or raise a reference error."""
        result = await self._git(
            repository,
            ("git", "rev-parse", "--verify", f"{name}^{{commit}}"),
            stage=stage,
        )
        commit = result.stdout.strip()
        if result.returncode != 0 or not _FULL_COMMIT.fullmatch(commit):
            raise GitOperationError("target reference is invalid", stage=stage)
        return commit

    async def _commit_present(self, repository: Path, commit: str) -> bool:
        """Return whether one full commit id is already present locally."""
        result = await self._git(
            repository,
            ("git", "cat-file", "-e", f"{commit}^{{commit}}"),
            stage="clone",
        )
        return result.returncode == 0

    def _cache_usable(self, cache_path: Path) -> bool:
        """Return whether a cache directory already holds a complete bare repository."""
        return (
            (cache_path / "HEAD").is_file()
            and (cache_path / "config").is_file()
            and (cache_path / "objects").is_dir()
        )

    def _remove_cache(self, cache_path: Path) -> None:
        """Remove one cache path and its lifecycle marker inside the root."""
        try:
            cache_path.resolve().relative_to(self.repos_root.resolve())
        except (OSError, ValueError):
            return
        remove_state(cache_path)
        if cache_path.is_file() or cache_path.is_symlink():
            cache_path.unlink(missing_ok=True)
            return
        shutil.rmtree(cache_path, ignore_errors=True)

    async def _resolve_push_url(self, run: EvolutionRunRecord) -> str | None:
        """Resolve one per-run push target without a process-global URL."""
        if not self._push_enabled:
            return None
        snapshot = (run.push_repo_url or "").strip()
        if snapshot:
            return snapshot
        if self._provider is not None and self._provider.has_token:
            try:
                return await self._provider.ensure_fork(run.repo_url)
            except GitPushProviderError as exc:
                detail = _provider_failure_detail(exc.status_code)
                raise GitOperationError(
                    f"push fork preparation failed ({detail})",
                    stage="push",
                    retryable=exc.status_code is None
                    or exc.status_code in {429, 500, 502, 503, 504},
                ) from None
        return self._fallback_push_url

    async def _ensure_push_remote(
        self,
        workspace_path: Path,
        push_url: str | None,
    ) -> str:
        """Ensure the optional per-run push remote and return its git name."""
        if push_url is None:
            return "origin"
        remote_name = "push"
        current = await self._git(
            workspace_path,
            ("git", "remote", "get-url", remote_name),
            stage="push",
        )
        if current.returncode != 0:
            await self._git_checked(
                workspace_path,
                ("git", "remote", "add", remote_name, push_url),
                stage="push",
                failure="push remote setup failed",
            )
        elif current.stdout.strip() != push_url:
            await self._git_checked(
                workspace_path,
                ("git", "remote", "set-url", remote_name, push_url),
                stage="push",
                failure="push remote update failed",
            )
        return remote_name

    async def _validate_candidate(self, candidate: CandidateWorkspace) -> None:
        """Validate the exact local commit immediately before candidate publication."""
        await self._validate_publication_state(
            candidate.workspace_path,
            branch=candidate.local_branch,
            base_commit=candidate.base_commit,
            expected_commit=candidate.commit,
            expected_run_id=candidate.run_id,
            require_trailer=True,
        )

    async def _validate_accepted_replay(
        self,
        workspace_path: Path,
        *,
        evaluated_commit: str,
        accepted_commit: str,
        run_id: str,
        base_commit: str,
    ) -> None:
        """Reuse only the deterministic accepted amend produced by an earlier attempt."""
        await self._require_clean(workspace_path)
        await self._require_ancestry(
            workspace_path,
            base_commit,
            commit=accepted_commit,
        )
        evaluated_tree = (
            await self._git_checked(
                workspace_path,
                ("git", "rev-parse", f"{evaluated_commit}^{{tree}}"),
                stage="workspace",
                failure="evaluated commit tree could not be resolved",
            )
        ).stdout.strip()
        accepted_tree = (
            await self._git_checked(
                workspace_path,
                ("git", "rev-parse", f"{accepted_commit}^{{tree}}"),
                stage="workspace",
                failure="accepted commit tree could not be resolved",
            )
        ).stdout.strip()
        if accepted_tree != evaluated_tree:
            raise GitOperationError(
                "accepted replay changed the evaluated tree",
                stage="commit",
            )
        evaluated_parent = (
            await self._git_checked(
                workspace_path,
                ("git", "rev-parse", f"{evaluated_commit}^"),
                stage="commit",
                failure="evaluated commit parent could not be resolved",
            )
        ).stdout.strip()
        accepted_parent = (
            await self._git_checked(
                workspace_path,
                ("git", "rev-parse", f"{accepted_commit}^"),
                stage="commit",
                failure="accepted commit parent could not be resolved",
            )
        ).stdout.strip()
        if accepted_parent != evaluated_parent:
            raise GitOperationError(
                "accepted replay does not descend directly from the evaluated parent",
                stage="commit",
            )
        message = await self._commit_message(workspace_path, accepted_commit)
        if not _has_trailer(message, "Harness-Run-Id", run_id):
            raise GitOperationError(
                "accepted replay is missing the Harness-Run-Id trailer",
                stage="commit",
            )
        if not _has_trailer(message, "Harness-Evaluated-Commit", evaluated_commit):
            raise GitOperationError(
                "accepted replay does not reference the evaluated commit",
                stage="commit",
            )
        if not any(line.startswith("Harness-Verdict: accepted ") for line in message.splitlines()):
            raise GitOperationError(
                "accepted replay is missing the accepted verdict",
                stage="commit",
            )

    async def _validate_publication_state(
        self,
        workspace_path: Path,
        *,
        branch: str,
        base_commit: str | None = None,
        expected_commit: str | None = None,
        expected_run_id: str | None = None,
        require_trailer: bool = False,
    ) -> None:
        """Validate one exact branch/commit snapshot through a shared push boundary."""
        candidate_branch = re.fullmatch(r"harness-candidate/[0-9a-f]{16}", branch) or (
            _CANDIDATE_BRANCH.fullmatch(branch)
        )
        if not self._RUN_BRANCH.fullmatch(branch) and candidate_branch is None:
            raise GitOperationError("publication branch name is unsafe", stage="workspace")
        current_branch = await self._git_checked(
            workspace_path,
            ("git", "branch", "--show-current"),
            stage="workspace",
            failure="publication branch could not be resolved",
        )
        if current_branch.stdout.strip() != branch:
            raise GitOperationError("publication branch is not selected", stage="workspace")
        await self._require_clean(workspace_path)
        commit = expected_commit or "HEAD"
        if expected_commit is not None:
            head = await self._git_checked(
                workspace_path,
                ("git", "rev-parse", "HEAD"),
                stage="workspace",
                failure="publication commit could not be resolved",
            )
            if head.stdout.strip() != expected_commit:
                raise GitOperationError(
                    "publication commit changed before push",
                    stage="workspace",
                )
        if base_commit is not None:
            await self._require_ancestry(
                workspace_path,
                base_commit,
                commit=commit,
            )
        if require_trailer:
            if expected_run_id is None:
                raise GitOperationError(
                    "publication run id is required for trailer validation",
                    stage="workspace",
                )
            message = await self._commit_message(workspace_path, commit)
            if not _has_trailer(message, "Harness-Run-Id", expected_run_id):
                raise GitOperationError(
                    "publication commit is missing the Harness-Run-Id trailer",
                    stage="workspace",
                )

    async def _require_ancestry(
        self,
        workspace_path: Path,
        base_commit: str,
        *,
        commit: str = "HEAD",
    ) -> None:
        """Require the publication commit to descend from the frozen base."""
        result = await self._git(
            workspace_path,
            ("git", "merge-base", "--is-ancestor", base_commit, commit),
            stage="workspace",
        )
        if result.returncode != 0:
            raise GitOperationError(
                "bounded commit does not share the frozen base ancestry",
                stage="workspace",
            )

    async def _commit_message(self, workspace_path: Path, commit: str) -> str:
        """Read one local commit subject/body for trailer validation."""
        return (
            await self._git_checked(
                workspace_path,
                ("git", "log", "-1", "--format=%B", commit),
                stage="workspace",
                failure="commit message could not be read",
            )
        ).stdout

    async def _optional_ref(self, cwd: Path, argv: tuple[str, ...]) -> str | None:
        """Return a ref only when it resolves, without treating absence as failure."""
        result = await self._git(cwd, argv, stage="workspace")
        return result.stdout.strip() if result.returncode == 0 else None

    async def _push_checked(self, cwd: Path, argv: tuple[str, ...]) -> None:
        """Run one push and retain both failure classification and retryability."""
        result = await self._git(cwd, argv, stage="push")
        if result.returncode != 0:
            raise self._error_from_result(
                result,
                stage="push",
                failure="git push failed",
            )

    async def _git_checked(
        self,
        cwd: Path | None,
        argv: tuple[str, ...],
        *,
        stage: GitStage,
        failure: str,
        retryable: bool = False,
    ) -> GitProcessResult:
        """Run git and replace raw diagnostics with a stable safe error."""
        result = await self._git(cwd, argv, stage=stage)
        if result.returncode != 0:
            raise self._error_from_result(
                result,
                stage=stage,
                failure=failure,
                retryable=retryable,
            )
        return result

    async def _git(
        self,
        cwd: Path | None,
        argv: tuple[str, ...],
        *,
        stage: GitStage,
    ) -> GitProcessResult:
        """Invoke the process seam with one bounded timeout."""
        try:
            if self._runner is not None:
                call = self._runner(argv, cwd)
            else:
                call = _run_process(argv, cwd, environment=self._auth_environment)
            return await asyncio.wait_for(call, timeout=self._timeout_seconds)
        except (TimeoutError, OSError, RuntimeError):
            raise GitOperationError(
                f"{stage} operation failed",
                stage=stage,
                retryable=True,
            ) from None

    def _error_from_result(
        self,
        result: GitProcessResult,
        *,
        stage: GitStage,
        failure: str,
        retryable: bool = False,
    ) -> GitOperationError:
        """Classify transient transport failures without exposing command output."""
        diagnostic = sanitize_message(result.stderr, limit=500).lower()
        is_retryable = retryable or any(marker in diagnostic for marker in self._TRANSIENT_MARKERS)
        detail = sanitize_message(result.stderr, limit=1_000).strip() or None
        return GitOperationError(
            failure,
            stage=stage,
            retryable=is_retryable,
            detail=detail,
        )

    @staticmethod
    def _write_patch(workspace_path: Path, patch: Patch) -> None:
        """Write a bounded repository-relative patch without path traversal."""
        relative = _validated_patch_path(patch.file)
        destination = workspace_path.joinpath(*relative.parts)
        try:
            destination.parent.resolve().relative_to(workspace_path.resolve())
        except ValueError:
            raise GitOperationError("patch path escapes the workspace", stage="patch") from None
        destination.parent.mkdir(parents=True, exist_ok=True)
        if patch.overwrite:
            destination.write_text("\n".join(patch.lines) + "\n", encoding="utf-8")
            return
        existing = destination.read_text(encoding="utf-8") if destination.exists() else ""
        separator = "\n" if existing and not existing.endswith("\n") else ""
        destination.write_text(
            existing + separator + "\n".join(patch.lines) + "\n",
            encoding="utf-8",
        )


async def retry_push(
    push: Callable[[], Awaitable[None]],
    *,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    on_retry: Callable[[int, GitOperationError], Awaitable[None]] | None = None,
    interval_seconds: float = 5.0,
    attempts: int = 3,
) -> int:
    """Retry a transient push immediately and return its successful attempt count."""
    for attempt in range(1, attempts + 1):
        try:
            await push()
            return attempt
        except GitOperationError as exc:
            if not exc.retryable or attempt == attempts:
                raise
            if on_retry is not None:
                await on_retry(attempt, exc)
            await sleep(interval_seconds)
    raise AssertionError("push retry loop exhausted without a result")


def _required_trailer(message: str, name: str) -> str:
    """Return one required trailer value or reject an untraceable commit."""
    prefix = f"{name}: "
    for line in reversed(message.splitlines()):
        if line.startswith(prefix):
            value = line[len(prefix) :].strip()
            if value:
                return value
    raise GitOperationError(
        f"candidate commit is missing the {name} trailer",
        stage="workspace",
    )


def _has_trailer(message: str, name: str, expected: str) -> bool:
    """Return whether one commit message contains the exact required trailer."""
    prefix = f"{name}: "
    return any(
        line[len(prefix) :].strip() == expected
        for line in message.splitlines()
        if line.startswith(prefix)
    )


async def _run_process(
    argv: Sequence[str],
    cwd: Path | None,
    *,
    environment: Mapping[str, str] | None = None,
) -> GitProcessResult:
    """Execute git through a sanitized argument array with prompts disabled."""
    resolved_environment = dict(os.environ)
    resolved_environment.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GCM_INTERACTIVE": "Never",
        },
    )
    if environment is not None:
        resolved_environment.update(environment)
    process = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(cwd) if cwd is not None else None,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=resolved_environment,
        start_new_session=sys.platform != "win32",
    )
    try:
        stdout, stderr = await process.communicate()
    except asyncio.CancelledError:
        await _terminate_process_group(process)
        raise
    return GitProcessResult(
        returncode=process.returncode or 0,
        stdout=stdout.decode(errors="replace"),
        stderr=stderr.decode(errors="replace"),
    )


async def _terminate_process_group(process: asyncio.subprocess.Process) -> None:
    """Terminate, escalate, and reap a timed-out Git process and its children."""
    if sys.platform == "win32":
        if process.returncode is not None:
            return
        try:
            process.terminate()
        except ProcessLookupError:
            return
    else:
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
    if process.returncode is None:
        with suppress(TimeoutError):
            await asyncio.wait_for(process.wait(), timeout=0.5)
    else:
        await asyncio.sleep(0.5)
    try:
        if sys.platform == "win32":
            if process.returncode is None:
                process.kill()
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    if process.returncode is None:
        await process.wait()


def _provider_failure_detail(status_code: int | None) -> str:
    """Map a provider HTTP status to a durable, credential-free diagnosis."""
    if status_code is None:
        return "network error"
    if status_code == 401:
        return "HTTP 401: token rejected or expired"
    if status_code == 403:
        return "HTTP 403: token lacks repository or fork permission"
    if status_code == 404:
        return "HTTP 404: upstream repository not found"
    if status_code == 429:
        return "HTTP 429: rate limited"
    if status_code >= 500:
        return f"HTTP {status_code}: host temporarily unavailable"
    return f"HTTP {status_code}: request rejected"


def _safe_component(value: str) -> str:
    """Reduce one database identifier to a safe single path component."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip(".-")
    if not cleaned:
        raise GitOperationError("workspace identifier is empty", stage="workspace")
    return cleaned


def _validated_patch_path(file: str) -> PurePosixPath:
    """Validate one canonical, relative bundle path outside Git metadata."""
    if not file or file != file.strip():
        raise GitOperationError("patch path is empty or padded with whitespace", stage="patch")
    if "\x00" in file:
        raise GitOperationError("patch path contains a NUL byte", stage="patch")
    if "\\" in file:
        raise GitOperationError("patch path must use POSIX separators", stage="patch")
    if re.match(r"^[A-Za-z]:", file):
        raise GitOperationError("patch path must not start with a drive prefix", stage="patch")
    relative = PurePosixPath(file)
    if relative.is_absolute() or relative.as_posix() != file:
        raise GitOperationError(
            "patch path must be a canonical relative POSIX path",
            stage="patch",
        )
    if not relative.parts or any(part in {"", ".", ".."} for part in relative.parts):
        raise GitOperationError("patch path is unsafe", stage="patch")
    if _is_git_path(file):
        raise GitOperationError(
            f"patch path {file!r} targets .git, which is never stageable",
            stage="patch",
        )
    return relative


def _is_git_path(file: str) -> bool:
    """Return whether a path has a case-insensitive ``.git`` segment.

    Case folding matters on macOS, where ``.GIT`` resolves to the same
    directory as ``.git`` on the default case-insensitive filesystem.
    """
    return any(part.casefold() == _GIT_DIR for part in PurePosixPath(file).parts)


def _is_harness_evolution_path(file: str) -> bool:
    """Return whether a path has a case-insensitive ``.harness-evolution`` segment."""
    return any(part.casefold() == _HARNESS_EVOLUTION_DIR for part in PurePosixPath(file).parts)


def _is_scratch_status_line(line: str) -> bool:
    """Return whether one porcelain line only touches agent scratch.

    Porcelain v1 renders two status columns, a separator space, and the path;
    a rename renders ``old -> new``. A rename is ignored only when both sides
    are scratch, because moving a tracked file out of scratch is a real change.
    Quoted paths stay dirty on purpose: guessing C-style unquoting could hide a
    genuine modification, and the scratch plan path is plain ASCII.
    """
    if len(line) < 4:
        return False
    path = line[3:]
    if path.startswith('"'):
        return False
    if " -> " in path:
        source, destination = path.rsplit(" -> ", 1)
        return _is_harness_evolution_path(source) and _is_harness_evolution_path(destination)
    return _is_harness_evolution_path(path)


_GIT_DIR = ".git"
"""Git metadata directory; never part of a candidate patch or bundle."""

_HARNESS_EVOLUTION_DIR = ".harness-evolution"
"""Agent scratch directory; only the legacy placeholder may stage it."""


_FULL_COMMIT = re.compile(r"[0-9a-f]{40}")
"""Only a full object id can be fetched directly from a single-ref cache."""

_FULL_DIGEST = re.compile(r"[0-9a-f]{64}")
"""Candidate bundle hashes are lowercase SHA-256 hex digits."""

_SYNTHETIC_REF = "harness-target"
"""Clone-visible local branch used to carry a directly fetched full commit."""


def _checked_ref(ref: str) -> str:
    """Reject a ref that could be parsed as an option or spans control characters."""
    if (
        not ref
        or ref.startswith("-")
        or any(character.isspace() or ord(character) < 0x20 for character in ref)
    ):
        raise GitOperationError("target reference is invalid", stage="reference")
    return ref


def _fetch_source(ref: str) -> str:
    """Return the remote-side name accepted by a single-ref ``git fetch``."""
    if ref.startswith("origin/"):
        return ref[len("origin/") :]
    return ref


def _missing_ref(stderr: str) -> bool:
    """Return whether git reported that the requested remote ref does not exist."""
    diagnostic = stderr.lower()
    return any(marker in diagnostic for marker in GitWorkspaceManager._MISSING_REF_MARKERS)


def _normalize_sub_dir(value: str) -> str:
    """Normalize and validate a repository-relative target directory."""
    normalized = PurePosixPath((value or ".").strip()).as_posix()
    if normalized.startswith("/") or ".." in PurePosixPath(normalized).parts:
        raise GitOperationError("target subdirectory is unsafe", stage="subdirectory")
    return normalized or "."


def _is_definition_file_path(sub_dir: str) -> bool:
    """Return whether the target subDir names a Markdown definition file.

    An agent subDir may point at ``<name>.md`` itself instead of a directory
    holding ``AGENT.md``; that file form exists in git as a blob.
    """
    return PurePosixPath(sub_dir.strip()).suffix.lower() == ".md"


def _run_sub_dirs(run: EvolutionRunRecord) -> tuple[str, ...]:
    """Return every member directory of a run, preserving snapshot order."""
    values = tuple(
        dict.fromkeys(_normalize_sub_dir(item.sub_dir) for item in run.targets),
    )
    return values or (_normalize_sub_dir(run.sub_dir),)


_CANDIDATE_BRANCH = re.compile(r"^evo-candidate/\d{8}-.+-r[1-9]\d*$")
_LEGACY_CANDIDATE_TAG = re.compile(r"^.+/candidate/r[1-9]\d*$")


def is_legacy_candidate_ref(candidate_ref: str) -> bool:
    """Return whether a persisted candidate ref still uses the legacy tag form."""
    return bool(_LEGACY_CANDIDATE_TAG.fullmatch(candidate_ref))


def candidate_branch_ref(run_branch: str, seq: int) -> str:
    """Map one run branch and round sequence to its candidate branch ref.

    The top-level ``evo-candidate`` directory never equals the run branch's
    ``evo``, so under ``refs/heads`` the two can never form a directory-prefix
    conflict while the name still reads as the owning run.
    """
    return f"evo-candidate/{run_branch.removeprefix('evo/')}-r{seq}"


def candidate_local_branch(candidate_ref: str) -> str:
    """Map a remote candidate ref to a legal, non-conflicting local work branch."""
    if not is_legacy_candidate_ref(candidate_ref):
        # Branch-form candidates are themselves legal branch names.
        return candidate_ref
    digest = hashlib.sha256(candidate_ref.encode()).hexdigest()[:16]
    return f"harness-candidate/{digest}"
