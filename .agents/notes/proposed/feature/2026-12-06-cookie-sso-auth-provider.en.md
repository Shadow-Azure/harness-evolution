# Agent Note: Authentication provider factory — parent template method and signed-cookie stub

Status: proposed

English | [中文](2026-12-06-cookie-sso-auth-provider.md)

## Problem

The tenant wants its own unified sign-in: an unauthenticated browser is redirected to the sign-in page, returns with a cookie that passes server-side authentication, profile data is fetched by the server from the authentication system's API, and the administrator is configured by employee number. The [auth provider seam](../../implemented/architecture/2026-11-15-auth-provider-seam.en.md) left behind an `AuthProvider` protocol with only `authenticate(Credentials)`, a `ProviderRegistry` that refuses to start on any value other than `password`, an `AuthMiddleware` that inlines Bearer decoding, and external identities that can only map to existing users. Connecting a cookie-style sign-in means changing all three, and every future real authentication system would repeat it. The existing `CallbackService` speaks the OIDC authorization-code protocol (the server exchanges a code for a token), which is not "the browser passes a cookie straight through"; reusing it would weld two protocols together. The full design is in [plans/fullstack-design/19](../../../../plans/fullstack-design/19-cookie-sso-auth.md); this Note records the trade-offs.

## Decision

**A parent template method instead of another middleware branch.** `BaseAuthProvider.authenticate_request` fixes four steps: `extract_credential` (abstract) → `resolve_identity` (abstract, `None` means unauthenticated) → `map_user` (by default external mapping plus automatic provisioning; the password subclass overrides it with claims → principal) → return a `Principal`. `AuthMiddleware` keeps only the public paths, the administrator routing rules, and this one call; a third provider changes nothing in the middleware.

**The unauthenticated-versus-forbidden boundary lives in the parent and cannot be overridden.** `resolve_identity` returning `None` makes the middleware answer `401 AUTH_REQUIRED` and call the `decorate_unauthenticated` hook; `map_user` raising `AppError(403)` is returned as is. The Web navigates to the login entry only on 401 and shows an error on 403. This is the bottom line against the "the authentication system thinks you are signed in, this site refuses" redirect loop; subclasses may only override `login_entry` (build the redirect target, optionally adding a forced-relogin parameter) and `decorate_unauthenticated` (clear this site's cookie).

**Do not reuse the OIDC callback skeleton; add a `cookie-stub` subclass.** `CallbackService` / `/api/auth/callback` stay reserved. The stub cookie is `<employee number>.<exp>.<hmac>` with an HMAC key derived from `HE_JWT_SECRET` under its own label; the stub ships a built-in login page (the default entry when `HE_AUTH_LOGIN_URL` is unset) so that "unauthenticated → redirect → cookie → return → pass" is verified end to end without any external system, and the GitHub Secrets → `.env` → mode switch deployment chain is exercised first. Because that page issues a cookie for any employee number, it must go away once an external login URL is configured: the path is neither public nor registered, or it would defeat the real login system.

**Cache identities, not principals.** `ProviderIdentity` is cached per credential hash for 60 seconds (calling the authentication API with the cookie is the only expensive step for a real subclass), the user row is re-read on every request, and disabling or remapping applies at once. The password subclass sets `caches_identities=False` and stays byte-identical to the current middleware.

**Automatic provisioning, overturning the seam Note's "never create users".** The seam Note rejected creating users from IdP claims (it hands account takeover to the IdP's email field). Here the tenant's own authentication system is the user source and the employee number is the only identity, and pre-mapping every user by SQL is impractical for every tenant: first sign-in creates a `member` keyed by `(auth_provider, external_subject)` with `must_change_password=false`, the employee number equal to `HE_AUTH_ADMIN_SUBJECT` is created or promoted to `admin`, and demotion never happens automatically. An external user's `username = subject` and `password_hash` is an argon2 hash of a random secret, so local sign-in is impossible.

