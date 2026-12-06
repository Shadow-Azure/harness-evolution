"""Authentication-provider extension point with package-time provider discovery."""

from __future__ import annotations

import importlib
import pkgutil

from app.service.identity.auth_provider.base import BaseAuthProvider
from app.service.identity.auth_provider.cookie_stub import CookieStubAuthProvider
from app.service.identity.auth_provider.factory import PROVIDER_ENV, AuthProviderFactory
from app.service.identity.auth_provider.password import PasswordAuthProvider

_INFRASTRUCTURE_MODULES = frozenset({"base", "factory"})


def _discover_providers() -> None:
    """Import every sibling provider module so registration needs no factory edit."""
    for module in pkgutil.iter_modules(__path__):
        if module.name in _INFRASTRUCTURE_MODULES or module.name.startswith("_"):
            continue
        importlib.import_module(f"{__name__}.{module.name}")


_discover_providers()

__all__ = [
    "PROVIDER_ENV",
    "AuthProviderFactory",
    "BaseAuthProvider",
    "CookieStubAuthProvider",
    "PasswordAuthProvider",
]
