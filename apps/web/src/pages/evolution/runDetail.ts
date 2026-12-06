import type {
  EvolutionRunCard,
  EvolutionRunStep,
  EvolutionStep,
  EvolutionStepKey,
} from "@harness/contracts";

/** Backend-emitted stepper node; `clickable` gates query and step requests. */
export type RunStep = EvolutionRunStep;

/** One immutable run target snapshot; the generated contract does not export a name. */
export type RunTarget = EvolutionRunCard["target"];

/** Smallest run shape needed to read its member snapshots. */
type RunTargetsSource = Pick<EvolutionRunCard, "target" | "targets">;

/**
 * Read every member of a run, falling back to the legacy single target.
 * @param run Run card or detail shell with an optional member snapshot.
 * @returns The member snapshot, or the compatibility target for older runs.
 */
export function runTargets(run: RunTargetsSource): RunTarget[] {
  return run.targets && run.targets.length > 0 ? run.targets : [run.target];
}

/**
 * Label a run at configuration level: the first member plus the member count.
 * @param run Run card or detail shell with an optional member snapshot.
 * @returns `deep-research 等 2 个对象` for multi-member runs, else the member name.
 */
export function runTargetLabel(run: RunTargetsSource): string {
  const members = runTargets(run);
  const first = members[0]?.name ?? "—";
  return members.length > 1 ? `${first} 等 ${members.length} 个对象` : first;
}

/**
 * Resolve the change-scope directory of one cluster/round from the run member
 * snapshot. Reports that cannot identify a single member fall back to the
 * member union so an object-level round still shows every directory it may
 * touch, never a borrowed first member.
 * @param run Run card or detail shell with an optional member snapshot.
 * @param memberId Cluster/round member id, null for an object-level round.
 * @param memberName Cluster/round member name, null for an object-level round.
 * @returns The matched member subDir, else every run subDir joined as the union.
 */
export function memberScopeDir(
  run: RunTargetsSource,
  memberId?: string | null,
  memberName?: string | null,
): string {
  const members = runTargets(run);
  const byId =
    memberId != null
      ? members.find((member) => member.memberId === memberId)
      : undefined;
  const matched =
    byId ??
    (memberName != null
      ? members.find((member) => member.name === memberName)
      : undefined);
  if (matched?.subDir) return matched.subDir;
  const dirs = [
    ...new Set(
      members
        .map((member) => member.subDir)
        .filter((dir): dir is string => Boolean(dir)),
    ),
  ];
  return dirs.join("、") || run.target.subDir || "—";
}

/**
 * Select the first active step, otherwise the last completed step.
 * @param steps Backend-owned run steps (seven for full runs, five for cluster preview).
 * @returns The stable key to open when no valid query selection exists.
 */
export function defaultRunStepKey(steps: readonly RunStep[]): EvolutionStepKey {
  const active = steps.find((step) => step.status === "active");
  if (active) return active.key;
  const done = [...steps].reverse().find((step) => step.status === "done");
  return done?.key ?? "range";
}

/**
 * Resolve a route query key against backend-derived clickable state.
 * @param value Query-string value.
 * @param steps Backend-owned run steps (seven for full runs, five for cluster preview).
 * @returns A valid reached key or the default key.
 */
export function resolveRunStepKey(
  value: unknown,
  steps: readonly RunStep[],
): EvolutionStepKey {
  const candidate = typeof value === "string" ? value : "";
  const match = steps.find((step) => step.key === candidate);
  return match?.clickable ? match.key : defaultRunStepKey(steps);
}

/**
 * Format one backend timestamp in the viewer's local time.
 * @param value ISO-8601 timestamp returned by the backend.
 * @returns `YYYY-MM-DD HH:mm:ss` in local time, or the input when unparsable.
 */
export function formatLocalDateTime(value: string): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (part: number) => String(part).padStart(2, "0");
  return [
    `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`,
    `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`,
  ].join(" ");
}

/**
 * Render one run-level push status without misrepresenting local-only runs.
 * @param status Backend run push status.
 * @returns Human-readable status label.
 */
export function workspacePushStatusLabel(status: string): string {
  switch (status) {
    case "pending":
      return "待推送";
    case "pushing":
      return "推送中";
    case "succeeded":
      return "推送成功";
    case "failed":
      return "推送失败";
    case "skipped":
      return "已跳过（本地模式）";
    default:
      return status;
  }
}

/**
 * Fold attribution rows into the source-case → Session lookup shared by the
 * step 5, step 6 and cluster-only deep links.
 * @param step Loaded attribution step, or undefined while it is unreachable.
 * @returns First Session per bad case; empty when attribution is not loaded.
 */
export function caseSessionMap(
  step: EvolutionStep | undefined,
): Record<string, string> {
  if (step?.key !== "attribution") return {};
  const sessions: Record<string, string> = {};
  for (const row of step.payload.rows) {
    sessions[row.badCaseId] ??= row.sessionId;
  }
  return sessions;
}
