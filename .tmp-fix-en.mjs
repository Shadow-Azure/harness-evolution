// One-shot repair for the mojibake-damaged English issue file (line indexes are
// 0-based over the current file; run once from the worktree root).
import { readFileSync, writeFileSync } from "node:fs";

const p = ".agents/flow/issues/bugfix-candidate-rule-entry-impl.en.md";
const lines = readFileSync(p, "utf8").split("\n");
lines[72] = "pnpm test:e2e --pattern 候选规则";
lines.splice(73, 0, "pnpm verify:web-style && pnpm verify:flow && pnpm lint:docs");
lines[76] =
  '- Open the production equivalent of `?u=admin&page=overview&tab=targets`: the three cards show "默认＋自定义 · 2 条", "默认", and "默认" respectively, and the `ws-agent` workspace shows "仅自定义 · 1 条", matching the prototype at the same viewport.';
writeFileSync(p, lines.join("\n"), "utf8");
console.log("repaired:", lines[72], "|", lines[73], "|", lines[76].slice(0, 40), "...");
