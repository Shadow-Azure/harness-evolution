# Agent targets accept a direct Markdown definition path

English | [中文](bugfix-agent-md-file-path.md)

```yaml flow
kind: issue
id: bugfix-125
milestone: bugfix
depends: []
priority: P2
status: ready
scope:
  - apps/api/**
  - apps/web/**
  - packages/**
  - docs/**
  - plans/**
  - .agents/**
adr: [../../notes/implemented/bug-fix/2026-12-07-agent-md-file-path.md]
github:
  number: 861
  url: https://github.com/Shadow-Azure/harness-evolution/issues/861
```

## Background

Agent target configuration currently accepts only a directory-form subdirectory and the server always reads `{sub_dir}/AGENT.md` (with `agent.md` as a case fallback) as the definition. This mismatches how agents actually ship: a Claude Code subagent is itself a single Markdown file (for example `.claude/agents/explore.md`, YAML frontmatter plus body), and no file named `AGENT.md` exists in such repositories. The eval-platform adapter already tolerates the `agents/<name>.md` form (`_platform_asset_path` strips the `.md` suffix), but target validation, content resolution, the workspace directory check, and candidate patch allowed paths still treat the value as a directory, so entering `agents/explore.md` directly fails at the `subdirectory` stage with "target subdirectory is not a directory", or is read as `agents/explore.md/AGENT.md` and returns `TARGET_CONTENT_UNRESOLVED`.

## Goals

- The agent member subdirectory field accepts two forms: directory form reads `{sub_dir}/AGENT.md` (with `agent.md` as a case fallback), file form treats the `.md` file itself as the definition.
- The file form works end to end: target version resolution (body hash), definition freeze snapshot, workspace preparation check, and candidate patch allowed paths.
- Skill and knowledge members keep the directory form unchanged: skills already follow the "directory + SKILL.md" convention and knowledge subdirectories are document scope prefixes.
- The web form and wizard copy explain both forms, and error messages stop implying a directory is the only option.

## Design authority

- [18 §Multi-member evolution target](../../../plans/fullstack-design/18-multi-member-evolution-target.md): the member-level `sub_dir` contract and the current "read `{sub_dir}/SKILL.md` or `AGENT.md` per member" freeze; this issue adds the file form for agents on top of it.
- [15 §V1/V2 gap analysis](../../../plans/fullstack-design/15-v1-v2-gap-analysis.md): the agent body comes from `AGENT.md` (with `agent.md` as a case fallback) to compute `definition_hash`; the file form only changes how the definition file is located, not the body-hash semantics.
- [05 §API design targetVersion semantics](../../../plans/fullstack-design/05-api-design.md): bare git refs read `repoUrl/subDir/SKILL.md` or `AGENT.md` and produce a `digest:` with stable error semantics; the file form reuses the same resolver and error surface.
- [Claude Code official docs: create custom subagents](https://code.claude.com/docs/en/sub-agents): a subagent is a single `.claude/agents/<name>.md` definition file.

## Implementation

1. Add a shared path helper in `service/evolution`: a `subDir` ending in `.md` (case-insensitive) is the file form and splits into parent directory plus file name; anything else stays directory form.
2. `targets.py` member validation: only agent members accept the file form; a `.md`-suffixed subdirectory on skill/knowledge still fails with `sub_dir_format`.
3. `target_content.py` resolution: the agent file form reads that file directly and computes `digest:` with the unchanged `definition_file_hash` pipeline, still returning `TARGET_CONTENT_UNRESOLVED` on failure; directory form behavior is unchanged.
4. `target_definition.py` freeze: the file form reads that file and records the actual file path in the snapshot `path`.
5. `third_party_api/git/workspace.py`: the `git cat-file -t` check accepts `blob` for the file form while the directory form still requires `tree`.
6. `patch_source.py` allowed paths: the file form admits the file itself plus its subtree (candidate patches still write `{sub_dir}/.harness-evolution/`).
7. Web `TargetFormDialog`: the agent member subdirectory placeholder and hint describe both forms; `LaunchWizard` error copy is updated accordingly.

## Implementation steps

1. Write the path helper and member validation change with validation unit tests.
2. Update resolver and freeze file-form reads with resolution unit tests.
3. Update the workspace check and patch allowed paths with integration unit tests.
4. Update the web form hints and wizard copy with component tests.
5. Add an Agent Note; run the gates and open the PR.

## Dependencies and boundary

- Dependencies: none.
- Delivery boundary: agent definition file location across the four backend modules above, the target form/wizard copy, the corresponding tests, and an Agent Note; no database column changes, no OpenAPI field changes, no matching semantics changes.
- Non-goals: skills and knowledge do not get the file form; no remote URLs or out-of-repo paths; no body-hash normalization changes; no migration of existing configurations.

## Verification

```sh
cd apps/api && uv run pytest tests/m28-01-multi-member tests/m13-01-body-hash-attribution -q
pnpm test:web -- TargetFormDialog
pnpm verify:flow && pnpm test:gates
```

- Expected: an agent member with `subDir=agents/explore.md` passes validation, resolves a `digest:` from the file, passes the workspace check, and gets patch allowed paths covering the file; a skill member with a `.md`-suffixed subdirectory is still rejected; the directory form regresses nothing.

## Acceptance

- Both agent forms behave consistently across version resolution, freeze, workspace, and patch stages, locked by tests.
- The skill/knowledge directory constraint and existing error codes are unchanged, with `sub_dir_format` still covering invalid paths.
- Both forms are visible in the web hints, and wizard error copy no longer claims an agent must be a directory.
- All relevant gates are green: `pnpm test:api`, `pnpm lint:api`, `pnpm typecheck:api`, `pnpm test:web`, `pnpm verify:flow`.

## Gates and CI

- `pnpm test:api`, `pnpm lint:api`, `pnpm typecheck:api`, `pnpm typecheck:web`, `pnpm test:web`.
- `pnpm verify:flow`, `pnpm test:gates`, and the `pnpm record:i18n` pairing check.

## Non-goals

- Skill or knowledge targets do not accept single-file definitions.
- No extensions other than `.md` inside the repo, and no out-of-repo or remote file references.
- No changes to Session association, body-hash matching, or cache-key semantics.
