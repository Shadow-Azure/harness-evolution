"""Fail-closed authentication boundary delegated to the configured provider."""

import re
from http import HTTPStatus

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.errors import AppError, ErrorCode, error_response
from app.service.identity.auth_provider import BaseAuthProvider

_PUBLIC_API_PATHS = {
    "/api/health",
    "/api/app-config",
    "/api/auth/login",
    "/api/auth/refresh",
    "/api/auth/callback",
    "/api/events",
}
_DOC_PATHS = {"/api/docs", "/api/openapi.json"}
_MCP_ALLOWED_PATHS = {
    "/api/auth/change-password",
    "/api/auth/logout",
    "/api/auth/me",
    "/api/auth/session",
}
_ADMIN_EXACT_ROUTES = {("POST", "/api/workspaces")}
_ADMIN_ROUTE_RULES = (
    (frozenset({"GET", "POST"}), "/api/users"),
    (frozenset({"POST"}), "/api/acquisition/sync"),
    (frozenset({"POST"}), "/api/acquisition/replay"),
    (frozenset({"POST"}), "/api/acquisition/pull"),
    (frozenset({"POST"}), "/api/acquisition/backfill-locators"),
    (frozenset({"POST", "PUT", "DELETE"}), "/api/evolution/targets"),
)
_CREDENTIAL_INGEST_ROUTE = re.compile(r"^/api/workspaces/[^/]+/bad-cases$")
"""The only route that authenticates with a workspace ingest credential."""


def _requires_admin(method: str, path: str) -> bool:
    """Return whether this method/path pair requires the administrator role."""
    if (method, path) in _ADMIN_EXACT_ROUTES:
        return True
    return any(
        method in methods and (path == prefix or path.startswith(f"{prefix}/"))
        for methods, prefix in _ADMIN_ROUTE_RULES
    )


def _is_credential_route(method: str, path: str) -> bool:
    """Return whether this method/path pair resolves its own credential.

    Exactly one POST route is exempt from access-token decoding. The match is
    anchored, so trailing slashes, extra segments, and other methods stay on the
    JWT path and a leaked workspace credential cannot authenticate anywhere else.
    """
    return method == "POST" and _CREDENTIAL_INGEST_ROUTE.match(path) is not None


class AuthMiddleware(BaseHTTPMiddleware):
    """Delegate every non-public request to the configured authentication provider.

    The provider decides what a credential is (bearer token, cookie, ...);
    this boundary keeps only the public path list, the administrator routing
    rules, and the unauthenticated-versus-forbidden split: ``None`` answers
    401 and may redirect a browser, an ``AppError`` answers as is and never
    redirects.
    """

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        """Reject unauthenticated, expired, and password-change-blocked requests."""
        path = request.url.path
        settings = request.app.state.settings
        provider: BaseAuthProvider = request.app.state.identity.provider
        public_paths = (
            _PUBLIC_API_PATHS
            | provider.public_paths
            | (_DOC_PATHS if settings.docs_enabled else set())
        )
        if path in public_paths or (path.startswith("/api/") and path in _DOC_PATHS):
            return await call_next(request)
        if not path.startswith("/api/"):
            return await call_next(request)
        if _is_credential_route(request.method, path):
            return await call_next(request)

        try:
            principal = await provider.authenticate_request(request)
        except AppError as exc:
            return error_response(
                status_code=exc.status_code,
                code=exc.code,
                message=exc.message,
                details=exc.details,
            )
        if principal is None:
            response = self._unauthorized()
            provider.decorate_unauthenticated(request, response)
            return response

        if principal.must_change_password and path not in _MCP_ALLOWED_PATHS:
            return error_response(
                status_code=HTTPStatus.FORBIDDEN,
                code=ErrorCode.MUST_CHANGE_PASSWORD,
                message="password change is required",
            )
        if principal.role != "admin" and _requires_admin(request.method, path):
            return error_response(
                status_code=HTTPStatus.FORBIDDEN,
                code=ErrorCode.FORBIDDEN,
                message="administrator role is required",
            )
        request.state.principal = principal
        return await call_next(request)

    @staticmethod
    def _unauthorized() -> Response:
        """Return the stable missing-or-invalid credential response."""
        return error_response(
            status_code=HTTPStatus.UNAUTHORIZED,
            code=ErrorCode.AUTH_REQUIRED,
            message="authentication is required",
        )
