# Agent Note: Attribution feedback revisions and pre-clustering review

Status: implemented

English | [中文](2026-12-02-attribution-feedback-review.md)

## Problem

A single bad case can have several evaluated targets. Cache-key updates can replace a platform report under the same ID. Attaching feedback to that mutable ID can pair a correction with the wrong reasoning. Operators also need to adjust inputs for one run while preserving the case history.

## Decision

Each fresh attribution receives an output ID. The service derives a revision from the persisted output, target, execution manifest and analysis time. It archives the revision in the transaction that writes the report and candidate pointer. Cache hits reuse the revision. A historical report is archived from its visible record on first feedback. The authenticated reviewer has one current assessment per revision and an audit history.

When an operator enables manual review at launch, the prepare job releases its worker at step 4. Exclusion, restoration and confirmation share the run row lock and membership version. Confirmation freezes inputs and queues continuation in one transaction. The operator can explicitly finish an empty run. An open drawer can still save its annotation if another operator confirms first.

## Alternatives considered

Editing the candidate match would alter policy history. Separate votes per surface would count cache hits as additional training samples.

## Consequences

Snapshots retain the evolution object and member IDs so objects with the same member name can be distinguished. Filter `attribution_feedback_snapshots` by reporter, target, Skill and prompt hash. Join `attribution_feedback_votes` on `revision` for direction, reasons and expected conclusion. The snapshot's `record` holds the original report. Its `context.origin` references the generating batch and its input and prompt archives. Missing historical provenance stays null. The viewing run and cache use live in `attribution_feedback_events`. The [database test](../../../../apps/api/tests/attribution/test_feedback.py) exercises the scenario query and cache overwrite.
