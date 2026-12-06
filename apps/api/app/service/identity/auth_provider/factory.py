"""Provider registry and startup selection for authentication providers."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, ClassVar

from app.config import AuthProviderName
from app.service.identity.auth_provider.base import BaseAuthProvider
from app.service.identity.providers import AuthProviderConfigurationError

if TYPE_CHECKING:
    from app.config import Settings
    from app.db.crud.users import UserRepository

PROVIDER_ENV = "HE_AUTH_PROVIDER"


class AuthProviderFactory:
    """Select one authentication provider from deployment configuration."""

    _registry: ClassVar[dict[str, type[BaseAuthProvider]]] = {}

    @classmethod
    def register(cls, provider_cls: type[BaseAuthProvider]) -> type[BaseAuthProvider]:
        """Register one subclass and reject an empty or duplicate provider key."""
        provider = provider_cls.name.value.strip().lower()
        if not provider:
            raise RuntimeError("auth provider name must not be empty")
        if provider in cls._registry:
            raise RuntimeError(f"duplicate auth provider: {provider}")
        cls._registry[provider] = provider_cls
        return provider_cls

    @classmethod
    def provider_key(cls, settings: Settings) -> str:
        """Return the normalized configured provider key."""
        return settings.auth_provider.value.strip().lower()

    @classmethod
    def from_settings(cls, settings: Settings, users: UserRepository) -> BaseAuthProvider:
        """Build the configured provider once at composition time.

        An unregistered value fails startup instead of silently falling back to
        password authentication, so a deployment typo cannot masquerade as a
        working deployment.
        """
        provider = cls.provider_key(settings)
        implementation = cls._registry.get(provider)
        if implementation is None:
            known = ", ".join(sorted(cls._registry)) or "none"
            raise AuthProviderConfigurationError(
                f"{PROVIDER_ENV}={AuthProviderName(provider).value} is reserved and not "
                f"implemented; available providers: {known}",
            )
        return implementation.from_settings(settings, users)

    @classmethod
    def registered(cls) -> Mapping[str, type[BaseAuthProvider]]:
        """Return a read-only view of the registry for diagnostics."""
        return dict(cls._registry)


__all__ = ["PROVIDER_ENV", "AuthProviderFactory"]