**Push the cookie domain into the subclass.** The parent only reads `request.cookies` by `HE_SESSION_COOKIE_NAME`; Domain / Path / Secure / SameSite and the way the credential is read live in the subclass, and the stub writes a host-only `Path=/` cookie. The parent knows nothing about deployment topology.

**Local sign-in endpoints answer `403 AUTH_LOCAL_LOGIN_DISABLED` and the routes stay.** The message is "local account sign-in is disabled on this deployment; sign in through the unified login". In cookie mode `seed_admin_if_empty` does not seed.

## Alternatives considered

- **Put cookie validation into `CallbackService` so it both exchanges codes and verifies cookies**: one service, two protocols, with error codes and state validation forking; it would have to be split again when the real system arrives. Rejected.
- **Keep the Bearer branch in the middleware and add a cookie branch**: the smallest change, but the seam degenerates into a switch and the third provider is a third `if`; the whole value of the parent template method is that the middleware knows one call. Rejected.
- **Answer unauthenticated requests with a direct 302**: XHR follows the redirect, receives the sign-in page's HTML, fails to parse JSON, and the SPA cannot cope; instead answer 401, let the Web navigate to `GET /api/auth/login`, and let that endpoint 302, so the redirect target is still built in the subclass. Rejected.
- **Cache principals per credential**: saves one primary-key lookup, but a disabled user keeps passing until the TTL expires; caching the identity and re-reading the user row costs one indexed query. Rejected.
- **Keep "never create users; administrators pre-map rows"**: inserting every user of every tenant by hand is not operable and contradicts the tenant model where the employee number is the identity. Rejected, and this Note explicitly records the scope of the reversal of that decision in the [seam Note](../../implemented/architecture/2026-11-15-auth-provider-seam.en.md).
- **Disable local sign-in by not registering the routes**: OpenAPI would vary by mode and the contract snapshot and E2E interface would no longer be stable; keep the routes and answer a stable error code. Rejected.
- **Let the stub trust any non-empty cookie**: simplest, but a misconfigured production deployment accepts arbitrary identities; an HMAC signature is twenty more lines and makes the stub testable and safe. Rejected.
- **Serve several authentication systems from one deployment by domain / path**: needs a tenant resolution layer and a per-tenant configuration model, inconsistent with "one deployment, one provider" in the [Git push provider](../../implemented/architecture/2026-11-21-git-push-provider.en.md) and the [bad-case sync source](../../implemented/architecture/2026-11-23-bad-case-sync-source-factory.en.md); the requirement is one authentication system per deployment. Rejected.

## Consequences

- Adding a real authentication system = one `BaseAuthProvider` subclass + `@AuthProviderFactory.register` + one `AuthProviderName` value + `HE_AUTH_PROVIDER` / `HE_AUTH_LOGIN_URL`; middleware, routes, and database do not change. Where the cookie lives is decided by deployment topology (parent-domain cookie, same origin, or a same-origin gateway) and the parent does not care.
- `cookie` / `oidc` stay reserved and fail startup, so the existing `test_reserved_providers_fail_startup` is unchanged; `ProviderRegistry` has only the callback skeleton as a reader and can be deleted together with the OIDC skeleton.
- In cookie mode `HE_ADMIN_USERNAME` / `HE_ADMIN_PASSWORD` have no effect and `must_change_password` is always false for external users; the existing unique key on `username` means an employee number equal to a password user's name surfaces as a unique violation on first provisioning rather than silently merging.
- The redirect-loop backstop is the 401 / 403 boundary plus clearing this site's cookie; if the real system's cookie is valid for it but rejected here (for example after a signing-key rotation), the real system must support a forced-relogin parameter, otherwise adding it in `login_entry` is the subclass's call.
- The Web's `isAuthenticated` now keys on `user`; in password mode `setSession` still guarantees that `accessToken` is present, and existing tests must be re-checked against this.
- The credential cache is in-process, so multi-instance deployments each keep their own; identity changes may lag by the 60-second TTL, which is acceptable, and disabling is unaffected.
