# M30 Multi-tenant unified sign-in

English | [中文](m30-milestone.md)

```yaml flow
kind: milestone
id: m30
title: M30 多租户统一登录鉴权
status: active
github:
  number: 40
  url: https://github.com/Shadow-Azure/harness-evolution/milestone/40
```

## Goals

- Turn authentication providers into a factory: the `BaseAuthProvider` parent defines "request authentication plus login entry" as a template method, `PasswordAuthProvider` carries the existing password sign-in unchanged, and `CookieStubAuthProvider` implements "redirect to unified sign-in, return with a cookie, pass the middleware" with a signed-cookie stub.
- Without `HE_AUTH_PROVIDER` the existing password sign-in stays byte-identical; with `cookie-stub` the provider is selected by `.env` (injected from GitHub Secrets), and local password sign-in, refresh, logout, password change, and local user creation are all disabled with an explicit message.
- An external identity is provisioned automatically as `member` on first sign-in; the employee number equal to `HE_AUTH_ADMIN_SUBJECT` is the only administrator; profile data is fetched by the subclass through an API and cached briefly by the parent per credential.

## Scope

`config`, `middleware/auth`, `service/identity`, `api/auth`, `api/app_config`, and `main` in `apps/api`; `packages/contracts` (`app-config` gains `authMode`); the auth store, http transport, router guard, and login page in `apps/web`; `.github/workflows/deploy.yml`, `.env.example`, `docs/deployment.md`, `docs/architecture.md`; `tests/e2e`; `plans/fullstack-design/19-cookie-sso-auth.md`; flow files and the Agent Note.

## Acceptance

- Without `HE_AUTH_PROVIDER`: every existing authentication test passes unchanged and the OpenAPI contract only gains optional fields.
- With `cookie-stub`: a protected endpoint without a cookie answers 401; a browser entering `GET /api/auth/login` is redirected to the stub login page; entering an employee number issues the cookie and redirects back to the original page, and `GET /api/auth/session` returns 200.
- First sign-in provisions the user; the configured employee number signs in as `role=admin`; a disabled account answers 403 without redirecting, so no redirect loop exists.
- In cookie mode the local password sign-in, refresh, logout, password change, and local user creation endpoints all answer `403 AUTH_LOCAL_LOGIN_DISABLED`.
- Deploy injects the `HE_AUTH_*` secrets into `.env` and removes stale values when a secret is empty, falling back to password mode.

## Non-goals

Do not connect a real authentication system (a follow-up subclass issue); do not implement the OIDC authorization-code callback (the existing callback skeleton stays as is); do not serve several authentication systems from one deployment; do not change the workspace member role model; do not provide a UI for disabling external users.
