# Agent Note: 多成员 run 的对象级潜在关联与对象级归因跳过

Status: implemented

[English](2026-12-03-multi-member-object-level-attribution.en.md) | 中文

## Problem

多成员进化对象的潜在 bad case 关联已经是对象级：候选以 `(evolution_object_id, bad_case_id)` 落在 run 上，`member_id` 只在 case 自身对象就是某个成员时记录。生产 run 里的发现型 case 对象是 `claude-code`，不是进化对象的成员，因此 `member_id=null` 是正确结果。

但第 4 步归因在成员未知时调用 `_target_for`，后者静默返回 `targets[0]`，把对象级 case 变成了首成员的 case：本次 4 条 case 全部以 `code-generator` 为 selected target 生成报告，第二个成员从未参与。第 3 步的 UI 又把 case 自身的 `object_name` 放进“成员”列，用户因此看到“只匹配了一个成员”。

## Decision

- 潜在关联保持对象级，不为了展示给候选强行分配成员；`member_id=null` 是合法状态。
- `_target_for` 只做“候选 member_id 精确匹配 → case 对象身份匹配”，不再有 `targets[0]` 兜底。
- 多成员 run 中无法归到单一成员的候选走显式对象级跳过：新增 `OBJECT_LEVEL_UNATTRIBUTED`，不调用归因引擎、不写 probe/report/候选指针，只记录跳过原因；单成员 run 仍回退到唯一成员，保证历史缓存键与 probe 身份逐字兼容。
- 第 3 步显示“进化对象 / case 对象 / Session 命中成员（上下文）”，候选标对象级；第 4 步显示“进化对象 · 归因成员”，对象级行显示“对象级 · 未归因”；第 5/6 步的来源 case 标归因成员或对象级。

## Alternatives considered

- **把对象级候选补成入口成员**：会让对象级 case 错误成员化，重新引入首成员兜底；否决。
- **保留 `targets[0]` 但把 member_id 置空**：报告目标仍借用首成员的定义与提示词，只是 UI 改名；否决。
- **完整对象级 executor**：让归因 Skill 同时读取全部成员定义并判断责任成员；需要改 executor 契约、Skill 提示词与报告 schema，超出本 issue 的最小修复；留作后续 issue。
- **按成员展开多条报告**：候选表只有一个 probe 指针，现有数据模型无法表达同一 case 的多成员报告；需要额外建模，暂不做。

## Consequences

对象级 case 不再产生错误的首成员报告，也不会进入聚类；第 4 步会显示对象级行与 `OBJECT_LEVEL_UNATTRIBUTED` 跳过原因。第二成员即使 0 条报告也能在成员摘要中看到。单成员与历史 run 保持原路径和缓存键。新 run 的 4 条 `claude-code` discovery case 会显示为对象级未归因，而不是全部归到 `code-generator`；已有历史报告仍按持久化的 `member_id`/`probe_object` 显示，本 PR 不会自动改写它们的归属；要修正已发生的错误报告，需要重新归因或清理候选指针（留作后续）。这是当前 executor 尚不支持多成员定义时的诚实降级；后续若要让对象级 case 真正参与归因，需要单独设计多成员 executor/Skill 契约。

实现与测试：`apps/api/tests/attribution/test_object_level_attribution.py`、`apps/api/tests/evolution/test_m10_04_stages.py`、`apps/web/src/pages/evolution/components/StepContent.test.ts`；UI 基线为 `plans/ui-prototype-v2/harness-evolution.html` 的多成员原型。
