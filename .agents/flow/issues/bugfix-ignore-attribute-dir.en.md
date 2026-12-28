# Ignore the attribute directory in .gitignore

English | [中文](bugfix-ignore-attribute-dir.md)

```yaml flow
kind: issue
id: bugfix-130
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - .gitignore
  - attribute/README*
  - docs/attribution-workspace*
  - docs/README*
  - docs/architecture*
  - scripts/doc-budgets.manifest.json
  - .agents/flow/issues/bugfix-ignore-attribute-dir*
  - .agents/notes/implemented/process/2026-12-28-ignore-attribute-dir*
adr: [../../notes/implemented/process/2026-12-28-ignore-attribute-dir.md]
github:
  number: 878
  url: https://github.com/Shadow-Azure/harness-evolution/issues/878
```

## Background

The repository-root `attribute/` directory is the default output location for attribution runtime data in development; the API writes Skill snapshots, evidence archives, logs and reports there. `.gitignore` excludes runtime data through `attribute/`, `/attribute/*` and three README whitelist entries while still tracking the three `attribute/README*.md` documents, so the `attribute` directory remains in the repository tree. The user asked to add the whole `attribute` directory to `.gitignore`. The documents are standing current-state documentation and belong under `docs/` under “one fact, one home”; they must not be ignored or lost with the runtime directory.

## Goals

- Root `.gitignore` ignores the whole directory with the single `attribute/` rule and keeps no whitelist for the documents.
- Move the three attribution-workspace documents into `docs/`, register them in the documentation map, word budget and bilingual pairing, and keep all content.
- Update document references and budget registration with the move; gates pass.

## Design authority

- [07 Backend implementation § attribution Skill package directory](../../../plans/fullstack-design/07-backend-implementation.md): the default attribution package directory is `attribute/<workspace>/attribute_skill/uploads/<package_id>/`; the runtime directory is not source or documentation.
- [docs/AGENTS.md](../../../docs/AGENTS.md): one fact, one home; current-state documents live in `docs/`; standing documents register a budget and the index.
- [.gitignore](../../../.gitignore): the single source of ignore rules.

## Implementation

- `.gitignore` drops `!/attribute/`, `/attribute/*` and the three README whitelist entries, keeping only `attribute/`.
- Move `attribute/README.md`, `attribute/README.en.md` and `attribute/README.i18n.yaml` to `docs/attribution-workspace.md`, `docs/attribution-workspace.en.md` and `docs/attribution-workspace.i18n.yaml`, updating the language switch and the opening paragraph.
- Register the new document in `docs/README.md`/`docs/README.en.md`; point the workspace link in `docs/architecture.md`/`.en.md` at the new page; change the budget key in `scripts/doc-budgets.manifest.json` to `docs/attribution-workspace.md`.
- Add an Agent Note recording the migration and ignore decision.

## Implementation steps

1. Move the three documents and update the language switch and opening wording.
2. Simplify the attribute rules in `.gitignore`.
3. Update the documentation map, architecture links and word budget, and re-record bilingual pairing.
4. Run documentation and flow gates, then open the PR.

## Dependencies and boundary

- Dependencies: none.
- Boundary: only `.gitignore`, the three documents above, the documentation map and architecture links, the word budget, the flow record and the Agent Note; runtime code, historical flow issue scopes and other tracked content stay unchanged.

## Verification

```sh
git check-ignore -v attribute/ws/attribute_output/batch/case/probe_report.json attribute/README.md
git ls-files attribute
pnpm verify:docs
pnpm verify:flow
```

- `git check-ignore` matches `attribute/` in `.gitignore`.
- `git ls-files attribute` is empty; the repository no longer tracks anything under `attribute/`.
- Documentation and flow gates pass.

## Acceptance

- The repository ignores the whole runtime directory with the single `attribute/` rule; new files and directories never appear in `git status`.
- The documents are readable at `docs/attribution-workspace*.md`; the documentation map, budget and bilingual pairing are registered and consistent.
- Links in `docs/architecture*.md` resolve and gates pass.

## Gates and CI

- `pnpm verify:docs`, `pnpm verify:flow`, `pnpm lint:docs`, `pnpm test:gates`.

## Non-goals

- Do not change attribution code or migrate historical runtime data.
- Do not change the scope of historical flow issues.
