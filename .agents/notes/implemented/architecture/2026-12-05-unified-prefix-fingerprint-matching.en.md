# Agent Note: unified prefix-fingerprint matching for SKILL/AGENT targets

Status: implemented

English | [中文](2026-12-05-unified-prefix-fingerprint-matching.md)

## Problem

Claude Code substitutes a Skill invocation's arguments for `$ARGUMENTS` in the injected body. The evolution object reads the template from the repository, while the trace records the instance body with the placeholder already replaced: the sha256 of the two normalized bodies can never be equal, the `digest:` candidate-set intersection misses, the overview splits one logical version into one row per instance digest, and the template bucket frozen as `targetRevision` finds no potential bad case. Argument length is unbounded (multiple lines, embedded newlines), so neither a sliding window nor a set-style hash can pin positions and allow an unbounded gap at the same time.

## Decision

- Matching uses two-layer prefix fingerprints: `line_fingerprint` hashes one line including its trailing newline over UTF-8 bytes with a 61-bit rolling hash (mod 2^61−1, BASE 333331); `body_fingerprints` builds the polynomial prefix sum of those line hashes (BASE 1000003) and stores 16-char hex. Any line range is `(prefix[j] − prefix[i]·BASE^(j−i)) mod M` in O(1).
- The target side finds separator lines by `HE_TEMPLATE_SEPARATOR` (default `$ARGUMENTS`): a separator line belongs to no block, adjacent separators produce empty blocks that are skipped and counted, and a body without a separator is one block. The block list `{lineCount, fingerprint}` is frozen into `evolution_run_targets.blocks` together with `has_separator` (a single block without a separator requires whole-body equality, the old sha256 semantics).
- The trace side computes the fingerprints where Skill injections and Agent prompt-snapshot bodies are already normalized; evidence binding persists them into `agent_events.body_fingerprints`. `definition_hash`, the template digest, the registry, and cache keys stay sha256: fingerprints are only the matching structure.
- Matching is unified ordered block matching: block 0 anchors the head, middle blocks take the earliest hit inside the remaining range, and the last block anchors the tail; all blocks must hit. `match_blocks` is the only implementation and `associated_sessions_from` is the only filter point. Whole-body sha256 equality is the separator-less short circuit, not a new branch.
- Degradation: when fingerprints are missing (not yet backfilled), blocks are empty, or alignment fails, a member with `matchByName` falls back to name matching and one without does not participate; knowledge targets and `digest:`-prefixed inputs have no content to split and keep the legacy candidate-set path.
- The overview loads events before aligning: aligned events count as the template digest bucket and failed ones keep their instance digest; version rows gain `occurrences` and `template`, flagged members also return `separator` and `unmatchedVersions`, and the front end renders only matched versions while folding unmatched ones into a single count.
- Backfill: the parser version rises to 9 with claude-code `replay_scope=all`, so one upgrade replays every stale root to derive the fingerprints; `POST /api/acquisition/replay` gains `workspaceId` to unwaive one workspace and limit the sync job to those roots, and the `rootIds` path also limits the job to the requested roots.

## Alternatives considered

- **10-line sliding window plus positional verification**: fixed windows drift when the gap length changes and need an extra position table; two-layer prefix sums give any block fingerprint by one range subtraction.
- **Set-style existence matching**: it only proves a block appeared, so repeated paragraphs in one template are mis-anchored; ordered matching pins order and both edges.
- **The #776 two-segment scheme**: it only covers one separator and does not split into blocks, so agents and multiple separators need another path; the unified block model keeps separator-less members on the same flow.
- **Keeping whole-body hash equality**: a template with a placeholder and the substituted body are never equal, which is the problem itself.
- **Treating fingerprints as identity**: reports, cache keys, and historical versions would drift with the matching structure; fingerprints only decide whether two segments are the same content while sha256 keeps identity.
- **Bounded replay per workspace**: a new column cannot be derived from the old hash, and replaying only recent roots leaves old Sessions without fingerprints forever; the decision is a full replay plus a manual per-workspace backfill entry.

## Consequences

- The launch path tightens from "associate by name" to "fingerprinted events must align": Sessions that used an older version of the Skill no longer associate with a `main` launch, which is the intended content-derived identity semantics; `matchByName` remains the explicit escape hatch.
- Within the backfill window, an event with NULL fingerprints can only hit through whole-body sha256 equality; otherwise it cannot align and is excluded unless the member opts into `matchByName` (only misses, never mismatches). The overview's unmatched count drops as backfill progresses; that drift is expected.
- The separator only affects later launch snapshots, and changing it never triggers a replay; the trace side never sees it.
- Fingerprint lists store hashes, never body text: line counts and range fingerprints locate blocks but cannot reconstruct the arguments.
- Overview template resolution is bounded by the shared deadline; a version whose content cannot be read falls back to the legacy path instead of blocking the page.
