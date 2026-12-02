# Agent Note: Candidate-rule entry as a full-row state control

Status: proposed

English | [中文](2026-12-02-candidate-rule-entry-redesign.md)

## Problem

Target cards in the evolution-target overview use a footer row for the per-target candidate rules: faint text such as "默认规则" on the left and an outlined "候选规则" button on the right. The label has no subject and the button repeats the noun, so users cannot tell whether it inspects, edits or toggles. Default and custom policies share the same faint text, so scanning targets does not reveal which ones have custom rules. The divider also turns the row into a footer that is easy to miss. Meanwhile the prototype lags behind the implementation and lacks the entry, so later implementation work has no design reference.

## Decision

Turn the entry into a full-row clickable control that sits directly with the target title, before the members and stats, and no longer reads as a footer behind a divider: a slider icon, a "候选规则" label and a state chip on the left, and the verb action "调整 →" on the right. The chip covers three modes: default (neutral), default plus custom · N sources (purple) and custom only · N sources (blue). A `title` describes the mode and an `aria-label` names the target to adjust. Disabled targets keep the same entry with a lower-contrast chip. The prototype adds examples of all three policies plus a minimal mode-switch dialog so the entry can be clicked; source-level editing inside the dialog keeps the existing implementation and stays out of scope.

## Alternatives considered

Rename the button to "调整规则" only: cheapest, but the state stays faint text and the footer stays unclickable, so scanability and hit area remain unsolved. Remove only the divider and keep the entry in the card footer: a group of stats and attribution still sits between it and the object title, so it still reads as a footer action. Fold the entry into the "编辑 / 移除" action group and show the policy as a badge beside the title: three actions crowd the card head, the state separates from its action, and the disabled card's action group is already full. Add an explanatory line under every card: the same sentence repeats five times, grows the right column and adds no operability.

## Consequences

The design and prototype land first; frontend implementation belongs to a later issue. Until then `plans/fullstack-design/08` and the live page keep the old form, and this note plus the issue are the reference. The chip uses purple for "default plus custom", which does not collide with existing state colours, but the implementation must reuse design tokens instead of adding a new colour. The before capture is a prototype baseline backfilled from the current implementation, not a production screenshot; review compares it with the after capture at the same viewport and data state.
