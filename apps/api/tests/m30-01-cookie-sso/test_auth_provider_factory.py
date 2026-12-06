"""Factory selection, registration rules, return-path sanitizing, and new settings."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import AuthProviderName
from app.db.crud.users import UserRepository
from app.db.factory import create_database
from app.service.identity.auth_provider import (
    AuthProviderFactory,
    BaseAuthProvider,
    CookieStubAuthProvider,
    PasswordAuthProvider,
)
from app.service.identity.auth_provider.base import safe_return_path
from app.service.identity.providers import AuthProviderConfigurationError
from tests.identity.helpers import identity_settings


def _users(tmp_path: Path) -> UserRepository:
    settings = identity_settings(tmp_path)
    return UserRepository(create_database(settings))


def test_registry_discovers_password_and_cookie_stub() -> None:
    registered = AuthProviderFactory.registered()
    assert registered["password"] is PasswordAuthProvider
    assert registered["cookie-stub"] is CookieStubAuthProvider
    assert issubclass(registered["cookie-stub"], BaseAuthProvider)


def test_default_settings_select_the_password_provider(tmp_path: Path) -> None:
    provider = AuthProviderFactory.from_settings(identity_settings(tmp_path), _users(tmp_path))
    assert isinstance(provider, PasswordAuthProvider)
    assert provider.browser_redirect_login is False
    assert provider.login_entry("/") is None


def test_cookie_stub_settings_select_the_stub_provider(tmp_path: Path) -> None:
    settings = identity_settings(tmp_path, auth_provider=AuthProviderName.COOKIE_STUB)
    provider = AuthProviderFactory.from_settings(settings, _users(tmp_path))
    assert isinstance(provider, CookieStubAuthProvider)
    assert settings.uses_browser_login is True
    assert provider.browser_redirect_login is True
    assert provider.public_paths == {"/api/auth/stub-login"}
    assert provider.login_entry("/workspaces") == "/api/auth/stub-login?redirect=%2Fworkspaces"


def test_password_mode_does_not_use_browser_login(tmp_path: Path) -> None:
    assert identity_settings(tmp_path).uses_browser_login is False


@pytest.mark.parametrize("provider", [AuthProviderName.COOKIE, AuthProviderName.OIDC])
def test_reserved_providers_list_the_available_ones(
    tmp_path: Path,
    provider: AuthProviderName,
) -> None:
    settings = identity_settings(tmp_path, auth_provider=provider)
    with pytest.raises(
        AuthProviderConfigurationError,
        match=r"reserved and not implemented; available providers: .*cookie-stub.*password",
    ):
        AuthProviderFactory.from_settings(settings, _users(tmp_path))


def test_duplicate_registration_is_rejected() -> None:
    class Duplicate(CookieStubAuthProvider):
        pass

    with pytest.raises(RuntimeError, match="duplicate auth provider: cookie-stub"):
        AuthProviderFactory.register(Duplicate)


@pytest.mark.parametrize(
    ("candidate", "expected"),
    [
        ("/workspaces/abc?tab=1#top", "/workspaces/abc?tab=1#top"),
        ("/", "/"),
        (None, "/"),
        ("", "/"),
        ("workspaces", "/"),
        ("https://evil.example/", "/"),
        ("//evil.example/", "/"),
        ("/\\evil.example", "/"),
        ("/a\x00b", "/"),
        ("/%2F%2Fevil.example", "/"),
        ("/%5Cevil", "/"),
        ("/%252F%252Fevil", "/"),
    ],
)
def test_safe_return_path_keeps_only_app_relative_targets(
    candidate: str | None,
    expected: str,
) -> None:
    assert safe_return_path(candidate) == expected


def test_stub_login_entry_prefers_the_configured_external_url(tmp_path: Path) -> None:
    settings = identity_settings(
        tmp_path,
        auth_provider=AuthProviderName.COOKIE_STUB,
        auth_login_url="https://sso.example.com/login",
        auth_login_redirect_param="return_url",
        web_base_url="https://harness.example.com",
    )
    provider = CookieStubAuthProvider.from_settings(settings, _users(tmp_path))
    assert (
        provider.login_entry("/workspaces/w1")
        == "https://sso.example.com/login?return_url=https%3A%2F%2Fharness.example.com%2Fworkspaces%2Fw1"
    )
    # The built-in page issues a cookie for any subject, so it must disappear
    # once a real login system owns the entry.
    assert provider.stub_login_enabled is False
    assert provider.public_paths == frozenset()


def test_external_login_url_requires_the_site_base_url(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="HE_WEB_BASE_URL is required"):
        identity_settings(
            tmp_path,
            auth_provider=AuthProviderName.COOKIE_STUB,
            auth_login_url="https://sso.example.com/login",
        )


def test_external_login_url_must_be_http_without_credentials(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="HE_AUTH_LOGIN_URL"):
        identity_settings(
            tmp_path,
            auth_provider=AuthProviderName.COOKIE_STUB,
            auth_login_url="ftp://sso.example.com/login",
            web_base_url="https://harness.example.com",
        )


@pytest.mark.parametrize("value", ["", "   "])
def test_blank_admin_subject_is_unset(tmp_path: Path, value: str) -> None:
    settings = identity_settings(
        tmp_path,
        auth_provider=AuthProviderName.COOKIE_STUB,
        auth_admin_subject=value,
    )
    assert settings.auth_admin_subject is None


def test_admin_subject_is_trimmed_and_rejects_whitespace(tmp_path: Path) -> None:
    settings = identity_settings(
        tmp_path,
        auth_provider=AuthProviderName.COOKIE_STUB,
        auth_admin_subject=" A001 ",
    )
    assert settings.auth_admin_subject == "A001"
    with pytest.raises(ValidationError, match="HE_AUTH_ADMIN_SUBJECT"):
        identity_settings(
            tmp_path,
            auth_provider=AuthProviderName.COOKIE_STUB,
            auth_admin_subject="A 001",
        )


def test_redirect_param_must_be_a_cookie_token(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="HE_AUTH_LOGIN_REDIRECT_PARAM"):
        identity_settings(
            tmp_path,
            auth_provider=AuthProviderName.COOKIE_STUB,
            auth_login_redirect_param="re direct;",
        )


def test_password_provider_rejects_malformed_bearer_headers(tmp_path: Path) -> None:
    from starlette.requests import Request

    provider = PasswordAuthProvider(identity_settings(tmp_path), _users(tmp_path))
    for header in ("", "Basic abc", "Bearer", "bearer "):
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [(b"authorization", header.encode())],
            "query_string": b"",
        }
        assert provider.extract_credential(Request(scope)) is None
