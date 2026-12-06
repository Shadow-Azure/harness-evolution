# Roadmap

English | [中文](roadmap.md)

```yaml flow
kind: roadmap
milestones:
  - m1
  - m2
  - m3
  - m4
  - m5
  - m6
  - m7
  - m8
  - m9
  - m10
  - m11
  - m12
  - m13
  - m14
  - m15
  - m16
  - m17
  - m18
  - m19
  - m20
  - m21
  - m22
  - m23
  - m24
  - m25
  - m27
  - m28
  - m30
  - bugfix
```

## Vision

Harness Evolution connects traceable Claude Code sessions, reported problems, and attribution evidence to diagnose and improve coding agents. V2 makes workspaces the data and permission boundary and closes the loop between trace evidence, object attribution, and evolution runs.

## Milestone sequence

- **m1 Engineering foundation and quality gates**: FastAPI, Vue 3, dual-dialect storage, contracts, identity, jobs/SSE, and meta-gates.
- **m2 Trace data and normalization**: fixtures, local import, normalization, agent trees, idempotency, query APIs, and scheduling.
- **m3 Session browsing and execution flow**: list, overview, agent graph, deep links, and performance budgets.
- **m4 Problems and attribution**: V1 bad cases, probes, problem cards, error detail, and read-only attribution.
- **m5 Evolution loop**: targets, runs, six stages, events, git candidates, and placeholder evaluation.
- **m6 Real integration and delivery**: real upstream, contracts, execution, and clustering upgrades.
- **m7 Identity and workspace boundary**: one global admin, workspace roles, auth-provider seam, routing, and administration.
- **m8 Workspace data plane and overview**: ingest, quota, latest sessions, overview, and time filters.
- **m9 Session evidence and object revisions**: runtime identity, parser factory, completion, revisions, file evidence, trigger coordinates, and knowledge-document evidence.
- **m10 Attribution pipeline and seven-step evolution**: potential matching, cache, candidates, wizard, and run detail.
- **m11 Multi-attribution experience and V2 cutover**: lane DAG execution flow, multi-attribution detail, target overview, cross-stack verification, and retirement.
- **m12 Real integrations and algorithm delivery**: live upstream, contracts, patch/evaluation, and platform-quality debt.
- **m13 Attribution identity and post-process anchors**: normalized body-hash matching for skill/agent/knowledge, tag/document-revision resolution, and an explicit last trigger for post-processed cases.
- **m14 Problem-card display aligned with the prototype**: session cards lead with the description and carry type/object badges, the full case ID, and an association row.
- **m15 Production Claude Code operations**: the deploy pipeline installs Claude Code and injects model configuration without root or Node.js on the server.
- **m16 Production data directory and deploy writability**: systemd-owned directory, absolute `HE_DATA_DIR`, deploy write checks.
- **m17 Target-card version labels**: refs and short commits replace digests; merge aliases.
- **m18 Production git egress proxy and fallback**: local Xray/VLESS proxy, Secret injection, git-only wiring, and a health circuit breaker.
- **m19 Production single-ref target-content reads**: shallow per-ref caching instead of a full mirror.
- **m20 Launch-wizard Session association display**: short labels with full-title tooltips, four columns on one row; association and counting stay unchanged.
- **m21 Run detail aligned with the prototype**: the run detail page follows the V2 prototype for goal-and-input, workspace collapse, and the execution-log tab.
- **m23 Run list aligned with the prototype**: history cards gain workspace, potential-policy, and cache labels, and the creator leaves the list meta.
- **m24 Single-ref clones and iterative pushes for run workspaces**: run workspaces fetch only the target ref, the cache hits and refreshes per target + ref, and push URLs and git observability are added.
- **m25 Session-scoped parser and trace selection**: can_parse selection and subclass session links.
- **m27 Project introduction and README showcase**: rewrite the README around a capability map, one key screenshot and quick start, paired in Chinese and English while keeping the demo-data boundary.
- **m28 Multi-member evolution target in one repository**: one configuration holds several skills or agents from the same repository, sharing the repository, baseline, test projects, and primary metric; each member freezes its own definition and associates its own bad cases, and one run evolves the whole set.
- **m30 Multi-tenant unified sign-in**: authentication providers become a factory; a signed-cookie stub redirects to unified sign-in and passes on return with the cookie, provisioning users on first sign-in; `.env` selects the provider and an unset value keeps the current behavior.

## Delivery rules

- Every issue uses linked `plans/fullstack-design` sections as authority; the M9 evidence gate precedes M10 matching and attribution.
- Every issue passes repository gates and focused verification before merge.
- CI uses synthetic or sanitized fixtures; raw sessions, prompts, document bodies, and production credentials never enter the repository.
- Remote flow objects are closed rather than deleted; `pnpm flow:sync -- --retire-missing` is the only retirement path.
