#!/usr/bin/env node
// Poll GitHub PR checks until all complete. Exit 0 all green, 2 failures, 3 timeout.
import { execFile } from "node:child_process";

const pr = process.argv[2] ?? "736";
const intervalMs = 30_000;
const deadline = Date.now() + 45 * 60_000;
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * Run gh with arguments and resolve stdout.
 * @param {string[]} args gh arguments.
 * @returns {Promise<string>} stdout.
 */
function gh(args) {
  return new Promise((resolve, reject) => {
    execFile("gh", args, { encoding: "utf8", windowsHide: true, timeout: 60_000 }, (error, stdout, stderr) => {
      if (error) reject(new Error(stderr || error.message));
      else resolve(stdout);
    });
  });
}

let confirmPass = false;
while (Date.now() < deadline) {
  let rollup;
  try {
    rollup = JSON.parse(await gh(["pr", "view", pr, "--json", "statusCheckRollup"])).statusCheckRollup;
  } catch (error) {
    console.log(`gh error: ${error.message}`);
    await sleep(intervalMs);
    continue;
  }
  const pending = rollup.filter((check) => check.status !== "COMPLETED");
  const completed = rollup.filter((check) => check.status === "COMPLETED");
  const failed = completed.filter((check) => !["SUCCESS", "SKIPPED", "NEUTRAL"].includes(check.conclusion));
  const ts = new Date().toISOString().slice(11, 19);
  console.log(`[${ts}] total=${rollup.length} pending=${pending.length} failed=${failed.length}`);
  for (const check of pending) console.log(`  pending: ${check.name} (${check.status})`);
  if (pending.length === 0) {
    if (confirmPass) {
      if (failed.length === 0) {
        console.log("CI_ALL_GREEN");
        process.exit(0);
      }
      for (const check of failed) console.log(`FAILED: ${check.name} -> ${check.conclusion} ${check.detailsUrl ?? ""}`);
      process.exit(2);
    }
    confirmPass = true;
  } else {
    confirmPass = false;
  }
  await sleep(intervalMs);
}
console.log("CI_WATCH_TIMEOUT");
process.exit(3);
