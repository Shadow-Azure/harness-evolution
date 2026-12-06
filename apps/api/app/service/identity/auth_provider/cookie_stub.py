"""Signed-cookie stub provider for redirect-based unified sign-in.

The stub stands in for a tenant's authentication system so the whole chain
(unauthenticated 401, redirect to a login page, cookie issued, return, pass
through the middleware) runs without any external dependency. A real system
adds a sibling subclass whose ``resolve_identity`` calls its user-info API.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, ClassVar, Self
from urllib.parse import quote

from fastapi import Request
from starlette.responses import Response

from app.config import AuthProviderName
from app.service.identity.auth_provider.base import BaseAuthProvider
from app.service.identity.auth_provider.factory import AuthProviderFactory
from app.service.identity.providers import ProviderIdentity

if TYPE_CHECKING:
    from app.config import Settings
    from app.db.crud.users import UserRepository

STUB_LOGIN_PATH = "/api/auth/stub-login"
_COOKIE_LABEL = b"harness-evolution-auth-cookie-v1"
_SUBJECT = re.compile(r"[A-Za-z0-9._@-]{1,64}")
_SIGNATURE_LENGTH = 64


@AuthProviderFactory.register
class CookieStubAuthProvider(BaseAuthProvider):
    """Trust a cookie of the form ``<subject>.<exp>.<hmac>`` signed by this service."""

    name: ClassVar[AuthProviderName] = AuthProviderName.COOKIE_STUB
    browser_redirect_login: ClassVar[bool] = True
    caches_identities: ClassVar[bool] = True

    def __init__(
        self,
        settings: Settings,
        users: UserRepository,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Derive the cookie signing key from the JWT secret under a distinct label."""
        super().__init__(settings, users)
        self._key = hmac.new(
            settings.jwt_secret.get_secret_value().encode("utf-8"),
            _COOKIE_LABEL,
            hashlib.sha256,
        ).digest()
        self._clock = clock

    @classmethod
    def from_settings(cls, settings: Settings, users: UserRepository) -> Self:
        """Build the stub from deployment settings."""
        return cls(settings, users)

    @property
    def stub_login_enabled(self) -> bool:
        """Return whether the built-in login page is in use.

        The page issues a cookie for any employee number, so it exists only
        while no external login URL is configured; with one configured it
        must not stay reachable, or it would defeat the real login system.
        """
        return self._settings.auth_login_url is None

    @property
    def public_paths(self) -> frozenset[str]:
        """Expose the built-in login page only while it is the configured entry."""
        return frozenset({STUB_LOGIN_PATH}) if self.stub_login_enabled else frozenset()

    @property
    def cookie_name(self) -> str:
        """Return the configured session cookie name."""
        return self._settings.session_cookie_name

    def cookie_max_age(self) -> int:
        """Return the cookie lifetime in seconds from ``HE_SESSION_TTL_HOURS``."""
        return self._settings.session_ttl_hours * 3600

    def extract_credential(self, request: Request) -> str | None:
        """Return the session cookie, or ``None`` when the browser sent none."""
        return request.cookies.get(self.cookie_name)

    async def resolve_identity(self, credential: str) -> ProviderIdentity | None:
        """Verify the signature and expiry; any defect means unauthenticated."""
        payload, _, signature = credential.rpartition(".")
        subject, _, expires = payload.rpartition(".")
        if not subject or not expires or not signature:
            return None
        if len(signature) != _SIGNATURE_LENGTH or not hmac.compare_digest(
            signature,
            self._sign(payload),
        ):
            return None
        if not expires.isdigit() or int(expires) <= int(self._clock()):
            return None
        if self.normalize_subject(subject) is None:
            return None
        return ProviderIdentity(
            provider=self.name,
            subject=subject,
            display_name=subject,
        )

    @staticmethod
    def normalize_subject(value: str) -> str | None:
        """Return a trimmed, printable employee number, or ``None`` when it is unusable."""
        candidate = value.strip()
        if _SUBJECT.fullmatch(candidate) is None:
            return None
        return candidate

    def issue_cookie(self, subject: str) -> tuple[str, int]:
        """Return a freshly signed cookie value and its max-age for the stub login page."""
        max_age = self.cookie_max_age()
        expires = int(self._clock()) + max_age
        payload = f"{subject}.{expires}"
        return f"{payload}.{self._sign(payload)}", max_age

    def set_cookie(self, response: Response, request: Request, value: str) -> None:
        """Write the session cookie on this host only; domain scoping is the subclass's call."""
        response.set_cookie(
            self.cookie_name,
            value,
            max_age=self.cookie_max_age(),
            secure=self._cookie_secure(request),
            httponly=True,
            samesite="lax",
            path="/",
        )

    def login_entry(self, return_path: str) -> str | None:
        """Return the configured external login URL, else the built-in stub login page."""
        url = self._settings.auth_login_url
        if url is None:
            return f"{STUB_LOGIN_PATH}?redirect={quote(return_path, safe='')}"
        target = f"{self._settings.web_base_url or ''}{return_path}"
        param = self._settings.auth_login_redirect_param
        return f"{url}?{param}={quote(target, safe='')}"

    def decorate_unauthenticated(self, request: Request, response: Response) -> None:
        """Expire this host's stale cookie so a login system cannot loop back with it."""
        response.delete_cookie(
            self.cookie_name,
            path="/",
            httponly=True,
            samesite="lax",
            secure=self._cookie_secure(request),
        )

    def _sign(self, payload: str) -> str:
        """Return the hex HMAC-SHA256 of one ``<subject>.<exp>`` payload."""
        return hmac.new(self._key, payload.encode("utf-8"), hashlib.sha256).hexdigest()

    def _cookie_secure(self, request: Request) -> bool:
        """Let ``HE_COOKIE_SECURE`` override the request-scheme default."""
        if self._settings.cookie_secure is not None:
            return self._settings.cookie_secure
        return request.url.scheme == "https"


__all__ = ["STUB_LOGIN_PATH", "CookieStubAuthProvider"]
