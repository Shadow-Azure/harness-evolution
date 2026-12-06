"""Parent contract and shared templates for every authentication provider.

The middleware depends only on this type. A provider answers two questions:
who is calling this request, and where an unauthenticated browser should go.
Credential extraction, identity verification, and login-entry composition live
in subclasses; the unauthenticated-versus-forbidden split, external user
mapping with automatic provisioning, and the identity cache stay here.

The resolution template is: extract a credential, turn it into a cached or
freshly verified ``ProviderIdentity``, map that identity onto a user row, and
return a ``Principal``. ``None`` from any verification step means
unauthenticated (the middleware answers 401 and may redirect); raising
``AppError`` means authenticated-but-forbidden (the middleware answers as is
and never redirects). Subclasses cannot weaken that split.
"""

from __future__ import annotations

import hashlib
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from http import HTTPStatus
from typing import TYPE_CHECKING, ClassVar, Self
from urllib.parse import unquote

from fastapi import Request
from starlette.responses import Response

from app.config import AuthProviderName
from app.errors import AppError, ErrorCode
from app.service.identity.principals import Principal
from app.service.identity.providers import AuthProvider, ProviderIdentity

if TYPE_CHECKING:
    from app.config import Settings
    from app.db.crud.users import UserRepository
    from app.db.models.users import UserRecord

IDENTITY_CACHE_TTL_SECONDS = 60
IDENTITY_CACHE_CAPACITY = 1024
DEFAULT_RETURN_PATH = "/"


def safe_return_path(value: str | None) -> str:
    """Reduce a client-supplied return target to an app-relative path or ``/``.

    Only a leading-slash path without a second slash, backslash, or control
    character can pass; up to four decoding rounds reject encoded variants.
    The result is always safe to prepend to a trusted site base URL.
    """
    if not isinstance(value, str) or not value.startswith("/"):
        return DEFAULT_RETURN_PATH
    decoded = value
    for _ in range(5):
        if (
            decoded.startswith("//")
            or "\\" in decoded
            or any(ord(character) <= 0x1F or ord(character) == 0x7F for character in decoded)
        ):
            return DEFAULT_RETURN_PATH
        try:
            nxt = unquote(decoded)
        except UnicodeDecodeError:
            return DEFAULT_RETURN_PATH
        if nxt == decoded:
            return value
        decoded = nxt
    return DEFAULT_RETURN_PATH


