# ruff: noqa: RUF001
"""Built-in login page for the signed-cookie stub provider.

Mounted only when ``HE_AUTH_PROVIDER=cookie-stub``: a form asks for an
employee number, ``POST`` issues the signed session cookie and redirects
back, imitating a tenant's unified sign-in without any external system.
"""

import html
from http import HTTPStatus
from typing import cast
from urllib.parse import parse_qsl

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from app.api.auth import identity_from
from app.config import Settings
from app.service.identity.auth_provider.base import safe_return_path
from app.service.identity.auth_provider.cookie_stub import CookieStubAuthProvider

router = APIRouter(prefix="/api/auth", tags=["auth"])

_NO_STORE = {"Cache-Control": "no-store"}
_PAGE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="icon" href="data:,">
<title>统一登录 · __BRAND__</title>
<style>
  body { margin:0; min-height:100vh; display:grid; place-items:center; background:#f6f7fb;
         font:14px/1.6 system-ui,-apple-system,"Segoe UI",sans-serif; color:#1f2430; }
  main { width:min(360px,100%); padding:28px 28px 24px; background:#fff;
         border:1px solid #e3e6ee; border-radius:12px;
         box-shadow:0 8px 24px rgba(31,36,48,.06); }
  h1 { margin:0 0 4px; font-size:18px; }
  p  { margin:0 0 18px; color:#6b7280; font-size:12.5px; }
  label { display:block; margin-bottom:6px; font-size:12.5px; color:#374151; }
  input { width:100%; box-sizing:border-box; padding:9px 10px; border:1px solid #cbd2e0;
          border-radius:8px; font:inherit; }
  button { width:100%; margin-top:16px; padding:10px; border:0; border-radius:8px;
           background:#2563eb; color:#fff; font:inherit; font-weight:600; cursor:pointer; }
  .error { margin-top:12px; color:#b91c1c; font-size:12.5px; }
  .note { margin-top:16px; padding-top:12px; border-top:1px solid #eef0f4;
          color:#9ca3af; font-size:11px; }
</style>
</head>
<body>
<main>
  <h1>统一登录</h1>
  <p>输入工号完成登录，登录后将返回来源页面。</p>
  <form method="post" action="/api/auth/stub-login" data-testid="stub-login-form">
    <input type="hidden" name="redirect" value="__REDIRECT__">
    <label for="subject">工号</label>
    <input id="subject" name="subject" autocomplete="username" required autofocus
           data-testid="stub-login-subject">
    __ERROR__
    <button type="submit" data-testid="stub-login-submit">登录</button>
  </form>
  <div class="note">桩登录页：模拟租户统一登录系统签发会话 cookie，仅供部署链验证。</div>
</main>
</body>
</html>
"""
_SUBJECT_ERROR = "工号只能包含字母、数字、. _ @ -，长度不超过 64 个字符"


def _page(settings: Settings, return_path: str, error: str | None = None) -> str:
    """Render the stub page with escaped brand, return path, and optional error text."""
    error_html = ""
    if error:
        escaped = html.escape(error)
        error_html = f'<div class="error" data-testid="stub-login-error">{escaped}</div>'
    return (
        _PAGE.replace("__BRAND__", html.escape(settings.brand_name))
        .replace("__REDIRECT__", html.escape(return_path, quote=True))
        .replace("__ERROR__", error_html)
    )


@router.get(
    "/stub-login",
    response_class=HTMLResponse,
    response_model=None,
    responses={200: {"description": "Stub login form"}},
)
async def stub_login_page(
    request: Request,
    redirect: str | None = None,
) -> HTMLResponse | RedirectResponse:
    """Render the stub login form, or return early when a valid cookie already exists."""
    settings: Settings = request.app.state.settings
    return_path = safe_return_path(redirect)
    provider = cast(CookieStubAuthProvider, identity_from(request).provider)
    if await provider.authenticate_request(request) is not None:
        return RedirectResponse(return_path, status_code=HTTPStatus.FOUND, headers=_NO_STORE)
    page = _page(settings, return_path)
    return HTMLResponse(page, headers=_NO_STORE)


@router.post(
    "/stub-login",
    status_code=HTTPStatus.FOUND,
    response_class=RedirectResponse,
    response_model=None,
    responses={
        302: {"description": "Session cookie issued; back to the return path"},
        400: {"description": "The employee number is unusable"},
    },
)
async def stub_login_submit(request: Request) -> Response:
    """Issue the signed session cookie and redirect back, or re-render with an error."""
    settings: Settings = request.app.state.settings
    body = (await request.body()).decode("utf-8", errors="replace")
    fields = dict(parse_qsl(body, keep_blank_values=True))
    return_path = safe_return_path(fields.get("redirect"))
    provider = cast(CookieStubAuthProvider, identity_from(request).provider)
    subject = provider.normalize_subject(fields.get("subject", ""))
    if subject is None:
        return HTMLResponse(
            _page(settings, return_path, _SUBJECT_ERROR),
            status_code=HTTPStatus.BAD_REQUEST,
            headers=_NO_STORE,
        )
    value, _max_age = provider.issue_cookie(subject)
    response = RedirectResponse(return_path, status_code=HTTPStatus.FOUND)
    provider.set_cookie(response, request, value)
    response.headers.update(_NO_STORE)
    return response


__all__ = ["router"]
