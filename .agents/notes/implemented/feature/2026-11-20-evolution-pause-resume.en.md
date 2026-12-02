# Agent Note: Evolution safe boundary pause

Status: implemented

English | [中文](2026-11-20-evolution-pause-resume.md)

## Problem

Evolution lacks user-controlled recoverable pause. Abnormal interruption leaves uncertain side effects and does not provide pause semantics.

## Decision

Persist durable control separate from execution stage: persist intent, save artifacts at safe boundaries and release the worker; resume the same run, commit and external evaluation ID. Submitted evaluation may continue, with results collected without progression. Initial run and job creation share one transaction; claiming and pausing lock the run first. A failure racing with pause keeps blocked evidence and disables automatic retry. Historical runs with unprovable frozen inputs fail explicitly. Recovery chooses stages from durable workspace publication and per-cluster turns, retaining completed evaluations and persisted decisions. Local candidate replay restores the selected branch and frozen push target to avoid duplicate side effects.

## Alternatives considered

turn-only pause waits too long. Killing tasks can leave partial state or uncertain publication. Reusing blocked conflicts with automatic retry. Waiting inside a handler holds the serial worker.

## Consequences

All schedulers, conditional writes, restart recovery, evaluation timeouts and workspace retention must agree. Pause cannot guarantee immediate external compute cancellation or allow editing frozen input.

Browser regression protocol requests and HTTP waits require deadlines. Disconnection must settle pending requests and release resources so acceptance cannot wait indefinitely. Stage logs locate timeout boundaries without replacing business assertions. Normal stage images are collected only when retaining artifacts; failure diagnosis remains bounded. Behavioral acceptance does not depend on discarded screenshots that have no image assertions.

Only blocked runs can be permanently cancelled. A pending request retains target occupancy during cleanup. The request transaction retires queued work. Claimed stages and attribution children retain their execution records until their owner exits. An expired lease cannot establish handler exit. Same-host recovery can verify process death, while unconfirmed foreign claims remain pending. Cancellation preserves blocked evidence and accepted external operations. Repeating the request retries cleanup acknowledgement.
