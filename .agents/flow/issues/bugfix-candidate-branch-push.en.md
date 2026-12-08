# Push self-evolution candidates as branches with a non-conflicting prefix

English | [中文](bugfix-candidate-branch-push.md)

```yaml flow
kind: issue
id: bugfix-127
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/**
  - tests/**
  - plans/**
  - docs/**
  - .agents/**
  - scripts/**
adr: [../../notes/implemented/architecture/2026-12-08-candidate-branch-push.md]
github:
  number: 870
  url: https://github.com/Shadow-Azure/harness-evolution/issues/870
```

## Background

Requester demand (2026-12-08): during self-evolution push iterations, each turn's candidate must no longer be pushed as a tag; the candidate must be a real remote branch, and the prefix conflict between the candidate ref and the run branch must be solved by changing the candidate ref prefix instead of hiding in the `refs/tags` namespace.

Analysis — current state: the run branch `evo/{YYYYMMDD}-{runId}` is pushed as a branch (`_push_run_branch` writes `{head}:refs/heads/{branch}`, fast-forward only, never force); each candidate `evo/{date}-{runId}/candidate/r{N}` has a branch-shaped name but is actually pushed as a tag: `push_candidate` writes `{commit}:refs/tags/{ref}`, acceptance amends with a `--force-with-lease=refs/tags/{ref}` lease, `remote_tag_commit` resolves via `ls-remote --tags`, and `_delete_remote_tag` deletes via `:refs/tags/{ref}`; the local candidate work branch uses a separate hashed name `harness-candidate/{first 16 hex of sha256}` (`candidate_local_branch`) that shares nothing with the remote tag name.

Analysis — why tags were chosen originally (Agent Note `2026-10-28-git-candidate-workspaces`): git forbids `refs/heads/evo/{date}-{run}` coexisting with the longer prefix `refs/heads/evo/{date}-{run}/candidate/r{N}`, so keeping the visible `.../candidate/rN` name forced candidates into `refs/tags`. Analysis — the cost of tags: on the hosting platform a candidate is not visible as a checkoutable branch, so opening a PR or diffing locally from a candidate is awkward; operational moves over candidates (list branches, fetch, diff) must go around tag semantics; the double mapping between the hashed local name and the remote name complicates triage; resolution, lease, and deletion each carry a tag-specific function.

## Goals

- New candidate refs are real branches under `refs/heads` with a prefix that never path-conflicts with the run branch; normal paths stop writing any new candidate into `refs/tags`.
- Candidate lifecycle semantics stay unchanged: commit → push candidate → evaluation → accept (amend + fast-forward run branch) / reject (delete candidate branch); push remains a precondition for evaluation, failures land in `blocked(push)` with backoff, and `/retry` recovers.
- A candidate rewrite still touches only its own ref: acceptance keeps the exact `--force-with-lease` lease and rejects acceptance when the remote ref moved externally.
- In-flight historical runs stay compatible: a persisted `candidate_ref` in the legacy `*/candidate/r{N}` form keeps resolving, repushing, and cleaning up with legacy tag semantics, with no data migration.
- The prefix constraint is enforced: candidate refs get format validation that rejects protected names like `main`/`master`, the run branch name itself, and any path-prefix conflict with it.

Solution — name candidate branches `evo-candidate/{YYYYMMDD}-{runId}-r{N}` (for example `evo-candidate/20261208-ab12cd34-r1`): the top-level directory `evo-candidate` differs from the run branch's top-level `evo`, so under `refs/heads` the two can never form a directory-prefix conflict; the name reads the owning run directly; the local branch uses the same name, and the `candidate_local_branch` hash mapping is removed. The exact shape may be adjusted during implementation as long as the constraint above holds.

## Design authority

