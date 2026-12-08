# Agent Note: Self-evolution candidates move from tags to branches

Status: implemented

English | [中文](2026-12-08-candidate-branch-push.md)

## Problem

Since m5-09 the candidate ref has been stored under `refs/tags` (background in [2026-10-28-git-candidate-workspaces](2026-10-28-git-candidate-workspaces.en.md)): on the hosting platform a candidate is not visible as a checkoutable branch, opening a PR or diffing locally is awkward, and the hashed local branch name plus the remote tag name form a double mapping that complicates triage; resolution, lease, and deletion each carry a tag-specific function. The maintainer (2026-12-08) explicitly required that candidates be real remote branches, with the prefix conflict against the run branch solved by changing the candidate ref prefix instead of using tags.

## Decision

The candidate ref becomes a real branch under `refs/heads` named `evo-candidate/{YYYYMMDD}-{runId}-r{n}`: the top-level `evo-candidate` directory differs from the run branch's `evo`, so the two can never form git's directory-prefix conflict; the name reads the owning run directly; the local candidate branch shares the remote name, and the `candidate_local_branch` hash mapping remains only for legacy formats. Push, lease, resolution, and deletion branch on the ref format: new-format refs use `refs/heads` (`ls-remote --heads`, deletion via `:refs/heads/`), while persisted legacy `*/candidate/r{n}` tags keep tag semantics for resolution, `--force-with-lease` rewrites, and deletion; no data migration happens, no bulk deletion of existing tags, and creating new candidates under the legacy format is rejected by format validation. Lifecycle semantics are unchanged: push stays the precondition for evaluation, acceptance amends and fast-forwards the run branch, and rejection deletes only the candidate branch.

## Alternatives considered

Keeping tags was rejected by the requester: invisible on the platform, not checkoutable, double name mapping. Building candidates as child-path branches of the run branch (`evo/{date}-{run}/candidate/rN`) is rejected by git's file/directory ref conflict — the very reason tags were chosen originally; renaming the run branch would break existing run snapshots and remote-branch compatibility. A generic top-level directory (such as `candidate/`) loses the readable correspondence with `evo/`, so the `evo-candidate/` prefix keeps the pairing obvious.

## Consequences

On the hosting platform each turn's candidate is a real, checkoutable branch that can open PRs, and triage reads one name; `refs/tags` no longer gains new candidates. The legacy path is locked by dedicated m5-09 cases; the candidate branch name joins the legal publication branch set alongside `harness-candidate/{16-hex}`.
