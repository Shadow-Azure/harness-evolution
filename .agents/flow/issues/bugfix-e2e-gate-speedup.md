# PR 的 e2e 门禁耗时 18–20 分钟：98 个真实浏览器用例串行执行的成因与加速方案

[English](bugfix-e2e-gate-speedup.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-34
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - .github/workflows/**
  - scripts/run-e2e.mjs
  - scripts/gates.spec.mjs
  - tests/support/**
  - tests/e2e/**
  - package.json
  - docs/development.md
  - docs/development.en.md
  - docs/development.i18n.yaml
  - AGENTS.md
  - .agents/**
adr:
  - ../../notes/implemented/process/2026-11-22-e2e-time-limit.md
github:
  number: 754
  url: https://github.com/Shadow-Azure/harness-evolution/issues/754
```

## 背景

### 问题场景

`ci-ok` 是分支保护唯一 required check，必须等全部 lane 结束；2026-12-02 的 PR 运行里 `e2e` 已经是最长 lane。最近几次成功运行的 e2e job 墙钟如下：

| Run | PR | e2e job | 真实浏览器步骤 |
|---|---|---:|---:|
| [46946522060](https://github.com/Shadow-Azure/harness-evolution/actions/runs/46946522060) | #746 | 19:58 | 18:14 |
| [46922259271](https://github.com/Shadow-Azure/harness-evolution/actions/runs/46922259271) | #749 | 20:07 | 18:58 |
| [46926226833](https://github.com/Shadow-Azure/harness-evolution/actions/runs/46926226833) | #735 | 17:59 | — |
| [46921298916](https://github.com/Shadow-Azure/harness-evolution/actions/runs/46921298916) | #746 | 19:36 | — |

同一时段的 `unit-tests-api` 在 17:18–19:55 之间，e2e 与它并列最长，PR 的可合并时间被钉在 18–20 分钟。2026-11-22 的 Agent Note 记录 e2e 当时是 79 个用例、共享 runner 上 8–13 分钟，并明确“健康运行逼近 15 分钟就应优先并行化或拆分 lane，而不是继续抬上限”；现在套件是 98 个用例、33 个文件，已经越过这个触发线。

### 耗时构成

以 run 46946522060 的 e2e job 日志为准（job 19:02:10–19:22:08，19 分 58 秒）：

| 阶段 | 日志时间 | 耗时 | 占 job |
|---|---|---:|---:|
| checkout + pnpm/pip setup + Python venv | 19:02:11–19:02:51 | 40s | 3% |
| 跨栈集成测试 | 19:02:51–19:03:48 | 57s | 5% |
| 真实浏览器 E2E（`pnpm test:e2e`） | 19:03:48–19:22:02 | 18:14 | 91% |
| 收尾 | 19:22:02–19:22:08 | 6s | <1% |

真实浏览器 TAP 汇总 98 个用例、33 个测试文件、`duration_ms` 1093425（18 分 13 秒）；逐用例 duration 之和 1085 秒，几乎等于整个套件墙钟，说明时间花在串行执行本身，不是 node runner 的空转。

### 为什么是 18 分钟

1. **一次只跑一个文件**：`scripts/run-e2e.mjs` 固定 `--test-concurrency=1`，4 vCPU runner 上同一时间只有一个 API、一个 Vite、一个 Chrome 在工作，另外 3 个核空闲；33 个文件按文件名顺序串行。
2. **每个文件都从零拉起运行时**：32 个浏览器测试文件在 `before` 里各自创建 SQLite 数据目录、跑 `pnpm fixtures:seed`（含 Alembic 迁移）、启动 `scripts/run-api.mjs start` 和 Vite，再等待就绪。日志里 issue-436 与 issue-722 的 setup 都是 6.5 秒；按 32 个文件计，至少 3.5 分钟固定成本。
3. **每个浏览器用例都新开 Chrome**：95 次 `createBrowserPage()` 各自启动一个 headless Chrome、创建 target、删除 profile；单次约 0.5–1 秒，累计接近 1 分钟，而且每次启动都可能撞上共享 runner 的 CDP 握手抖动。
4. **时间集中在少数大文件**：33 个文件里前 10 个占 52% 墙钟：

| 文件 | 用例 | 墙钟（含 setup） |
|---|---:|---:|
| m8-04-overview | 13 | 122s |
| m10-06-run-detail-v2 | 6 | 68s |
| m12-09-bad-case-list-filters | 6 | 56s |
| m3-session-browser | 4 | 54s |
| m5-run-list | 3 | 54s |
| m1-shell | 5 | 49s |
| m12-08-overview-actions-context | 5 | 49s |
| m4-problem-cards | 4 | 39s |
| m11-05-v2-cross-stack | 1 | 38s |
| m7-08-workspace-shell | 4 | 37s |

所以不是某一个用例的单点问题；只优化最慢的一个文件也只能省 2 分钟，必须改变执行拓扑。

5. **预算已被反复抬高**：内部套件上限从 600 秒到 900 秒，CI 再通过 `HE_E2E_TIMEOUT_MS=1200000` 设成 20 分钟；step 42 分钟、job 50 分钟，失败还整包重试一次。健康运行 18–19 分钟只剩 1–2 分钟余量：慢 runner 一旦越线就会进入整包重试，最坏 40 分钟，而且与“用例真的失败”混在一起。

### 已有的可行基础

- 每个测试文件已经各自使用 `mkdtemp` 数据目录和 `availablePort()` 动态端口（`tests/e2e/*.test.mjs` 共 71 处 `mkdtemp`，32 个文件自起 API/Vite），文件之间没有共享数据库或固定端口，理论上可以并发。
- 真正的共享点只有两个：Vite 默认写同一个 `node_modules/.vite` 依赖缓存（29 个文件用 `--force` 启动），以及 runner 的 CPU/内存。前者需要给并发文件独立 cacheDir，或在并发前统一预热；后者决定并发度。
- 跨 job 分片不需要合并覆盖率或测试产物：e2e 没有 coverage 阈值，`ci-ok` 只按 `needs.*.result` 聚合。2026-10-28 的 Agent Note 里“分片需要 artifact 合并”的顾虑对 e2e 不成立。

结论：主因是串行执行，其次是每个文件的固定启动成本；不是个别慢用例。

## 目标

- 在标准 4 vCPU GitHub 托管 runner 上，把真实浏览器套件墙钟从 18:14 降到 ≤8 分钟；e2e lane（含 setup、集成与全部分片）≤10 分钟。
- 保持完整套件：98 个用例、33 个文件全部执行，不跳过、不加路径过滤、不降低断言。
- 连续 3 次 PR 运行稳定达标；单次 flake 能定位到具体用例/分片并可单独复跑，不能靠整包重试掩盖。
- e2e job summary 输出每个文件（或分片）耗时与最慢用例，使后续套件增长可见。
- `ci-ok` 仍是唯一 required check，所有 e2e 分片进入 `needs`，任一失败一票否决。

## 设计依据

- [AGENTS.md 开发流程](https://github.com/Shadow-Azure/harness-evolution/blob/main/AGENTS.md#L67)：行为变更同步单测与跨栈集成；CI 必须执行测试，不能靠跳过或弱化覆盖换速度。
- [03 §10 构建、性能与质量门禁](../../../plans/fullstack-design/03-frontend-architecture.md#10-构建性能与质量门禁)：测试运行是 CI 与本地同一份配置；本 issue 只改执行拓扑，不改测试集与断言。
- [Agent Note：真实浏览器 E2E 的超时上限按 runner 实测设定](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/process/2026-11-22-e2e-time-limit.md)：明确“套件继续增长、健康运行逼近 15 分钟时，优先并行化或拆分 lane，而不是继续抬上限”，并记录当时保持串行的理由；本 issue 是该决策的后续项。
- [Agent Note：CI 拆分为并发 lane 与 ci-ok 聚合门](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/process/2026-10-28-ci-lane-split.md)：`ci-ok` 聚合语义与“E2E 按文件分片另立 issue 评估”的遗留项；本 issue 同时修正其中“分片需要 artifact 合并”的旧顾虑（e2e 无覆盖率产物）。
- [scripts/run-e2e.mjs](https://github.com/Shadow-Azure/harness-evolution/blob/main/scripts/run-e2e.mjs)：`--test-concurrency=1` 与 `--test-timeout=180000` 是当前串行执行与墙钟预算的物理位置。
- [tests/support/runtime.mjs](https://github.com/Shadow-Azure/harness-evolution/blob/main/tests/support/runtime.mjs)：`createBrowserPage` 每个用例启停 Chrome，是固定成本与 CDP 抖动的来源。

## 实现内容

- 先做可见性与基线下沉：让 `scripts/run-e2e.mjs` 解析 `node --test` 的 duration，按测试文件汇总墙钟、setup 与最慢用例，写入 `GITHUB_STEP_SUMMARY`；本地同样输出，PR 描述固化 3 次基线。
- 修并发前置隔离：给每个测试文件独立的 Vite `cacheDir`（或去掉 `--force` 并在并发前统一预热），确认 32 个文件的 `mkdtemp` 数据目录、动态端口与 Chrome profile 没有共享写点；先用两个文件并发连续跑 3 次。
- 启用文件级并发：`run-e2e.mjs` 增加 `--test-concurrency`（可用 `HE_E2E_CONCURRENCY` 覆盖），CI 从 2 开始，按 4 vCPU 实测调整；文件内仍串行，保留现有 before/after 生命周期。
- 降低固定成本：同一文件内复用一个 Chrome 浏览器进程（每个用例新建 target/page，而不是新进程），减少 95 次进程启停与 profile 删除；`runtime-boundaries` 的 5 个 5 秒级挂起用例通过可注入的短超时运行，断言语义不变。
- 若单 job 内并发仍达不到 ≤8 分钟：把 e2e 拆成 GitHub Actions matrix 分片（建议 2–4 片，按文件列表轮转/哈希确定性分配），每片跑自己的文件并上传日志；`ci-ok.needs` 仍引用 `e2e`，矩阵所有分片都受聚合。分片不需要覆盖率或产物合并。
- 集成测试不再阻塞浏览器步骤：把 `pnpm test:integration` 挪到独立 lane（或与浏览器分片并行的 job），省掉 e2e job 前置的 27–57 秒。
- 收紧超时：以实测 p95 为基准设置套件与 step/job 上限，保留硬挂起检测；失败只重跑失败的分片，不再整包重试。
- 为 `run-e2e.mjs` 的新参数与分片分配补 `scripts/gates.spec.mjs` 自测试；同步 `AGENTS.md`、`docs/development.md` 与中英配对。

## 实施步骤

1. 记录基线：在 3 次 PR 运行上采集 e2e lane、真实浏览器步骤、逐文件耗时、setup 与用例数，写进 PR 描述。
2. 加 job summary 与逐文件耗时输出；先不改执行方式，确认数据与本地一致。
3. 修 Vite 缓存与其它共享写点，连续 3 次双文件并发本地运行，确认 98 个用例全绿且无端口/数据目录冲突。
4. CI 打开 `HE_E2E_CONCURRENCY=2`，观察 3 次 PR 运行；记录墙钟、失败率与最慢分片。
5. 若未达 ≤8 分钟，加入 matrix 分片（2→4 片）并按实测选择并发度；确认 `ci-ok` 与分支保护仍只认一个 required check。
6. 收紧 timeout、更新 AGENTS/开发文档与 Agent Note，回填最终 run 编号、前后对比与剩余瓶颈。
7. 若并发放大 flake，先与 #744 的 CDP/点击加固对齐，不通过放宽断言或自动重试掩盖。

## 依赖与交付边界

- 依赖：标准 4 vCPU GitHub 托管 runner；矩阵分片会增加 runner 分钟数（2–4 倍），接受的边界是 PR 墙钟优先于总分钟成本；无外部服务或凭据。
- 协调：#744 正在加固真实浏览器导航/点击竞态；并发与分片落地前应确认该修复已合入或与之兼容。
- 交付边界：只改 CI 拓扑与 e2e 测试基础设施，不改应用行为、生产代码、数据库 schema 或测试断言；不删除/跳过用例，不加路径过滤，不引入 Playwright 等新框架，不做覆盖率或产物合并。
- 若 3 次连续达标失败，保留已完成的分片/并发代码并记录阻塞原因，不以首期数据代替收尾。

## 独立验证

```sh
pnpm test:e2e
HE_E2E_CONCURRENCY=2 pnpm test:e2e
pnpm test:gates
pnpm verify:flow
pnpm verify:docs
```

- 本地串行基线应仍为 98 个用例全绿；并发运行通过数/失败数必须与串行一致，墙钟下降。
- 连续 3 次本地并发运行无端口、数据目录或 CDP 隔离失败。
- CI 侧连续 3 次 PR 运行记录：e2e lane ≤10 分钟、浏览器套件 ≤8 分钟、分片全绿；若任一次未达，按实测调整并发度/分片数，而不是调高验收线。
- 分片失败时只重跑该分片并能指出失败用例；`ci-ok` 在任一分片失败时红、在分片 skipped 时不误红。

## 验收标准

- 连续 3 次 PR 运行的 `e2e` lane（含 setup、集成与全部分片）≤10 分钟，真实浏览器套件 ≤8 分钟。
- 98 个用例、33 个文件全部执行；通过/失败集合与串行一致，没有 skip、路径过滤或断言弱化。
- `ci-ok` 仍是分支保护唯一 required check；所有分片进入 `needs`，任一失败/取消一票否决，skipped 不误判。
- job summary 含逐文件/分片耗时与最慢用例；timeout 预算与实测匹配，真实挂起仍能被硬闸识别。
- 3 次连续运行没有新增隔离性 flake；若出现，已定位到具体用例并修复，而不是依赖整包重试。
- PR 描述带前后对比表、run 编号、实测命令与剩余瓶颈。

## 门禁与 CI

- `pnpm test:gates`：`run-e2e.mjs` 参数、分片分配与 summary 解析的自测试。
- `pnpm verify:flow` / `verify-flow --diff`：本 issue 的 scope 覆盖全部改动文件，PR/提交标题含 `(#N)`。
- `pnpm verify:docs`：`AGENTS.md` 与 `docs/development*` 中英成对、配对记录更新。
- GitHub Actions：e2e 分片 job、`ci-ok` 的 `needs` 与分支保护仍以单 required check 为准；首跑与 3 次稳定性观察以真实 PR 运行为准。

## 非目标

- 不删除、跳过、弱化任何 e2e 用例，不加路径过滤，不为提速降低断言或覆盖率。
- 不在本 issue 优化 `unit-tests-api`/`unit-tests-web` 的 17–20 分钟瓶颈（它决定加速后的下一个关键路径，另行登记）。
- 不改应用运行时行为、测试语义、数据库 schema 或 fixtures 的覆盖内容。
- 不引入 Playwright/Jest 等新测试框架，不做跨 job 覆盖率/产物合并。
- 不通过继续抬高 `HE_E2E_TIMEOUT_MS` 或增加自动重试次数来“解决”慢。
