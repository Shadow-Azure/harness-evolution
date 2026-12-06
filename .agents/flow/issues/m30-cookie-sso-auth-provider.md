# 鉴权提供方工厂化与签名 cookie 桩

[English](m30-cookie-sso-auth-provider.en.md) | 中文

```yaml flow
kind: issue
id: m30-01
milestone: m30
depends: []
priority: P0
status: in-progress
scope:
  - apps/api/app/config.py
  - apps/api/app/db/crud/users.py
  - apps/api/pyproject.toml
  - apps/api/app/main.py
  - apps/api/app/errors.py
  - apps/api/app/middleware/**
  - apps/api/app/service/identity/**
  - apps/api/app/api/auth.py
  - apps/api/app/api/auth_entry.py
  - apps/api/app/api/auth_stub.py
  - apps/api/app/api/app_config.py
  - apps/api/app/api/users.py
  - apps/api/tests/identity/**
  - apps/api/tests/m30-01-cookie-sso/**
  - apps/api/tests/test_app_config.py
  - apps/web/src/**
  - packages/contracts/**
  - .github/workflows/deploy.yml
  - .env.example
  - docs/**
  - plans/fullstack-design/**
  - reports/2026-12-06/issue-851/**
  - tests/e2e/**
  - .agents/flow/**
  - .agents/notes/**
  - scripts/doc-budgets.manifest.json
adr:
  - ../../notes/proposed/feature/2026-12-06-cookie-sso-auth-provider.md
github:
  number: 851
  url: https://github.com/Shadow-Azure/harness-evolution/issues/851
```

## 背景

一个部署面向一个租户，租户有自己的统一登录系统：未登录的浏览器应被跳转到登录页，登录完成后浏览器拿到 cookie 并回跳原页面，此后请求带着 cookie 通过服务端鉴权；不同用户登录后 cookie 不同，服务端据此得到不同身份，用户资料由子类调用鉴权系统接口获取。现有鉴权只支持本地密码登录：`AuthProvider` 协议只定义 `authenticate(Credentials)`，`ProviderRegistry.from_settings` 对 `password` 之外的值拒绝启动，`AuthMiddleware` 只解析 Bearer 并内联 JWT 解码，外部身份只能映射到已有用户且没有创建入口；`/api/auth/callback` 是 OIDC 授权码协议，与 cookie 直通不是同一协议；`HE_SESSION_COOKIE_NAME` / `HE_SESSION_TTL_HOURS` 已定义但无读者。

## 目标

- 鉴权提供方做成工厂 + 父类 + 子类：`BaseAuthProvider` 以模板方法定义请求鉴权与登录入口，`PasswordAuthProvider` 平移现行为，`CookieStubAuthProvider` 以签名 cookie 实现桩，`AuthProviderFactory` 按 `HE_AUTH_PROVIDER` 在装配期实例化一次。
- `HE_AUTH_PROVIDER` 未配置时行为零变化；配置 `cookie-stub` 后未登录浏览器经 `GET /api/auth/login` 跳转登录页，回跳带 cookie 后通过中间件；本地密码登录、刷新、退出、改密与本地建号统一关闭并返回明确提示。
- 外部身份首次登录自动建号为 `member`，工号等于 `HE_AUTH_ADMIN_SUBJECT` 者为唯一管理员；凭据按哈希短时缓存身份，用户行每次请求重读。
- Deploy 把 `HE_AUTH_*` Secrets 注入 `.env`，Secret 为空时移除旧值回落密码模式。

## 设计依据

