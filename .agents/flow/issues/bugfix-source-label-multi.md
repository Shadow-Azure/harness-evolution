# 潜在 bad case 候选规则的来源支持多选 label（默认全选）

[English](bugfix-source-label-multi.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-81
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - plans/ui-prototype-v2/**
  - .agents/flow/issues/bugfix-source-label-multi*
  - .agents/notes/proposed/feature/2026-12-02-candidate-source-label-multi*
adr:
  - ../../notes/proposed/feature/2026-12-02-candidate-source-label-multi.md
github:
  number: 723
  url: https://github.com/Shadow-Azure/harness-evolution/issues/723
```

## 背景

进化对象总览的「潜在 bad case 候选规则」弹窗里，每条来源规则只能选一个「来源名称」（Skill 或 Agent），要覆盖多个来源就得重复添加规则。用户希望在配置来源时改用 label 多选，默认全选，再逐项取消；这样一条规则可以先覆盖全部来源，再缩小范围。

这里的「来源 label」指当前工作区已有上报记录的对象名称（`bad_cases.object_name`，Skill/Agent），不是 bad case 的上报标签（`catalog_label` / `metaData.label`）。两者在弹窗右侧的「来源已上报的 bad case」面板里同时出现，容易混淆，本 issue 在现状核实里分开说明。

## 目标

- 把候选规则中的「来源名称」单选改为 label 多选；新增来源默认勾选当前类型下全部可用 label。
- 多选结果与上报类型、轨迹顺序组合后仍按现有单来源规则语义执行；保存时不改变匹配口径。
- 保留逐来源查看上报记录；多选后默认展示全部所选来源的并集，并可切到单个来源。
- 右侧「上报标签」筛选保持多选语义，并把「默认全部」显式表达为全部标签选中 + 全选/清空。
- 只交付原型、设计说明、issue 与 Agent Note；生产前端与后端实现由后续 issue 承接。

## 现状核实

- 代码：`SourceRule` 的 `name` 是单个字符串（`apps/api/app/service/evolution/candidate_policy.py`），候选规则弹窗的「来源名称」是单选 `ElSelect`（`apps/web/src/pages/evolution/targets/components/CandidateRules.vue`），保存时每条规则只对应一个来源。
- 代码：同一弹窗右侧的「标签」筛选已经把选中项放在数组里，点击多个标签取并集，默认空数组等于全部标签（`CandidateRules.vue` 的 `labels` / `toggleTag`）。它只影响上报列表的显示，不写入候选规则。
- 代码：工作空间总览的「bad case 上报来源」已有多选控件 `SourceMultiSelect.vue`，带搜索、全选、清空，空选等于全部来源；这是本次要复用的交互参照。
- 生产：用户提供的截图里「来源名称」仍是「Agent · claude-code」单选；右侧「标签」只有「全部 / 无标签」，因为该来源在该时段的上报都没有标签。截图不能证明多标签时是否可多选，代码确认可以。
- 结论：来源 label 多选与默认全选尚未支持；上报标签多选已经支持，但只是预览筛选，不是规则范围。本 issue 设计前者，并把后者的默认全部状态做显式化。

## 前端原型对比

| 修改前 · 按当前实现回填的原型基线（来源单选） | 修改后 · 来源 label 多选，默认全选 |
| --- | --- |
| ![修改前 · 来源单选](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/1a03bb2094ae469e33cdd299bf86195e1ef643bf/plans/ui-prototype-v2/evidence/candidate-source-labels/before-candidate-rules.png) | ![修改后 · 来源 label 多选](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/1a03bb2094ae469e33cdd299bf86195e1ef643bf/plans/ui-prototype-v2/evidence/candidate-source-labels/after-candidate-rules.png) |

| 修改前 · 来源字段与上报标签 | 修改后 · 来源字段与上报标签 |
| --- | --- |
| ![修改前 · 来源字段](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/1a03bb2094ae469e33cdd299bf86195e1ef643bf/plans/ui-prototype-v2/evidence/candidate-source-labels/before-source-field.png) ![修改前 · 上报标签](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/1a03bb2094ae469e33cdd299bf86195e1ef643bf/plans/ui-prototype-v2/evidence/candidate-source-labels/before-tag-filter.png) | ![修改后 · 来源字段](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/1a03bb2094ae469e33cdd299bf86195e1ef643bf/plans/ui-prototype-v2/evidence/candidate-source-labels/after-source-field.png) ![修改后 · 上报标签](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/1a03bb2094ae469e33cdd299bf86195e1ef643bf/plans/ui-prototype-v2/evidence/candidate-source-labels/after-tag-filter.png) |

[下载单文件交互原型](https://github.com/Shadow-Azure/harness-evolution/blob/1a03bb2094ae469e33cdd299bf86195e1ef643bf/plans/ui-prototype-v2/harness-evolution.html?raw=true)。在浏览器打开后追加 `?u=admin&page=overview&tab=targets&demo=candidate-labels&variant=after`；把 `variant` 改成 `before` 可对照当前实现的基线。修改前截图是按当前实现回填的原型基线，不是生产截图；生产页面在后续实现 issue 合入前保持单选。

## 设计依据

- [接口设计 §4.20](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/05-api-design.md#420-自进化预览与启动v2)：自进化预览与启动的候选策略入口。
- [数据库设计 §7.5](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/fullstack-design/06-database-design.md#75-v2-口径空间--触发点--潜在--归因三态)：空间、触发点与潜在 bad case 的判定口径。
- [V2 设计说明 §5.3](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/design-v2.md#53-双视角bad-case--进化对象)：进化对象总览与候选规则的交互边界。
- [候选来源 Agent Note](https://github.com/Shadow-Azure/harness-evolution/blob/main/.agents/notes/implemented/feature/2026-11-26-target-candidate-sources.md)：对象级候选来源的数据与交互边界。
- [#625](https://github.com/Shadow-Azure/harness-evolution/issues/625)：候选来源规则的既有能力、逐来源查看与标签多选语义。

## 设计方案

**推荐方案：界面多选，保存时展开为多条单来源规则；接口与存储不变。**

- 来源 label 列表来自现有 `candidate-sources` 返回：按 `kind` 过滤当前工作区、当前时间窗内有上报的 Skill/Agent 名称，并显示 self/discovery 计数。新增规则默认勾选该 `kind` 下全部 label；切换 `kind` 时重置为新类型的全部 label。
- 每个来源规则卡片展示「来源 label」多选、已选数量、全选/清空和逐项计数。至少保留一个 label；清空后禁用保存并提示。已保存规则里的名称若在当前时间窗没有上报，仍显示为已选并标注「当前时段无上报」，避免静默丢失配置。
- 保存时把一张卡片的 N 个 label 展开为 N 条现有 `SourceRule`（`name` 各取一个 label，`types` 与 `relation` 相同），按 `(kind, name, types, relation)` 去重。这样匹配器、`policy_version`、历史快照与权限校验都不需要改；同一组 label 保存两次得到同一组规则。
- 读取时按 `(kind, types, relation)` 把已保存的多条单来源规则聚合成一张卡片；只有一条时退化为单 label 选中。类型或轨迹顺序不同的规则不会被强行合并。
- 「查看 badcase」对多选卡片默认展示全部所选来源的并集：前端并行调用现有 `candidate-source-reports`（每个 label 一次），按创建时间合并并保留 `sourceTotal`/`labels` 的并集；也可切到单个来源查看分页。单条规则 label 数设上限（建议 20），超出时提示拆分为多条规则。
- 右侧「上报标签」筛选保持现有数组语义；默认全部时所有标签 chip 显示为选中态，并提供全选/清空。它仍只影响预览显示，不进入规则。
- 兼容：现有单来源策略无需迁移；`name` 字段继续存在；`policy_version` 对同一组展开规则保持稳定。若未来需要一条规则级的来源集合，再评估 `names: string[]` 契约，不在本次范围。

**放弃的方案：** 直接把 `SourceRule.name` 改成 `names: string[]`。它表达更直接，但要同时改契约、生成类型、匹配、校验、版本哈希和历史策略读取，收益只是省掉读取时的聚合；本次先用界面层展开，等出现跨来源规则级语义（例如组级顺序约束）再升级。

## 实现内容

- 原型 `plans/ui-prototype-v2/harness-evolution.html`：
  - 新增 `?u=admin&page=overview&tab=targets&demo=candidate-labels&variant=after` 演示；`variant=before` 按当前实现回填单选基线。
  - 修改前：来源名称单选，右侧标签筛选为「全部 / 无标签」。
  - 修改后：来源 label 复选列表默认全选，带已选计数、全选/清空、self/discovery 计数和至少一项校验；右侧来源标题聚合为「3 个来源」，标签筛选全部选中并带全选/清空；上报列表展示来源名。
  - 保存演示把多选展开为多条单来源规则，并提示展开条数；不连接后端。
- 设计说明 `plans/ui-prototype-v2/design-v2.md`：在进化对象总览小节记录来源 label 多选、默认全选、保存展开与标签筛选的默认全部状态。
- 新增 issue 三件套与 proposed Agent Note；截图证据放 `plans/ui-prototype-v2/evidence/candidate-source-labels/`，附可复跑的 `capture.mjs`。
- 不改 `apps/**`、`packages/contracts/**`、数据库或匹配实现。

## 实施步骤

1. 先按当前实现补齐来源单选与右侧标签筛选，截取修改前基线。
2. 实现来源 label 多选、默认全选、全选/清空、类型切换重置与校验；补齐右侧并集与标签全选状态。
3. 用同一视口、主题与数据状态截取修改后对照，检查 1280px 与 1440px 不溢出。
4. 补设计说明、Agent Note、issue 正文与截图，运行文档、流程与门禁自测试。

## 依赖与交付边界

- 依赖：[#625](https://github.com/Shadow-Azure/harness-evolution/issues/625) 已提供对象级候选来源、逐来源上报与标签筛选。与 #720 的入口重设计互不阻塞；本次弹窗内容可嵌入任一入口。
- 交付边界：只交付原型、设计说明、issue 与 Agent Note；不实现生产前端/后端，不改接口、迁移、匹配器或历史数据。
- 非目标：不改变来源 label 的精确匹配口径，不引入模糊搜索或跨空间来源，不重做上报类型/轨迹顺序，不把上报标签筛选变成规则范围。

## 独立验证

```sh
node plans/ui-prototype-v2/evidence/candidate-source-labels/capture.mjs before
node plans/ui-prototype-v2/evidence/candidate-source-labels/capture.mjs after
pnpm lint:docs
pnpm verify:flow
pnpm verify:docs
pnpm test:gates
```

- `capture.mjs` 生成同视口、同主题、同数据状态的修改前/修改后 PNG；修改前是原型按实现回填的基线，修改后是多选设计。
- 打开 `?u=admin&page=overview&tab=targets&demo=candidate-labels&variant=after`：来源 label 默认勾选 3/3；取消一个后计数变为 2/3、右侧标题与列表同步收窄；清空后保存禁用并提示至少选一个；切换来源类型后重置为新类型的全部 label。
- 右侧「标签」在修改后默认全部选中；全选/清空可切换；上报列表的来源名与所选 label 一致。
- 1280px 与 1440px 视口下弹窗不横向溢出，来源列表与上报卡片可滚动，键盘可聚焦复选框与全选/清空按钮。

## 验收标准

- 新增来源默认勾选当前类型下全部可用 label，可逐项取消、全选、清空；至少一个 label 才能保存。
- 多选保存后展开为多条单来源规则，匹配语义、`types`、`relation` 与现有规则一致；同一组 label 重复保存不产生重复规则。
- 已有单来源规则读取为单 label 选中；当前时段无上报的历史 label 仍保留并标注，不静默丢失。
- 右侧来源标题与上报列表反映所选 label 的并集；上报标签筛选保持多选，默认全部时所有标签选中，全选/清空可用。
- 修改前后截图为同一视口、主题与数据状态，明确标注基线；生产实现未改动。
- `pnpm lint:docs`、`pnpm verify:flow`、`pnpm verify:docs`、`pnpm test:gates` 通过，原型控制台无错误。

## 门禁与 CI

- `pnpm verify:flow`：issue 三件套、状态机、`(#N)` 关联与 PR diff scope。
- `pnpm lint:docs`：issue 与 Agent Note 的双语配对、结构镜像与链接。
- `pnpm verify:docs`：文档结构、死链与配对记录。
- `pnpm test:gates`：门禁脚本自测试（本次不改脚本，应保持绿）。
- 原型截图脚本依赖本机 Chrome；CI 不跑截图，只跑文档与流程门禁。

## 非目标

- 不实现生产前端或后端，不改 `SourceRule` 契约与数据库。
- 不改候选匹配算法、上报类型、轨迹顺序、权限与历史运行快照。
- 不改工作空间级 label 白名单、上报标签路由或 `catalog_label` 语义。
- 不重做进化对象卡片入口、总览图表或运行详情。
