# 潜在 bad case 候选规则的来源支持按对象标签多选（默认全选）

[English](bugfix-source-label-multi.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-99
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/**
  - apps/web/**
  - packages/contracts/**
  - plans/**
  - tests/**
  - .agents/flow/issues/bugfix-source-label-multi*
  - .agents/flow/issues/bugfix-cluster-waiting-state-ux*
  - .agents/flow/issues/bugfix-attribution-skip-unavailable-trace*
  - .agents/notes/proposed/feature/2026-12-02-candidate-source-label-multi*
  - .agents/notes/implemented/feature/2026-12-02-candidate-source-label-multi*
adr:
  - ../../notes/implemented/feature/2026-12-02-candidate-source-label-multi.md
github:
  number: 723
  url: https://github.com/Shadow-Azure/harness-evolution/issues/723
```

## 背景

进化对象总览的「潜在 bad case 候选规则」弹窗里，每条来源规则现在只能按来源对象（Skill/Agent）、上报类型和轨迹顺序筛选。弹窗右侧的「标签」筛选虽然已经多选并默认全部，但只影响预览，不写入规则。用户希望选中来源对象后，可以多选该对象相关的上报标签，默认全选，让候选范围按标签收窄。

这里的「标签」是 bad case 的上报标签（`catalog_label` / `metaData.label`，含无标签），不是来源对象名称。截图里的「标签：全部 / 无标签」就是这一维度；当前它只过滤右侧列表，不影响保存后的候选规则。

## 目标

- 在来源规则中，选定来源对象后增加该对象关联标签的多选；选项来自该对象在当前时间窗、当前上报类型下的上报。
- 新增规则默认全选这些标签（含无标签）；标签选择使用下拉框多选，带搜索、全选/清空和逐项取消；至少保留一个。
- 标签写入候选规则并参与候选匹配；未设置标签时等同于全部，兼容已有策略。
- 右侧「来源已上报的 bad case」按规则标签过滤；不再保留独立的第二个标签筛选，避免两处状态不一致。
- 同时交付生产实现：标签写入候选规则、参与候选匹配，并在生产弹窗内提供下拉多选与预览跟随；原型作为设计对照保留。

## 现状核实

- 代码：`SourceRule` 目前只有 `kind`、`name`、`types`、`relation`，没有标签字段（`apps/api/app/service/evolution/candidate_policy.py`）。
- 代码：候选规则弹窗的右侧「标签」筛选把选中项放在数组里，点击多个标签取并集，默认空数组等于全部标签（`CandidateRules.vue` 的 `labels` / `toggleTag`）。它只过滤预览列表，不写入规则，也不影响候选匹配。
- 代码：预览端点 `candidate-source-reports` 已经支持 `labels` 与 `unlabelled` 参数，`_report_label` 统一读取 `catalog_label` 与直接上报的 `metaData.label`（`apps/api/app/db/crud/candidate_sources.py`）；标签词表可以直接复用。
- 生产：用户提供的截图里来源名称仍是「Agent · claude-code」单选，右侧「标签」为「全部 / 无标签」；这证明标签筛选已经存在，但它只是预览筛选，规则本身没有标签范围。
- 结论：规则级的对象标签多选尚未支持；预览级标签多选已经支持。本 issue 把标签从预览筛选提升为来源规则字段，并让预览跟随规则。

## 前端原型对比

| 修改前 · 当前实现（来源单选 + 预览标签筛选） | 修改后 · 选定来源后多选该对象标签（默认全选） |
| --- | --- |
| ![修改前 · 候选规则](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/candidate-source-labels-evidence-v2/plans/ui-prototype-v2/evidence/candidate-source-labels/before-candidate-rules.png) | ![修改后 · 候选规则](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/candidate-source-labels-evidence-v2/plans/ui-prototype-v2/evidence/candidate-source-labels/after-candidate-rules.png) |

| 修改前 · 来源卡片与预览标签 | 修改后 · 来源卡片标签多选与预览摘要 |
| --- | --- |
| ![修改前 · 来源卡片](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/candidate-source-labels-evidence-v2/plans/ui-prototype-v2/evidence/candidate-source-labels/before-source-field.png) ![修改前 · 预览标签](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/candidate-source-labels-evidence-v2/plans/ui-prototype-v2/evidence/candidate-source-labels/before-tag-filter.png) | ![修改后 · 来源卡片](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/candidate-source-labels-evidence-v2/plans/ui-prototype-v2/evidence/candidate-source-labels/after-source-field.png) ![修改后 · 预览摘要](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/candidate-source-labels-evidence-v2/plans/ui-prototype-v2/evidence/candidate-source-labels/after-tag-filter.png) |

[下载单文件交互原型](https://github.com/Shadow-Azure/harness-evolution/blob/candidate-source-labels-evidence-v2/plans/ui-prototype-v2/harness-evolution.html?raw=true)。在浏览器打开后追加 `?u=admin&page=overview&tab=targets&demo=candidate-labels&variant=after`；把 `variant` 改成 `before` 可对照当前实现的基线。修改前截图是按当前实现回填的原型基线，不是生产截图；生产页面在后续实现 issue 合入前保持现状。

## 设计依据

- [接口设计 §4.20](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/05-api-design.md#420-自进化预览与启动v2)：自进化预览与启动的候选策略入口。
- [数据库设计 §7.5](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/06-database-design.md#75-v2-口径空间--触发点--潜在--归因三态)：空间、触发点与潜在 bad case 的判定口径。
- [V2 设计说明 §5.3](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/design-v2.md#53-双视角bad-case--进化对象)：进化对象总览与候选规则的交互边界。
- [候选来源 Agent Note](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/feature/2026-11-26-target-candidate-sources.md)：对象级候选来源、逐来源上报与标签读取的既有边界。
- [#625](https://github.com/Shadow-Azure/harness-evolution/issues/625)：候选来源规则与预览标签筛选的既有能力。

## 设计方案

**推荐方案：把标签变成 `SourceRule` 的持久字段，预览复用同一组标签。**

- 数据：`SourceRule` 增加 `labels: list[str | None] | None = None`。`None` 表示全部标签（含无标签，默认，兼容旧策略）；`[]` 表示未选择（保存时拒绝）；显式列表保存 `catalog_label` / `metaData.label` 值，`None` 元素代表无标签。标签精确匹配，大小写敏感，与预览端点现有语义一致。
- 契约：候选策略 JSON 增加 `labels`，不需要数据库迁移（策略保存在 JSON 列）；更新 Pydantic 模型、OpenAPI 与生成类型。`policy_version` 序列化时排除为 `None` 的 `labels`，使旧策略的版本哈希保持稳定；显式标签改变版本，历史 run 仍读自己的策略快照。
- 匹配：复用 `report_label_expression` 表达式；`labels is None` 不加条件；否则按 `label.in_(非空标签)` 或 `label.is_(None)`（列表含 `None` 时）过滤。`types`、`relation` 与来源对象身份不变。
- 界面：来源对象仍是单选；选定对象后，来源卡片内用下拉框多选该对象在当前时间窗、当前上报类型下的标签（含无标签及条数），默认全选。触发器只占一行，显示「全部标签」或「已选 N 个标签」；展开后是带搜索的复选列表，底部全选/清空，列表限高滚动，标签增多不会撑高卡片。切换来源对象或上报类型时重置为新集合的全选。右侧预览按规则标签过滤，只保留类型筛选；原来的标签筛选行改为只读摘要，避免两处状态。
- 兼容：旧策略没有 `labels` 读取为 `None`，行为与现在一致；显式子集不会自动包含以后新增的标签，想始终包含全部时保留「全选」（`None`）。
- 放弃的方案：把来源名称做多选。它改变的是来源对象集合，不是标签维度，和用户要的「选定对象后选该对象的标签」不符；前端只做预览筛选也不行，因为候选匹配不会变；单独新增标签词表端点没有必要，预览端点已经返回标签。

## 实现内容

- 原型（已由 #725 合入）：`plans/ui-prototype-v2/harness-evolution.html` 的 `demo=candidate-labels` 同时提供 `variant=before` 基线与 `variant=after` 标签下拉设计；`design-v2.md` §5.3 记录来源卡片标签多选、默认全选、预览跟随规则与只读摘要。
- 生产契约：`apps/api/app/service/evolution/candidate_policy.py` 给 `SourceRule` 增加 `labels: list[str | None] | None`；`None` 表示全部，`[]` 由 Pydantic `min_length=1` 拒绝；`policy_version` 排除 `None` 标签，旧策略哈希与缓存键不变；候选策略 API 与生成类型随 FastAPI OpenAPI 重新生成。
- 匹配：`apps/api/app/db/crud/candidate_sources.py` 导出 `report_label_expression`，`potential.py` 的窗口 case 读取标签并在来源规则命中后按显式标签过滤；规则身份加入标签列表，仅标签不同的规则不再被 `normalize_sources` 合并。
- 预览端点：`candidate-source-reports` 响应增加 `labelCounts`（含无标签及条数），标签词表仍复用现有 `labels`/`unlabelled` 查询语义。
- 前端：`CandidateRules.vue` 在来源卡片内实现单行触发器、带搜索的复选列表、全选/清空、逐项取消、限高滚动、对象/类型切换重置与至少一个标签校验；右侧预览按规则标签取数，原标签筛选行改为只读摘要，清空时停止预览并提示。
- 测试：API 覆盖契约、版本哈希、规则去重、标签/无标签匹配、`combined` 与 `custom` 语义、端点回读与 `labelCounts`；Web 组件覆盖默认全选、搜索、逐项取消、清空/全选、切换重置与预览跟随。
- Agent Note 移入 `implemented/feature/2026-12-02-candidate-source-label-multi.md` 并补充落地事实。
- 不改数据库结构：策略仍存 JSON 列，旧行缺少 `labels` 时按全部处理。

## 实施步骤

1. 原型与设计说明已由 #725 合入，本实现沿用其视觉与交互口径。
2. API 先改 `SourceRule`、标签表达式、匹配与版本序列化，补契约与匹配测试。
3. 重新生成 OpenAPI 与生成类型，前端按同一契约实现标签下拉、默认全选与预览跟随。
4. 补 Web 组件测试与集成冒烟，跑 API/Web/契约/文档/流程门禁。
5. 截图与冒烟结论放 PR 描述，不提交代码仓；合并后按流程关闭 issue。

## 依赖与交付边界

- 依赖：[#625](https://github.com/Shadow-Azure/harness-evolution/issues/625) 已提供对象级候选来源、逐来源上报与标签读取；预览端点已有 `labels`/`unlabelled` 参数。
- 交付边界：本 issue 落地生产前端/后端与契约；不改数据库迁移、来源对象单选、上报类型、轨迹顺序或历史数据。
- 非目标：不改变标签精确匹配口径；不重做入口、图表或运行详情。

## 独立验证

```sh
node plans/ui-prototype-v2/evidence/candidate-source-labels/capture.mjs before
node plans/ui-prototype-v2/evidence/candidate-source-labels/capture.mjs after
pnpm test:api tests/m10-02-potential-matcher
pnpm test:web
pnpm typecheck:api && pnpm typecheck:web && pnpm lint:api && pnpm lint:web
pnpm contract:check
pnpm verify:flow && pnpm lint:docs && pnpm verify:docs && pnpm test:gates
```

- 打开候选规则弹窗：来源为 claude-code 时标签下拉默认全选 8/8（review 2 条、tool-use 2 条、security / perf / docs / test / ux 各 1 条、无标签 1 条），右侧显示 10 条；取消 review 后变 7/8、右侧变 8 条；清空后保存禁用并提示至少选一个；全选恢复 10 条；搜索 `re` 只保留 review。
- 切换来源到 Explore 后标签重置为 review / tool-use / 无标签全选，右侧显示 3 条；取消 discovery 后标签集合与右侧同步收窄。
- 保存显式标签后重新打开规则，标签子集回读；旧策略（无 `labels`）读回 `labels: null`，候选范围与改动前一致。
- 1280px 与 1440px 视口下弹窗不横向溢出，来源卡片与上报列表可滚动，键盘可聚焦标签复选框与全选/清空按钮。

## 验收标准

- 选定来源对象后，来源卡片用下拉框展示该对象相关的标签（含无标签）与条数，默认全选；可搜索、逐项取消、全选、清空；至少一个标签才能保存，标签增多时菜单内部滚动而不撑高卡片。
- 标签写入规则；未设置等同于全部，旧策略无需迁移；显式标签子集参与候选匹配并在预览中生效。
- 切换来源对象或上报类型时标签重置为新集合的全选，不保留上一个对象的标签。
- 右侧预览按规则标签过滤，只保留类型筛选；标签行是只读摘要，不再出现第二个可保存的标签状态。
- 修改前后截图为同一视口、主题与数据状态，明确标注基线；冒烟截图与原型对照放 PR 描述。
- API、Web、契约、文档与流程门禁全部通过，原型控制台无错误。

## 门禁与 CI

- `pnpm verify:flow`：issue 三件套、状态机、`(#N)` 关联与 PR diff scope。
- `pnpm lint:docs`：issue 与 Agent Note 的双语配对、结构镜像与链接。
- `pnpm verify:docs`：文档结构、死链与配对记录。
- `pnpm test:gates`：门禁脚本自测试（本次不改脚本，应保持绿）。
- `pnpm test:api`、`pnpm test:web`、`pnpm typecheck:api`、`pnpm typecheck:web`、`pnpm lint:api`、`pnpm lint:web`、`pnpm contract:check`。
- 原型截图脚本依赖本机 Chrome；CI 不跑截图，只跑代码、契约、文档与流程门禁。

## 非目标

- 不实现生产前端或后端，不改 `SourceRule` 契约与数据库。
- 不改候选匹配算法、上报类型、轨迹顺序、权限与历史运行快照。
- 不改工作空间级 label 白名单、上报标签路由或 `catalog_label` 语义。
- 不重做进化对象卡片入口、总览图表或运行详情。
