This is by an automated agent, not a human.

# 第 6 步生成的 edit patch 要等评测结束才显示：patch 落库后没有触发轮次刷新

[English](bugfix-iteration-patch-live-display.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-97
milestone: bugfix
depends:
  - bugfix-27
  - bugfix-62
priority: P2
status: ready
scope:
  - .agents/flow/issues/bugfix-iteration-patch-live-display*
  - .agents/flow/**
  - .agents/notes/**
  - apps/api/app/service/evolution/**
  - apps/api/tests/**
  - apps/web/src/pages/evolution/**
  - apps/web/src/composables/useRunEvents.ts
  - packages/contracts/**
  - plans/fullstack-design/05-api-design.md
  - plans/fullstack-design/08-frontend-implementation.md
  - plans/2026-*-pr*-review.md
adr: []
github:
  number: 762
  url: https://github.com/Shadow-Azure/harness-evolution/issues/762
```

## 背景

### 用户诉求

2026-12-03（+08）有人报告：当前自进化在迭代优化阶段生成完 edit patch 后不会马上显示出来，需要等评测执行完之后才会出现；希望在 patch 生成后立即在第 6 步看到它。报告的问题是展示时机，不是 patch 内容错误，也不是第 6 步整体不可用。

### 现象与影响

- 运行进行中打开第 6 步时，轮次卡片可能已经显示「生成 patch 中」或「评测中」，但「生成的 patch（current → candidate）」区块迟迟不出现或停留在旧内容；刷新页面、切换步骤或等运行进入终态后，patch 才出现。
- 用户因此无法在提交评测前核对这一轮到底改了什么，也无法根据 patch 质量决定是否暂停或停止运行；评测耗时越长，这段不可见时间越长，评测资源已经花掉却没有可审阅的产物。
- 第 6 步的设计职责是展示 patch、candidate、推送、评测与接纳的完整链条。patch 展示被推迟到评测之后，等于把本可在评测前完成的审核推到评测后，破坏了这条链的审计顺序。

### 已完成的事实核对

- 写侧并不需要等评测：`EvolutionCandidateService.publish` 在 `apps/api/app/service/evolution/git_candidate.py:349` 生成 bundle，在 `:374` 调用 `save_round_patch` 把 patch 持久化到轮次，此时轮次状态是 `patching`；`candidate_committed` 事件要到 `:419` 才写入，推送和评测更在其后。
- 读侧本来就接受这个中间态：`_iteration` 在 `apps/api/app/service/evolution/stages.py:795` 直接列出全部轮次，没有按状态过滤；`_round_item` 在 `:1282` 投影 `patch=_round_patch(...)`，而 `_round_patch` 在 `:1177` 从已落库的 bundle 读取。因此只要前端重新请求 `steps/iteration`，`patching` 轮次也能拿到 patch。
- 页面没有为第 6 步建立实时失效：`useEvolutionRunStep` 没有 `refetchInterval`，查询默认 `staleTime` 为 30 秒（`apps/web/src/api/queryClient.ts:30`）；`useRunEvents.ts:157` 的 `run.event` 处理器只追加日志，只有暂停/继续事件在 `:163` 触发失效；真正失效 run 前缀的是 `:178` 的生命周期事件与 `:207` 的 `run.progress`。第 6 步没有像第 5 步那样的 `runUpdatedAt` 监听（`RunDetail.vue:293` 只处理 clusters，`:191` 的 `onProgress` 也只失效 clusters）。

### 根因

1. **patch 落库没有实时通知。** `save_round_patch` 只写数据库，不记录事件，也不发布 `run.progress` 或等价通知；紧接着的 `candidate_committed` 虽然通过 `run.event` 到达浏览器，但前端并不因为它失效第 6 步查询。也就是说，patch 已经可以读取，却没有任何信号告诉页面「现在可以重新读」。
2. **迭代阶段没有 `run.progress`。** `apps/api/app/service/jobs.py:406` 的 `update_progress` 会发布 `run.progress`，但当前只有归因批次调用它（`attribution_jobs.py:296`）；advance、eval poll、apply、finalize 等进化 job 都不调用。第 6 步运行期间因此没有设计文档预期的进度失效兜底。
3. **第 6 步查询一旦加载就长期保留旧快照。** step 查询键挂在 run 键前缀下，失效 run 前缀确实会连带刷新 step；但迭代期间既没有 `run.progress`，`candidate_committed`/`eval_*` 等 `run.event` 又不失效查询，REST 轮询只刷新 run 外壳、不失效 step，所以页面持续展示第一次打开第 6 步时的 rounds。只有 run 进入 `blocked`/`completed`/`failed`/`interrupted` 等生命周期事件，或用户手动刷新/切换步骤重新挂载时，旧快照才会被替换。
4. **活动轮次不会自动展开。** `StepIterations.vue:18` 的 `expanded` 只在组件挂载时用 `initialExpanded` 初始化一次；即使后续数据刷新让新的轮次进入执行中，它也不会自动展开。多轮运行时，新轮次的 patch 即使已经进入页面数据，也可能因为折叠而看不见，进一步放大「patch 没出来」的观感。

**结论**：不是 patch 生成慢，也不是评测阻塞了 patch 落库；patch 在 `patching` 阶段已经落库且读接口支持返回。真正的根因是**第 6 步缺少轮次级实时失效信号**，页面只能等生命周期事件或手动刷新，用户看到的「等评测结束」只是旧快照最终被替换的外在表现。

## 目标

- 第 6 步在 patch 落库后立即显示本轮 patch，不依赖评测完成、不依赖手动刷新或切换步骤。
- 轮次进入推送、评测、决策、接纳/拒绝时，第 6 步的 candidate、push、eval、accepted 状态也随事实更新，保持整张轮次卡实时可读。
- 新进入执行中的轮次默认展开，让用户直接看到本轮 patch；用户手动折叠后不被强制重开。
- 保持 SSE 只做通知、REST 仍是唯一事实源的现有契约；不为第 6 步引入定时轮询或伪造状态。
- 不改变 patch 生成、diff 渲染、评测平台、轮次状态机与既有历史数据的语义。

## 设计依据

- [05 §3.6 步骤读取契约](../../../plans/fullstack-design/05-api-design.md)：`steps/iteration` 的 `rounds[]` 已包含 `patch`，读取只按持久化事实投影，不按评测状态裁剪。
- [08 §10.2 交互与实时更新](../../../plans/fullstack-design/08-frontend-implementation.md)：`run.progress`/生命周期事件失效 run 前缀，SSE 只做通知，REST 读取为准。
- [08 §10.3 第 6 步迭代优化](../../../plans/fullstack-design/08-frontend-implementation.md)：第 6 步沿用轮次卡，顺序展示 patch、candidate、push、eval 与接纳。
- [bugfix-62 第 6 步 patch diff](https://github.com/Shadow-Azure/harness-evolution/issues/617)：已把落库 diff 投影到 `patch.diff`；本 issue 只解决展示时机，不改 diff 语义。
- [bugfix-27 第 6 步 patch 读取](https://github.com/Shadow-Azure/harness-evolution/issues/522)：已让 `steps/iteration` 接受当前落库结构；本 issue 复用该读取路径。

## 实现内容

### 一、在 patch 落库后发出可刷新信号

1. 在 `EvolutionRunEventType` 与事件白名单中增加 `patch_generated`，并在 `git_candidate.py` 的 `save_round_patch` 成功之后、candidate commit 之前记录一条 `patch_generated` 事件；事件带 `round_id`、轮次序号、文件列表和 `note`/`intent` 是否存在，不把完整 patch 内容塞进事件，页面仍从 REST 读取。
2. 该事件自动走现有 `run.event` SSE 通道，因此不需要新的推送机制；它也让执行日志能看到「patch 已生成」这一事实，顺序上早于 `candidate_committed`。
3. 如果实现时不想新增事件类型，退而求其次是在同一位置发布一次 run 级 `run.progress` 通知；但专用事件语义更准确，也避免把「patch 已生成」伪装成 job 进度，推荐采用专用事件。

### 二、让第 6 步跟随轮次事件刷新

1. 在 `RunDetail.vue` 的 `useRunEvents` 回调中，当第 6 步是当前步骤且可点击时，对 `patch_generated`、`candidate_committed`、`push_started`、`push_succeeded`、`push_failed`、`eval_submitted`、`eval_polled`、`eval_completed`、`eval_failed`、`eval_timeout`、`cluster_accepted`、`cluster_rejected` 失效 `steps/iteration` 查询；不在第 6 步时只标记 stale，避免无谓请求。
2. 失效范围限定为 iteration step，而不是整个 run 前缀，避免每次轮次事件都重读更重的步骤；如果复用 run 前缀失效，也必须确认不会引入多余请求。
3. `run.progress` 与终态生命周期事件继续保留现有行为；它们不是本 issue 的唯一入口，而是兜底。
4. 不使用 `setInterval` 轮询第 6 步作为主方案：它会把「立即」变成「最多等一个轮询周期」，并给服务端增加与轮次无关的固定读压力。

### 三、让活动轮次保持展开

1. `StepIterations.vue` 在活动轮次 id 变化时把新轮次加入 `expanded`，确保 patch 刷新后立即可见；保留用户手动折叠的状态，用户明确折叠过的轮次不强制重开。
2. 首次加载仍按现有规则展开当前活动轮次或第一条；空轮次保持现有空态，不伪造占位 patch。

## 实施步骤

1. 增加 `patch_generated` 事件类型、记录点与顺序测试，确认它先于 `candidate_committed` 落库。
2. 在前端接入轮次事件失效，补「只失效 iteration、不在其他步骤发起请求」的测试。
3. 调整活动轮次展开逻辑，补多轮场景下新轮次自动展开、手动折叠不被覆盖的测试。
4. 若事件枚举进入 OpenAPI，运行 `pnpm contract:generate` 并同步生成类型与设计文档中的事件清单。
5. 用 fake Provider 构造「patch 已生成、评测长时间不返回」的测试场景，确认第 6 步在 `eval.status=evaluating` 时已经显示 patch，再补一条终态回归。

## 依赖与交付边界

- 依赖：`bugfix-27` 已建立的 patch 读取模型与 `bugfix-62` 已建立的 diff 投影；本 issue 不重做这两项。
- 交付边界：只改 patch 落库后的通知、第 6 步的失效/刷新和活动轮次展开，以及对应测试与契约；不改 patch 生成策略、diff 渲染、评测平台、轮次状态机与数据库 schema。
- 数据与兼容：历史轮次没有 `patch_generated` 事件时保持现状，靠现有加载与终态失效读取；不批量回填事件，不重写已落库 patch。

## 独立验证

```sh
pnpm test:api tests/evolution/test_iteration_round_patch.py
pnpm test:web
pnpm typecheck:api
pnpm typecheck:web
pnpm contract:check
pnpm verify:flow
pnpm verify:docs
```

- API 测试：patch 落库后立即能读到 `patch_generated` 事件，且 `steps/iteration` 在轮次 `patching` 时已返回 patch；事件顺序早于 `candidate_committed`。
- Web 测试：挂载第 6 步时轮次没有 patch，收到 `patch_generated` 后触发 iteration 查询刷新并渲染 patch；在 `eval_completed`/`run.completed` 之前即可见，且其他步骤不产生多余的 iteration 请求。
- 展开测试：多轮运行中第二个轮次进入执行时自动展开；用户手动折叠后不被下一次刷新强制重开。

## 验收标准

- 在第 6 步打开的情况下，patch 落库后无需手动刷新、无需切换步骤、无需等评测完成，轮次卡就显示本轮 patch。
- patch 显示时轮次仍可以是 `patching` 或 `evaluating`；评测完成只更新评测对比，不再是 patch 出现的前置条件。
- 推送、评测、接纳/拒绝等状态也随事件实时更新，且没有为第 6 步新增固定轮询。
- 活动轮次默认展开；用户手动折叠后不被强制重开；历史轮次仍能正常读取。
- 新增/修改测试覆盖事件顺序、失效范围、展开行为和「评测未完成时已显示 patch」的场景，CI 全绿。

## 门禁与 CI

- `pnpm lint:api`、`pnpm typecheck:api`、`pnpm test:api`、`pnpm test:web`、`pnpm typecheck:web`、`pnpm contract:check`、`pnpm test:gates`、`pnpm verify:flow`、`pnpm verify:docs`。
- 提交与 PR 标题带 `(#N)`（N 为本 issue 编号）；事件枚举与契约变更必须同步生成文件，不得手改生成类型。

## 非目标

- 不改 patch 生成策略、AI 编辑工具面、`EDIT_BUDGET` 或 `MAX_CONTENT_LINES`。
- 不改 `bugfix-62` 已完成的 diff 渲染与 `bugfix-27` 已完成的读取容错。
- 不改评测平台、评测调度、轮次状态机、数据库 schema 或历史数据。
- 不为第 6 步引入全局定时轮询、伪造进度或提前展示未落库的 patch。
