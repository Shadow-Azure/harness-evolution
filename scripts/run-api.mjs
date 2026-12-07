#!/usr/bin/env node
// Thin cross-platform wrapper around the API virtual environment. The Python
// package remains outside the pnpm workspace; this script only forwards
// developer commands and keeps CI/local invocations identical.
//
// Shard mode (`--shard i/n`) splits the suite across CI matrix jobs: test
// files are assigned deterministically by declared case counts, coverage is
// still collected, and the 90% threshold judgement is deferred to the
// `api-coverage` aggregation job that merges every shard's data file.

import { appendFileSync } from "node:fs";
import { existsSync } from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { isMain } from "./is-main.mjs";

const API_DIR = path.resolve("apps/api");
const PYTHON =
  process.platform === "win32"
    ? path.join(API_DIR, ".venv", "Scripts", "python.exe")
    : path.join(API_DIR, ".venv", "bin", "python");

// pytest-cov merges the per-worker data files that xdist leaves behind, so the
// branch threshold stays one number for serial and parallel runs alike. The
// 90% gate only applies to a full-suite run: a focused path selection cannot
// reach the threshold by design, and a shard run defers it to api-coverage.
const TEST_ARGS = [
  "-m",
  "pytest",
  "--cov=app",
  "--cov-branch",
  "--cov-report=term-missing",
  "--durations=25",
];

const VALUE_OPTIONS = new Set([
  "-k",
  "-m",
  "-n",
  "-p",
  "--deselect",
  "--durations",
  "--dist",
  "--ignore",
  "--maxfail",
  "--timeout",
]);

/** Whether the forwarded arguments select specific tests instead of the whole suite. */
function selectsTests(arguments_) {
  for (let index = 0; index < arguments_.length; index += 1) {
    const argument = arguments_[index];
    if (argument.startsWith("-")) {
      if (VALUE_OPTIONS.has(argument)) index += 1;
      continue;
    }
    return true;
  }
  return false;
}

/**
 * Parse the `--shard i/n` option out of the forwarded arguments.
 * @param {string[]} forwarded Forwarded arguments with the literal `--` already removed.
 * @returns {{index: number, total: number} | null} Parsed shard descriptor, or null when absent.
 * @throws {Error} When `--shard` is present but malformed or out of range.
 */
export function parseShardOption(forwarded) {
  const position = forwarded.indexOf("--shard");
  if (position === -1) return null;
  const raw = forwarded[position + 1];
  if (raw === undefined || raw.startsWith("-")) throw new Error("--shard 需要 i/n 形式的分片参数");
  const match = /^(\d+)\/(\d+)$/.exec(raw);
  if (!match) throw new Error(`--shard 需要 i/n 形式，实有 ${raw}`);
  const index = Number(match[1]);
  const total = Number(match[2]);
  if (total < 1) throw new Error("--shard 分片总数至少为 1");
  if (index < 1 || index > total) throw new Error(`--shard 编号必须在 1..${total} 内，实有 ${index}`);
  return { index, total };
}

/**
 * Collect declared case counts per test file via `pytest --collect-only -q`.
 * Depending on how many `-q` levels land (pyproject addopts + CLI), pytest
 * prints either compact `file.py: count` summaries or one node id per line;
 * both formats are parsed.
 * @param {(args: string[]) => {status: number | null, stdout: string}} runPython
 *   Spawn wrapper around the API virtual environment's Python.
 * @returns {Map<string, number>} Forward-slashed test file path mapped to its declared case count.
 * @throws {Error} When collection fails or yields no cases.
 */
export function collectFileCounts(runPython) {
  const result = runPython(["-m", "pytest", "--collect-only", "-q"]);
  if (result.status !== 0) throw new Error(`pytest --collect-only 失败（exit ${result.status}）`);
  const counts = new Map();
  for (const line of result.stdout.split(/\r?\n/)) {
    const nodeId = line.indexOf("::");
    if (nodeId !== -1) {
      const file = line.slice(0, nodeId).replaceAll("\\", "/");
      if (file.endsWith(".py")) counts.set(file, (counts.get(file) ?? 0) + 1);
      continue;
    }
    const compact = /^(\S+\.py): (\d+)$/.exec(line.replaceAll("\\", "/"));
    if (compact) counts.set(compact[1], Number(compact[2]));
  }
  if (counts.size === 0) throw new Error("pytest --collect-only 输出中没有收集到用例");
  return counts;
}

