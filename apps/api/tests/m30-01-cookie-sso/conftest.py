"""Shared fixtures for the signed-cookie stub provider (m30-01)."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.config import AuthProviderName, Settings
from app.db.factory import create_database
from app.main import create_app
from app.service.identity.auth_provider.cookie_stub import CookieStubAuthProvider
from tests.identity.helpers import identity_settings

CookieApp = Callable[..., Any]
SignedIn = tuple[httpx.AsyncClient, CookieStubAuthProvider, FastAPI]


def cookie_settings(tmp_path: Path, **overrides: Any) -> Settings:
    """Build an isolated configuration that selects the signed-cookie stub provider."""
    values: dict[str, Any] = {"auth_provider": AuthProviderName.COOKIE_STUB}
    values.update(overrides)
    return identity_settings(tmp_path, **values)


def issue_cookie(client: httpx.AsyncClient, provider: CookieStubAuthProvider, subject: str) -> str:
    """Issue a stub cookie for ``subject`` and install it on the client."""
    value, _max_age = provider.issue_cookie(subject)
    client.cookies.set(provider.cookie_name, value)
    return value


@pytest.fixture
def cookie_app(tmp_path: Path) -> CookieApp:
    """Return a factory that boots one cookie-stub API per call with overrides."""

    @asynccontextmanager
    async def start(**overrides: Any) -> AsyncIterator[SignedIn]:
        settings = cookie_settings(tmp_path, **overrides)
        app = create_app(settings, database=create_database(settings))
        provider: CookieStubAuthProvider = app.state.identity.provider
        transport = httpx.ASGITransport(app=app)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=transport, base_url="http://testserver") as client,
        ):
            yield client, provider, app

    return start


@pytest.fixture
async def cookie_client(cookie_app: CookieApp) -> AsyncIterator[SignedIn]:
    """Provide a migrated cookie-stub API with the default (built-in) login entry."""
    async with cookie_app() as started:
        yield started


@pytest.fixture
def sign_in() -> Callable[[httpx.AsyncClient, CookieStubAuthProvider, str], str]:
    """Return a helper that installs a freshly signed cookie for an employee number."""
    return issue_cookie


__all__ = ["SignedIn", "cookie_app", "cookie_settings", "issue_cookie", "sign_in"]