- [19 多租户统一登录鉴权 §1.3 决策](../../../plans/fullstack-design/19-cookie-sso-auth.md#13-决策)：工厂化、不复用 OIDC 回调、未认证与无权区分、cookie 域下沉子类、自动建号。
- [19 §2 配置与开关矩阵](../../../plans/fullstack-design/19-cookie-sso-auth.md#2-配置与开关矩阵)：四个新键与两种模式的行为矩阵。
- [19 §3.1 父类 BaseAuthProvider](../../../plans/fullstack-design/19-cookie-sso-auth.md#31-父类-baseauthprovider)：模板方法与抽象钩子。
- [19 §3.3 子类 CookieStubAuthProvider](../../../plans/fullstack-design/19-cookie-sso-auth.md#33-子类-cookiestubauthprovider桩)：cookie 格式、签发、登录入口与清 cookie 钩子。
- [19 §3.5 中间件](../../../plans/fullstack-design/19-cookie-sso-auth.md#35-中间件) 与 [§3.6 HTTP 端点](../../../plans/fullstack-design/19-cookie-sso-auth.md#36-http-端点)：401 / 403 边界、跳转入口、桩登录页与禁用端点。
- [19 §4 前端设计](../../../plans/fullstack-design/19-cookie-sso-auth.md#4-前端设计) 与 [§5 部署与配置注入](../../../plans/fullstack-design/19-cookie-sso-auth.md#5-部署与配置注入)。

## 实现内容

- `apps/api/app/service/identity/auth_provider/`：`base.py`（`BaseAuthProvider` 模板方法：`extract_credential` / `resolve_identity` 抽象，`map_user` 默认做外部映射与自动建号，`login_entry` 抽象，`decorate_unauthenticated` 钩子，凭据哈希缓存身份 60 秒）、`password.py`（`PasswordAuthProvider`，迁入现有 `PasswordProvider`）、`cookie_stub.py`（`CookieStubAuthProvider`：`<subject>.<exp>.<hmac>` 签名 cookie、`issue_cookie`、登录入口、清 cookie）、`factory.py`（`AuthProviderFactory` 注册表）。
- `apps/api/app/config.py`：`AuthProviderName` 增加 `COOKIE_STUB`；新增 `auth_login_url`、`auth_login_redirect_param`、`auth_admin_subject` 及校验。
- `apps/api/app/middleware/auth.py`：公开路径并入 `provider.public_paths`；鉴权委托 `provider.authenticate_request`；`AppError` 按其状态码返回；`None` 回 `401` 并调用 `decorate_unauthenticated`。
- `apps/api/app/api/auth_entry.py`：`GET /api/auth/login` 安全回跳规整后 302 到 `provider.login_entry`。
- `apps/api/app/api/auth_stub.py`：仅 `cookie-stub` 挂载的内置桩登录页（GET 表单 / POST 签发并回跳）。
- `apps/api/app/api/auth.py`、`users.py`、`service/identity/service.py`：cookie 模式下本地登录、刷新、退出、改密、本地建号回 `403 AUTH_LOCAL_LOGIN_DISABLED`；`seed_admin_if_empty` 不播种。
- `apps/api/app/db/crud/users.py`：`create_external` / `update_external`。
- `apps/api/app/api/app_config.py` + `pnpm contract:generate`：`authMode` 字段。
- `apps/web/src`：`appConfig` 暴露 `authMode`；auth store cookie 模式直连 session；未认证整页导航到登录入口；登录页显示跳转提示；隐藏退出与改密入口。
- `.github/workflows/deploy.yml`、`.env.example`、`docs/deployment.md`、`docs/architecture.md`（中英成对）与 Agent Note。

## 实施步骤

1. 配置与错误码：枚举、新字段校验、`AUTH_LOCAL_LOGIN_DISABLED`。
2. 父类、两个子类、工厂；`IdentityService` 改由工厂装配，`ProviderRegistry` 保留给回调骨架。
3. 中间件委托；`GET /api/auth/login`；桩登录页；禁用端点；仓储与自动建号。
4. `app-config` 契约与重生成；Web 端 store / 守卫 / 页面。
5. Deploy 注入、`.env.example`、文档、Agent Note。
6. 测试与门禁。

## 依赖与交付边界

- 依赖：无。
- 边界：无数据库迁移；`CallbackService` / `/api/auth/callback` 原样保留；password 模式下现有鉴权测试逐字通过。
- 非目标：不接真实鉴权系统；不实现 OIDC 回调；不支持一套部署多个鉴权系统；不改空间成员角色模型；不提供外部用户停用界面。

## 独立验证

```sh
pnpm test:api -- tests/identity tests/m30-01-cookie-sso
pnpm test:web
pnpm test:e2e -- --pattern cookie-stub
pnpm contract:check
pnpm verify:flow
pnpm lint:docs
```

- API：工厂默认产出 `PasswordAuthProvider`；`cookie-stub` 下无 cookie 访问 `/api/auth/session` 得 `401 AUTH_REQUIRED` 且响应过期同名 cookie，带桩签发 cookie 后得 `200` 且首次访问自动建号为 `member`，`HE_AUTH_ADMIN_SUBJECT` 对应工号为 `admin`，停用用户 `403` 且无 `Set-Cookie`，`POST /api/auth/login` 等禁用端点 `403 AUTH_LOCAL_LOGIN_DISABLED`，`GET /api/auth/login?redirect=//evil` 302 目标回跳为 `/`。
- Web：cookie 模式未认证导航到 `/api/auth/login?redirect=…`，password 模式仍 `router.push("/login")`。
- E2E：受保护页 → 桩登录页输入工号 → 回跳后页面加载。
- `contract:check`、`verify:flow`、`lint:docs` 全绿。

## 冒烟截图

桩 `cookie-stub` 在真实 Chrome 中走完整条链路（`HE_AUTH_PROVIDER=cookie-stub`、`HE_AUTH_ADMIN_SUBJECT=A001`）；截图由 [capture.mjs](../../../reports/2026-12-06/issue-851/capture.mjs) 生成，同一次运行的事实数据见 [report-data.json](../../../reports/2026-12-06/issue-851/report-data.json)。

**步骤 1 · 未登录访问受保护页，经 `GET /api/auth/login` 302 到内置桩登录页**

![桩登录页](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/325f5b2476f80293629357a5097d302031a90380/reports/2026-12-06/issue-851/screenshots/01-stub-login-page.png)

**步骤 2 · 输入工号 `A001` → 签发 cookie → 302 回跳原页面，顶栏显示 `A001`**

![回跳后的已登录外壳](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/325f5b2476f80293629357a5097d302031a90380/reports/2026-12-06/issue-851/screenshots/02-after-return-shell.png)

**步骤 3 · 用户菜单：`A001` 为全局管理员，没有「退出登录」**

![用户菜单无退出入口](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/325f5b2476f80293629357a5097d302031a90380/reports/2026-12-06/issue-851/screenshots/03-user-menu-no-logout.png)

同一次运行的接口事实：`GET /api/app-config` → `authMode=cookie`；匿名 `GET /api/auth/session` → `401 AUTH_REQUIRED`；`POST /api/auth/login` → `403 AUTH_LOCAL_LOGIN_DISABLED`。

## 验收标准

- 未配置 `HE_AUTH_PROVIDER`：现有鉴权测试逐字通过，OpenAPI 只新增可选字段。
- 配置 `cookie-stub`：未登录 401 → `GET /api/auth/login` 302 登录页 → 输入工号签发 cookie → 302 回跳原页 → `/api/auth/session` 200。
- 首次登录自动建号；配置工号为唯一管理员；停用账号 403 且不跳转，无重定向循环。
- cookie 模式下本地登录、刷新、退出、改密、本地建号统一 `403 AUTH_LOCAL_LOGIN_DISABLED`。
- Deploy 注入 `HE_AUTH_*`，Secret 为空时移除旧值回落密码模式。

## 门禁与 CI

- `pnpm lint:api`、`pnpm typecheck:api`、`pnpm test:api`（覆盖率不低于 80%）。
- `pnpm lint:web`、`pnpm typecheck:web`、`pnpm test:web`、`pnpm verify:bundle`。
- `pnpm contract:check`、`pnpm verify:flow`、`pnpm lint:docs`、`pnpm verify:docs`、`pnpm test:e2e -- --pattern cookie-stub`。

## 非目标

- 不接入真实鉴权系统，真实子类以后续 issue 落地。
- 不实现或改动 OIDC 授权码回调骨架。
- 不支持一套部署同时服务多个鉴权系统。
- 不改空间成员角色模型，不提供外部用户停用界面。
