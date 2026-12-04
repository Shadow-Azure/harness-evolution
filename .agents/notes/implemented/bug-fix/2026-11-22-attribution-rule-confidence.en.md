# Agent Note: Case confidence comes from the attribution engine

Status: implemented

English | [中文](2026-11-22-attribution-rule-confidence.md)

## Problem

Step four needs the executing engine’s confidence in its case verdict. The offline engine can measure reproducible evidence completeness. The local Agent also reads the trace and object definition and can weigh direct evidence, conflicts and gaps when it decides. [Three-signal rule design](https://github.com/Shadow-Azure/harness-evolution/issues/491) · [Backend design §5.5.2](../../../../plans/fullstack-design/07-backend-implementation.md)

## Decision

- The local Agent assesses a finite score from 0 to 1 for any of the three verdicts in the same call and submits it with `--confidence`. The script, tool and report verifier accept the same range. The analysis explains the assessment.
- The offline `rule-v1` engine counts three signals. These are comparable order (`order=comparable`), matching reported and attributed object names, and direct version proof from the reported revision or bare body hash matching the resolved revision.
- Positive `rule-v1` verdicts score 0.9, 0.8, 0.5 or 0.3 for three down to zero votes. Direct version proof with a conflicting object identity scores 0.2.
- A non-target `rule-v1` verdict takes the complement of evidence completeness. An order-unknown case that names the object and exact version scores 0.2. A case with no signal scores 0.7.
- The rule engine uses the candidate’s frozen `order_state`, the reported object and version, and the selected target’s name and revision. This engine scores `inconclusive` as zero.
- Version proof only accepts the resolved revision (`tag:` / `digest:` / `provider:`), never the run's selected version: the selected version is not part of the cache key, so including it would let one cache key produce different scores and still share the cached row.
- The optional "low-confidence stays out of clusters" gate ships as two constants (switch `False`, threshold 0.6) and is not wired in this issue; enabling it also needs the cluster-input query change.

## Alternatives considered

- **A separate model call to score each report** adds an inference per case. The model that evaluates the evidence can supply both outputs together, and cache hits reuse the stored score.
- **Use the matcher's session-level version match as version proof**: session association already requires that match, so the signal would be constantly true and could not distinguish cases. Prepare retries also do not re-run the matcher, they only reload candidates and evidence, so the score would stop being reproducible from the same evidence.
- **Use historical cases' failures as the object's known failure signatures**: that needs a new cross-case query and a new persisted surface, beyond this issue's boundary of changing only the confidence produced by the attribution write path. The signature starts as the object name the bad case declares, matching the matcher's name-only same-object rule; a more detailed error fingerprint can extend the same signal function later.
- **Keep a fixed 0.7 for non-target**: it conflicts with "confidence means confidence in the conclusion" and is equally unexplained; the complement makes the semantics consistent.

## Consequences

- New reports carry the same score in the file, V2 JSON, database column and public reads. Readers map the historical `CONFIDENCE_NOT_REPORTED` warning to null, preserving the original report revision referenced by feedback. Reuse reads the stored report and retries use frozen inputs.
- The failure signature is an object name, not an error-text fingerprint; a cross-object case that carries the same version lands in the contradictory band (0.2). That conservative choice is intentional. Name-only comparison aligns with the matcher: catalog sync defaults a missing upstream `object_type` to `skill`, so including the type would mark legitimate self reports as contradictory.
- The low-confidence gate remains an off switch with no consumer today; its threshold of 0.6 sits above the one-vote 0.5 band, so wiring it later treats one-vote, zero-vote, and contradictory cases as low confidence. It is a reserved design slot, not a defect of this issue.
- The unit matrix pins 0/1/2/3 votes and the contradictory signal; the engine and the runner each have one integration assertion.