- [07 §5.6 single-iteration execution](../../../plans/fullstack-design/07-backend-implementation.md#56-单轮执行candidate--push--提交评测fullevolutionengineadvance_one_round): the candidate → push → evaluation git chain and failure-classification boundary; this PR revises the candidate ref naming and `refs/tags` storage wording in that section.
- [07 §5.8.1 blocked retry policy](../../../plans/fullstack-design/07-backend-implementation.md#581-阻塞重试策略): the `blocked(push)` and backoff semantics this issue keeps unchanged.
- [06 §5.5 evolution_rounds](../../../plans/fullstack-design/06-database-design.md#55-evolution_rounds--每簇的迭代轮): the `candidate_ref` column note describing the tag/head namespace split; this PR revises it.
- [01 §6 deployment shape](../../../plans/fullstack-design/01-architecture.md#6-部署形态与扩展路径): the summary of remote artifacts as a run branch plus per-turn temporary candidate refs; this PR revises it.
- [README decision table D6/D14](../../../plans/fullstack-design/README.md): the self-evolution git flow and boundary decision rows; this PR revises them.

## Implementation

1. `apps/api/app/third_party_api/git/workspace.py`: change the candidate ref validation regex to the new prefix format; `push_candidate` pushes `{commit}:refs/heads/{ref}` and acceptance amends with `--force-with-lease=refs/heads/{ref}:{expected}`; candidate remote resolution moves to `ls-remote --heads`; accept/reject deletion becomes `git push {remote} :refs/heads/{ref}`; the local candidate branch uses the candidate branch name directly, removing the `candidate_local_branch` hash mapping and its call sites.
2. `apps/api/app/service/evolution/git_candidate.py`: generate `candidate_ref` as `evo-candidate/{date}-{runId}-r{seq}`; the recovery path recognizes legacy versus new ref formats by shape when rebuilding `CandidateWorkspace` from the persisted `candidate_ref`.
3. Legacy compatibility: when the DB `candidate_ref` matches the legacy `*/candidate/r{N}` form, resolution, lease checks, and deletion keep legacy tag semantics (including leftover tag cleanup); no data migration and no bulk deletion of existing tags.
4. Tests: update candidate ref literals in `tests/m5-09-git-candidate`, `tests/m5-10-placeholder-eval`, `tests/m5-11-evolution-recovery`, `tests/bugfix-11-prepare-resume`, `tests/bugfix-09-git-push-provider`, `tests/bugfix-63-real-eval`, `tests/m12-03-real-patch-eval`, and `tests/m24-01-git-single-ref-workspace`; add assertions that candidates live under remote `refs/heads`, accept/reject delete the candidate branch, `refs/tags` gains no new candidate, the legacy tag compatibility path works, and invalid prefixes (`main`/`master`, the run branch name, path-prefix conflicts) are rejected by format validation.
5. Docs: update `docs/git-workspace.md` (cache-and-clone and push sections) paired with `docs/git-workspace.en.md`; revise the related wording in `plans/fullstack-design` 06/07/01 and README D6/D14 within the same PR.
6. Agent Note: add a decision record explaining the demand and reasons for moving from tags to branches, referencing the prefix-conflict analysis in the 2026-10-28 note; land the bilingual pair under `.agents/notes/` per the rules.

## Implementation steps

1. Attach this issue and branch off; implement the workspace-layer ref format, push, resolution, and deletion changes.
2. Update `git_candidate.py` candidate ref generation and the recovery path with legacy compatibility.
3. Update literals in the test suites above, add the new assertions, and run focused pytest.
4. Revise `plans/fullstack-design` and `docs/git-workspace.md` bilingually and re-record i18n.
5. Add the Agent Note bilingual pair.
6. Run the gates (see Gates and CI), open the PR with `(#N)` in the title, and let the requester confirm the candidate branch shape.

## Dependencies and boundary

- Dependencies: none; recovery and compatibility build on the existing persisted fields `candidate_ref` / `candidate_commit`.
- Delivery boundary: `apps/api/app/third_party_api/git/`, `apps/api/app/service/evolution/git_candidate.py`, the corresponding tests, the `docs/git-workspace.md` bilingual pair, the related `plans/fullstack-design` sections, and the Agent Note.
- Non-goals: see the section below.

## Verification

```sh
cd apps/api && uv run pytest tests/m5-09-git-candidate tests/m5-10-placeholder-eval tests/m5-11-evolution-recovery tests/bugfix-11-prepare-resume tests/bugfix-09-git-push-provider tests/bugfix-63-real-eval tests/m12-03-real-patch-eval tests/m24-01-git-single-ref-workspace -q
pnpm test:api
pnpm verify:flow && pnpm verify:docs
```

- Expected: on a temporary bare remote, `git for-each-ref refs/heads` lists `refs/heads/evo-candidate/{date}-{runId}-r1` and `refs/tags` gains no candidate; acceptance fast-forwards the run branch and deletes the candidate branch; rejection deletes only the candidate branch and leaves the run branch untouched; `HE_GIT_PUSH=false` and push-failure backoff behave as before; the legacy `*/candidate/rN` tag compatibility cases pass.

## Acceptance

- On normal paths every remote candidate ref lives under `refs/heads` with a prefix that never conflicts with the run branch; `ls-remote --tags` shows no new candidate tags.
- Acceptance amend + fast-forward, rejection deletion, crash recovery, and push-failure `blocked(push)` semantics match the current behavior, with all existing cases green.
- A historical run's legacy tag candidates resolve and clean up correctly on the accept/reject paths, with no data migration.
- Invalid candidate prefixes (protected names, the run branch name itself, or prefix conflicts) are rejected by format validation with tests locked in.
- The `docs/git-workspace.md` bilingual pair and the design-doc sections are revised in sync, with `verify:docs` green.

## Gates and CI

- `pnpm lint:api`, `pnpm typecheck:api`, `pnpm test:api`, `pnpm test:gates`.
- `pnpm verify:flow`, `pnpm verify:docs`, `pnpm record:i18n -- .agents\flow\issues\bugfix-candidate-branch-push.md`.
- PR title contains `(#N)` (after `flow:sync` backfills the remote number).

## Non-goals

- No changes to patch generation, the evaluation contract, clustering, or frontend display; the `ref` field reaching the eval gateway only changes value, not meaning.
- No change to run branch naming (`evo/{date}-{runId}`) or its fast-forward push semantics.
- No migration of historical DB data and no bulk deletion of existing candidate tags; cleanup happens only on the accept/reject/recovery paths that actually touch them.
- No change to the `HE_GIT_PUSH` / `HE_GIT_PUSH_URL` / provider fork mechanics or the credential policy.
