# Auth provider factory and signed-cookie stub

English | [中文](m30-cookie-sso-auth-provider.md)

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

## Background

One deployment serves one tenant, and the tenant has its own unified sign-in system: an unauthenticated browser should be redirected to the sign-in page, receive a cookie after signing in, and return to the original page, after which requests carrying the cookie pass server-side authentication. Different users receive different cookies, the server derives different identities from them, and profile data is fetched by the subclass through the authentication system's API. Today only local password sign-in exists: the `AuthProvider` protocol defines nothing but `authenticate(Credentials)`, `ProviderRegistry.from_settings` refuses to start on any value other than `password`, `AuthMiddleware` only parses Bearer and inlines JWT decoding, external identities can only map to existing users with no way to create them, `/api/auth/callback` speaks the OIDC authorization-code protocol rather than cookie pass-through, and `HE_SESSION_COOKIE_NAME` / `HE_SESSION_TTL_HOURS` are defined but never read.

## Goals

- Turn authentication providers into a factory with a parent class and subclasses: `BaseAuthProvider` defines request authentication and the login entry as a template method, `PasswordAuthProvider` carries the existing behavior, `CookieStubAuthProvider` implements the stub with a signed cookie, and `AuthProviderFactory` instantiates one provider at composition time from `HE_AUTH_PROVIDER`.
- Without `HE_AUTH_PROVIDER` nothing changes; with `cookie-stub` an unauthenticated browser is redirected through `GET /api/auth/login` to the sign-in page and passes the middleware after returning with the cookie, while local password sign-in, refresh, logout, password change, and local user creation are disabled with an explicit message.
- An external identity is provisioned as `member` on first sign-in, the employee number equal to `HE_AUTH_ADMIN_SUBJECT` is the only administrator, identities are cached per credential hash for a short time, and the user row is re-read on every request.
- Deploy injects the `HE_AUTH_*` secrets into `.env` and removes stale values when a secret is empty, falling back to password mode.

## Design authority

