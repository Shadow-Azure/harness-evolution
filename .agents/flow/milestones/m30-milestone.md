# M30 多租户统一登录鉴权

[English](m30-milestone.en.md) | 中文

```yaml flow
kind: milestone
id: m30
title: M30 多租户统一登录鉴权
status: active
github:
  number: 40
  url: https://github.com/Shadow-Azure/harness-evolution/milestone/40
```

## 目标

- 鉴权提供方工厂化：`BaseAuthProvider` 父类以模板方法定义「请求鉴权 + 登录入口」，`PasswordAuthProvider` 平移现有密码登录，`CookieStubAuthProvider` 以签名 cookie 桩实现「跳转统一登录 → 回跳带 cookie → middleware 放行」。
- `HE_AUTH_PROVIDER` 未配置时密码登录零变化；配置 `cookie-stub` 后由 `.env`（Secrets 注入）选择提供方，本地登录、刷新、退出、改密与建号全部关闭并返回明确提示。
- 外部身份首次登录自动建号为 `member`，工号等于 `HE_AUTH_ADMIN_SUBJECT` 者为唯一管理员；用户资料由子类经接口获取并按凭据短时缓存。

## 范围

`apps/api` 的 `config`、`middleware/auth`、`service/identity`、`api/auth`、`api/app_config` 与 `main`；`packages/contracts`（`app-config` 新增 `authMode`）；`apps/web` 的 auth store、http 传输、路由守卫与登录页；`.github/workflows/deploy.yml`、`.env.example`、`docs/deployment.md`、`docs/architecture.md`；`tests/e2e`；`plans/fullstack-design/19-cookie-sso-auth.md`；流程文件与 Agent Note。

## 验收

- 未配置 `HE_AUTH_PROVIDER`：现有鉴权测试逐字通过，OpenAPI 契约只新增可选字段。
- 配置 `cookie-stub`：无 cookie 访问受保护端点得 401；浏览器进入 `GET /api/auth/login` 被 302 到桩登录页；输入工号后签发 cookie 并 302 回跳原页面，`GET /api/auth/session` 返回 200。
- 首次登录自动建号；配置工号登录后 `role=admin`；已停用账号得 403 且不跳转，不产生重定向循环。
- cookie 模式下本地密码登录、刷新、退出、改密与本地建号端点统一返回 `403 AUTH_LOCAL_LOGIN_DISABLED`。
- Deploy 把 `HE_AUTH_*` Secrets 注入 `.env`，Secret 为空时移除旧值回落密码模式。

## 非目标

不接真实鉴权系统（后续子类 issue）；不实现 OIDC 授权码回调（现有回调骨架原样保留）；不支持一套部署同时服务多个鉴权系统；不改空间成员角色模型；不提供外部用户停用界面。
