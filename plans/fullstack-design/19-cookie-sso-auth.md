# 19 多租户统一登录鉴权：提供方工厂与签名 cookie 桩

> 状态：设计权威（m30-01 实施）。本文定义鉴权提供方的父类 / 子类 / 工厂、cookie 模式的中间件与跳转链路、自动建号、前端行为与部署注入。
>
> 关联：[01 架构 §4.4 鉴权链路](01-architecture.md#44-鉴权链路)、[05 接口设计 §4.1](05-api-design.md#41-基础端点健康检查与鉴权)、[08 前端实现 §4.1](08-frontend-implementation.md)、[鉴权提供方接缝 Agent Note](../../.agents/notes/implemented/architecture/2026-11-15-auth-provider-seam.md)、[roadmap](../../.agents/flow/roadmap.md) 的 m30。

## 1. 背景与决策

### 1.1 诉求

一个部署面向一个租户，租户有自己的统一登录系统：未登录的浏览器被跳转到登录页，登录完成后浏览器拿到一个 cookie 并回跳原页面，此后每个请求带着 cookie 通过服务端鉴权。不同用户登录后 cookie 不同，服务端据此得到不同的用户身份，用户资料由子类调用鉴权系统接口获取。管理员在 `.env` 里用工号指定，初始只有一个。

### 1.2 现状与缺口

`AuthProvider` 协议只定义 `authenticate(Credentials)`，`ProviderRegistry.from_settings` 对 `password` 之外的值一律拒绝启动；`AuthMiddleware` 只解析 `Authorization: Bearer` 并内联 JWT 解码；`/api/auth/callback` 是 OIDC 授权码协议（服务端拿 code 换 token），与「cookie 直通 + middleware 校验」不是同一协议；外部身份只能映射到已有用户且没有创建入口；`HE_SESSION_COOKIE_NAME` / `HE_SESSION_TTL_HOURS` 已定义但无读者。

### 1.3 决策

- **工厂 + 父类 + 子类**：`BaseAuthProvider` 以模板方法定义「请求鉴权 + 登录入口」，`PasswordAuthProvider` 平移现行为，`CookieStubAuthProvider` 以签名 cookie 实现桩；`AuthProviderFactory` 按 `HE_AUTH_PROVIDER` 在装配期实例化一次，未配置即 `password`，未知值启动失败。
- **不复用 OIDC 回调骨架**：`CallbackService` / `/api/auth/callback` 原样保留为预留（仍 501），cookie 模式不经过它。
- **未认证与无权严格区分**：提供方返回 `None` 表示未认证（中间件回 `401 AUTH_REQUIRED`，浏览器可跳登录入口）；已认证但无映射或被停用抛 `AppError(403)`（中间件原样返回，浏览器不跳转）。这是防重定向循环的底线，子类不可覆写。
- **cookie 域下沉到子类**：父类只按 cookie 名读 `request.cookies`；Set-Cookie 的 Domain / Path / Secure / SameSite 与凭据读取方式全部在子类。
- **自动建号**：外部身份首次登录按 `(auth_provider, external_subject)` 查不到即创建 `member`，`subject` 等于 `HE_AUTH_ADMIN_SUBJECT` 者创建或提升为 `admin`；只提升不降级。
- **凭据缓存只缓存身份**：按凭据哈希缓存 `ProviderIdentity`（默认 60 秒），用户行每次请求都重读，停用与映射变更即时生效。
- **本地登录彻底关闭**：cookie 模式下密码登录、刷新、退出、改密与本地建号端点统一 `403 AUTH_LOCAL_LOGIN_DISABLED`。

## 2. 配置与开关矩阵

| 键 | 默认 | 说明 |
|---|---|---|
| `HE_AUTH_PROVIDER` | `password` | `password` = 现状；`cookie-stub` = 签名 cookie 桩；`cookie` / `oidc` 仍为预留值，选中启动失败 |
| `HE_AUTH_LOGIN_URL` | 空 | 未登录时跳转的外部地址（http(s)、不带凭据 / query / fragment）；桩留空时使用内置桩登录页 |
| `HE_AUTH_LOGIN_REDIRECT_PARAM` | `redirect` | 回跳地址的查询参数名，RFC 6265 token 字符集 |
| `HE_AUTH_ADMIN_SUBJECT` | 空 | 唯一管理员的工号 |
| `HE_SESSION_COOKIE_NAME` | `he_session` | 已有键；cookie 名 |
| `HE_SESSION_TTL_HOURS` | `12` | 已有键；桩 cookie 有效期 |
| `HE_WEB_BASE_URL` | 空 | 已有键；拼回跳绝对地址，外部登录地址场景必填 |

| `HE_AUTH_PROVIDER` | 请求鉴权 | 未登录浏览器 | 本地登录端点 | 用户来源 |
|---|---|---|---|---|
| 未配置 / `password` | Bearer JWT | 进 `/login` 密码表单 | 可用 | 管理员创建、空库播种 |
| `cookie-stub` | 签名 cookie → 工号 | `401` → `GET /api/auth/login` → 302 登录页 | `403 AUTH_LOCAL_LOGIN_DISABLED` | 首次登录自动建号 |

## 3. 后端设计

### 3.1 父类 `BaseAuthProvider`

模块 `app/service/identity/auth_provider/base.py`。

```text
BaseAuthProvider(ABC)
  name: ClassVar[AuthProviderName]
  public_paths: frozenset[str]                        # 属性，默认空集；该提供方额外公开的路径
  browser_redirect_login: ClassVar[bool]              # True = 未登录浏览器应被跳转到登录入口
  caches_identities: ClassVar[bool]                   # True = 按凭据缓存 ProviderIdentity

  authenticate_request(request) -> Principal | None     # 模板方法
      credential = extract_credential(request)            # 抽象
      principal  = await resolve_principal(credential)    # 默认：缓存身份 | resolve_identity → map_user
  resolve_principal(credential) -> Principal | None      # 可覆写；密码子类覆写为 claims → principal
  resolve_identity(credential) -> ProviderIdentity | None # 默认 None；外部提供方覆写；None = 未认证
  map_user(identity) -> UserRecord                       # 默认外部映射 / 自动建号 / 停用即 403
  login_entry(return_path) -> str | None                 # 抽象；None = 无浏览器登录入口
  decorate_unauthenticated(request, response)            # 钩子，默认空实现
  password_exchanger() -> AuthProvider | None            # 钩子；密码子类返回自身供 POST /login
  from_settings(settings, users) -> Self                 # 抽象类方法
```

`map_user` 默认实现服务外部身份：按 `(provider, subject)` 查用户；查不到则 `create_external`（`role` 由 `HE_AUTH_ADMIN_SUBJECT` 决定，`must_change_password=false`，`display_name` 取 `ProviderIdentity.display_name` 或 `subject`）；查到则只做「提升为 admin」与「刷新 display_name」；`is_active=false` 抛 `403 FORBIDDEN`。密码子类覆写 `map_user` 为现有 claims → principal。

### 3.2 子类 `PasswordAuthProvider`

`auth_provider/password.py`，由现有 `PasswordProvider` 迁入并继承父类：`extract_credential` 读 Bearer；`resolve_identity` 解码 access token（过期抛 `401 AUTH_EXPIRED`，非法抛 `401 AUTH_REQUIRED`）；`map_user` 直接由 claims 构造 principal；`login_entry` 返回 `None`；保留 `authenticate(Credentials)` 供 `POST /api/auth/login` 使用；`caches_identities=False`。行为与现有中间件逐字等价。

### 3.3 子类 `CookieStubAuthProvider`（桩）

`auth_provider/cookie_stub.py`，`name = AuthProviderName.COOKIE_STUB`。

- cookie 值为 `<subject>.<exp>.<hmac>`：`subject` 为工号（`[A-Za-z0-9._@-]{1,64}`），`exp` 为 Unix 秒，`hmac` 为 HMAC-SHA256（密钥由 `HE_JWT_SECRET` 以独立标签派生）截 32 位十六进制；过期、篡改、格式错误均返回 `None`。
- `resolve_identity` 返回 `ProviderIdentity(COOKIE_STUB, subject, display_name=subject)`；真实子类在此带着 cookie 调鉴权系统接口取工号与姓名。
- `issue_cookie(subject)` 供桩登录页签发：`HttpOnly; SameSite=Lax; Path=/; Secure` 随协议（`HE_COOKIE_SECURE` 覆盖），`max_age = HE_SESSION_TTL_HOURS`。
- `login_entry(return_path)`：配置了 `HE_AUTH_LOGIN_URL` 则返回 `<url>?<param>=<quote(HE_WEB_BASE_URL + return_path)>`；否则返回 `/api/auth/stub-login?redirect=<return_path>`。
- `decorate_unauthenticated`：在本域过期同名 cookie（`Path=/`、无 Domain），避免「SSO 认为已登录而本站拒绝」的循环。
- 内置桩登录页仅在 `HE_AUTH_LOGIN_URL` 未配置时挂载（`stub_login_enabled`）：它能为任意工号签发 cookie，一旦真实登录地址接管入口就必须不可达，否则会架空真实登录；此时 `/api/auth/stub-login` 既不公开也不注册，未认证访问得 `401`。
- `browser_redirect_login=True`，`caches_identities=True`；`public_paths` 随 `stub_login_enabled` 在 `{"/api/auth/stub-login"}` 与空集之间切换。

### 3.4 工厂 `AuthProviderFactory`

`auth_provider/factory.py`，与 `BadCaseSyncSourceFactory` 同形：`_registry: ClassVar[dict[str, type[BaseAuthProvider]]]`；`@register` 拒绝空名与重复；`from_settings(settings, users)` 读取 `settings.auth_provider`，未注册的值抛 `ValueError` 启动失败；`registered()` 供诊断。子类在模块导入时自行注册，`main.py` 只调用工厂。

### 3.5 中间件

`AuthMiddleware` 退化为壳：公开路径 = 固定集合 ∪ 文档开关 ∪ `provider.public_paths`；凭据上报路由直通；其余调用 `provider.authenticate_request(request)`：抛 `AppError` 则按其状态码与错误码返回；`None` 则 `401 AUTH_REQUIRED` 并调用 `decorate_unauthenticated`；成功则沿用强制改密与管理员路由规则后写入 `request.state.principal`。

### 3.6 HTTP 端点

| 端点 | 模式 | 行为 |
|---|---|---|
| `GET /api/auth/login?redirect=` | 公开 | `redirect` 经安全回跳规整（必须以 `/` 开头、不得 `//`、不得含控制字符，默认 `/`）后交给 `provider.login_entry`；返回 `None` 的提供方回 `404`；否则 `302` |
| `GET /api/auth/stub-login?redirect=` | 仅 `cookie-stub` 且未配置 `HE_AUTH_LOGIN_URL` | 内置桩登录页：输入工号的表单，`Cache-Control: no-store` |
| `POST /api/auth/stub-login` | 同上 | 校验工号，签发 cookie，`302` 回 `redirect` |
| `POST /api/auth/login` / `refresh` / `logout` / `change-password`、`POST /api/users` | `cookie-stub` | `403 AUTH_LOCAL_LOGIN_DISABLED`，message「此部署已关闭本地账号登录，请通过统一登录进入」 |
| `GET /api/auth/me` / `session` | 全部 | 不变；cookie 模式下凭 cookie 通过中间件 |

`GET /api/auth/login` 与 `/api/auth/stub-login` 纳入现有登录限流（按路径匹配，GET 同样受限）。cookie 模式下 `seed_admin_if_empty` 不播种密码管理员。

### 3.7 `app-config`

`AppConfigResponse` 新增 `authMode: "password" | "cookie"`，取 `provider.browser_redirect_login`；契约由 `pnpm contract:generate` 重生成。

### 3.8 数据层

`UserRepository` 新增 `create_external(provider, subject, display_name, role)` 与 `update_external(user_id, *, display_name, role)`；外部用户 `username = subject`、`password_hash` 为随机口令的 argon2 哈希（不可登录）、`must_change_password=false`。无迁移：复用既有 `auth_provider` / `external_subject` 列与唯一键。

## 4. 前端设计

- `useAppConfigStore` 暴露 `authMode`；`bootstrap` 先加载 app-config 再安装鉴权运行时，运行时据此选择行为。
- `useAuthStore.isAuthenticated` 以 `user` 为准；cookie 模式下 `tryRefresh` 直接 `loadSession`，不再调用 refresh。
- 未认证处理：password 模式保持 `router.push("/login?redirect=")`；cookie 模式改为整页导航 `GET /api/auth/login?redirect=<当前应用路径>`。
- 路由守卫：cookie 模式下未认证访问受保护路由同样整页导航到登录入口并中止导航。
- `/login` 页在 cookie 模式渲染「正在跳转统一登录」并在挂载时导航；顶栏不渲染退出与改密入口。
- `403` 一律显示错误提示，不触发导航。

## 5. 部署与配置注入

Deploy「注入部署配置」步骤新增 `HE_AUTH_PROVIDER` / `HE_AUTH_LOGIN_URL` / `HE_AUTH_LOGIN_REDIRECT_PARAM` / `HE_AUTH_ADMIN_SUBJECT` 四个 Secret：非空写入，缺失或空显式 `--unset`，含换行的值在组装前失败；`.env.example` 与 `docs/deployment.md` 同步登记。删除全部 `HE_AUTH_*` Secret 即回到密码模式。

## 6. 测试与验收

- 工厂：默认 `password`；`cookie-stub` 产出桩；`cookie` / `oidc` / 未知值启动失败；重复注册被拒。
- 中间件：无 cookie → `401` 且响应过期同名 cookie；有效 cookie + 已映射活跃用户 → principal；未映射用户自动建号为 `member`；配置工号建号 / 提升为 `admin`；停用用户 `403` 且响应无 `Set-Cookie`；篡改与过期 cookie → `401`；Bearer 在 cookie 模式不再被接受。
- 端点：`GET /api/auth/login` 302 目标（外部地址带绝对回跳、内置页带相对回跳、`//evil` 回跳被规整为 `/`）；桩登录页签发并回跳；禁用端点 `403 AUTH_LOCAL_LOGIN_DISABLED`；password 模式 `GET /api/auth/login` 为 `404`。
- 缓存：同一 cookie 60 秒内 `resolve_identity` 只调用一次；停用后下一次请求即时 `403`。
- 契约：`app-config` 新增字段，`contract:check` 通过；password 模式现有鉴权测试逐字通过。
- Web：cookie 模式 store / 守卫 / 401 导航；password 模式行为不变。
- E2E：`HE_AUTH_PROVIDER=cookie-stub` 下访问受保护页面 → 被导航到桩登录页 → 输入工号 → 回跳后页面加载且 `/api/auth/session` 200。

## 7. 接入真实鉴权系统

新增一个 `BaseAuthProvider` 子类并以 `@AuthProviderFactory.register` 注册：覆写 `resolve_identity`（带 cookie 调鉴权系统接口取工号与姓名）、按需覆写 `extract_credential`（凭据名或位置不同时）与 `decorate_unauthenticated`（需清其他域 cookie 或追加强制重登参数时）；在 `AuthProviderName` 增加同名枚举值；配置 `HE_AUTH_PROVIDER` 与 `HE_AUTH_LOGIN_URL`。cookie 的域归属由部署拓扑决定：鉴权系统写父域 cookie、或本站与其同源、或经同源网关，父类不感知。
