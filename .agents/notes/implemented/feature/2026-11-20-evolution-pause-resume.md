# Agent Note: 自进化检查点暂停

Status: implemented

[English](2026-11-20-evolution-pause-resume.en.md) | 中文

## Problem

自进化启动后缺少用户可恢复的暂停；异常中断会留下不确定副作用，且不等价于暂停。

## Decision

将用户控制与执行阶段分开持久化，先记录暂停意图，在安全检查点保存产物并释放 worker；继续复用原 run、commit 与外部评测 ID。已提交评测可继续运行，只收集结果而不推进。初始运行与任务同事务写入，认领与暂停统一按运行行加锁。暂停事务提交后取消该 run 在跑的 stage job 与 `attribution_batch` 子 job；取消沿 await 展开，由 CLI/git/httpx 适配器清理子进程与连接，job 以 `yielded` 完成并由 `acknowledge` 确认 `paused`。检查点保留为协作兜底；终态收尾不被暂停取消吞掉，停机、lease 丢失与显式取消仍记 `interrupted`。暂停与失败交错时保留阻塞原因并关闭自动重试；无法证明冻结输入的历史运行明确失败，不重读可变输入。恢复依据工作区发布和每簇轮次的持久化事实选择阶段，保留已完成评测与已落库决定；本地候选回放恢复选中分支和冻结的推送目标，避免重复副作用。

## Alternatives considered

仅每轮末尾暂停等待过长；只加检查点无法打断单个长 await；强杀协程/进程可能产生半成品和未知推送，改由持久检查点、I/O 清理与恢复对账兜住，仍不采用进程强杀；把暂停复用为 blocked 会与自动重试混淆；在 handler 内等待会占住串行 worker。

## Consequences

需要统一所有调度入口、条件写入、重启恢复、评测超时和工作区保留策略。暂停不承诺立即停止外部计算，也不允许改变冻结输入。

暂停确认依赖单进程内的 `asyncio` task 取消；若未来改为多进程或 CI executor，必须把取消改成可跨进程传递的持久信号并保留轮询兜底。终态收尾若被停机取消，启动恢复的 `pending_acknowledgements` 补确认 `paused`。

`asyncio.to_thread` 的 await 可立即取消，但 Python 线程本身不能停，其输出不得当作已提交业务事实；归因 case 内用 `create_task` 起的证据预取 task 也不随 case 取消，只读/缓存、不写 run 事实。UI 的操作名取自既有 progress stage label，粒度是步/轮而不是 push/eval 子调用，不可用时回退「当前操作」。

浏览器回归的协议请求和HTTP等待必须有截止时间；断连应结束待处理请求并释放资源，避免验收无限等待。阶段日志用于定位超时边界，不替代业务断言。正常过程截图仅在显式保留产物时采集，失败诊断仍有界执行；业务验收不依赖生成后即删除、没有图像断言的截图副作用。