class BaseAuthProvider(ABC):
    """Authenticate one request and describe the browser login entry."""

    name: ClassVar[AuthProviderName]
    browser_redirect_login: ClassVar[bool] = False
    """Whether an unauthenticated browser is redirected to ``login_entry``."""
    caches_identities: ClassVar[bool] = False
    """Whether verified identities are cached per credential hash."""

    def __init__(self, settings: Settings, users: UserRepository) -> None:
        """Bind deployment settings and the user repository used for mapping."""
        self._settings = settings
        self._users = users
        self._identity_cache: dict[str, tuple[float, ProviderIdentity]] = {}
        self._cache_clock: Callable[[], float] = time.monotonic

    @property
    def public_paths(self) -> frozenset[str]:
        """Extra paths this provider needs reachable without authentication."""
        return frozenset()

    async def authenticate_request(self, request: Request) -> Principal | None:
        """Return the caller's principal, ``None`` when unauthenticated."""
        credential = self.extract_credential(request)
        if not credential:
            return None
        return await self.resolve_principal(credential)

    @abstractmethod
    def extract_credential(self, request: Request) -> str | None:
        """Return the raw credential this request carries, or ``None``."""

    async def resolve_principal(self, credential: str) -> Principal | None:
        """Resolve an external credential: cached identity, then user mapping.

        The identity cache is keyed by credential hash and holds only the
        verified identity; the user row is re-read on every request so that
        disabling a user or changing a mapping applies at once.
        """
        identity = self._cached_identity(credential)
        if identity is None:
            identity = await self.resolve_identity(credential)
            if identity is None:
                return None
            self._remember_identity(credential, identity)
        user = await self.map_user(identity)
        return Principal(
            user_id=user.id,
            role=user.role,
            must_change_password=user.must_change_password,
        )

    async def resolve_identity(self, credential: str) -> ProviderIdentity | None:
        """Verify an external credential; ``None`` means it was rejected."""
        return None

    async def map_user(self, identity: ProviderIdentity) -> UserRecord:
        """Map an external identity onto a user row, provisioning it on first sight.

        The configured administrator subject is created or promoted as
        ``admin``; an existing administrator is never demoted automatically.
        A disabled account raises ``403 FORBIDDEN``.
        """
        from app.service.identity.auth_provider.password import unusable_password_hash

        provider = identity.provider.value
        subject = identity.subject
        display_name = identity.display_name or subject
        is_admin = self._settings.auth_admin_subject == subject
        user = await self._users.get_by_provider_subject(provider=provider, subject=subject)
        if user is None:
            return await self._users.create_external(
                provider=provider,
                subject=subject,
                display_name=display_name,
                role="admin" if is_admin else "member",
                password_hash=unusable_password_hash(),
            )
        role = "admin" if is_admin else user.role
        if user.display_name != display_name or user.role != role:
            user = await self._users.update_external(
                user.id,
                display_name=display_name,
                role=role,
            )
        if not user.is_active:
            raise AppError(
                status_code=HTTPStatus.FORBIDDEN,
                code=ErrorCode.FORBIDDEN,
                message="account is disabled",
            )
        return user

    @abstractmethod
    def login_entry(self, return_path: str) -> str | None:
        """Return the browser redirect target for sign-in, or ``None`` for none.

        ``return_path`` is already sanitized by :func:`safe_return_path`.
        """

    def decorate_unauthenticated(self, request: Request, response: Response) -> None:  # noqa: B027
        """Adjust the 401 response before it leaves; subclasses may clear cookies.

        The default is deliberately an empty hook: only cookie-style providers
        need to touch the 401 response, so it is not abstract.
        """

    def password_exchanger(self) -> AuthProvider | None:
        """Return the credential-exchange view of this provider, or ``None`` if it has none."""
        return None

    @classmethod
    @abstractmethod
    def from_settings(cls, settings: Settings, users: UserRepository) -> Self:
        """Build the provider from deployment settings."""

    def _cached_identity(self, credential: str) -> ProviderIdentity | None:
        """Return an unexpired cached identity for this credential, if any."""
        if not self.caches_identities:
            return None
        key = self._cache_key(credential)
        entry = self._identity_cache.get(key)
        if entry is None:
            return None
        expires_at, identity = entry
        if expires_at <= self._cache_clock():
            del self._identity_cache[key]
            return None
        return identity

    def _remember_identity(self, credential: str, identity: ProviderIdentity) -> None:
        """Cache one verified identity, purging expired entries when full."""
        if not self.caches_identities:
            return
        if len(self._identity_cache) >= IDENTITY_CACHE_CAPACITY:
            self._purge_expired()
            while len(self._identity_cache) >= IDENTITY_CACHE_CAPACITY:
                self._identity_cache.pop(next(iter(self._identity_cache)))
        self._identity_cache[self._cache_key(credential)] = (
            self._cache_clock() + IDENTITY_CACHE_TTL_SECONDS,
            identity,
        )

    def _purge_expired(self) -> None:
        """Drop every entry whose TTL has passed."""
        now = self._cache_clock()
        for key in [k for k, (expires_at, _) in self._identity_cache.items() if expires_at <= now]:
            del self._identity_cache[key]

    @staticmethod
    def _cache_key(credential: str) -> str:
        """Return the cache key for a credential; the raw value is never stored."""
        return hashlib.sha256(credential.encode("utf-8")).hexdigest()


__all__ = [
    "DEFAULT_RETURN_PATH",
    "IDENTITY_CACHE_CAPACITY",
    "IDENTITY_CACHE_TTL_SECONDS",
    "BaseAuthProvider",
    "safe_return_path",
]
