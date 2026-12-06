"""Public runtime configuration route."""

from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

router = APIRouter(prefix="/api", tags=["app-config"])

AuthMode = Literal["password", "cookie"]
"""``password`` keeps the local login form; ``cookie`` redirects to a unified login."""


class AppConfigBrand(BaseModel):
    """Deployment brand name and subtitle exposed to every visitor."""

    model_config = ConfigDict(extra="forbid")

    name: str
    subtitle: str


class AppConfigResponse(BaseModel):
    """Public runtime configuration shared by the login page and the shell."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        extra="forbid",
    )

    brand: AppConfigBrand
    auth_mode: AuthMode = "password"


@router.get("/app-config")
async def app_config(request: Request) -> AppConfigResponse:
    """Report the brand and sign-in mode resolved from the API environment at startup."""
    settings = request.app.state.settings
    return AppConfigResponse(
        brand=AppConfigBrand(
            name=settings.brand_name,
            subtitle=settings.brand_subtitle,
        ),
        auth_mode="cookie" if settings.uses_browser_login else "password",
    )
