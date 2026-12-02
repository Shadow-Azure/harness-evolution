# Harden two real-browser E2E flake sources

English | [中文](bugfix-e2e-flake-hardening.md)

```yaml flow
kind: issue
id: bugfix-98
milestone: bugfix
depends: []
priority: P2
status: ready
scope:
  - tests/**
  - .agents/**
adr: []
github:
  number: 744
  url: https://github.com/Shadow-Azure/harness-evolution/issues/744
```

## Background

On 2026-12-02 the CI e2e lane of PR #736 (a pure `.agents/flow` docs change) failed both attempts on two different tests: `m5 target configuration and attribution-skill binding support admin CRUD and member read-only` first failed with `Runtime.evaluate: Inspected target navigated or closed`, and after the retry `m4 problem cards keep description links clickable above the select button` failed with `pressed 'true' !== 'false'`. Main CI was green at the same time, so both are flakes rather than regressions: when a cross-document navigation destroys the execution context while `waitForDocument` in `tests/support/runtime.mjs` polls `Runtime.evaluate`, CDP returns a transient error and the current code throws it straight at the test; in `tests/e2e/m4-problem-cards.test.mjs` the link test dispatches `Input.dispatchMouseEvent` only after assertions and two further CDP exchanges following the coordinate measurement, so on a slow runner a layout shift lands the click on the card-covering `button.problem-row` and activates the card. Slow runners widen both race windows; the lane has recent single-test failures that passed on retry across several PRs.

## Goals

- `waitForDocument` treats "execution context destroyed by navigation" transient CDP errors as not-ready for that poll and keeps polling until the existing timeout instead of failing the whole test.
- The m4 description-link test re-measures the link right before dispatching the mouse events and requires `elementFromPoint` to hit the link; if a click still misses and activates the card, the test reloads the page and retries with fresh coordinates, so the "clicking the link does not activate the card" assertion only applies to clicks that truly hit the link.

## Design authority

- [Frontend design §10 Build, performance and quality gates](../../../plans/fullstack-design/03-frontend-architecture.md): test runs share one configuration between CI and local; this issue only makes the CDP harness closer to that determinism and changes no tested behavior.
- Current code is the authority: the `waitForDocument` poll in `tests/support/runtime.mjs` and the link click sequence in `tests/e2e/m4-problem-cards.test.mjs`.

## Implementation

- `tests/support/runtime.mjs`: a single `Runtime.evaluate` failure inside the `waitForDocument` poll that matches transient navigation errors ("Inspected target navigated or closed" and similar context-destroyed messages) counts as not-ready for that turn; timeout semantics unchanged.
- `tests/e2e/m4-problem-cards.test.mjs`: the link click becomes a measure-verify-dispatch-check loop (measure and require a hit, dispatch press/release immediately, verify the card stayed inactive); wait briefly and re-measure on a miss, reload the page and start over on a mis-activation, with bounded retries.
- An Agent Note records both race mechanisms and the fix contract.

## Implementation steps

1. Harden `waitForDocument` transient error tolerance.
2. Rewrite the m4 link click sequence as the measure-hit-dispatch-check loop.
3. Run the target tests and gates locally, push, and watch the CI e2e lane.

## Dependencies and boundary

- Dependencies: none
- Non-goals: no production code or tested-behavior changes, no e2e timeout budget changes, no new test framework, no handling of other tests' failures (such as m11-04).

## Verification

```sh
pnpm test:e2e -- "m4 problem cards"
pnpm test:e2e -- "m5 target configuration"
pnpm test:gates
```

- All three commands exit 0; the target tests pass and `test:gates` is green.

## Acceptance

- `waitForDocument` no longer throws transient navigation races during polling and only fails on timeout.
- The m4 test keeps its assertion semantics: when the link is truly hit the card must not activate; misses and mis-activations retry within bounds.
- Local target tests and `test:gates` pass; the PR branch CI e2e lane turns green.

## Gates and CI

- GitHub Actions e2e lane; `pnpm test:gates`; `pnpm verify:flow --diff` (PR title contains `(#N)`).

## Non-goals

- No CDP harness rewrite, no `HE_E2E_TIMEOUT_MS` change, no touching failures outside the m4/m5 tests.
