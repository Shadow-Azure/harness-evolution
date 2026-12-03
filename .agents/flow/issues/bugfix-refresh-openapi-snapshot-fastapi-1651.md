# 刷新 FastAPI 0.165.1 下的 OpenAPI 契约快照

[English](bugfix-refresh-openapi-snapshot-fastapi-1651.en.md) | 中文

```yaml flow
kind: issue
id: bugfix-105
milestone: bugfix
depends: []
priority: P2
status: done
scope:
  - packages/contracts/**
  - .agents/flow/**
adr: []
github:
  number: 779
  url: https://github.com/Shadow-Azure/harness-evolution/issues/779
```

## 背景

`apps/api/pyproject.toml` 声明 `fastapi>=0.115,<1`，CI 的 `pnpm setup:api` 会解析并安装最新的 patch。FastAPI 0.165.1 发布后，multipart 文件字段的 OpenAPI 增加 `format: binary`；仓库签入的 `packages/contracts/openapi.json` 与 `packages/contracts/src/generated/api.d.ts` 仍是 0.165.0 的输出。于是 `pnpm contract:check` 与 `apps/api/tests/test_openapi.py::test_checked_in_openapi_snapshot_is_current` 在 CI 失败，且不限于某一个 PR——所有新 PR 的 `api-static` 都会红，`unit-tests-api` 的快照用例同样失败。

本地复现：FastAPI 0.165.0 下 `pnpm contract:check` 通过；0.165.1 下失败。生成差异只有 attribution Skill ZIP 上传字段的 `format: binary`。

## 目标

- 用 FastAPI 0.165.1 的 OpenAPI 重新生成 `packages/contracts/openapi.json` 与 `packages/contracts/src/generated/api.d.ts`，让快照与当前依赖解析一致。
- 不改 API 行为、字段与依赖范围；diff 只包含生成器输出。
- 恢复 `contract:check`、快照测试与所有 PR 的 `api-static` / `unit-tests-api`。

## 设计依据

- [接口设计 §4.11.1 空间归因 Skill 包](../../../plans/fullstack-design/05-api-design.md#4111-空间归因-skill-包)：上传端点的 multipart 文件字段。
- [仓库契约规则](../../../AGENTS.md)：`packages/contracts` 是前后端共享协议的唯一来源，生成文件禁止手改，改接口后运行 `pnpm contract:generate`。

## 实现内容

- 在 `fastapi==0.165.1` 下运行 `pnpm contract:generate`，更新 `openapi.json` 与 `api.d.ts` 各一行：attribution Skill ZIP 上传字段补 `format: binary`。
- 确认其他生成产物（health fixtures、upstream 契约）没有变化；不改 `apps/api/**` 源码或手写契约类型。
- 不收紧 `fastapi` 版本范围；后续 patch 若再改 schema，仍按 `pnpm contract:generate` 重录。

## 实施步骤

1. 确认本地 API 环境解析到 FastAPI 0.165.1（与 CI 一致）。
2. 运行 `pnpm contract:generate`，确认只有两个生成文件各一行变化。
3. 运行 `pnpm contract:check`、快照测试与门禁自测试。
4. 提 PR 并等待 CI；确认 `api-static` 与 `unit-tests-api` 恢复绿。

## 依赖与交付边界

- 依赖：无。
- 交付边界：只更新生成的契约快照；不改 API 行为、字段语义、依赖范围或手写契约类型。
- 不处理 #778 的 flow 收尾；本 PR 合并后重跑 #778 即可。

## 独立验证

```sh
pnpm contract:check
pnpm test:api tests/test_openapi.py::test_checked_in_openapi_snapshot_is_current
pnpm test:gates
pnpm verify:flow
```

- `contract:check` 输出 `generated contracts are current`。
- 快照测试 1 passed；`git diff` 只包含 `format: binary` 的两行生成变化。
- CI 的 `api-static` 与 `unit-tests-api` 恢复绿。

## 验收标准

- `openapi.json` 与 `api.d.ts` 与 FastAPI 0.165.1 生成的 OpenAPI 一致，且无其他生成产物 diff。
- 本地 `contract:check`、快照测试与门禁通过；PR CI 全绿。
- 不改 API 行为、字段语义或依赖版本范围。

## 门禁与 CI

- `pnpm contract:check`：生成契约与真实 OpenAPI 一致。
- `pnpm test:gates`：门禁脚本自测试。
- `pnpm verify:flow`、`pnpm verify:docs`：流程与文档配对。
- CI 的 `api-static`（contract:check）、`unit-tests-api`（快照用例）与其余 lane。

## 非目标

- 不升级或降级 FastAPI，不收紧 `fastapi` 版本范围。
- 不改上传端点实现或 multipart 字段语义。
- 不处理其他生成产物或历史契约差异。
