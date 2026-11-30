# Raise the attribution evidence page limit to 256 KiB

English | [中文](bugfix-attribution-evidence-page-size.md)

```yaml flow
kind: issue
id: bugfix-80
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/app/third_party_api/ai_agent/attribution_case_tools.py
  - apps/api/tests/attribution/test_case_tools.py
  - .agents/**
adr:
  - ../../notes/implemented/bug-fix/2026-11-30-attribution-evidence-page-size.md
github:
  number: 682
  url: https://github.com/Shadow-Azure/harness-evolution/issues/682
```

## Background

After the intranet rollout, attribution reads for long real sessions frequently timed out. When bubblewrap is explicitly disabled on Linux, Claude pages through the current case using the restricted `read_evidence` tool. The original 16 KiB limit left too little time for the serial model calls needed by long traces. Reading 1 MiB takes roughly 64 tool calls. The current case allowlist and the path checks define file access independently of the page size.

## Goals

- Raise the evidence page limit to 262,144 bytes so reading 1 MiB takes roughly four calls.

## Design authority

- [07 §5.5.1 AI Agent Provider outbound adapter](../../../plans/fullstack-design/07-backend-implementation.md) places isolated Skill execution in the Provider layer.
- [Claude Code MCP response limits](https://code.claude.com/docs/en/mcp#raise-the-limit-for-a-specific-tool) support a per-tool inline limit. Large results may become file references by default, while restricted attribution exposes only evidence reading and report submission.

## Implementation

- Raise the server page limit and declare a separate MCP text limit for `read_evidence`.
- Verify UTF-8 page boundaries, byte cursors, out-of-scope path rejection, and stdio tool responses.

## Implementation steps

1. Update the page limit and tool metadata.
2. Verify pagination with long synthetic evidence and record the decision in an Agent Note.

## Dependencies and boundary

- Depends on the existing Claude case tools and MCP stdio server.
- Delivery covers the evidence tool, attribution tests, and accompanying flow records.

## Verification

```sh
pnpm verify:flow
pnpm test:api
```

- Use a synthetic UTF-8 file that crosses the 256 KiB boundary to check the first cursor and reassembled content, then verify a full page over stdio.
- Retest attribution duration and the number of tool calls on a long intranet session.

## Acceptance

- A single read takes at most 262,144 bytes, and `next_offset` resumes at a complete character boundary.
- Stdio preserves the large page and cursor, and the path checks continue to reject paths outside the allowlist.

## Gates and CI

- Standard API tests and flow checks.

## Non-goals

- Adjusting attribution timeouts, enabling general file reads, or changing global MCP limits for the Provider.
