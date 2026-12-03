# Agent Note: 第 6 步按轮次事件实时刷新 patch

Status: implemented

[English](2026-12-03-iteration-patch-live-refresh.en.md) | 中文

## Problem

第 6 步的 patch 在 `patching` 阶段已经落库，`steps/iteration` 也按持久化事实返回它，但页面只在挂载、生命周期事件或手动刷新时重新读取 step，轮次级事实（patch、candidate、push、eval）没有对应的实时失效。用户因此要等评测结束或刷新页面才看见本轮改了什么，无法在评测前审阅 patch。多轮运行时，新进入执行中的轮次还可能停留在折叠状态，进一步放大「patch 没出来」的观感。

## Decision

patch 落库成功后立即记录一条新的 `patch_generated` 事件，携带轮次、序号、文件列表与 `note`/`intent` 是否存在，不内嵌 patch 正文；它走现有 `run.event` SSE 通道，顺序早于 `candidate_committed`。前端在 `RunDetail.vue` 的 `run.event` 回调里识别轮次事件：第 6 步是当前可点击步骤时只失效 `steps/iteration`，不在第 6 步时只标 stale；`run.progress` 与终态生命周期事件仍按原契约失效 run 前缀。`StepIterations.vue` 监听活动轮次 id 的变化，把新活动轮次加入展开集合，同时记录用户手动折叠的轮次，后续刷新不再强制打开。SSE 仍是通知，REST 仍是唯一事实源；没有为第 6 步新增轮询。

## Alternatives considered

只在前端给 `useEvolutionRunStep` 加 `refetchInterval`：能把「立即」降级成「最多等一个周期」，并给服务端增加与轮次无关的固定读压力。只发 run 级 `run.progress`：现有 SSE 会失效整个 run 前缀，能生效，但把「patch 已生成」伪装成 job 进度，执行日志也丢失该事实；issue 明确推荐专用事件。把 `patch_generated` 并进 `candidate_committed` 的 payload：patch 落库早于 candidate commit，用户仍看不到中间窗口。每次轮次事件都失效整个 run 前缀：会重读更重的步骤与 run 外壳，超出本 issue 的必要范围。

## Consequences

- `evolution_run_events.event_type` 增加 `patch_generated`；OpenAPI 生成类型、06 §5.7 与 07 §5.9 的事件清单同步更新。历史 run 没有该事件时行为不变。
- 第 6 步打开时，patch 一落库就通过一次 `steps/iteration` 重取出现；页面在 `patching`/`evaluating` 均能显示 patch，评测完成不再是前置条件。
- 轮次事件只失效 iteration step；第 5 步的 `runUpdatedAt` 监听、`run.progress` 失效与终态生命周期失效保持原样。
- 自动展开只作用于新的活动轮次；用户手动折叠的轮次由 `manualCollapsed` 记住，刷新与事件重取都不会强制重开。
- 新增 `patch_generated` 事件不改变轮次状态机、patch 生成策略、diff 渲染、评测或数据库 schema；本地模式（`HE_GIT_PUSH=false`）也会在 `candidate_committed` 之前看到该事件。