- [19 Multi-tenant unified sign-in §1.3 Decision](../../../plans/fullstack-design/19-cookie-sso-auth.md#13-决策): factory, no reuse of the OIDC callback, unauthenticated versus forbidden, cookie domain pushed into subclasses, automatic provisioning.
- [19 §2 Configuration and switch matrix](../../../plans/fullstack-design/19-cookie-sso-auth.md#2-配置与开关矩阵): the four new keys and the behavior matrix of both modes.
- [19 §3.1 Parent BaseAuthProvider](../../../plans/fullstack-design/19-cookie-sso-auth.md#31-父类-baseauthprovider): template method and abstract hooks.
- [19 §3.3 Subclass CookieStubAuthProvider](../../../plans/fullstack-design/19-cookie-sso-auth.md#33-子类-cookiestubauthprovider桩): cookie format, issuance, login entry, and the cookie-clearing hook.
- [19 §3.5 Middleware](../../../plans/fullstack-design/19-cookie-sso-auth.md#35-中间件) and [§3.6 HTTP endpoints](../../../plans/fullstack-design/19-cookie-sso-auth.md#36-http-端点): the 401 / 403 boundary, the redirect entry, the stub login page, and the disabled endpoints.
- [19 §4 Frontend design](../../../plans/fullstack-design/19-cookie-sso-auth.md#4-前端设计) and [§5 Deployment and configuration injection](../../../plans/fullstack-design/19-cookie-sso-auth.md#5-部署与配置注入).

## Implementation

- `apps/api/app/service/identity/auth_provider/`: `base.py` (`BaseAuthProvider` template method with abstract `extract_credential` / `resolve_identity`, a default `map_user` that maps and provisions external identities, abstract `login_entry`, the `decorate_unauthenticated` hook, and a 60-second credential-hash identity cache), `password.py` (`PasswordAuthProvider`, the existing `PasswordProvider` moved in), `cookie_stub.py` (`CookieStubAuthProvider`: the `<subject>.<exp>.<hmac>` signed cookie, `issue_cookie`, the login entry, and cookie clearing), and `factory.py` (the `AuthProviderFactory` registry).
- `apps/api/app/config.py`: add `COOKIE_STUB` to `AuthProviderName`; add `auth_login_url`, `auth_login_redirect_param`, and `auth_admin_subject` with validation.
- `apps/api/app/middleware/auth.py`: merge `provider.public_paths` into the public set; delegate authentication to `provider.authenticate_request`; return `AppError` with its own status; answer `None` with `401` and call `decorate_unauthenticated`.
- `apps/api/app/api/auth_entry.py`: `GET /api/auth/login` sanitizes the return path and redirects to `provider.login_entry`.
- `apps/api/app/api/auth_stub.py`: the built-in stub login page mounted only for `cookie-stub` (GET form / POST issue and redirect).
- `apps/api/app/api/auth.py`, `users.py`, `service/identity/service.py`: in cookie mode local sign-in, refresh, logout, password change, and local user creation answer `403 AUTH_LOCAL_LOGIN_DISABLED`; `seed_admin_if_empty` does not seed.
- `apps/api/app/db/crud/users.py`: `create_external` / `update_external`.
- `apps/api/app/api/app_config.py` plus `pnpm contract:generate`: the `authMode` field.
- `apps/web/src`: `appConfig` exposes `authMode`; the auth store loads the session directly in cookie mode; unauthenticated requests navigate to the login entry; the login page shows the redirect notice; logout and password-change entries are hidden.
- `.github/workflows/deploy.yml`, `.env.example`, `docs/deployment.md`, `docs/architecture.md` (paired Chinese and English), and the Agent Note.

## Implementation steps

1. Configuration and error code: the enum, validation for the new fields, and `AUTH_LOCAL_LOGIN_DISABLED`.
2. The parent class, both subclasses, and the factory; `IdentityService` is assembled through the factory while `ProviderRegistry` stays for the callback skeleton.
3. Middleware delegation; `GET /api/auth/login`; the stub login page; disabled endpoints; repository methods and automatic provisioning.
4. The `app-config` contract and regeneration; the Web store, guard, and pages.
5. Deploy injection, `.env.example`, documentation, and the Agent Note.
6. Tests and gates.

## Dependencies and boundary

- Dependencies: none.
- Boundary: no database migration; `CallbackService` / `/api/auth/callback` stay as they are; every existing authentication test passes unchanged in password mode.
- Non-goals: do not connect a real authentication system; do not implement the OIDC callback; do not serve several authentication systems from one deployment; do not change the workspace member role model; do not provide a UI for disabling external users.

## Verification

```sh
pnpm test:api -- tests/identity tests/m30-01-cookie-sso
pnpm test:web
pnpm test:e2e -- --pattern cookie-stub
pnpm contract:check
pnpm verify:flow
pnpm lint:docs
```

- API: the factory yields `PasswordAuthProvider` by default; with `cookie-stub`, `/api/auth/session` without a cookie answers `401 AUTH_REQUIRED` and expires the same-name cookie, a stub-issued cookie yields `200` and provisions the user as `member` on first access, the employee number in `HE_AUTH_ADMIN_SUBJECT` becomes `admin`, a disabled user answers `403` without `Set-Cookie`, the disabled endpoints such as `POST /api/auth/login` answer `403 AUTH_LOCAL_LOGIN_DISABLED`, and `GET /api/auth/login?redirect=//evil` redirects with a return path of `/`.
- Web: in cookie mode an unauthenticated request navigates to `/api/auth/login?redirect=…`, while password mode still calls `router.push("/login")`.
- E2E: protected page → stub login page with an employee number → the page loads after returning.
- `contract:check`, `verify:flow`, and `lint:docs` are all green.

## Smoke screenshots

The `cookie-stub` stub walks the whole chain in a real Chrome (`HE_AUTH_PROVIDER=cookie-stub`, `HE_AUTH_ADMIN_SUBJECT=A001`); [capture.mjs](../../../reports/2026-12-06/issue-851/capture.mjs) produced the screenshots and [report-data.json](../../../reports/2026-12-06/issue-851/report-data.json) holds the facts of the same run.

**Step 1 · an unauthenticated visit is sent through `GET /api/auth/login` to the built-in stub login page**

![Stub login page](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/325f5b2476f80293629357a5097d302031a90380/reports/2026-12-06/issue-851/screenshots/01-stub-login-page.png)

**Step 2 · entering employee number `A001` issues the cookie and returns to the page; the top bar shows `A001`**

![Authenticated shell after returning](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/325f5b2476f80293629357a5097d302031a90380/reports/2026-12-06/issue-851/screenshots/02-after-return-shell.png)

**Step 3 · user menu: `A001` is the global administrator and there is no sign-out entry**

![User menu without sign-out](https://raw.githubusercontent.com/Shadow-Azure/harness-evolution/325f5b2476f80293629357a5097d302031a90380/reports/2026-12-06/issue-851/screenshots/03-user-menu-no-logout.png)

API facts of the same run: `GET /api/app-config` → `authMode=cookie`; anonymous `GET /api/auth/session` → `401 AUTH_REQUIRED`; `POST /api/auth/login` → `403 AUTH_LOCAL_LOGIN_DISABLED`.

## Acceptance

- Without `HE_AUTH_PROVIDER`: every existing authentication test passes unchanged and the OpenAPI contract only gains optional fields.
- With `cookie-stub`: unauthenticated 401 → `GET /api/auth/login` redirects to the sign-in page → entering an employee number issues the cookie → redirect back to the original page → `/api/auth/session` returns 200.
- First sign-in provisions the user; the configured employee number is the only administrator; a disabled account answers 403 without redirecting, so no redirect loop exists.
- In cookie mode local sign-in, refresh, logout, password change, and local user creation all answer `403 AUTH_LOCAL_LOGIN_DISABLED`.
- Deploy injects `HE_AUTH_*` and removes stale values when a secret is empty, falling back to password mode.

## Gates and CI

- `pnpm lint:api`, `pnpm typecheck:api`, `pnpm test:api` (coverage not below 80%).
- `pnpm lint:web`, `pnpm typecheck:web`, `pnpm test:web`, `pnpm verify:bundle`.
- `pnpm contract:check`, `pnpm verify:flow`, `pnpm lint:docs`, `pnpm verify:docs`, `pnpm test:e2e -- --pattern cookie-stub`.

## Non-goals

- Do not connect a real authentication system; the real subclass lands in a follow-up issue.
- Do not implement or change the OIDC authorization-code callback skeleton.
- Do not serve several authentication systems from one deployment.
- Do not change the workspace member role model or provide a UI for disabling external users.
