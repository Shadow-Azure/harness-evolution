# Agent Note: 单条归因置信度随执行引擎取值

Status: implemented

[English](2026-11-22-attribution-rule-confidence.en.md) | 中文

## Problem

步骤四需要表达执行引擎对单条归因结论的把握。离线引擎可以度量可重复核验的证据完整度。本地 Agent 还会读轨迹和对象定义，可以在给出结论时衡量直接证据、反证与缺口。[三信号规则设计](https://github.com/Shadow-Azure/harness-evolution/issues/491) · [后端设计 §5.5.2](../../../../plans/fullstack-design/07-backend-implementation.md)

## Decision

- 本地 Agent 在同一次归因中为所选三态结论给出 0 到 1 的有限数值，并用 `--confidence` 提交。脚本、工具和服务端复核接受同一范围，归因分析记录评分依据。
- 离线 `rule-v1` 计算三项信号。时间序可比（`order=comparable`）、失败签名匹配（bad case 声明的对象名与归因对象名一致），以及版本直证（bad case 声明的版本或 revision 命中 run 解析出的 revision 身份或其裸 body hash）。
- `rule-v1` 的正向归因按票数分别取 0.9、0.8、0.5、0.3（三至零票）。版本直证与对象身份冲突时取 0.2。
- `rule-v1` 对非目标结论取证据完整度的补数。顺序未知而对象与版本都命中时为 0.2，完全没有信号时为 0.7。
- 规则引擎使用候选快照的 `order_state`、上报对象与版本、所选对象的名称与 revision。该引擎的 `inconclusive` 记为 0。
- 版本直证只认解析后的 revision（`tag:` / `digest:` / `provider:`），不认 run 的选版本：选版本不在缓存键里，把它纳入信号会让同一缓存键在不同选版本下得到不同分数却仍共用缓存。
- 「低置信不入簇」只落两个常量（开关 `False`、阈值 0.6），本 issue 不接线；启用时需要同时改聚类输入查询。

## Alternatives considered

- **独立的逐条模型评分调用**会为每条报告增加一次推理。让执行归因的模型同时提交置信度可以直接使用同一份证据，缓存命中时复用所存分数。
- **用 matcher 的 session 级版本匹配作为版本直证**：session 关联本身就要求版本命中，信号会恒真而无法区分 case；且 prepare 重试不重跑 matcher，只重读候选与证据，会破坏「同证据同分」。
- **用历史 case 的失败签名做「对象已知失败签名」**：需要新增跨 case 查询与新的持久面，超出本 issue 只改写入路径置信度产出的边界；先把失败签名定义为 bad case 声明的对象名，与 matcher 的 same-object 规则同名，后续要更细的错误指纹可在同一信号函数内扩展。
- **非目标沿用固定 0.7**：与「置信度即对结论的把握」冲突，同样不可解释；改为补数后语义一致。

## Consequences

- 新报告在文件、V2 JSON、库列和公开读接口中使用同一分数。历史报告的 `CONFIDENCE_NOT_REPORTED` 在读取时投影为 null，保留反馈引用的原始报告版本。复用和重试分别读取原报告和冻结输入。
- 失败签名目前是对象名，不是错误文本指纹；跨对象但版本相同的 case 会落到矛盾带（0.2），这是有意的保守取值。只比名字是为了对齐 matcher 的 same-object 规则：catalog sync 会把缺失的上游 object_type 默认为 `skill`，把类型纳入签名会让合法的自报被误判为矛盾。
- 低置信门槛仍是关闭常量，阈值 0.6 高于一票的 0.5，未来接线时一票、零票与矛盾都会被视为低置信；当前没有消费方，这是设计留下的开关位，不是本 issue 的缺陷。
- 单测矩阵钉住 0/1/2/3 票与矛盾信号；引擎与 runner 各有一条集成断言。
