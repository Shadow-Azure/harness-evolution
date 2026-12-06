"""End-to-end request behavior of the signed-cookie stub provider through the API."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import update

from app.config import AuthProviderName
from app.db.models.users import users
from app.service.identity.auth_provider.cookie_stub import CookieStubAuthProvider
from app.service.identity.providers import ProviderIdentity
from app.service.identity.tokens import TokenService
from tests.identity.helpers import identity_settings

SignedIn = tuple[httpx.AsyncClient, CookieStubAuthProvider, FastAPI]
CookieApp = Callable[..., AbstractAsyncContextManager[SignedIn]]
SignIn = Callable[[httpx.AsyncClient, CookieStubAuthProvider, str], str]


async def _session(client: httpx.AsyncClient) -> httpx.Response:
    return await client.get("/api/auth/session")


async def _stub_login(
    client: httpx.AsyncClient,
    subject: str,
    redirect: str = "/",
) -> httpx.Response:
    return await client.post(
        "/api/auth/stub-login",
        data={"subject": subject, "redirect": redirect},
        headers={"content-type": "application/x-www-form-urlencoded"},
    )


def _cookie_header(response: httpx.Response, name: str = "he_session") -> str | None:
    for value in response.headers.get_list("set-cookie"):
        if value.startswith(f"{name}="):
            return value
    return None


async def test_unauthenticated_request_answers_401_and_expires_the_cookie(
    cookie_client: SignedIn,
) -> None:
    client, provider, _app = cookie_client
    response = await _session(client)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTH_REQUIRED"
    header = _cookie_header(response, provider.cookie_name)
    assert header is not None
    assert "Max-Age=0" in header or "Expires=Thu, 01 Jan 1970" in header


async def test_login_entry_redirects_to_the_builtin_stub_page(cookie_client: SignedIn) -> None:
    client, _provider, _app = cookie_client
    response = await client.get("/api/auth/login", params={"redirect": "/workspaces/w1?tab=1"})
    assert response.status_code == 302
    assert (
        response.headers["location"] == "/api/auth/stub-login?redirect=%2Fworkspaces%2Fw1%3Ftab%3D1"
    )
    assert response.headers["cache-control"] == "no-store"


async def test_login_entry_sanitizes_the_return_path(cookie_client: SignedIn) -> None:
    client, _provider, _app = cookie_client
    response = await client.get("/api/auth/login", params={"redirect": "//evil.example/"})
    assert response.status_code == 302
    assert response.headers["location"] == "/api/auth/stub-login?redirect=%2F"


async def test_login_entry_targets_the_external_url_with_an_absolute_return(
    cookie_app: CookieApp,
) -> None:
    async with cookie_app(
        auth_login_url="https://sso.example.com/login",
        auth_login_redirect_param="return_url",
        web_base_url="https://harness.example.com",
    ) as (client, _provider, _app):
        response = await client.get("/api/auth/login", params={"redirect": "/workspaces/w1"})
        assert response.status_code == 302
        assert response.headers["location"] == (
            "https://sso.example.com/login"
            "?return_url=https%3A%2F%2Fharness.example.com%2Fworkspaces%2Fw1"
        )
        # The built-in page is unmounted and its path is no longer public.
        missing = await client.get("/api/auth/stub-login")
        assert missing.status_code == 401
        assert missing.json()["error"]["code"] == "AUTH_REQUIRED"


async def test_stub_login_page_renders_the_form(cookie_client: SignedIn) -> None:
    client, _provider, app = cookie_client
    response = await client.get("/api/auth/stub-login", params={"redirect": "/workspaces"})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.text
    assert 'data-testid="stub-login-form"' in body
    assert 'value="/workspaces"' in body
    assert app.state.settings.brand_name in body


async def test_stub_login_issues_a_cookie_and_provisions_a_member(cookie_client: SignedIn) -> None:
    client, provider, app = cookie_client
    response = await _stub_login(client, "A001", redirect="/workspaces")
    assert response.status_code == 302
    assert response.headers["location"] == "/workspaces"
    header = _cookie_header(response, provider.cookie_name)
    assert header is not None
    assert "HttpOnly" in header and "SameSite=lax" in header and "Path=/" in header
    assert "Domain=" not in header

    session = await _session(client)
    assert session.status_code == 200
    assert session.json()["user"]["displayName"] == "A001"
    assert session.json()["user"]["role"] == "member"
    assert session.json()["user"]["mustChangePassword"] is False

    stored = await app.state.identity.users.get_by_provider_subject(
        provider=AuthProviderName.COOKIE_STUB.value,
        subject="A001",
    )
    assert stored is not None
    assert stored.username == "A001"
    assert stored.must_change_password is False
    assert stored.password_hash != ""


async def test_stub_login_rejects_an_unusable_subject(cookie_client: SignedIn) -> None:
    client, provider, _app = cookie_client
    response = await _stub_login(client, "<script>alert(1)</script>", redirect="/")
    assert response.status_code == 400
    assert 'data-testid="stub-login-error"' in response.text
    assert _cookie_header(response, provider.cookie_name) is None


async def test_stub_login_rejects_an_external_redirect(cookie_client: SignedIn) -> None:
    client, _provider, _app = cookie_client
    response = await _stub_login(client, "A001", redirect="https://evil.example/")
    assert response.status_code == 302
    assert response.headers["location"] == "/"


async def test_configured_admin_subject_is_provisioned_and_promoted(cookie_app: CookieApp) -> None:
    async with cookie_app(auth_admin_subject="A001") as (client, provider, app):
        admin = await _stub_login(client, "A001")
        assert admin.status_code == 302
        me = await client.get("/api/auth/me")
        assert me.json()["role"] == "admin"

        member = await _stub_login(client, "B002")
        assert member.status_code == 302
        me = await client.get("/api/auth/me")
        assert me.json()["role"] == "member"

        # An existing member row for the configured subject is promoted on next request.
        record = await app.state.identity.users.get_by_provider_subject(
            provider=AuthProviderName.COOKIE_STUB.value,
            subject="A001",
        )
        assert record is not None
        async with app.state.database.transaction() as session:
            await session.execute(
                update(users).where(users.c.id == record.id).values(role="member"),
            )
        await _stub_login(client, "A001")
        me = await client.get("/api/auth/me")
        assert me.json()["role"] == "admin"
        assert provider.login_entry("/") is not None


async def test_other_admins_are_never_demoted(cookie_app: CookieApp) -> None:
    async with cookie_app(auth_admin_subject="A001") as (client, _provider, app):
        await _stub_login(client, "B002")
        assert (await client.get("/api/auth/me")).status_code == 200
        record = await app.state.identity.users.get_by_provider_subject(
            provider=AuthProviderName.COOKIE_STUB.value,
            subject="B002",
        )
        assert record is not None
        async with app.state.database.transaction() as session:
            await session.execute(
                update(users).where(users.c.id == record.id).values(role="admin"),
            )
        me = await client.get("/api/auth/me")
        assert me.json()["role"] == "admin"


async def test_disabled_user_is_forbidden_and_never_redirected(
    cookie_client: SignedIn, sign_in: SignIn
) -> None:
    client, provider, app = cookie_client
    sign_in(client, provider, "A001")
    assert (await _session(client)).status_code == 200
    record = await app.state.identity.users.get_by_provider_subject(
        provider=AuthProviderName.COOKIE_STUB.value,
        subject="A001",
    )
    assert record is not None
    async with app.state.database.transaction() as session:
        await session.execute(
            update(users).where(users.c.id == record.id).values(is_active=False),
        )
    response = await _session(client)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"
    assert _cookie_header(response, provider.cookie_name) is None
    assert "location" not in response.headers


async def test_tampered_cookie_is_unauthenticated(cookie_client: SignedIn, sign_in: SignIn) -> None:
    client, provider, _app = cookie_client
    value = sign_in(client, provider, "A001")
    forged = value[:-4] + ("0000" if not value.endswith("0000") else "1111")
    client.cookies.set(provider.cookie_name, forged)
    assert (await _session(client)).status_code == 401


async def test_expired_cookie_is_unauthenticated(cookie_client: SignedIn, sign_in: SignIn) -> None:
    client, provider, _app = cookie_client
    sign_in(client, provider, "A001")
    real_clock = provider._clock
    provider._clock = lambda: real_clock() + 13 * 3600
    assert (await _session(client)).status_code == 401


async def test_cookie_issued_after_ttl_expires(cookie_client: SignedIn, sign_in: SignIn) -> None:
    client, provider, _app = cookie_client
    sign_in(client, provider, "A001")
    assert (await _session(client)).status_code == 200
    real_clock = provider._clock
    provider._clock = lambda: real_clock() + 13 * 3600
    # The identity cache still holds the first verification for its own TTL.
    assert (await _session(client)).status_code == 200
    real_cache_clock = provider._cache_clock
    provider._cache_clock = lambda: real_cache_clock() + 120
    assert (await _session(client)).status_code == 401


async def test_bearer_tokens_are_not_accepted_in_cookie_mode(cookie_client: SignedIn) -> None:
    client, _provider, app = cookie_client
    token = TokenService(app.state.settings).create_access_token(
        user_id="anyone",
        role="admin",
        must_change_password=False,
    )
    response = await client.get("/api/auth/session", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTH_REQUIRED"


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("POST", "/api/auth/login", {"username": "admin", "password": "x"}),
        ("POST", "/api/auth/refresh", None),
        ("POST", "/api/auth/logout", None),
        (
            "POST",
            "/api/auth/change-password",
            {"oldPassword": "a", "newPassword": "b"},
        ),
        (
            "POST",
            "/api/users",
            {"username": "u1", "displayName": "U", "password": "p", "role": "member"},
        ),
    ],
)
async def test_local_login_endpoints_are_disabled_in_cookie_mode(
    cookie_app: CookieApp,
    sign_in: SignIn,
    method: str,
    path: str,
    payload: dict[str, str] | None,
) -> None:
    async with cookie_app(auth_admin_subject="A001") as (client, provider, _app):
        sign_in(client, provider, "A001")
        response = await client.request(method, path, json=payload)
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "AUTH_LOCAL_LOGIN_DISABLED"
        assert "unified login" in response.json()["error"]["message"]


async def test_get_users_still_works_for_an_admin_in_cookie_mode(cookie_app: CookieApp) -> None:
    async with cookie_app(auth_admin_subject="A001") as (client, _provider, _app):
        await _stub_login(client, "A001")
        response = await client.get("/api/users")
        assert response.status_code == 200
        assert [item["username"] for item in response.json()["items"]] == ["A001"]


async def test_password_mode_keeps_local_login_and_has_no_browser_entry(tmp_path: Path) -> None:
    from app.db.factory import create_database
    from app.main import create_app

    settings = identity_settings(
        tmp_path,
        admin_username="admin",
        admin_password="initial-password",  # noqa: S106 - test fixture value
    )
    app = create_app(settings, database=create_database(settings))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client,
    ):
        entry = await client.get("/api/auth/login")
        assert entry.status_code == 404
        assert entry.json()["error"]["code"] == "NOT_FOUND"
        stub = await client.get("/api/auth/stub-login")
        assert stub.status_code == 401
        login = await client.post(
            "/api/auth/login",
            json={"username": "admin", "password": "initial-password"},
        )
        assert login.status_code == 200
        config = await client.get("/api/app-config")
        assert config.json()["authMode"] == "password"


async def test_app_config_reports_cookie_mode(cookie_client: SignedIn) -> None:
    client, _provider, _app = cookie_client
    response = await client.get("/api/app-config")
    assert response.status_code == 200
    assert response.json()["authMode"] == "cookie"
    assert response.json()["brand"]["name"]


async def test_public_endpoints_stay_public_in_cookie_mode(cookie_client: SignedIn) -> None:
    client, _provider, _app = cookie_client
    assert (await client.get("/api/health")).status_code == 200


async def test_password_admin_is_not_seeded_in_cookie_mode(tmp_path: Path) -> None:
    from app.db.factory import create_database
    from app.main import create_app

    settings = identity_settings(
        tmp_path,
        auth_provider=AuthProviderName.COOKIE_STUB,
        admin_username="admin",
        admin_password="initial-password",  # noqa: S106 - test fixture value
    )
    app = create_app(settings, database=create_database(settings))
    async with app.router.lifespan_context(app):
        assert await app.state.identity.users.count() == 0


async def test_identity_is_cached_per_credential_but_user_rows_are_not(
    cookie_client: SignedIn,
    sign_in: SignIn,
) -> None:
    client, provider, app = cookie_client
    calls = 0
    original = provider.resolve_identity

    async def counting(credential: str) -> ProviderIdentity | None:
        nonlocal calls
        calls += 1
        return await original(credential)

    provider.resolve_identity = counting  # type: ignore[method-assign]
    sign_in(client, provider, "A001")
    assert (await _session(client)).status_code == 200
    assert (await _session(client)).status_code == 200
    assert calls == 1

    record = await app.state.identity.users.get_by_provider_subject(
        provider=AuthProviderName.COOKIE_STUB.value,
        subject="A001",
    )
    assert record is not None
    async with app.state.database.transaction() as session:
        await session.execute(
            update(users).where(users.c.id == record.id).values(is_active=False),
        )
    assert (await _session(client)).status_code == 403
    assert calls == 1


async def test_cache_entry_expires_after_ttl(cookie_client: SignedIn, sign_in: SignIn) -> None:
    client, provider, _app = cookie_client
    calls = 0
    original = provider.resolve_identity

    async def counting(credential: str) -> ProviderIdentity | None:
        nonlocal calls
        calls += 1
        return await original(credential)

    provider.resolve_identity = counting  # type: ignore[method-assign]
    sign_in(client, provider, "A001")
    assert (await _session(client)).status_code == 200
    assert calls == 1
    real_clock = provider._cache_clock
    provider._cache_clock = lambda: real_clock() + 120
    assert (await _session(client)).status_code == 200
    assert calls == 2
    assert len(provider._identity_cache) == 1