/**
 * Assign files to shards with greedy weighted balancing: heaviest file first
 * into the currently lightest shard, ties broken by the lowest shard index and
 * then by file path, so the same input always yields the same mapping.
 * @param {Map<string, number>} fileCounts Test file path mapped to declared case count.
 * @param {number} shardTotal Positive shard count.
 * @returns {Array<{files: Array<{file: string, count: number}>, total: number}>}
 *   One entry per shard, in shard order.
 * @throws {Error} When `shardTotal` is not a positive integer.
 */
export function assignShards(fileCounts, shardTotal) {
  if (!Number.isInteger(shardTotal) || shardTotal < 1) throw new Error("分片总数必须是正整数");
  const files = [...fileCounts.entries()]
    .map(([file, count]) => ({ file, count }))
    .sort((a, b) => b.count - a.count || (a.file < b.file ? -1 : a.file > b.file ? 1 : 0));
  const shards = Array.from({ length: shardTotal }, () => ({ files: [], total: 0 }));
  for (const entry of files) {
    let target = 0;
    for (let position = 1; position < shardTotal; position += 1) {
      if (shards[position].total < shards[target].total) target = position;
    }
    shards[target].files.push(entry);
    shards[target].total += entry.count;
  }
  return shards;
}

/**
 * Render the full shard mapping as human-readable lines.
 * @param {Array<{files: Array<{file: string, count: number}>, total: number}>} shards
 *   Output of `assignShards`.
 * @returns {string[]} Lines describing each shard and its files.
 */
export function renderShardMapping(shards) {
  const lines = [];
  shards.forEach((shard, position) => {
    lines.push(`shard ${position + 1}/${shards.length}: ${shard.files.length} files / ${shard.total} cases`);
    for (const { file, count } of shard.files) lines.push(`  ${file} ${count}`);
  });
  return lines;
}

/**
 * Resolve the coverage flags for a run. Shard runs collect coverage but defer
 * the 90% judgement to the api-coverage aggregation job: they pass an explicit
 * `--cov-fail-under=0` so pyproject's `fail_under = 90` does not veto a subset
 * run. Focused selections disable coverage entirely; full runs enforce the
 * threshold.
 * @param {{shard: {index: number, total: number} | null, selectsTests: boolean}} options
 *   Shard descriptor (null when not sharding) and whether the run selects paths.
 * @returns {string[]} Coverage flags to append to the pytest command line.
 */
export function resolveCoverageFlags({ shard, selectsTests: focused }) {
  if (shard) return ["--cov-fail-under=0"];
  return focused ? ["--no-cov"] : ["--cov-fail-under=90"];
}

/** Whether the caller already chose a worker count or asked for serial execution. */
function selectsWorkers(arguments_) {
  return arguments_.some(
    (argument) =>
      argument === "-n" ||
      /^-n\d+$/.test(argument) ||
      argument.startsWith("--numprocesses") ||
      argument === "--serial",
  );
}

function runPython(args) {
  return spawnSync(PYTHON, args, {
    cwd: API_DIR,
    encoding: "utf8",
    stdio: ["ignore", "pipe", "inherit"],
  });
}

