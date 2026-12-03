#!/usr/bin/env node
// Run the real-browser suite with an optional test-name pattern and deterministic
// file sharding. The suite is split across CI jobs; every shard still runs each
// selected file serially with its own API, Vite, SQLite and Chrome.

import { spawnSync } from "node:child_process";
import { appendFileSync, readFileSync, readdirSync } from "node:fs";
import path from "node:path";
import { isMain } from "./is-main.mjs";

const e2eDirectory = path.resolve("tests/e2e");
const defaultTimeoutMs = 900_000;

/**
 * List the browser test files in deterministic filename order.
 * @param {string} [directory] Directory that owns the `.test.mjs` files.
 * @returns {string[]} Absolute test file paths.
 */
export function listTestFiles(directory = e2eDirectory) {
  return readdirSync(directory)
    .filter((file) => file.endsWith(".test.mjs"))
    .map((file) => path.join(directory, file))
    .sort();
}

/**
 * Parse an `i/n` shard selector.
 * @param {string | undefined} value Raw selector.
 * @returns {{index: number, total: number} | null} Parsed selector, or null when invalid.
 */
export function parseShard(value) {
  const match = /^([1-9]\d*)\/([1-9]\d*)$/.exec(value ?? "");
  if (!match) return null;
  const index = Number(match[1]);
  const total = Number(match[2]);
  return index <= total ? { index, total } : null;
}

/**
 * Count the test declarations in one file. The count is a deterministic weight
 * for shard balancing; a file always counts as at least one.
 * @param {string} source Test file source.
 * @returns {number} Declared test count.
 */
