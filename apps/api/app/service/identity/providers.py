"""Identity-provider protocol, registry, and provider-neutral credential types."""

from dataclasses import dataclass
from typing import ClassVar, Protocol

from app.config import AuthProviderName


class AuthProviderConfigurationError(ValueError):
    """Raised at startup when the selected provider is missing or unusable."""


class AuthProviderError(RuntimeError):
    """Raised when an external identity provider cannot complete a grant."""


@dataclass(frozen=True, slots=True)
class Credentials:
    """Provider-neutral input; each provider consumes the fields it understands."""

    username: str | None = None
    password: str | None = None
    code: str | None = None


@dataclass(frozen=True, slots=True)
class ProviderIdentity:
    """A verified external or password identity before it is mapped to a user row."""

    provider: AuthProviderName
    subject: str
    email: str | None = None
    display_name: str | None = None
    """Profile name fetched by the provider, used when provisioning or refreshing a user."""


class AuthProvider(Protocol):
    """The only surface the business layer uses to verify an identity source."""

    name: ClassVar[AuthProviderName]

    async def authenticate(self, credentials: Credentials) -> ProviderIdentity | None:
        """Return a verified identity, or ``None`` when the credentials are rejected."""
        ...


class ProviderRegistry:
    """Hold the password-exchange provider and the optional callback provider.

    Request authentication is chosen by ``AuthProviderFactory``; this registry
    only serves ``POST /api/auth/login`` and the reserved OIDC callback
    skeleton, which both talk to the ``AuthProvider`` protocol.
    """

    def __init__(
        self,
        *,
        password: AuthProvider | None = None,
        external: AuthProvider | None = None,
    ) -> None:
        """Store the active providers; construction is the only wiring point."""
        self._password = password
        self._external = external

    @property
    def password(self) -> AuthProvider:
        """Return the password provider; the password flow always needs it."""
        if self._password is None:
            raise AuthProviderConfigurationError("the password provider is not configured")
        return self._password

    @property
    def external(self) -> AuthProvider | None:
        """Return the callback provider, if one is configured."""
        return self._external
