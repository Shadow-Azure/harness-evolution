# 自进化运行列表改为紧凑列表

[English](bugfix-evolution-run-compact-list.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-103
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - plans/ui-prototype-v2/**
  - .agents/flow/**
  - .agents/notes/**
  - .gitignore
adr:
  - ../../notes/proposed/feature/2026-12-03-evolution-run-compact-list.md
github:
  number: 757
  url: https://github.com/Shadow-Azure/harness-evolution/issues/757
```

## 背景

自进化页把「正在执行」与「历史记录」分成两组卡片：单条运行约 150px 高，卡片之间还有 12px；两组之间没有统一的时间轴，也没有筛选或分页。运行数到十几条时，要确认某次运行的状态、找到某个对象的历史运行，只能在两组之间滚动，无法按状态、对象或时间缩小范围。

参照是 bad case 列表：一个表头包含时间范围、来源与类型筛选、重置和总数，底部是分页；运行列表也需要同类入口，同时保留原卡片上的全部信息。

## 目标

- 进行中与历史运行合并为一个列表，按创建时间倒序，默认每页 10 条。
- 列表头部提供创建时间范围、状态、对象、策略四个筛选项与「重置」，底部提供总数与上一页/下一页；筛选变化回到第 1 页，无命中显示空态。
- 行内保留标题、状态、开始时间、对象配置与版本、对象数、时间段、工作空间、策略、缓存、六项统计、进度/终评等全部信息，并维持约 80px 的紧凑高度。

## 前端原型对比

| 修改前 · 两组卡片（同一组 12 条样例，1440×1100） | 修改后 · 单列表 + 筛选 + 分页（同一组 12 条样例，1440×1100） |
| --- | --- |
| ![修改前 · 两组卡片](https://github.com/user-attachments/assets/68b718c8-6225-4028-87fa-fa79a8116389) | ![修改后 · 单列表 + 筛选 + 分页](https://github.com/user-attachments/assets/952c7d34-d21e-4928-966a-8e4f25451b51) |

| 修改前 · 运行中卡片 | 修改后 · 运行中行 |
| --- | --- |
| ![修改前 · 运行中卡片](https://github.com/user-attachments/assets/09bfe2c5-30d5-4b82-8ad3-9c01ee8d8c33) | ![修改后 · 运行中行](https://github.com/user-attachments/assets/d8782cf7-e61a-4dab-bfd9-e5d384dd4a59) |

| 修改前 · 已完成卡片 | 修改后 · 已完成行 |
| --- | --- |
| ![修改前 · 已完成卡片](https://github.com/user-attachments/assets/b6a482c7-ef09-409a-94bf-9573afb8e3d0) | ![修改后 · 已完成行](https://github.com/user-attachments/assets/02a28bbd-d338-4966-b902-cda206d4e262) |

截图使用同一份原型文件谱系、同一组 12 条打桩运行与 1440×1100 视口（`?u=admin&page=evo`）；修改前为基线提交 `7034eaa8` 的卡片原型，截图脚本会把工作树的运行样例注入基线，保证前后数据一致；修改后为本 PR 的列表。截图作为 GitHub 附件嵌入本 issue，不进入仓库。

[下载单文件交互原型](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/harness-evolution.html?raw=true)。在浏览器打开下载的 HTML，在地址末尾追加 `?u=admin&page=evo`；筛选、重置、翻页、暂停/继续与行点击均可操作。

## 设计依据

- [前端设计 §8 自进化列表页](../../../plans/fullstack-design/08-frontend-implementation.md#8-自进化列表页pagesevolutionindexvue)：现有分组、RunCard 职责与状态徽标；本 issue 的单列表与筛选分页是该节待实现的新方向。
- [功能清单 §2.2 F10](../../../plans/fullstack-design/02-features.md#22-自进化域)：运行列表需要展示的字段与真实/占位边界。
- [V2 设计说明 §7.6](https://github.com/Shadow-Azure/harness-evolution/blob/main/plans/ui-prototype-v2/design-v2.md#76-自进化运行列表)：单列表、筛选、分页与紧凑行结构。

## 实现内容

- 原型 `plans/ui-prototype-v2/harness-evolution.html`：合并两组为一个运行列表卡；头部是标题、说明与筛选，底部是总数、页码与上一页/下一页；列表按创建时间倒序、每页 10 条。
- 筛选支持创建时间范围（`createdAt` 自然日闭区间）、状态（正在执行含准备中 / 已暂停 / 已完成 / 失败）、对象（运行快照成员名，多对象命中任一）与策略（默认/自定义）；「重置」清空全部条件，任一筛选变化回到第 1 页，无命中显示空态。
- 行内保留对象 chip、对象数、时间段、工作空间、潜在策略、缓存开关、关联 Session、bad case、潜在 bad case、可归因、复用归因、已跑轮次、开始时间、进度/终评与暂停/继续；标题单行省略并保留 `title`，单条约 80px。
- 样例把 `ws-harness` 的运行扩到 12 条，覆盖两页与各状态组合；截图脚本把同一组样例注入修改前基线，保证前后截图同数据。
- 设计说明 §7.6、证据脚本、issue 三件套与 Agent Note 同批更新；证据脚本生成的三组前后截图作为 GitHub 附件嵌入本 issue 与 PR，仓库不跟踪 PNG；不改 `apps/**`、`packages/contracts/**` 或任何生产实现。

## 实施步骤

1. 把两组卡片重构成一个列表卡，加入筛选栏、结果总数与分页。
2. 补齐状态、对象、策略、创建时间四类筛选与重置、空态、翻页交互，并扩充 12 条样例覆盖组合。
3. 让截图脚本把同一组样例注入修改前基线，截取同视口同数据的前后对照。
4. 更新设计说明、Agent Note 与 issue 正文，跑文档/流程门禁并等 CI 全绿。

## 依赖与交付边界

- 依赖：无。
- 交付边界：只交付原型、证据与文档；筛选条件、分页参数与前端实现由后续 issue 承接。
- 不把真实工作空间、运行数据或线上截图带入仓库。

## 独立验证

```sh
node plans/ui-prototype-v2/evidence/run-list-layout/capture.mjs before
node plans/ui-prototype-v2/evidence/run-list-layout/capture.mjs after
pnpm lint:docs
pnpm verify:flow
```

- `capture.mjs before` 从 `origin/main` 读取卡片原型并把工作树的 12 条样例注入，`after` 读取工作树；同视口 1440×1100，脚本遇 console error 以非 0 退出。
- 打开 `?u=admin&page=evo`：一个列表卡，第一页 10 行，底部「共 12 条 · 第 1 / 2 页」；第 2 页 2 行。
- 状态「已完成」剩 5 条，「正在执行」3 条，「已暂停」1 条，「失败」3 条；对象「Explore」3 条；策略「自定义」2 条；创建时间 2026-11-01 ~ 2026-11-30 剩 9 条；任一筛选后分页回第 1 页，「重置」恢复 10 行。
- 行点击进入详情；暂停 → 暂停中 → 已暂停 → 继续执行正常。

## 验收标准

- 进行中与历史在同一列表，无分组标题；按创建时间倒序，每页 10 条，底部有总数、页码与上一页/下一页。
- 创建时间、状态、对象、策略四类筛选与重置可用，组合取交集，筛选后回第 1 页，无命中显示空态。
- 行内保留全部字段，单条约 80px；运行中显示进度，已完成显示终评，失败行不塌陷。
- 前后截图使用同一组 12 条样例、同视口同主题，并明确标注修改前与修改后；设计说明与 Agent Note 记录取舍。
- `pnpm lint:docs`、`pnpm verify:flow` 通过，原型无 console error，且不修改生产实现文件。
- 分页与筛选全部在前端样例数据上完成，接口分页/筛选参数作为后续实现 issue 的前置。

## 门禁与 CI

- `pnpm verify:flow`：issue 三件套、状态机与 PR diff scope。
- `pnpm lint:docs`：双语配对、Agent Note 骨架、链接与段落换行。
- `pnpm verify:docs`：文档结构、死链、配对记录与门禁自测试。
- `pnpm test:gates`：门禁脚本自测试（本次不改脚本，应保持绿）。
- CI 的 `docs-flow`、`flow-online` 与静态/测试 lane；没有实现改动，预期全部通过。

## 非目标

- 不改 `apps/**`、`packages/contracts/**` 或任何生产实现，也不改接口与数据模型；筛选与分页的服务端参数由后续实现 issue 承接。
- 不改运行详情、七步 stepper、执行日志、启动向导与进化对象配置。
- 不改 bad case 列表的筛选与分页交互。
- 不调整移动端与更窄断点下的交互。
