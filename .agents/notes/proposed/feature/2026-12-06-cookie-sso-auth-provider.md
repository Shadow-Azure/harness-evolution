# Agent Note: 鉴权提供方工厂化——父类模板方法与签名 cookie 桩

Status: proposed

[English](2026-12-06-cookie-sso-auth-provider.en.md) | 中文

## Problem

租户要求用自己的统一登录：未登录浏览器跳转登录页，登录后带回 cookie 通过服务端鉴权，用户资料由服务端调鉴权系统接口获取，管理员以工号配置。[鉴权提供方接缝](../../implemented/architecture/2026-11-15-auth-provider-seam.md) 留下的 `AuthProvider` 协议只有 `authenticate(Credentials)`，`ProviderRegistry` 对 `password` 之外的值拒绝启动，`AuthMiddleware` 把 Bearer 解码内联在自己身上，外部身份只能映射到已有用户。要接 cookie 型登录，这三处都得改，而且未来的真实鉴权系统还会再来一遍。现有的 `CallbackService` 是 OIDC 授权码协议（服务端拿 code 换 token），与「浏览器带 cookie 直通」不是一回事，直接复用会把两种协议绑死。完整设计见 [plans/fullstack-design/19](../../../../plans/fullstack-design/19-cookie-sso-auth.md)；本 Note 记录取舍。

## Decision

**父类模板方法，而不是在中间件里加分支。** `BaseAuthProvider.authenticate_request` 固定四步：`extract_credential`（抽象）→ `resolve_identity`（抽象，`None` 即未认证）→ `map_user`（默认做外部映射与自动建号，密码子类覆写为 claims → principal）→ 返回 `Principal`。`AuthMiddleware` 只剩公开路径、管理员路由规则和调用这一处；第三个提供方出现时中间件零改动。

**未认证与无权的边界放父类，子类不可覆写。** `resolve_identity` 返回 `None` → 中间件 `401 AUTH_REQUIRED` 并调用 `decorate_unauthenticated` 钩子；`map_user` 抛 `AppError(403)` → 中间件原样返回。Web 只在 401 时导航到登录入口，403 显示错误。这是防「鉴权系统认为已登录、本站拒绝」死循环的底线；子类能做的只是覆写 `login_entry`（拼跳转地址，可加强制重登参数）与 `decorate_unauthenticated`（清本域 cookie）。

**不复用 OIDC 回调骨架，新增 `cookie-stub` 子类。** `CallbackService` / `/api/auth/callback` 原样保留为预留。桩的 cookie 为 `<工号>.<exp>.<hmac>`，HMAC 密钥由 `HE_JWT_SECRET` 以独立标签派生；桩自带内置登录页（`HE_AUTH_LOGIN_URL` 未配置时的默认入口），使「未登录 → 跳转 → 拿 cookie → 回跳 → 通过」不依赖任何外部系统即可端到端验证，也先验证 GitHub Secrets → `.env` → 模式切换这条部署链。内置页能为任意工号签发 cookie，所以配置了外部登录地址后它必须下线：路径既不公开也不注册，否则会架空真实登录。

**缓存身份，不缓存 principal。** 按凭据哈希缓存 `ProviderIdentity` 60 秒（真实子类要带 cookie 调接口，这是唯一昂贵的一步），用户行每次请求重读，停用与映射变更即时生效。密码子类 `caches_identities=False`，行为与现有中间件逐字等价。

**自动建号，推翻接缝 Note 的「不自动建号」。** 接缝 Note 否决的是按 IdP claims 建号（会把账号接管权交给 IdP 的 email 字段）。这里用户来源就是租户自己的鉴权系统，工号是其唯一身份，管理员预映射在每个租户都不现实：首次登录按 `(auth_provider, external_subject)` 建为 `member`、`must_change_password=false`，工号等于 `HE_AUTH_ADMIN_SUBJECT` 者建或升为 `admin`，只升不降。外部用户的 `username = subject`，`password_hash` 为随机口令的 argon2 哈希，不可本地登录。

