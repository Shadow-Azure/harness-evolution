# 加固真实浏览器 E2E 的两处抖动

[English](bugfix-e2e-flake-hardening.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-98
milestone: bugfix
depends: []
priority: P2
status: ready
scope:
  - tests/**
  - .agents/**
adr: []
github:
  number: 744
  url: https://github.com/Shadow-Azure/harness-evolution/issues/744
```

## 背景

2026-12-02 PR #736（纯 `.agents/flow` 文档变更）CI 的 e2e lane 两次尝试挂在两个不同用例：第一次 `m5 target configuration and attribution-skill binding support admin CRUD and member read-only` 报 `Runtime.evaluate: Inspected target navigated or closed`，重试后 `m4 problem cards keep description links clickable above the select button` 断言 `pressed 'true' !== 'false'`。main 同期 CI 全绿，两处都是抖动而非回归：`tests/support/runtime.mjs` 的 `waitForDocument` 轮询 `Runtime.evaluate` 时，页面一旦发生跨文档导航，执行上下文被销毁，CDP 返回瞬态错误，当前实现直接把错误抛给用例；`tests/e2e/m4-problem-cards.test.mjs` 的链接用例在测量链接中心坐标后还隔着断言与两次 CDP 往返才派发 `Input.dispatchMouseEvent`，慢 runner 上布局位移后点击落到覆盖整卡的 `button.problem-row`，卡片被激活。慢 runner 放大竞态窗口，同 lane 近期在多个 PR 上出现过单用例失败后重试通过的记录。

## 目标

- `waitForDocument` 把「执行上下文被导航销毁」类瞬态 CDP 错误当作本轮未就绪，继续按既有节奏轮询到超时，不再让整个用例直接失败。
- m4 描述链接用例在派发鼠标事件前即时复测坐标并要求 `elementFromPoint` 命中链接；若点击仍未命中而误激活卡片，重载页面后用新鲜坐标重试，保证「点击链接不激活卡片」的断言只作用于真实命中链接的点击。

## 设计依据

- [前端设计 §10 构建、性能与质量门禁](../../../plans/fullstack-design/03-frontend-architecture.md)：测试运行约定是 CI 与本地同一份配置；本 issue 只让 CDP 封装更接近这一约定的确定性，不改任何被测行为。
- 现状代码即依据：`tests/support/runtime.mjs` 的 `waitForDocument` 轮询与 `tests/e2e/m4-problem-cards.test.mjs` 的链接点击序列。

## 实现内容

- `tests/support/runtime.mjs`：`waitForDocument` 的单次 `Runtime.evaluate` 失败若命中瞬态导航错误（`Inspected target navigated or closed` 等上下文销毁类消息），该轮视为未就绪继续轮询，超时语义不变。
- `tests/e2e/m4-problem-cards.test.mjs`：链接点击改为「测量并校验命中 → 立即派发按压/释放 → 校验卡片未被激活」的循环；未命中则短暂等待后重测，误激活则重载页面重来，重试有上界。
- Agent Note 记录两处竞态机理与修复口径。

## 实施步骤

1. 加固 `waitForDocument` 的瞬态错误容忍。
2. 重写 m4 链接点击序列为测量-命中-派发-校验循环。
3. 本地跑目标用例与门禁，推送后观察 CI e2e lane。

## 依赖与交付边界

- 依赖：无
- 非目标：不改生产代码与被测行为，不改 e2e 超时预算，不引入新测试框架，不处理其他用例（如 m11-04）的失败。

## 独立验证

```sh
pnpm test:e2e -- "m4 problem cards"
pnpm test:e2e -- "m5 target configuration"
pnpm test:gates
```

- 三条命令退出码 0；目标用例通过，`test:gates` 全绿。

## 验收标准

- `waitForDocument` 在轮询期间遇到导航竞态不再抛瞬态错误，等待到超时才失败。
- m4 用例的断言语义不变：链接真实命中时卡片不得被激活；测量未命中或误激活时重试有界。
- 本地目标用例与 `test:gates` 通过；PR 分支 CI e2e lane 转绿。

## 门禁与 CI

- GitHub Actions e2e lane；`pnpm test:gates`；`pnpm verify:flow --diff`（PR 标题含 `(#N)`）。

## 非目标

- 不重写 CDP 封装，不改 `HE_E2E_TIMEOUT_MS` 预算，不触碰 m4/m5 之外用例的失败。
