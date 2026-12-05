# Agent Note: Member-level attribution reports, member clusters and member patches

Status: implemented

English | [中文](2026-12-05-member-scope-attribution-clustering-patch.md)

## Problem

Production run `01M9004SE7E4ZNS1SA1RV5K6M2` exposed three inconsistent identities across a multi-member evolution object: step 4 produced one attribution report per bad case and bound it to one member or object level; a step-5 cluster could contain source reports from both `code-generator` and `codespec-subagent-driven-development`; the step-6 patch took the union of every member directory and the commit was named after the first member. The reporter expected one bad case to attribute to several members with one report each, different members never to share a cluster, and the patch to modify only that cluster's member.

The old model was not data corruption: `probe_reports.member_id` and the execution manifest already carried a member, but the attribution runner built one input per case, the candidate had one `probe_id` pointer, the cluster key had no member, and the patch had no cluster member.

## Decision

- Attribution fans out over candidate members: a self case belongs only to the member that filed it; a discovery case gets one independent report per member observed in its Session (`member_id`/`probe_object`/category/conclusion/confidence/cache key). An object-level report is only the fallback when the candidate set is empty; single-member runs keep the sole-member compatibility path.
- A new run-scoped `evolution_run_candidate_probes` junction records every report; `evolution_run_candidates.probe_id` keeps only the first report and is no longer overwritten. Step 4 reads all reports through the junction and groups them by case.
- The cluster key includes the member: drafts and clusters carry `member_id`; the LLM review rejects cross-member merges and batches oversized inputs by `(type, member)`; degradation buckets also split by member. `probe_clusters.member_id` is persisted (migration 0044).
- The patch inherits the cluster member: `CandidateTrace.member` comes from the cluster, `allowed_paths` contains only that member's `sub_dir`, and the prompt/commit name that member; object-level rounds keep the union fallback; a cross-member change must be split into another member cluster/turn.
- The frontend follows the prototype: step 4 groups reports under a case with rowspan, step 5 groups clusters by member, and step 6 shows the member scope and change range.
- Historical `member_id=null` data is not rewritten; historical mixed clusters still render with the object-level union.

## Alternatives considered

- **Keep object-level patches and only relabel the UI**: it would not fix a patch changing two members, the wrong commit ownership, or the inability to explain evaluation per member; rejected.
- **Do member clusters and member patches without attribution fan-out**: clusters would still see only the first report per case and could not express “one case belongs to several members”; rejected.
- **Change the executor to return several member conclusions in one call**: it needs an executor request/response contract change, Skill prompt changes and report schema changes; this change uses one single-conclusion call per member and keeps the contract stable at the cost of N calls; deferred as a follow-up optimization.
- **Migrate `evolution_attribution_inputs` to a per-report primary key**: it would let the review freeze each report, but touches review UI and history; this change keeps review inputs case-level, lets secondary reports reach clustering through the run junction, and still shows every report in step 4; per-report review is a follow-up.
- **Add a separate member column to turns**: clusters already get migration 0044; turns inherit from the cluster instead of duplicating storage.

## Consequences

New runs produce several reports for a discovery case according to the Session's hit members, so step 4 has more rows; one case may enter several member clusters, increasing cluster and turn counts in steps 5/6. Attribution calls grow with the candidate member count, while single-member and historical cache keys and paths stay unchanged.

Two limits remain explicit: the frozen review input stays case-level (a secondary report cannot be excluded separately; it follows its case), and historical mixed clusters have no member and keep the object-level union patch without automatic splitting. Evaluation still produces one score for the whole run and does not score members separately.

Implementation: `apps/api/app/service/evolution/{attribution,cluster,cluster_llm,prepare,patch_source,git_candidate,stages}.py`, `apps/api/alembic/versions/0044_run_candidate_probes_member.py`, `apps/web/src/pages/evolution/components/{StepAttribution,StepClusters,StepIterations}.vue`; tests in `apps/api/tests/attribution/test_object_level_attribution.py`, `tests/evolution/test_cluster_attribution_drafts.py`, `apps/api/tests/test_agent_edit_source.py`.
