# 阻塞的进化运行缺少取消入口并阻塞对象删除

[English](bugfix-evolution-run-cancel.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-98
milestone: bugfix
depends: []
priority: P2
status: in-progress
scope:
  - apps/api/**
  - apps/web/**
  - packages/contracts/**
  - tests/**
  - plans/**
  - .agents/**
adr:
  - ../../notes/implemented/feature/2026-11-20-evolution-pause-resume.md
github:
  number: 691
  url: https://github.com/Shadow-Azure/harness-evolution/issues/691
```


## 背景

源码确认 runs.py 将 blocked 计为活跃运行，targets.py 删除遇到活跃运行返回 TARGET_IN_USE；control.py 仅支持暂停/继续。jobs.py 已有 job 取消，但不能终结 run。用户报告调不通的任务持续挂起并阻塞删除；具体外部调用挂起原因仍需复现。

## 目标

提供显式运行级取消，让用户放弃阻塞任务，安全释放对象占用，保留历史和错误证据。

## 设计依据

[05 §4.10 自进化运行与 §4.11 对象配置](../../../plans/fullstack-design/05-api-design.md)；[07 §5 自进化与 §6 任务执行](../../../plans/fullstack-design/07-backend-implementation.md)。取消是待设计扩展，实施前补齐状态契约。

## 实现内容

推荐运行级取消终态及取消中反馈，在列表与详情提供取消入口。按空间和角色鉴权，重复取消幂等。持久化取消意图，停止重试、sweeper、评测轮询与新 job 调度，取消关联 job 并确认执行退出后释放占用。完成与取消竞争、迟到回调、多 worker 与重启不能复活运行。外部不可撤回操作保留结果和审计，不承诺回滚。仅取消 job 会遗留 run；直接放开删除会产生后台写入竞态；暂停用于继续执行，不能替代取消。

## 实施步骤

1. 用合成 blocked run 复现删除冲突，盘点所有写入及恢复路径。
2. 确认运行状态机与取消服务、事务和执行退出协议，记录 Agent Note。
3. 补 API、生成契约、列表与详情按钮及删除冲突引导。
4. 验证并发、恢复、权限与跨栈行为。

## 依赖与交付边界

无前置依赖；取消入口仅对 blocked 运行开放。优先解决 blocked run，取消范围包含其关联任务；其他活跃状态是否开放同一入口在实施设计中确认。删除仍要求没有其他活跃运行。

## 独立验证

使用 fake Provider 构造 prepare/attribution/eval 阻塞与挂起、同对象多个运行；执行 pnpm test:api:serial、pnpm test、pnpm test:e2e。预期取消后重启及迟到回调均不恢复运行；最后一个占用解除后可删除对象；其他运行存在时仍拒绝删除。

## 验收标准

阻塞运行可取消并展示持久终态；重复请求幂等；无越权取消；取消失败可见且可重试；清理中不虚报完成；历史保留；后台不继续自动重试或写入已删除对象。覆盖取消与完成/重试/删除竞争及跨 worker 场景。

## 门禁与 CI

实施时运行 pnpm contract:generate、pnpm contract:check、pnpm typecheck、pnpm typecheck:web、pnpm lint:api、pnpm test:api:serial、pnpm test、pnpm test:e2e、pnpm verify:flow 与 pnpm lint:docs；CI 执行行为回归，覆盖率不低于 80%。

## 非目标

不强制删除正在被使用的对象，不删除历史，不实现外部操作回滚，不扩大为通用全平台任务管理。
