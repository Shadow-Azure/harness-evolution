# 归因结果增加人工反馈，按报告版本留存点赞、点踩及判断依据

[English](bugfix-attribution-report-feedback.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-89
milestone: bugfix
depends: []
priority: P2
status: ready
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

右键将 [单文件交互原型](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/a210c18c31df7908cf32f2af12607fac4624d50b/plans/ui-prototype-v2/attribution-feedback.html) 另存为 HTML，用 Chrome 打开即可体验。截图与原型使用同一组合成数据。打开原型后点顶部「自进化」。示例运行已开启聚类前人工复核。

### 1. Session 错误查看 · 归因分析

在当前报告推理过程下方评价。示例中 `BC-2417` 有两份报告，当前评的是 `deep-research@v2.4.1`。切换到 `workflow@v1.8.2` 可以独立评价。

![Session 中评价当前版本的归因报告](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/a210c18c31df7908cf32f2af12607fac4624d50b/plans/ui-prototype-v2/evidence/attribution-feedback/session-attribution.png)

### 2. 点踩后的补充面板

选择「有误」即记录，关闭面板也保留这一票。用户可多选归因对象、问题分类、证据或推理方面的错误，填写预期结论、适用的分类和判断依据。图中评审人认为事件 `#31` 已验证原链接，事件 `#36` 显示链接由下游 `workflow` 截断，因此预期为「非该对象问题」。点赞后也可以补充认可的理由。

![点踩后选填判错原因、预期结论和轨迹依据](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/a210c18c31df7908cf32f2af12607fac4624d50b/plans/ui-prototype-v2/evidence/attribution-feedback/feedback-detail.png)

### 3. 自进化 · 七步详情 · 第 4 步「对象归因」

**点「准确」或「有误」都立即打开补充面板。** 面板随即显示评价的保存状态，原因与依据均为选填。写入失败可原地重试。关闭面板保留已记录的评价。

![在对象归因列表点赞后立即打开补充面板](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/a210c18c31df7908cf32f2af12607fac4624d50b/plans/ui-prototype-v2/evidence/attribution-feedback/run-feedback-accurate.png)

**点踩后可以勾选「从本次运行移出这条归因」。** 选项默认不勾选。点「保存并移出」后，本次 run 的聚类与后续迭代跳过该条归因。移出前直接关闭面板仍只记录点踩。同一票在 Session 和复用该报告的其他运行中回显，移出只对当前运行生效。

![点踩后勾选移出本次运行，底部显示保存并移出](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/a210c18c31df7908cf32f2af12607fac4624d50b/plans/ui-prototype-v2/evidence/attribution-feedback/run-feedback-exclude.png)

**在「本次聚类」列核对结果。** 示例有 4 份报告，1 份结论为「非该对象问题」，3 份可聚类。将 `BC-2417` 对 `deep-research` 的归因移出后，4 份报告都可回看，待聚类变为 2 份。名单锁定前可点「恢复」。改票与撤回评价分别独立记录，范围调整对本次运行的所有操作者生效。

![第四步的已移出状态、恢复按钮和剩余两条的聚类确认](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/a210c18c31df7908cf32f2af12607fac4624d50b/plans/ui-prototype-v2/evidence/attribution-feedback/run-attribution.png)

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

支持按 Skill/prompt 版本、赞踩、原因、上报来源与被归因对象筛选。例如按 `attribute-badcases@r12`、`workflow · discovery` 和「归因对象有误」找到样本，可一起读到当时的输出、人工预期与证据。缓存复用同一快照，重新归因产生的新版本独立收集反馈。

## 实施步骤

1. 定义报告版本及快照、当前评价、变更记录的存储约束和索引。在后端从已保存的报告与执行记录取上下文。
2. 增加工作区内读取本人评价、投票、补充与撤回的接口。为结果列表批量读取评价，写入成功后更新显示，写入失败可重试。
3. 两个入口复用评价控件与补充面板。用同一条样本联验界面、数据库记录与按场景检索。
4. 在归因与聚类之间增加可选复核。将范围变更与锁定名单置于同一事务边界。聚类、重试和后续迭代使用冻结输入。全部移出时支持明确结束这次运行。

## 依赖与交付边界

依赖现有工作区身份、平台报告标识与归因执行记录。供检视的 HTML 使用合成样本和浏览器 IndexedDB。正式交付通过服务端数据库在工作区内保存反馈，按成员权限读取。

## 独立验证

在原型中，给 `BC-2417` 的 `deep-research` 报告点踩，先直接关闭，再补充预期结论。切换到七步详情查看同一行，刷新页面，再切换到 `workflow` 的独立报告。正式实现使用同一夹具执行 `pnpm test:api`、`pnpm test:db:mysql` 和 `pnpm test:e2e --pattern attribution-feedback`，核对响应与数据库样本。下列复核路径应纳入 CI。

在七步列表分别点「准确」「有误」并直接关闭，检查一票落库且名单不变。再勾选移出 `BC-2417` 并保存，核对待聚类由 3 变为 2 后可以恢复。在另一个窗口先确认聚类，验证打开着的面板仍能保存反馈，冻结的成员与数量保持一致。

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
