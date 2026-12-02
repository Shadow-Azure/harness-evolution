# Agent Note: Multi-select source labels in candidate rules

Status: proposed

English | [中文](2026-12-02-candidate-source-label-multi.md)

## Problem

A potential bad-case candidate rule models one rule as one source name. Covering several sources means adding a rule per source; the source-name field has no multi-select and no all-selected default. The "bad cases already reported by this source" panel's label filter is already multi-select and defaults to all, but it only filters the preview and never enters the rule, so it can be mistaken for rule scope. The workspace overview's "bad case report source" already has a mature multi-select, select-all and clear interaction; candidate rules lack the equivalent.

## Decision

Upgrade "source name" in the UI to multi-select "source labels"; a new rule selects every Skill/Agent with reports in the current kind by default. On save, the N labels expand into N existing `SourceRule` entries (one `name` each, same `types` and `relation`), deduplicated by `(kind, name, types, relation)`. On read, group them back into one card by `(kind, types, relation)`. A multi-label card shows the union of its sources' reports by default and can switch to one source; the report-label filter keeps its array semantics, rendering every label selected by default with select-all/clear. The approach changes no contract, database, matcher, `policy_version` or historical snapshot; existing single-source policies need no migration.

## Alternatives considered

Change `SourceRule.name` to `names: string[]` directly. It is more direct and lets the preview endpoint query several sources at once, but it also changes OpenAPI, generated types, matching, validation, the version hash and historical policy reads; the only gain is skipping read-time grouping. With no rule-level cross-source semantics yet, ship the behavior through UI expansion and upgrade the contract when group-level ordering or similar needs appear. Another alternative, making only the right-hand label filter multi-select, already exists and only affects display; it cannot satisfy source-scope multi-select.

## Consequences

Production implementation still needs one frontend change: multi-select source cards, all-selected defaults, grouped reads and expansion on save; the backend preview endpoint stays as is, with multi-source unions merged from parallel frontend requests, and a suggested cap of 20 labels per rule. When reading a historical policy, a name with no reports in the current window stays visible and marked "no reports in this window" rather than disappearing silently. If source counts or rule-level cross-source semantics grow, revisit the `names` array contract; that change needs its own design for historical-policy compatibility and `policy_version`.
