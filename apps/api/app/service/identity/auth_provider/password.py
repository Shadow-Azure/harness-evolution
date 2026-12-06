"""Password provider: local username/password login and bearer request authentication."""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING, ClassVar, Self

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import Request

from app.config import AuthProviderName
from app.service.identity.auth_provider.base import BaseAuthProvider
from app.service.identity.auth_provider.factory import AuthProviderFactory
from app.service.identity.principals import Principal, principal_from_claims
from app.service.identity.providers import AuthProvider, Credentials, ProviderIdentity
from app.service.identity.tokens import TokenService

if TYPE_CHECKING:
    from app.config import Settings
    from app.db.crud.users import UserRepository


def unusable_password_hash() -> str:
    """Return an argon2 hash of a random secret so external users can never sign in locally."""
    return PasswordHasher().hash(secrets.token_urlsafe(32))


@AuthProviderFactory.register
class PasswordAuthProvider(BaseAuthProvider):
    """Verify local credentials for login and bearer tokens for requests."""

    name: ClassVar[AuthProviderName] = AuthProviderName.PASSWORD
    caches_identities: ClassVar[bool] = False

    def __init__(
        self,
        settings: Settings,
        users: UserRepository,
        hasher: PasswordHasher | None = None,
    ) -> None:
        """Bind the repository, one reusable hash verifier, and the token service."""
        super().__init__(settings, users)
        self._hasher = hasher or PasswordHasher()
        self._dummy_hash = self._hasher.hash("timing-equalization-dummy")
        self._tokens = TokenService(settings)

    @classmethod
    def from_settings(cls, settings: Settings, users: UserRepository) -> Self:
        """Build the provider from deployment settings."""
        return cls(settings, users)

    async def authenticate(self, credentials: Credentials) -> ProviderIdentity | None:
        """Return a verified password identity, or ``None`` for a uniform rejection."""
        username = credentials.username
        password = credentials.password
        if not username or not password:
            return None
        user = await self._users.get_by_username(username)
        stored_hash = user.password_hash if user else self._dummy_hash
        password_matches: bool
        try:
            password_matches = self._hasher.verify(stored_hash, password)
        except VerificationError:
            password_matches = False
        if user is None or not password_matches:
            return None
        if user.auth_provider != self.name.value:
            return None
        return ProviderIdentity(provider=self.name, subject=user.id)

    def extract_credential(self, request: Request) -> str | None:
        """Return the bearer token, or ``None`` when the header is absent or malformed."""
        authorization = request.headers.get("authorization", "")
        scheme, separator, token = authorization.partition(" ")
        if not separator or scheme.lower() != "bearer" or not token:
            return None
        return token

    async def resolve_principal(self, credential: str) -> Principal | None:
        """Decode the access token and turn its claims into a principal.

        Expired and malformed tokens raise the stable ``AUTH_EXPIRED`` /
        ``AUTH_REQUIRED`` failures exactly as the middleware boundary did
        before providers existed.
        """
        claims = self._tokens.decode_access_token(credential)
        return principal_from_claims(claims)

    def login_entry(self, return_path: str) -> str | None:
        """Return ``None``: the web application owns its own password login route."""
        return None

    def password_exchanger(self) -> AuthProvider:
        """Return this provider, whose ``authenticate`` exchanges local credentials."""
        return self


__all__ = ["PasswordAuthProvider", "unusable_password_hash"]