export function countDeclaredTests(source) {
  return Math.max(1, [...source.matchAll(/\b(?:test|it)\s*\(/g)].length);
}

/**
 * Assign files to deterministic, case-count-balanced shards.
 * @param {string[]} files Sorted test file paths.
 * @param {{index: number, total: number}} shard Requested shard.
 * @param {(file: string) => number} weightOf Per-file balancing weight.
 * @returns {string[]} Files assigned to the requested shard, in filename order.
 */
export function selectShard(files, shard, weightOf) {
  const buckets = Array.from({ length: shard.total }, () => ({ files: [], weight: 0 }));
  const ordered = [...files].sort((left, right) => weightOf(right) - weightOf(left) || left.localeCompare(right));
  for (const file of ordered) {
    const bucket = buckets.reduce((smallest, candidate) => (candidate.weight < smallest.weight ? candidate : smallest));
    bucket.files.push(file);
    bucket.weight += weightOf(file);
  }
  return buckets[shard.index - 1].files.sort();
}

/**
 * Parse runner arguments.
 * @param {string[]} args Arguments after the script name.
 * @returns {{pattern?: string, shard: {index: number, total: number} | null, concurrency: number, list: boolean, errors: string[]}} Parsed options.
 */
export function parseOptions(args) {
  const options = { pattern: undefined, shard: null, concurrency: 1, list: false, errors: [] };
  const positional = [];
  for (let index = 0; index < args.length; index += 1) {
    const argument = args[index];
    if (argument === "--shard" || argument === "--concurrency" || argument === "--pattern") {
      const value = args[index + 1];
      index += 1;
      if (value === undefined) {
        options.errors.push(`${argument} requires a value`);
      } else if (argument === "--shard") {
        const shard = parseShard(value);
        if (shard) options.shard = shard;
        else options.errors.push(`invalid shard ${JSON.stringify(value)} (expected i/n with 1 <= i <= n)`);
      } else if (argument === "--concurrency") {
        const concurrency = Number(value);
        if (Number.isInteger(concurrency) && concurrency > 0) options.concurrency = concurrency;
        else options.errors.push(`invalid concurrency ${JSON.stringify(value)}`);
      } else {
        options.pattern = value;
      }
    } else if (argument === "--list") {
      options.list = true;
    } else if (argument.startsWith("-")) {
      options.errors.push(`unknown option ${JSON.stringify(argument)}`);
    } else {
      positional.push(argument);
    }
  }
  if (options.pattern === undefined && positional.length > 1) {
    options.errors.push(`unexpected extra arguments: ${JSON.stringify(positional.slice(1))}`);
  }
  options.pattern ??= positional[0];
  const envConcurrency = process.env.HE_E2E_CONCURRENCY;
  if (envConcurrency !== undefined) {
    const concurrency = Number(envConcurrency);
    if (Number.isInteger(concurrency) && concurrency > 0) options.concurrency = concurrency;
    else options.errors.push(`invalid HE_E2E_CONCURRENCY ${JSON.stringify(envConcurrency)}`);
  }
  return options;
}

/**
 * Return the test titles declared by one file.
 * @param {string} source Test file source.
 * @returns {string[]} Declared titles.
 */
export function testTitles(source) {
  const pattern = /\b(?:test|it)\s*\(\s*(["'`])((?:\\.|(?!\1)[\s\S])*?)\1/g;
  return [...source.matchAll(pattern)].map((match) => match[2]);
}

/**
 * Append one shard's summary to the GitHub Actions step summary.
 * @param {{label: string, files: string[], durationMs: number}} summary Shard summary.
 * @returns {void}
 */
function writeSummary({ label, files, durationMs }) {
  const destination = process.env.GITHUB_STEP_SUMMARY;
  if (!destination) return;
  const rows = files.map((file) => `| ${path.basename(file)} |`).join("\n");
  const seconds = (durationMs / 1000).toFixed(1);
  appendFileSync(
    destination,
    `## e2e ${label}\n\n- files: ${files.length}\n- wall: ${seconds}s\n\n| test file |\n|---|\n${rows}\n\n`,
  );
}

/**
 * Run the selected browser tests.
 * @param {string[]} [args] Arguments after the script name.
 * @returns {number} Process exit code.
 */
export function main(args = process.argv.slice(2).filter((argument) => argument !== "--")) {
  const options = parseOptions(args);
  if (options.errors.length > 0) {
    for (const error of options.errors) console.error(`run-e2e: ${error}`);
    return 2;
  }

  let selectedFiles = listTestFiles();
  if (options.pattern) {
    let matcher;
    try {
      matcher = new RegExp(options.pattern);
    } catch (error) {
      console.error(`run-e2e: invalid test-name pattern: ${error.message}`);
      return 2;
    }
    selectedFiles = selectedFiles.filter((file) =>
      testTitles(readFileSync(file, "utf8")).some((title) => matcher.test(title)),
    );
    if (selectedFiles.length === 0) {
      console.error(`run-e2e: no tests matched test-name pattern ${JSON.stringify(options.pattern)}`);
      return 2;
    }
  }

  if (options.shard) {
    const weights = new Map(
      selectedFiles.map((file) => [file, countDeclaredTests(readFileSync(file, "utf8"))]),
    );
    selectedFiles = selectShard(selectedFiles, options.shard, (file) => weights.get(file));
  }

  const label = options.shard ? `shard ${options.shard.index}/${options.shard.total}` : "all files";
  if (selectedFiles.length === 0) {
    console.log(`run-e2e: ${label} has no test files`);
    return 0;
  }
  if (options.list) {
    for (const file of selectedFiles) console.log(file);
    return 0;
  }

  console.log(`run-e2e: ${label} (${selectedFiles.length} files, concurrency ${options.concurrency})`);
  for (const file of selectedFiles) console.log(`run-e2e: - ${path.basename(file)}`);

  const nodeArguments = [
    "--test",
    `--test-concurrency=${options.concurrency}`,
    // Backstop: a stalled CDP command or a hook that never settles must fail
    // with the test name instead of consuming the whole shard budget.
    "--test-timeout=180000",
  ];
  if (options.pattern) nodeArguments.push(`--test-name-pattern=${options.pattern}`);
  nodeArguments.push(...selectedFiles);

  const startedAt = Date.now();
  const result = spawnSync(process.execPath, nodeArguments, {
    // Individual Skill scenarios select their registered test provider explicitly.
    env: { ...process.env, AI_AGENT_PROVIDER: "fake" },
    stdio: "inherit",
    // CI shards work across jobs; a healthy shard is about a quarter of the
    // old suite, so the budget can shrink with the work.
    timeout: Number(process.env.HE_E2E_TIMEOUT_MS ?? defaultTimeoutMs),
    killSignal: "SIGTERM",
  });
  const durationMs = Date.now() - startedAt;
  writeSummary({ label, files: selectedFiles, durationMs });
  if (result.error?.code === "ETIMEDOUT") {
    console.error(`run-e2e: ${label} exceeded its time limit`);
    return 124;
  }
  if ((result.status ?? 1) !== 0) {
    console.error(`run-e2e: ${label} failed after ${(durationMs / 1000).toFixed(1)}s`);
  }
  return result.status ?? 1;
}

if (isMain(import.meta.url)) {
  process.exit(main());
}
