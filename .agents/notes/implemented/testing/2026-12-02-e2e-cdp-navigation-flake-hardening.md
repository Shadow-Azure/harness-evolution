# Agent Note: E2E CDP 导航竞态与链接点击的抖动口径

Status: implemented

[English](2026-12-02-e2e-cdp-navigation-flake-hardening.en.md) | 中文

## Problem

真实浏览器 E2E 直接对着 CDP 编程，慢 runner 上两类竞态把纯文档 PR（#736）的 e2e lane 打红。其一：`waitForDocument` 轮询的 `Runtime.evaluate` 撞上页面跨文档导航时执行上下文被销毁，CDP 返回 `Inspected target navigated or closed`，该轮错误被直接抛给用例，m5 target configuration 因此整测失败。其二：m4 描述链接用例测量链接中心坐标后隔着断言与两次 CDP 往返才派发鼠标事件，布局在间隙位移后点击落到覆盖整卡的 `button.problem-row` 上，卡片被激活，断言 `pressed 'true' !== 'false'` 失败。两者都与被测行为无关，但每次都会烧掉一次全量重试，且重试换一个用例再抖时无法定位。

## Decision

`waitForDocument` 把上下文销毁类瞬态 CDP 错误（`Inspected target navigated or closed`、`Cannot find context with specified id`）当作该轮未就绪，继续按既有节奏轮询到原超时；其余协议错误原样抛出。m4 链接点击改为「测量并要求 `elementFromPoint` 命中 A → 立即派发按压/释放 → 校验卡片未被激活」的循环：测量未命中则 100ms 后重测（至多 20 次），误激活则整页重载重开（至多 2 次）。断言语义不变——只有真实命中链接的点击才被允许作为「点击链接不激活卡片」的证据（bugfix-98）。

## Alternatives considered

没有把重试上移到 lane 级多次全量重跑——成本高且不解释机理，e2e lane 预算也不允许。没有给 `Runtime.evaluate` 加无差别自动重试——会掩盖非瞬态协议错误并拉长真正的失败路径。m4 没有改用 JS 合成 `click`——那会绕过真实命中测试，失去「链接在 select 按钮之上可点击」这一被测性质；也没有点击后反向去激活再断言——那会让一次误击悄悄通过。

## Consequences

导航竞态从随机红变成正常等待，慢 runner 的布局位移由有界重试吸收，e2e lane 的红更接近真实回归。超时语义未动：真等不到的用例仍按原超时失败。最坏情形 m4 该用例多付两次整页重载的耗时；`waitForDocument` 的容忍面只覆盖两条已知的上下文销毁消息，新瞬态消息出现时需要再登记。
