# Agent Note: Agent target definitions accept the single-file form

Status: implemented

English | [中文](2026-12-07-agent-md-file-path.md)

## Problem

Target configuration pins an agent member's `subDir` to "a directory that contains `AGENT.md`", while an agent's real shape is a single Markdown file: a Claude Code subagent is `.claude/agents/<name>.md` (frontmatter plus body) and such repositories usually contain no file named `AGENT.md`. When a user enters `agents/explore.md` for a real repository, target version resolution looks for `agents/explore.md/AGENT.md` and returns `TARGET_CONTENT_UNRESOLVED`, and workspace preparation fails at the `subdirectory` stage with "target subdirectory is not a directory", so the configuration is unusable. The eval-platform adapter has long tolerated `agents/<name>.md` (`_platform_asset_path` strips the `.md`), so validation and resolution were stricter than their own consumer — the two layers contradicted each other.

## Decision

- An agent member's `subDir` accepts two forms: directory form reads `{sub_dir}/AGENT.md` (with `agent.md` as a case fallback), and file form treats a path ending in `.md` (case-insensitive) as the definition itself. The distinction lives in one place, `split_definition_file_path` in `service/evolution/definition_path.py`, shared by validation, content resolution, and freeze.
- The file form widens agents only: skills already follow the "directory + SKILL.md" convention and a knowledge `subDir` is a document scope prefix, so a `.md`-suffixed `subDir` on either still fails with `sub_dir_format`.
- The whole chain aligns: `TargetContentResolver` and `TargetDefinitions.freeze` read that file directly and keep the unchanged body-hash pipeline; the workspace `git cat-file -t` check accepts `blob` for the file form; patch allowed paths reuse the `X/**` semantics unchanged (the applier already treats `X/**` as including `X` itself).
- Body hash, Session association, cache keys, and the error surface (`TARGET_CONTENT_UNRESOLVED` plus reason) are all unchanged; the file form only changes how the definition file is located.

## Alternatives considered

- **Splitting `subDir` into `dir` + `file` fields**: rejected. It touches database columns, OpenAPI, and the web form, and the migration cost dwarfs the benefit; the directory form already encodes an implicit "subdirectory + fixed file name" mapping, and the file form merely makes that implicit mapping explicit.
- **Opening the file form for skills and knowledge too**: rejected. A skill's real shape is a directory (`SKILL.md` plus companion assets), and a knowledge `subDir` is a retrieval scope rather than a definition path; widening them would only introduce a configuration surface that mismatches reality.
- **Converting a `.md` path into directory + file name in the frontend only**: rejected. Validation lives in the backend, so a conversion that bypasses it would mask the contradiction instead of resolving it, and the server would still join the wrong path.

## Consequences

- Users can paste a Claude Code repository's `.claude/agents/<name>.md` path straight into an agent member, and version resolution, freeze, workspace preparation, and candidate patching behave consistently, each locked by tests.
- A real directory whose name ends in `.md` (such as `docs/faq.md/`) can no longer be a skill/knowledge member `subDir`; that is deliberate tightening, not a regression, because that shape was never covered by a defined semantic.
- Windows checkout path length remains a pre-existing constraint for git content reads (`git show` fails with Filename too long once the mirror path exceeds `MAX_PATH`); this issue's worktree tripped it once, unrelated to this decision, kept as a separate observation. Reference: [issue](../../../flow/issues/bugfix-agent-md-file-path.en.md).