async function main() {
  const command = process.argv[2];
  const commandArguments = process.argv.slice(3);
  if (!Object.hasOwn(COMMANDS, command)) {
    console.error(`run-api: expected one of ${Object.keys(COMMANDS).join(", ")}`);
    process.exit(2);
  }

  if (!existsSync(PYTHON)) {
    console.error("run-api: apps/api/.venv is missing; run `pnpm setup:api` first");
    process.exit(2);
  }

  const lintFormat =
    command === "lint" ? spawnSync(PYTHON, ["-m", "ruff", "format", "--check", "."], {
      cwd: API_DIR,
      stdio: "inherit",
    }) : { status: 0 };
  if (lintFormat.status !== 0) process.exit(lintFormat.status ?? 1);

  let shard = null;
  let listOnly = false;
  let forwarded = commandArguments;
  if (command === "test" || command === "test:serial") {
    // pnpm forwards a literal `--`; pytest treats it as the end of options.
    forwarded = forwarded.filter((argument) => argument !== "--");
    try {
      shard = parseShardOption(forwarded);
    } catch (error) {
      console.error(`run-api: ${error.message}`);
      process.exit(2);
    }
    listOnly = forwarded.includes("--list");
    if (shard) {
      const position = forwarded.indexOf("--shard");
      forwarded = [...forwarded.slice(0, position), ...forwarded.slice(position + 2)];
      if (selectsTests(forwarded)) {
        console.error("run-api: --shard 不能与路径选择同时使用；分片文件集由 --shard 决定");
        process.exit(2);
      }
    }
    if (listOnly && !shard) {
      console.error("run-api: --list 需要与 --shard i/n 同时使用");
      process.exit(2);
    }
  }

  let shardFiles = [];
  if (shard) {
    let shards;
    try {
      shards = assignShards(collectFileCounts(runPython), shard.total);
    } catch (error) {
      console.error(`run-api: ${error.message}`);
      process.exit(1);
    }
    const mine = shards[shard.index - 1];
    shardFiles = mine.files.map((entry) => entry.file);
    const line = `run-api: shard ${shard.index}/${shard.total}: ${mine.files.length} files / ${mine.total} cases`;
    console.log(line);
    if (process.env.GITHUB_STEP_SUMMARY) {
      appendFileSync(
        process.env.GITHUB_STEP_SUMMARY,
        `### unit-tests-api shard ${shard.index}/${shard.total}\n\n${mine.files.length} files / ${mine.total} declared cases\n\n`,
      );
    }
    if (listOnly) {
      console.log(renderShardMapping(shards).join("\n"));
      process.exit(0);
    }
  }

  let commandLine = [...COMMANDS[command]];
  if (command === "attribution:repair") {
    // pnpm forwards a literal `--`; argparse treats it as end-of-options.
    forwarded = forwarded.filter((argument) => argument !== "--");
    commandLine = [...commandLine, ...forwarded];
  }
  if (command === "test" || command === "test:serial") {
    const serial = command === "test:serial" || forwarded.includes("--serial");
    const passthrough = forwarded.filter((argument) => argument !== "--serial");
    // Local runs use the machine's cores; CI passes an explicit `-n 4`.
    const workers = serial || selectsWorkers(passthrough) ? [] : ["-n", "auto"];
    // A shard run keeps collecting coverage; the threshold is judged once by
    // the api-coverage job after `coverage combine`.
    const coverage = resolveCoverageFlags({ shard, selectsTests: selectsTests(passthrough) });
    commandLine = [...commandLine, ...coverage, ...workers, ...passthrough, ...shardFiles];
  }

  const result = spawnSync(PYTHON, commandLine, {
    cwd: API_DIR,
    env:
      command === "dev"
        ? {
            ...process.env,
            HE_DB_DIALECT: process.env.HE_DB_DIALECT ?? "sqlite",
            HE_DOCS_ENABLED: process.env.HE_DOCS_ENABLED ?? "true",
          }
        : process.env,
    stdio: "inherit",
  });
  if (result.error) {
    console.error(result.error.message);
    process.exit(1);
  }
  process.exit(result.status ?? 1);
}

const COMMANDS = {
  dev: ["-m", "app", "--reload"],
  db: ["-m", "pytest", "tests/test_database.py", "-m", "not mysql"],
  "db-mysql": [
    "-m",
    "pytest",
    "tests/test_database.py",
    "tests/m11-05-v2-cross-stack",
    "tests/m12-02-external-contract-live",
    "tests/bugfix-810-utf8-charset",
    "-m",
    "mysql",
    "--maxfail=1",
  ],
  lint: ["-m", "ruff", "check", ".", "--output-format", "concise"],
  start: ["-m", "app"],
  test: TEST_ARGS,
  "test:serial": TEST_ARGS,
  "attribution:repair": ["scripts/repair_attribution.py"],
  typecheck: ["-m", "mypy", "app", "tests"],
};

if (isMain(import.meta.url)) {
  await main();
}
