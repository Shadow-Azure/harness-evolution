# PR 的 unit-tests-api 门禁耗时 12–21 分钟：2751 个用例单 job 执行的成因与 matrix 分片加速方案

[English](bugfix-api-unit-tests-sharding.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-100
milestone: bugfix
depends:
  - bugfix-07
priority: P2
status: in-progress
scope:
  - .github/workflows/**
  - scripts/run-api.mjs
  - scripts/flow-lib.mjs
  - scripts/flow-new-issue.mjs
  - scripts/gates.spec.mjs
  - apps/api/pyproject.toml
  - apps/api/tests/**
  - package.json
  - docs/development.md
  - docs/development.en.md
  - docs/development.i18n.yaml
  - AGENTS.md
  - .agents/**
adr:
  - ../../notes/implemented/process/2026-10-28-ci-lane-split.md
github:
  number: 763
  url: https://github.com/Shadow-Azure/harness-evolution/issues/763
```

## 背景

### 问题场景

`ci-ok` 是分支保护唯一 required check（ruleset "Protect main"），必须等全部 lane 结束；e2e 浏览器套件的串行问题由 [#754](https://github.com/Shadow-Azure/harness-evolution/issues/754) 另案处理（实现 PR [#761](https://github.com/Shadow-Azure/harness-evolution/pull/761) 已合入），`unit-tests-api` 就是唯一超过 10 分钟的 lane。2026-12-02/03 成功运行里这条 lane 的 job 墙钟如下：

| Run | 分支/事件 | unit-tests-api job | setup | pytest 步骤 |
|---|---|---:|---:|---:|
| [47007966443](https://github.com/Shadow-Azure/harness-evolution/actions/runs/47007966443) | PR（#761 分支） | 20:58 | — | — |
| [46998987409](https://github.com/Shadow-Azure/harness-evolution/actions/runs/46998987409) | main push | 20:30 | — | — |
| [47011710187](https://github.com/Shadow-Azure/harness-evolution/actions/runs/47011710187) | main push | 16:53 | 19s | 16:24 |
| [47017621982](https://github.com/Shadow-Azure/harness-evolution/actions/runs/47017621982) | PR | 12:50 | 15s | 723.42s |

同一时段全部成功运行落在 706–1258 秒（11:46–20:58），快慢 runner 对同一套件的差距约 40%；PR 的可合并时间由这条 lane 决定。

### 耗时构成

以 run [47017621982](https://github.com/Shadow-Azure/harness-evolution/actions/runs/47017621982) 的 `unit-tests-api` job 日志为准（job 02:11:19–02:24:09，12 分 50 秒）：

| 阶段 | 耗时 | 占 job |
|---|---:|---:|
| checkout + venv + `pip install -e apps/api[dev]` | 15s | 2% |
| API pytest（`-n 8 --dist worksteal`，覆盖率收集） | 723.42s | 94% |
| 覆盖率汇总 + job summary | <12s | 4% |

pytest 输出 2718 通过 / 28 跳过；当前 main 本地 `pytest --collect-only -q` 收集 2751 个用例、238 个测试文件。时间不在 setup 也不在覆盖率汇总，全部花在单 job 内执行整个套件。

### 为什么是 12–21 分钟

1. **单 job 已把 4 vCPU 用满**：`ci.yml` 用 `-n 8 --dist worksteal`，8 个 worker 靠 I/O 等待重叠塞进 4 个 vCPU；xdist 只在单 job 的 worker 池内再平衡，不能再加核。套件从 bugfix-07 时的 1724 个用例涨到 2751 个，墙钟随之线性上涨。
2. **尾部大用例封顶**：`--durations=25` 前 4 名是 33.29s（m5-05 launch wizard 复用 provider 的启动认领）、28.56s（wizard→聚类全链路）、25.57s 与 25.15s（m2-07 sync scheduler 的关停语义），合计约 113 秒；它们落在哪个 worker，那个 worker 就决定整跑下界，单 job 拓扑无法把这类用例摊到更多机器上。
3. **共享 runner 方差没有余量**：同一套件快 runner 12:03、慢 runner 16:54；job timeout 已经放宽到 30 分钟。慢 runner 越过 20 分钟后，PR 合并等待退回 e2e 分片前的水平，而一旦触发 job 超时只能整包重跑。
4. **覆盖率阈值绑死单 job**：[ci.yml](https://github.com/Shadow-Azure/harness-evolution/blob/main/.github/workflows/ci.yml#L92-L145) 注释明确"90% 分支覆盖率仍由本 job 单独判定，不做跨 job coverage 聚合"；[run-api.mjs](https://github.com/Shadow-Azure/harness-evolution/blob/main/scripts/run-api.mjs#L43-L53) 的 `selectsTests()` 对任何显式路径选择直接 `--no-cov`。pytest-cov 只合并单 job 内 xdist worker 的数据，把套件拆到多个 job 必须先解决 `.coverage` 的跨 job 聚合，这是唯一的结构性障碍。
5. **预算抬高的老路**：bugfix-07 记录过把超时当"正常"的代价；现在 30 分钟 timeout 之外没有逐分片可见性，新增慢文件只会静默推高墙钟。

### 已有的可行基础

- 测试文件之间没有共享状态：`tests/conftest.py` 只注入离线 provider 与签名 secret，各文件用独立临时数据目录与动态端口；238 个文件是现成的分片单元。`tests/test_database.py` 的 `mysql` 标记用例在 unit lane 保持默认跳过语义，不因分片改变。
- matrix 分片的聚合语义已被 #761 在 e2e lane 验证：`ci-ok.needs` 引用 job 名即可覆盖矩阵全部 leg，failure/cancelled 一票否决、skipped 放行；本 issue 不改聚合门。
- 覆盖率合并是现成能力：`coverage combine` + `coverage report --fail-under=90`（`coverage[toml]` 已在 dev 依赖），matrix 各 leg 的 runner 路径一致，combine 后单次判定即可。
- [bugfix-07（#445）](https://github.com/Shadow-Azure/harness-evolution/issues/445) 的交付边界把"按套件跨 runner 分片，需要 coverage artifact 合并"列为另案评估的 fallback；[#754](https://github.com/Shadow-Azure/harness-evolution/issues/754) 已修正 2026-10-28 Agent Note 中对 e2e 的同款顾虑（e2e 无覆盖率产物），unit lane 侧顾虑成立、由本 issue 以 artifact 合并正面落实。

结论：主因是 2751 个用例只摊到单 job 一份 4 vCPU，其次是尾部大用例与慢 runner 方差；继续加 `-n` 或继续抬 timeout 都无效，必须把套件摊到 matrix 分片，并把覆盖率判定改成跨 job 合并。

## 目标

- 在标准 4 vCPU GitHub 托管 runner 上，把 `unit-tests-api` lane（全部 matrix 分片 + 聚合 job）墙钟从 12–21 分钟降到 ≤8 分钟；连续 3 次 PR 运行稳定达标。
- 保持完整套件：2751 个用例一个不少，通过/失败/skip 集合与单 job 整跑一致；不删用例、不加路径过滤、不改断言。
- 覆盖率口径不变：全仓 `app/` ≥90% 分支覆盖仍只判一次，由聚合 job 在 `coverage combine` 后统一判定；单分片不判阈值。
- 任一分片失败可单独复跑（re-run failed jobs 只重跑红片），`ci-ok` 仍是唯一 required check。
- 每分片 job summary 输出文件数/用例数/墙钟与最慢用例，聚合 job 输出全量覆盖率表；timeout 收紧到实测 p95 加余量，套件增长持续可见。

## 设计依据

- [AGENTS.md 开发流程](https://github.com/Shadow-Azure/harness-evolution/blob/main/AGENTS.md)：CI 必须执行测试，覆盖率不得低于 80%；门禁参数经 API runner 透传，门禁脚本改动同步本文件与 `scripts/gates.spec.mjs`。
- [03 §10 构建、性能与质量门禁](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/03-frontend-architecture.md#10-构建性能与质量门禁)：测试运行是 CI 与本地同一份配置；本 issue 只改执行拓扑，不改测试集与断言。
- [bugfix-07（#445）](https://github.com/Shadow-Azure/harness-evolution/issues/445)：引入 pytest-xdist 与 pytest-cov 的前案，交付边界明确"跨 runner 分片需要 coverage artifact 合并，另案评估"；本 issue 是该另案。
- [Agent Note：CI 拆分为并发 lane 与 ci-ok 聚合门](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/process/2026-10-28-ci-lane-split.md)：`ci-ok` 聚合语义与"分片需要 artifact 合并"顾虑的 home；e2e 侧已被 #754 修正，unit lane 侧由本 issue 落实并更新该 note。
- [#754 / PR #761](https://github.com/Shadow-Azure/harness-evolution/pull/761)：e2e 浏览器套件 4 分片 matrix 的落地模式——确定性分片、`fail-fast: false`、分片内保留原有生命周期、`ci-ok.needs` 名单不变；本 issue 复用同一拓扑。
- [scripts/run-api.mjs](https://github.com/Shadow-Azure/harness-evolution/blob/main/scripts/run-api.mjs#L43-L53)：`selectsTests()` 把显式路径选择视为聚焦运行并 `--no-cov`，`--cov-fail-under=90` 只在整跑注入——分片模式必须与聚焦选择区分，否则分片丢覆盖率。
- [apps/api/pyproject.toml](https://github.com/Shadow-Azure/harness-evolution/blob/main/apps/api/pyproject.toml#L45-L52)：`[tool.coverage.run] branch = true, source = ["app"]` 与 `[tool.coverage.report] fail_under = 90` 是聚合判定的现有口径。

## 实现内容

- 登记先行：把 flow issue 编号从两位放宽到两位以上（`scripts/flow-lib.mjs` 与 `scripts/flow-new-issue.mjs` 的 id 正则），本 issue 是第一个三位数编号；除此之外不携带与分片无关的改动。
- `scripts/run-api.mjs` 增加 `--shard i/n`（与 `run-e2e.mjs` 的 `--shard` 同形）和 `--list`：先以 `pytest --collect-only -q` 收集全部测试文件的声明用例数，按用例数加权做贪心分配（最重文件优先放进当前最轻分片）——同输入两次运行得到同一映射；`--list` 打印分片映射，CI 里写入 `GITHUB_STEP_SUMMARY`。
- 分片模式与聚焦选择区分：`--shard` 不触发 `selectsTests()` 的 `--no-cov` 短路，照常 `--cov=app --cov-branch` 收集，并注入 `--cov-fail-under=0` 显式压过 `pyproject.toml` 的 `fail_under = 90`（阈值仍只由聚合 job 判定）；无 `--shard` 的整跑语义（含 90% 阈值）保持不变。
- [ci.yml](https://github.com/Shadow-Azure/harness-evolution/blob/main/.github/workflows/ci.yml#L92-L145) 把 `unit-tests-api` 改为 matrix（3 片起步，`fail-fast: false`），每片独立 venv + pip，`-n 8 --dist worksteal` 跑本片文件，上传 `.coverage` artifact（按分片编号命名）；job timeout 按实测最慢分片收紧。
- 新增聚合 job `api-coverage`：`needs: [unit-tests-api]`（矩阵全部 leg 通过后运行），下载各分片 artifact，`coverage combine` 后 `coverage report --fail-under=90`，把全量覆盖率表写进 job summary；失败一票否决，并加入 `ci-ok.needs`。
- 若 combine 后出现跨 runner 路径差异，补 `[tool.coverage.paths]` 映射；不改变 90% 口径。
- `scripts/gates.spec.mjs` 增自测试：分片分配确定性（同输入同映射）、加权均衡（最大分片的声明用例数不超过均值加重文件）、`--shard`/聚焦选择/整跑三种覆盖率 flag 组合、非法 shard 参数报错、编号放宽规则（三位数合法、单位数拒绝）。
- 同步 `AGENTS.md` 命令说明、`docs/development.md` / `.en.md` 中英配对；实现 PR 内更新 2026-10-28 的 ci-lane-split Agent Note，登记分片参数与聚合判定位置。

## 实施步骤

1. 固化基线进 PR 描述：3 次 PR 运行的 lane 墙钟、setup/pytest 拆分、用例数与 top durations（背景两张表即基线起点）。
2. 实现 `run-api.mjs --shard` 与分配算法，补 gates 自测试；本地校验各分片并集等于全量收集（文件无重无漏、用例总数一致、分配确定）。
3. 本地并行跑三片，确认通过/失败/skip 集合与整跑一致；三份 `.coverage` combine 后 `--fail-under=90` 通过。
4. 改 `ci.yml`：matrix 分片 + artifact 上传 + `api-coverage` 聚合 job，更新 `ci-ok.needs`；确认 skipped 不误红、failure/cancelled 一票否决。
5. 首个实现 PR 连续 3 次运行：记录最慢分片墙钟，按实测把分片数在 2–4 片间调整、必要时复核 `-n`；不达标继续调拓扑，不抬验收线。
6. 收紧 job timeout 至实测 p95 加余量；同步 AGENTS/docs/Agent Note；回填前后对比表、run 编号与剩余瓶颈。

## 依赖与交付边界

- 依赖：bugfix-07（done）的 xdist + pytest-cov 基础；标准 4 vCPU GitHub 托管 runner；matrix 会把这条 lane 的 runner 分钟数放大 2–4 倍，接受的边界是 PR 墙钟优先于总分钟成本。
- 协调：#761（e2e 分片）合入后本 lane 是唯一超过 10 分钟的 lane；两者互不依赖、合入顺序不分先后，但同一 PR 上并行 job 总数上升会加剧共享 runner 排队，比较墙钟时应避开高峰。
- 交付边界：只改 CI 拓扑与 API 测试 runner（`ci.yml`、`run-api.mjs`、覆盖率聚合、gates 自测试、文档）；不改应用行为、测试断言、fixtures、数据库 schema；不删/跳用例，不加路径过滤，不引入新测试框架。
- 若 3 次连续运行不达标，保留分片拓扑与已完成的自测试并记录阻塞原因；不以首期数据代替收尾。

## 独立验证

```sh
apps/api/.venv/bin/python -m pytest --collect-only -q | tail -1
pnpm test:api -- --shard 1/3
pnpm test:api -- --shard 2/3
pnpm test:api -- --shard 3/3
pnpm test:api
pnpm test:gates
pnpm verify:flow
pnpm verify:docs
```

- `--collect-only -q` 输出 2751 collected；三个分片的并集文件数、用例数与之相等，`--shard 1/3` 重复运行输出同一文件清单。
- 三个分片并行全绿，通过/失败/skip 集合与 `pnpm test:api` 整跑一致；三份 `.coverage` combine 后 `coverage report --fail-under=90` 通过。
- 无 `--shard` 的 `pnpm test:api` 仍是整跑加 90% 阈值，行为与改前一致；聚焦选择仍走 `--no-cov`。
- CI 侧连续 3 次 PR 运行：最慢分片 ≤8 分钟、`api-coverage` 全量覆盖率 ≥90%；`re-run failed jobs` 只重跑红片；任一分片失败时 `ci-ok` 红。

## 验收标准

- 连续 3 次 PR 运行，`unit-tests-api` 全部 matrix 分片加聚合 job ≤8 分钟。
- 2751 个用例全部执行；通过/失败/skip 集合与单 job 整跑一致，没有 skip、路径过滤或断言弱化。
- 90% 分支覆盖率只由 `api-coverage` 判定一次，分片 job 不各自判阈值；口径与 `apps/api/pyproject.toml` 现状一致。
- 分片分配确定性可复现；`--shard`、聚焦选择、整跑三种模式互不串扰（gates 自测试覆盖）。
- `ci-ok` 仍是唯一 required check；矩阵分片与 `api-coverage` 全部进入 `needs`，failure/cancelled 一票否决、skipped 放行。
- job summary 含逐分片文件数/用例数/墙钟与最慢用例，`api-coverage` 输出全量覆盖率表；timeout 与实测 p95 匹配，真实挂起仍能被硬闸识别。
- PR 描述带前后对比表、run 编号、实测命令与剩余瓶颈。

## 门禁与 CI

- `pnpm test:gates`：分片分配、覆盖率 flag 组合与参数解析的自测试。
- `pnpm verify:flow` / `verify-flow --diff`：本 issue 的 scope 覆盖全部改动文件；提交与 PR 标题含 `(#N)`。
- `pnpm verify:docs`：`AGENTS.md` 与 `docs/development*` 中英成对、配对记录更新。
- GitHub Actions：matrix 分片、`api-coverage` 聚合与 `ci-ok` 聚合语义以真实 PR 运行为准；3 次稳定性观察回填 PR。

## 非目标

- 不优化 `api-static`：实测 35–110 秒（venv+pip 约 14s、mypy 约 16s、contract 约 6s、ruff 约 1s）且与其它 lane 并行，不在合入门禁关键路径上。
- 不改 `unit-tests-web`、`db-sqlite`、`mysql`、`build-lane` 等 lane 的拓扑；e2e 浏览器套件的分片归 #754/#761。
- 不删、跳过、弱化任何用例，不降覆盖率阈值，不引入新测试框架。
- 不做每用例固定成本优化（`create_app` 重建、Alembic 迁移、argon2 dummy hash 是 bugfix-07 记录的 Phase 2 遗留项，另行登记）。
- 不通过继续抬高 timeout 或增加自动重试掩盖慢。
