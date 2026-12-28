# Agent Note: 默认忽略 attribute 运行目录

Status: implemented

[English](2026-12-28-ignore-attribute-dir.en.md) | 中文

## Problem

开发环境的归因运行数据默认写入仓库根 `attribute/`，该目录曾用三条 README 白名单保留说明文档。用户要求把整个 `attribute` 目录加入 `.gitignore`。直接删除文档会丢失归因输入、批次与报告追踪的唯一说明；全部忽略又会让说明文档失去 home。

## Decision

`.gitignore` 只保留 `attribute/`，删除目录内放行与 README 白名单，运行数据与说明文档不再共享目录。三份说明文档迁到 `docs/attribution-workspace.{md,en.md,i18n.yaml}`，登记进文档地图、词数预算与双语配对；`docs/architecture.md` 的归因工作目录链接改指新页。

## Alternatives considered

保留 README 白名单（原状态）：`attribute` 目录仍出现在仓库树，且与「整个目录加入 .gitignore」的诉求不符。只删白名单、保留 `attribute/README*.md` 为已跟踪文件：忽略规则不改变已跟踪文件，目录仍留在仓库；同时新文档会被静默忽略，后续维护需要 `git add -f`。直接删除三份文档：能彻底忽略目录，但丢失归因输入、批次与报告追踪的说明，不可接受。

## Consequences

`attribute/` 下的运行数据与临时文件默认被忽略，仓库不再跟踪该目录任何文件。说明文档在 `docs/` 下继续受文档索引、预算与配对门禁保护；今后新增归因目录文档放 `docs/`，不再放回运行目录。归因运行目录路径、环境变量与历史数据不受影响。
