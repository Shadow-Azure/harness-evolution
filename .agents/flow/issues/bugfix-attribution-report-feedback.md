# 归因结果增加人工反馈，按报告版本留存点赞、点踩及判断依据

[English](bugfix-attribution-report-feedback.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-97
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/**
  - apps/web/src/**
  - packages/contracts/**
  - tests/**
  - plans/ui-prototype-v2/harness-evolution.html
  - plans/ui-prototype-v2/attribution-feedback.html
  - plans/ui-prototype-v2/evidence/attribution-feedback/**
  - .agents/flow/issues/bugfix-attribution-report-feedback*
  - .agents/notes/**
  - docs/**
adr: []
github:
  number: 717
  url: https://github.com/Shadow-Azure/harness-evolution/issues/717
```

## 背景

同一条 bad case 可以对多个对象分别生成归因报告。用户复核时，有时认可问题现象，却发现报告选错了归属对象，或引用的轨迹无法支持结论。为了改进归因 Skill 的 prompt，需要把人工判断连回用户当时看到的报告、证据与实际执行的 Skill 版本。

## 目标

在两处归因结果中提供「准确 / 有误」。自进化列表点任一评价立即打开补充面板。在聚类前复核的运行中，评审人还可选择将该条归因移出本次运行。请重点检视评价与移出各自的生效时机、可恢复的范围，以及反馈数据能否支持改进 prompt。

## 原型检视

在 Chrome 打开 [Harness Evolution V2 原型](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/af03bce2390672fea59eb277547ae007c00d65c6/plans/ui-prototype-v2/harness-evolution.html)。从 GitHub 查看时，先将链接另存为 `harness-evolution.html`。在原型登录页选「林澈」并登录，在「Harness 核心研发」空间进入「自进化」，打开标有「待人工复核」的 `agent-skills 2 个对象 v2.4.0 自进化`（`EV-20261109-01`）。第 4 步中的报告 ID 可打开对应的 Session 归因分析。以下五张截图均来自这份原型。

### 1. Session 错误查看 · 归因分析

点 `BC-HC-024` 这一行的报告 `AR-0901-002`，Session 侧栏会选中对应报告。可以在推理过程下方评价 `deep-research@v2.4.0`，也可以切换到同一 bad case 的另一份报告分别评价。

![Session 中评价当前版本的归因报告](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/af03bce2390672fea59eb277547ae007c00d65c6/plans/ui-prototype-v2/evidence/attribution-feedback/session-attribution.png)

### 2. 点踩后的补充面板

选择「有误」即记录，直接关闭面板也会保留。可多选原因并补充预期结论和证据。截图里，评审人对「检索索引读取失败」选择了「证据不支持结论」，预期为「证据不足」。点赞后也可以补充认可的理由。

![点踩后选填判错原因、预期结论和轨迹依据](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/af03bce2390672fea59eb277547ae007c00d65c6/plans/ui-prototype-v2/evidence/attribution-feedback/feedback-detail.png)

### 3. 自进化 · 七步详情 · 第 4 步「对象归因」

**点「准确」或「有误」都立即打开补充面板。** 面板随即显示评价的保存状态，原因与依据均为选填。写入失败可原地重试。关闭面板保留已记录的评价。

![在对象归因列表点赞后立即打开补充面板](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/af03bce2390672fea59eb277547ae007c00d65c6/plans/ui-prototype-v2/evidence/attribution-feedback/run-feedback-accurate.png)

**点踩后可以勾选「从本次运行移出这条归因」。** 选项默认不勾选。点「保存并移出」后，本次 run 的聚类与后续迭代跳过该条归因。移出前直接关闭面板仍只记录点踩。同一票在 Session 和复用该报告的其他运行中回显，移出只对当前运行生效。

![点踩后勾选移出本次运行，底部显示保存并移出](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/af03bce2390672fea59eb277547ae007c00d65c6/plans/ui-prototype-v2/evidence/attribution-feedback/run-feedback-exclude.png)

**在「本次聚类」列核对结果。** 示例共 10 条候选，4 条有归因报告，其中 3 条可聚类。移出 `BC-HC-024` 对 `deep-research` 的归因后，待聚类由 3 条变为 2 条。报告仍可打开，确认名单前可在该行点「恢复」。改票或撤回只更新个人评价，运行范围对本次运行的操作者共享。

![第四步的已移出状态、恢复按钮和剩余两条的聚类确认](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/af03bce2390672fea59eb277547ae007c00d65c6/plans/ui-prototype-v2/evidence/attribution-feedback/run-attribution.png)

## 设计依据

七步列表现有的 `attributionId` 可以定位 Session 中的对应报告。相同缓存键写入时可能更新已有报告内容，因此人工评价需要锚定具体输出版本。归因执行清单已提供 Skill 修订、内容哈希、模型配置指纹及上下文指纹。[Session 错误查看](../../../plans/fullstack-design/02-features.md#21-session-错误查看域) · [自进化](../../../plans/fullstack-design/02-features.md#22-自进化域) · [归因读取](../../../plans/fullstack-design/05-api-design.md#419-归因读取v2错误详情) · [归因数据读写](../../../plans/fullstack-design/06-database-design.md#43-bad_case_analysis--probe_reports-读写口径)

后端现在在归因完成后自动开始聚类，仅消费本次运行中结论为 `attributed` 的已入选报告。建议在启动向导提供「聚类前人工复核」，默认关闭。开启时，后台在第 4 步结束后持久化待复核状态并释放工作线程。有运行管理权限的成员可移出、恢复，或确认最终名单。聚类读取输入时即锁定名单，重试和恢复读取同一版本。已锁定或已完成的运行仍可反馈。既有簇与迭代保留原来的输入。 [归因到聚类的衔接](https://github.com/Shadow-Azure/harness-evolution/blob/e206c966c4221f7950d764b3bbee30302b23b85e/apps/api/app/service/evolution/prepare.py#L361-L379) · [聚类输入条件](https://github.com/Shadow-Azure/harness-evolution/blob/e206c966c4221f7950d764b3bbee30302b23b85e/apps/api/app/db/crud/attributions.py#L588-L617) · [从簇生成迭代轮次](https://github.com/Shadow-Azure/harness-evolution/blob/e206c966c4221f7950d764b3bbee30302b23b85e/apps/api/app/service/evolution/prepare.py#L770-L789)

## 实现内容

| 数据 | 后端持久化内容 |
| --- | --- |
| 归因场景 | 工作区、Session、bad case、上报对象类型和名称、`self` / `discovery`、被归因对象及版本、可用的触发顺序与证据引用。 |
| 原报告快照 | 平台 `attributionId`、不可变报告版本、原始结论、分类与推理。关联生成时的执行记录、实际归因 Skill 标识/修订/内容哈希、prompt 版本哈希与可回读的归档引用、模型配置与上下文快照。历史未知项可显式标为未知。 |
| 报告产生与查看 | 记录生成来源（对象绑定批次或自进化运行）及其可用 ID。另记反馈入口、查看时所在的 run，以及该行是新增或缓存复用。 |
| 人工判断 | 从服务端登录身份确定评价人。存赞/踩、结构化原因、人工预期结论和分类、可选说明、创建与更新时间。以「工作区 + 平台报告 ID + 报告版本 + 评价人」约束当前评价唯一，另记改票和撤回历史。 |
| 本次运行的聚类输入 | 以工作区、run、候选记录和报告版本关联移出或恢复，保留操作者、时间、关联反馈与名单版本。候选规则原来是否命中、报告原文、个人评价分别留存。冻结时保存最终输入及版本。 |

支持按 Skill/prompt 版本、赞踩、原因、上报来源与被归因对象筛选。图中样本可以按 `attribute-badcases`、该报告的 prompt 内容哈希、`deep-research · self` 和「证据不支持结论」检索，并回读原报告和人工判断。缓存复用同一快照，重算生成的新版本独立收集反馈。

## 实施步骤

1. 定义报告版本及快照、当前评价、变更记录的存储约束和索引。在后端从已保存的报告与执行记录取上下文。
2. 增加工作区内读取本人评价、投票、补充与撤回的接口。为结果列表批量读取评价，写入成功后更新显示，写入失败可重试。
3. 两个入口复用评价控件与补充面板。用同一条样本联验界面、数据库记录与按场景检索。
4. 在归因与聚类之间增加可选复核。将范围变更与锁定名单置于同一事务边界。聚类、重试和后续迭代使用冻结输入。全部移出时支持明确结束这次运行。

## 依赖与交付边界

依赖现有工作区身份、平台报告标识与归因执行记录。供检视的 HTML 使用合成样本和浏览器 IndexedDB。正式交付通过服务端数据库在工作区内保存反馈，按成员权限读取。

## 独立验证

在原型中给 `BC-HC-024` 的 `AR-0901-002` 点踩，直接关闭，再次点击补充预期结论。在 Session 与第 4 步之间切换，刷新后核对同一票，再切换到另一份报告检验评价独立性。正式实现使用同一组用例执行 `pnpm test:api`、`pnpm test:db:mysql` 和 `pnpm test:e2e --pattern attribution-feedback`，核对响应与数据库样本。下列复核路径应纳入 CI。

在七步列表分别点「准确」「有误」并直接关闭，检查一票落库且名单不变。再勾选移出 `BC-HC-024` 并保存，核对待聚类由 3 变为 2 后可以恢复。在另一个窗口先确认聚类，验证打开着的面板仍能保存反馈，冻结的成员与数量保持一致。

## 验收标准

- [ ] 两个入口读取同一人的当前评价。重复点击或网络重试保留一票，改票和撤回可追溯。数据库写入失败时给出失败提示。
- [ ] 点赞、点踩均即时持久化。关闭补充面板仍留票，后续可编辑原因、预期和依据。尚无报告的条目不提供评价。
- [ ] 同一 bad case 的不同对象、不同报告版本各自评价。同一报告的缓存复用回显已有评价。不同用户各自留票，工作区之间隔离。
- [ ] 用上述筛选条件能取回对应的负例、生成该结果的 Skill/prompt 版本、原始报告和人工判断。报告重算后仍可回读原样本。
- [ ] 第 4 步点击任意评价立即弹出面板，个人反馈独立持久化。勾选后取消或直接关闭保留原名单。只有「保存并移出」成功后才改变本次 run 的输入，并显示可恢复的状态。
- [ ] 自动模式按原流程推进。复核模式等待有运行管理权限的成员确认，提交后名单冻结。第 4 步仍可回看所有报告，`non_target` 与 `inconclusive` 显示无需聚类。有效输入全部移出时，操作者可确认结束，生成零个簇、零轮迭代。
- [ ] 范围变更对本次运行的操作者共享，每位用户的评价分别统计。撤回或改票不触发恢复。并发提交、重试或服务重启均使用同一份冻结输入，其他 run、Session 及历史结果可独立复核。

## 门禁与 CI

实现 PR 覆盖 `pnpm contract:check`、`pnpm typecheck:web`、API/数据库与浏览器用例。流程记录通过 `pnpm verify:flow`。

## 非目标

自动修改归因结论、自动调优或发布 prompt、反馈运营看板另行设计。