**cookie 域下沉到子类。** 父类只按 `HE_SESSION_COOKIE_NAME` 读 `request.cookies`；Domain / Path / Secure / SameSite 与凭据读取方式全在子类，桩写 host-only `Path=/`。父类不感知部署拓扑。

**本地登录端点回 `403 AUTH_LOCAL_LOGIN_DISABLED`，路由保留。** message「此部署已关闭本地账号登录，请通过统一登录进入」。cookie 模式下 `seed_admin_if_empty` 不播种。

## Alternatives considered

- **把 cookie 校验塞进 `CallbackService`，让它既换 code 又验 cookie**：一个服务两种协议，错误码与 state 校验都要分叉；真实系统接入时还得再拆。否决。
- **中间件保留 Bearer 分支，再加一个 cookie 分支**：改动最小，但接缝退化成 switch，第三个提供方就是第三段 if，父类模板方法的价值恰恰是让中间件只认一种调用。否决。
- **中间件对未认证直接 302**：XHR 会跟随重定向拿到登录页 HTML，JSON 解析失败且 SPA 无法处理；改为 401，由 Web 整页导航到 `GET /api/auth/login`，再由该端点 302，跳转地址的拼装仍在子类。否决。
- **按凭据缓存 principal**：省一次主键查询，但停用用户在 TTL 内继续通行；缓存身份、重读用户行只贵一次索引查询。否决。
- **沿用「不自动建号、管理员改库预映射」**：每个租户每位用户手工插库不可运维，且与「工号即身份」的租户模型冲突。否决，并在本 Note 明确记录对 [接缝 Note](../../implemented/architecture/2026-11-15-auth-provider-seam.md) 该项决定的推翻范围。
- **不注册路由来关闭本地登录**：OpenAPI 随模式变化，契约快照与 E2E 的接口面不再稳定；路由保留、回稳定错误码。否决。
- **桩信任任意非空 cookie**：实现最简，但误配到生产即任意身份可登录；HMAC 签名只多二十行，桩因此可测且安全。否决。
- **一套部署按域名 / 路径服务多个鉴权系统**：需要租户解析层与每租户配置模型，与 [Git 推送提供者](../../implemented/architecture/2026-11-21-git-push-provider.md)、[bad case 同步源](../../implemented/architecture/2026-11-23-bad-case-sync-source-factory.md) 的「单部署单 provider」不一致；用户诉求是一套部署一个鉴权系统。否决。

## Consequences

- 新增真实鉴权系统 = 一个 `BaseAuthProvider` 子类 + `@AuthProviderFactory.register` + `AuthProviderName` 枚举值 + `HE_AUTH_PROVIDER` / `HE_AUTH_LOGIN_URL`；中间件、路由、数据库零改动。cookie 的域归属由部署拓扑决定（父域 cookie、同源或同源网关），父类不感知。
- `cookie` / `oidc` 仍为预留值且启动失败，现有 `test_reserved_providers_fail_startup` 不变；`ProviderRegistry` 只剩回调骨架一个读者，OIDC 骨架退役时可一并删除。
- cookie 模式下 `HE_ADMIN_USERNAME` / `HE_ADMIN_PASSWORD` 不生效，`must_change_password` 对外部用户恒为 false；现有 `username` 唯一键意味着与密码用户同名的工号会在首次建号时以唯一冲突暴露，而不是静默合并。
- 死循环的兜底是 401 / 403 边界加清本域 cookie；若真实系统的 cookie 对它有效而被本站拒绝（如签名密钥轮换），需要真实系统支持强制重登参数，否则在 `login_entry` 里追加参数由子类决定。
- Web 的 `isAuthenticated` 改为以 `user` 为准；password 模式下 `accessToken` 仍是必要条件之一的行为由 `setSession` 保证，现有测试需据此复核。
- 凭据缓存是进程内的，多实例部署各自缓存，TTL 60 秒内的身份变更延迟可接受；停用不受影响。
