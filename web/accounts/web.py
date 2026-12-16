"""Session cookie, CSRF protection and "who is signed in" for every request.

Cookies (production names carry the __Host- prefix, which browsers only
accept when Secure, Path=/ and no Domain -- so a subdomain can't plant them):
  sid    the session token; HttpOnly, SameSite=Lax, 30 days
  csrf   a random value every form repeats in a hidden field (double submit);
         a cross-site page can't read it, so it can't forge a valid form

Every unsafe request (POST) must carry the csrf field and, when the browser
sends one, an Origin header matching SITE_URL.
"""

import hmac
import os
import secrets
from urllib.parse import urlparse

from fastapi import HTTPException, Request
from markupsafe import Markup, escape
from starlette.concurrency import run_in_threadpool

from .. import security, userdb
from . import service

SID = "__Host-sid" if security.PRODUCTION else "sid"
CSRF = "__Host-csrf" if security.PRODUCTION else "csrf"


def _site_origin():
    u = urlparse(os.environ.get("SITE_URL", "http://127.0.0.1:8000"))
    return f"{u.scheme}://{u.netloc}"


def _load_user(token):
    try:
        with userdb.connection() as conn:
            return service.session_user(conn, token)
    except userdb.Unavailable:
        return None


async def middleware(request: Request, call_next):
    """Attach request.state.user (None when signed out) and make sure the
    browser holds a CSRF cookie before it renders any form."""
    token = request.cookies.get(SID)
    request.state.user = await run_in_threadpool(_load_user, token) if token else None
    request.state.csrf = request.cookies.get(CSRF) or secrets.token_urlsafe(24)
    response = await call_next(request)
    if CSRF not in request.cookies:
        response.set_cookie(CSRF, request.state.csrf, httponly=True, samesite="lax",
                            secure=security.PRODUCTION, path="/")
    if token and request.state.user is None and SID not in response.headers.get("set-cookie", ""):
        response.delete_cookie(SID, path="/")           # expired or signed out elsewhere
    if request.url.path.startswith("/account"):
        response.headers["Cache-Control"] = "no-store"
    elif request.state.user and "cache-control" not in response.headers:
        response.headers["Cache-Control"] = "private, no-cache"   # pages carry this user's forms
    return response


def current_user(request):
    return getattr(request.state, "user", None)


def require_user(request):
    """The signed-in user, or a redirect to sign-in that comes back here."""
    user = current_user(request)
    if user is None:
        raise HTTPException(303, headers={"Location": "/account/login?next=" + _safe_next(
            request.url.path + (("?" + request.url.query) if request.url.query else ""))})
    return user


def check_csrf(request: Request, form):
    """Reject a forged form: wrong or missing token, or posted from another site."""
    origin = request.headers.get("origin")
    if origin and origin != _site_origin() and origin != f"{request.url.scheme}://{request.url.netloc}":
        raise HTTPException(403, "Cross-site form submissions aren't allowed.")
    sent = form.get("csrf") or ""
    cookie = request.cookies.get(CSRF) or ""
    if not cookie or not hmac.compare_digest(sent, cookie):
        raise HTTPException(403, "This form expired. Go back, reload the page and try again.")


def csrf_field(request):
    return Markup(f'<input type="hidden" name="csrf" value="{escape(request.state.csrf)}">')


def sign_in(response, token):
    response.set_cookie(SID, token, max_age=service.SESSION_DAYS * 86400, httponly=True,
                        samesite="lax", secure=security.PRODUCTION, path="/")


def sign_out(response):
    response.delete_cookie(SID, path="/")


def _safe_next(path):
    """Only same-site paths: '/stocks/AAPL' yes; 'https://evil', '//evil',
    '/\\evil' no -- otherwise sign-in becomes an open redirect."""
    if not path or not path.startswith("/") or path.startswith("//") or "\\" in path:
        return "/"
    return path[:500]


safe_next = _safe_next
