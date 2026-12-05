# Agent Note: joint attribution for a multi-member evolution object

Status: implemented

English | [中文](2026-12-05-joint-member-attribution.md)

## Problem

After #814, a discovery bad case of a multi-member evolution object fanned out by Session member: every `(case, member)` built its own `AttributionInput`, called the attribution Skill once, and wrote its own `probe_reports` row. Step 4 therefore showed several rows for one case, each seeing only one member's frozen definition and call evidence, and the platform had no case-level conclusion saying what each member did, which was primary, and which was collateral. In production run `01M9297ZSHMEHCKZR4WB0AEXG7` one report for a case succeeded and another timed out, so the operator only saw a missing report and could not get a joint judgment.

The real limit is not a custom Skill's prompt: the shared `INSTRUCTIONS`, the default `attribute-badcases/SKILL.md`, and the input all force a single `selected_target` member. Upgrading only the default prompt cannot fix it; input, shared instructions, and writer must change together.

## Decision

- A discovery case with Session member hits in a multi-member run gets one joint attribution (a case with no hits keeps the object-level fallback): the input carries every frozen member (`type:name@version`, `subDir`, definition summary, member list) plus the case evidence; `scope="joint"`, `member_id=null`, and the cache key covers case + all member identities/versions + Skill + policy + context.
- The Skill emits 0..N `AttributionFinding` entries decided by evidence: 0 writes a case-level `unattributed` result (`member_id=null`, `outcome="unattributed"`) that clusters nothing; 1 writes one member row; N writes N member rows plus one joint row. Self cases still attribute only to the reporting member.
- The joint row's `report_payload` stores `target_scope="joint"`, `findings[]`, `case_summary`/`outcome`; member rows link back through `report_payload.joint_probe_id` (no new column, so no migration). The candidate `probe_id` points at the joint row; member rows have derived cache keys and do not compete for `uq_probe_reports_cache_key`.
- The joint row has `attribute_type=null`, so clustering consumes only member rows with an owner; `unattributed` has no member row and thus clusters nothing. The preselection `scope="object"` path is unchanged and still enters the object bucket.
- The contract is additive/neutral: keep `selected_target` and the legacy `--conclusion` writer; add `probe-report/v3` findings and the writer `--findings-json`; old v2 prompts/reports keep being normalized and v2/v3 cache keys never mix; the management page adds no schema selector.
- The default `attribute-badcases/SKILL.md` gains a joint-analysis section; `local_attribution` reads every member definition for a joint input and normalizes findings into `AttributionResult`.

## Alternatives considered

- **Keep per-member fan-out and add a case-level summary only in the UI**: each member still cannot see the others' definitions and evidence, so "primary vs collateral" stays unanswerable; rejected.
- **Add a `probe_reports.parent_probe_id` column plus migration**: a more direct link, but the optional `report_payload.joint_probe_id` already supports reads and clustering isolation and avoids a dual-dialect migration and backfill; this change chose the payload link.
- **Write only one report carrying all findings and expand them in the frontend**: smallest implementation, but clustering/patch depend on report rows with a `member_id`; without member rows, multi-object findings could not enter member clusters. Rejected.
- **Require custom Skills to upload v3 or choose a schema**: violates the additive/neutral and v2 compatibility hard constraints; rejected.
- **Force every case to attribute to a member**: `unattributed` is a legal result; forcing it would fabricate member reports; rejected.

## Consequences

A multi-member discovery case of a new run calls the attribution Skill once, and its report rows go from "candidate member count" to "one joint row + finding count"; step 4 groups by case, shows the joint row and expands each object's problem, and the summary cards add joint/multi-object/unattributed counts. Clustering and patch stay member-isolated; `unattributed` clusters nothing.

Single-member runs, self cases, the V1 six-step read endpoints, and the preselection object path keep their semantics; old v2 reports remain readable. Remaining: historical per-member reports are not rerun or merged; a joint execution failure is recorded per case (failure annotation and non-blocking belong to #117).

Implementation: `apps/api/app/service/evolution/{attribution,attribution_contracts,local_attribution,stages}.py`, `attribute-badcases/{SKILL.md,make_probe_report.py}`, `apps/web/src/pages/evolution/components/StepAttribution.vue`; tests in `apps/api/tests/attribution/test_joint_attribution.py`.
