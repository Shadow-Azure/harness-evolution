# Agent Note: E2E CDP navigation races and the link-click flake contract

Status: implemented

English | [中文](2026-12-02-e2e-cdp-navigation-flake-hardening.md)

## Problem

The real-browser E2E suite talks to CDP directly, and two races turned the pure docs PR #736's e2e lane red on slow runners. First, when `waitForDocument`'s `Runtime.evaluate` poll collides with a cross-document page navigation, the execution context is destroyed, CDP answers `Inspected target navigated or closed`, and that turn's error is thrown straight at the test — the m5 target configuration test failed wholesale this way. Second, the m4 description-link test dispatches the mouse events only after assertions and two further CDP exchanges following the coordinate measurement; when the layout shifts in that gap the click lands on the card-covering `button.problem-row`, the card activates, and the `pressed 'true' !== 'false'` assertion fails. Neither relates to tested behavior, but each failure burns a full-suite retry, and a retry that flakes on a different test cannot be attributed.

## Decision

`waitForDocument` treats context-destroyed transient CDP errors (`Inspected target navigated or closed`, `Cannot find context with specified id`) as not-ready for that poll turn and keeps polling to the original timeout; every other protocol error is rethrown unchanged. The m4 link click becomes a measure-require-hit-dispatch-check loop: measure and require `elementFromPoint` to hit the A, dispatch press/release immediately, then verify the card stayed inactive. A measurement miss waits 100ms and re-measures (at most 20 times); a mis-activation reloads the page and starts over (at most twice). Assertion semantics are unchanged — only a click that truly hits the link counts as evidence that "clicking the link does not activate the card" (bugfix-98).

## Alternatives considered

Not moving retries up to the lane level with repeated full-suite runs — expensive, explains nothing, and the e2e budget does not allow it. Not adding indiscriminate automatic retries to `Runtime.evaluate` — that would mask non-transient protocol errors and stretch the real failure path. Not switching m4 to a synthesized JS `click` — that bypasses real hit-testing and loses the tested property "the description link is clickable above the select button"; nor deactivating the card after a suspicious click and asserting then — a stray click would slip through silently.

## Consequences

Navigation races become ordinary waits instead of random reds, bounded retries absorb slow-runner layout shifts, and the e2e lane's red moves closer to a genuine regression. Timeout semantics are untouched: tests that never settle still fail on the original timeout. In the worst case the m4 test pays for two extra full page reloads; the tolerance surface of `waitForDocument` covers only the two known context-destroyed messages, and a newly observed transient message needs to be added explicitly.
