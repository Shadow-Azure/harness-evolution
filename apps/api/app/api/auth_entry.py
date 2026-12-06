"""Browser redirect entry that sends an unauthenticated user to the provider's login.

The web application navigates here with an app-relative ``redirect`` path;
the provider composes the real target (an external login URL or a built-in
page) so the client never needs to know the login system's address format.
"""

from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import RedirectResponse

from app.api.auth import identity_from
from app.errors import AppError, ErrorCode, ErrorResponse
from app.service.identity.auth_provider.base import safe_return_path

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get(
    "/login",
    status_code=HTTPStatus.FOUND,
    response_class=RedirectResponse,
    responses={
        302: {"description": "Redirect to the deployment's login page"},
        404: {"model": ErrorResponse, "description": "No browser login entry is configured"},
    },
)
async def login_entry(
    request: Request,
    redirect: Annotated[str | None, Query()] = None,
) -> RedirectResponse:
    """Redirect the browser to the configured login page with a sanitized return path."""
    provider = identity_from(request).provider
    target = provider.login_entry(safe_return_path(redirect))
    if target is None:
        raise AppError(
            status_code=HTTPStatus.NOT_FOUND,
            code=ErrorCode.NOT_FOUND,
            message="no browser login entry is configured for this deployment",
        )
    return RedirectResponse(
        url=target,
        status_code=HTTPStatus.FOUND,
        headers={"Cache-Control": "no-store"},
    )


__all__ = ["login_entry", "router"]
