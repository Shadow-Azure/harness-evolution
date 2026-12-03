# 多成员对象的对象级归因缺失与存量错误报告修复

[English](bugfix-multi-member-object-attribution-repair.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-106
milestone: bugfix
depends: []
priority: P2
status: ready
scope:
  - apps/api/app/service/evolution/**
  - apps/api/app/db/**
  - apps/api/app/api/**
  - apps/api/tests/**
  - apps/web/src/pages/evolution/**
  - packages/contracts/**
  - tests/e2e/**
  - plans/**
  - .agents/**
adr: []
github:
  number: 783
  url: https://github.com/Shadow-Azure/harness-evolution/issues/783
```

## 背景

生产进化对象 `01M8WRB9Y7RMGKPYJE1345VADE` 有两个成员：

- `agent:code-generator`（`agents/code-generator`，member `01M8WRB9YN3X4YKDDEHAY4DWMJ`）
- `skill:codespec-subagent-driven-development`（`skills/codespec-subagent-driven-development`，member `01M8WRB9YNFXV7DB4PAX7MV86E`）

提出人反馈截图里的运行列表只显示 `agent:code-generator`，且对象归因结果全部落到 `code-generator`。核对 live app 的两条 run 后确认这是**两个不同层面的问题**：

1. **新 run `01M8Z3G45B3V5PYHMN7J1SZC86`（2026-12-04 07:23）**：`range`、`sessions`、`potential` 三步都能看到两个成员；第 3 步 4 条候选全部是 `objectLevel=true`、`memberId=null`，`hitMembers` 分别命中 `code-generator` 和/或 `codespec-subagent-driven-development`。第 4 步却把 4 条全部投影为 `source=skipped`、`objectLevel=true`、`memberId=null`，`summary.objectLevel=4`、`fresh=0`；第 5 步 0 簇，第 6 步 0 轮。也就是说，新逻辑只是**不再错误地归到首成员**，并没有为对象级 case 产出归因结论。
2. **旧 run `01M8XDKWTK8KB7GAMBFCGMVPCF`（2026-12-03 15:41）**：4 条 case 的 `memberId` 都是 `code-generator`（1 条 `prompt`，3 条 `non_target`），`summary.objectLevel=0`，第 4 步只出现一个成员；第 5 步只有 1 个 `code-generator` 簇。这些是旧 `_target_for` 首成员兜底写入的持久化报告，当前部署已经运行修复后的投影，但不会改写已存在的 `probe_reports`/候选指针，所以页面仍显示旧结果。

两条 run 的第 7 步都阻塞在同一错误：`error.stage=eval`，`test_final evaluation submission failed: evaluation platform submission request failed`（新 run 83%，旧 run 86%）。这是评测平台提交失败，不是多成员归因错误，应单独处理；但它解释了截图中的“操作失败，请稍后重试”和“已阻塞”状态，不应与多成员支持缺失混为一谈。

运行列表卡片只显示一个成员是**前端展示缺陷**：`EvolutionRunCard.targets[]` 已经返回两个成员，`RunCard.vue` 的 `targetLabel` 只读取 `run.target`（后端固定取 `targets[0]`）。第 4 步只显示一个成员或全部对象级，则不是前端问题：API 返回的 `StepAttributionRow` 已经是实际数据，旧 run 是持久化报告错误，新 run 是对象级报告缺失。

## 目标

- 为多成员对象中无法归属单一成员的对象级 bad case **产出一条对象级归因报告**（`member_id=null`、对象级可见、有分类与结论），而不是只跳过。
- 对已存在的多成员旧 run 提供可重入、可审计的**存量修复路径**，不再把历史首成员兜底报告继续展示成成员归因。
- 运行列表、第 4 步、第 5/6 步都能一致展示“对象级 / 成员级”两种归因结果；列表卡片展示全部成员（agent + skill）。
- 评测提交失败保持独立，不在本 issue 内改变评测平台行为。

## 设计依据

- `plans/fullstack-design/18-multi-member-evolution-target.md` §5.2 已明确：潜在关联是对象级，成员只是归因结论；当前“显式跳过”是多成员 executor 尚不支持时的降级，不是最终形态。
- 上一轮实现 `bugfix-102` / PR #777 的 Agent Note：`.agents/notes/implemented/feature/2026-12-03-multi-member-object-level-attribution.md`；该 Note 已记录“存量报告不自动改写、完整多成员 executor 后续”。
- 现有契约：`StepAttributionRow.objectLevel`、`memberId=null`、`StepClusterCase.objectLevel` 已具备对象级表达；缺口在“对象级报告”和“存量数据修复”。

## 实现内容

### 1. 对象级归因报告（根因修复）

- 在归因执行器中新增 **object scope**：对 `member_id=null` 的候选，不再在 `_build_input` 前直接跳过，而是构造一个对象级 `AttributionInput`：
  - 输入包含进化对象 id/name、全部成员的 `type:name@version` 清单，以及每个成员的 subDir 与定义摘要（manifest）；
  - `target` 使用对象级标识（`evolution_object_id`），不伪造某个成员；
  - 归因 Skill 允许输出 `member_id=null` 的对象级结论；若证据明确指向某个成员，可输出该成员 id，但必须给出可核验的成员级证据。
- 数据模型新增对象级报告标记（例如 `object_scope=true` 或复用 `member_id=null` + 新 `target_scope` 列）；`StepAttributionRow.objectLevel` 对**有报告**的对象级行也为 true，并保留 `category/conclusion/description`；UI 显示“对象级 · 分类”，不再只显示“未归因”。
- `AttributionRunSummary` 区分 `objectLevelAttributed` 与 `objectLevelSkipped`；`strict` 失败策略下对象级报告失败仍写显式 skip，不阻塞成员级报告。
- 第 5/6 步：`StepClusterCase` 已有 `objectLevel`；对象级报告进入聚类时保留对象级来源，不再按首成员聚类。

### 2. 存量 run 修复

- 新增幂等修复命令 `pnpm attribution:repair -- --run <runId> [--dry-run]`（或等价管理 API，二选一；CLI 优先，避免扩大 HTTP 面）：
  - 只处理多成员 run；
  - 识别旧首成员兜底报告：候选 `member_id=null`、报告 `member_id` 等于 `run.targets[0].member_id`、且候选 case 对象不是该成员；
  - 在事务中清空候选 `probe_id`/报告链接（或标记 `stale`），保留合法自身上报/成员级报告；
  - 重新入队归因；新执行器产出对象级报告；重复执行不重复清理。
- 修复命令需记录审计日志（run id、清理条数、报告 id、执行者），并提供 dry-run 输出；修复后旧 run 的第 4 步不再出现“全部 code-generator”，而是对象级/成员级混合。
- 不直接修改历史报告正文；清理指针后由归因重新生成。

### 3. 前端

- `RunCard.vue` 用 `run.targets[]` 渲染全部成员 chip（`type:name@version`），`run.targets` 为空时回退 `run.target`；新增 `RunCard` 测试覆盖 agent+skill 两成员。
- 第 4 步对象级有报告的行显示分类、结论和“对象级”标识；无报告 skip 继续显示“对象级 · 未归因”；第 5/6 步对象级来源 case 不显示成员名。
- 不改变第 3 步“潜在关联在对象级”的语义；不把 case 对象强行当成员。

## 实施步骤

1. 先补 API 投影与执行器的对象级报告契约、迁移、单测；保留现有 skip 作为对象级输入不可用时的 fallback。
2. 实现存量修复 CLI + dry-run + 审计；在合成多成员 fixture 上覆盖旧首成员报告清理。
3. 更新 `StepAttribution`/`RunCard`/`StepCaseTable` 与生成契约；补前端测试。
4. 增加真实浏览器 E2E：两成员 run 的对象级 case 在第 4 步有报告、第 5 步进入聚类、列表卡片显示两个成员；旧数据修复后再跑一次。
5. 更新 Agent Note、设计文档 18 §5.2/§6.4，补验证与限制说明。

## 依赖与交付边界

- 依赖：`bugfix-102`（#772）已合入的多成员候选与对象级投影基础；`bugfix-68` 的多成员对象模型。
- 非目标：评测平台提交失败的根因修复（另开 issue）；UI 视觉重做；为每个成员并行跑完整归因的 fan-out（若对象级 manifest 输入不可行，可作为后续方案，但本 issue 需先落地对象级报告）。
- 不在本 issue 中改写生产数据；修复 CLI 由维护者在目标环境显式执行，默认 dry-run。

## 独立验证

```sh
pnpm test:api -- tests/attribution tests/evolution
pnpm test:web -- src/pages/evolution
pnpm contract:check
pnpm test:e2e -- --pattern "multi-member|object-attribution"
pnpm verify:flow
```

- 期望：对象级报告 `member_id=null`、`objectLevel=true`、`category` 非空；旧首成员报告被修复后不再出现；两成员 run 的列表卡片显示 agent+skill；E2E 通过。
- 手工核对 live run 时只读 API 字段，不把 Session 正文或报告正文写入 issue/PR。

## 验收标准

- 新多成员 run 的 4 条对象级 case 不再全部 `skipped`：至少生成对象级报告，第 4 步可见分类/结论，第 5 步可进入聚类；无法生成时明确记录 skip 原因，不回到首成员。
- 旧 run `01M8XDKWTK8KB7GAMBFCGMVPCF` 经修复 CLI 后，第 4 步不再出现“全部 code-generator”；合法成员报告保留，历史首成员兜底报告被清理/重建。
- 运行列表卡片对同一 run 显示 `agent:code-generator` 与 `skill:codespec-subagent-driven-development` 两个 chip。
- 第 7 步评测提交失败仍作为独立错误呈现，不因本 issue 被吞掉或误标为归因失败。

## 门禁与 CI

- `pnpm verify:flow`、`pnpm verify:docs`、`pnpm contract:check`
- `pnpm test:api`、`pnpm test:web`、`pnpm test:e2e`
- 覆盖率不低于 80%，新增/更新 Agent Note 与 i18n 配对。

## 非目标

- 不修改评测平台或最终评测提交协议。
- 不把对象级 case 重新归到首成员。
- 不承诺在一次 PR 内完成所有历史 run 的批量修复；先提供可审计 CLI 与单 run 验收。
