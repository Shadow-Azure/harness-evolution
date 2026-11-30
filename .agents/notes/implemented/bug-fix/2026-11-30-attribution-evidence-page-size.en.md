# Agent Note: Attribution evidence page capacity

Status: implemented

English | [中文](2026-11-30-attribution-evidence-page-size.md)

## Problem

In restricted attribution mode on Linux, Claude must extract the byte cursor from each `read_evidence` response before it can request the next page. At 16 KiB per page, serial model calls for long traces consume the attribution time budget. Long real sessions on the intranet exposed this capacity gap.

## Decision

Read at most 262,144 bytes per page. The file allowlist, path checks and UTF-8 cursor continue to bound reads. Declare the largest inline text limit Claude Code supports for `read_evidence` to leave room for large pages and their JSON serialization. Restricted mode exposes evidence reading and report writing, so the model needs the evidence and cursor directly in the response. See [Claude Code MCP response limits](https://code.claude.com/docs/en/mcp#raise-the-limit-for-a-specific-tool).

## Alternatives considered

Increasing the attribution timeout alone would leave the number of model calls unchanged. Reading entire files would let the size of each response grow with the evidence.

## Consequences

Reading 1 MiB of evidence takes roughly four calls, down from roughly 64. Each page can consume more model context, and actual duration still depends on the evidence and Provider. Tracked in [GitHub issue #682](https://github.com/Shadow-Azure/harness-evolution/issues/682).
