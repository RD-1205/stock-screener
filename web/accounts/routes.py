"""Account pages: sign up, sign in/out, email links, password reset, Google,
and the account settings page. Thin by design: parse, call service, render."""

import json
import os

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from ..core import templates
from .. import userdb
from . import google, mail, service, web
from .service import AccountError

router = APIRouter()


def _page(request, name, status=200, **ctx):
    return templates.TemplateResponse(request, f"account/{name}.html", {
        "noindex": True, "google_on": google.configured(), **ctx}, status_code=status)


def _unavailable(request):
    return _page(request, "message", 503, heading="Accounts are offline",
                 message="Sign-in isn't available right now. The rest of the site works as usual.")


def _db(fn, *args):
    """Run a service call in one transaction, off the event loop."""
    def run():
        with userdb.connection() as conn:
            return fn(conn, *args)
    return run_in_threadpool(run)


def _site(request):
    """Public origin for links in emails and the Google redirect. Production
    must set SITE_URL (a Host header can be forged, and these links go out in
    email); locally the address you're browsing on is used."""
    return (os.environ.get("SITE_URL") or str(request.base_url)).rstrip("/")


def _link(request, path, token):
    return f"{_site(request)}{path}?token={token}"


def _redirect(path):
    return RedirectResponse(path, status_code=303)


async def _form(request):
    form = await request.form()
    web.check_csrf(request, form)
    return form


def _signed_in(path, token):
    resp = _redirect(web.safe_next(path))
    web.sign_in(resp, token)
    return resp


# ------------------------------------------------------------------ sign up

@router.get("/account/signup", response_class=HTMLResponse)
def signup_page(request: Request):
    if web.current_user(request):
        return _redirect("/account")
    return _page(request, "signup")


@router.post("/account/signup", response_class=HTMLResponse)
async def signup(request: Request):
    form = await _form(request)
    email, password = form.get("email", ""), form.get("password", "")

    def run(conn):
        user, created = service.register(conn, email, password)
        if created:
            return ("verify", user["email"], service.issue_token(conn, user["id"], "verify"))
        return ("exists", user["email"], None)
    try:
        kind, to, token = await _db(run)
    except AccountError as e:
        return _page(request, "signup", 400, error=str(e), email=email)
    except userdb.Unavailable:
        return _unavailable(request)
    if kind == "verify":
        mail.verify_email(to, _link(request, "/account/verify", token))
    else:
        mail.already_registered(to, f"{_site(request)}/account/login", f"{_site(request)}/account/forgot")
    # Same page either way: sign-up never says whether an email has an account.
    return _page(request, "message", heading="Check your email",
                 message=f"We sent a link to {email.strip()}. Open it to confirm your address "
                         "and finish signing up.")


# ------------------------------------------------------------------ email confirmation

@router.get("/account/verify", response_class=HTMLResponse)
def verify_page(request: Request, token: str = ""):
    # A button, not an automatic confirm: mail scanners open links, and must
    # not use up the token before the person clicks.
    return _page(request, "confirm", token=token, action="/account/verify",
                 heading="Confirm your email", button="Confirm my email")


@router.post("/account/verify")
async def verify(request: Request):
    form = await _form(request)

    def run(conn):
        uid = service.consume_token(conn, form.get("token", ""), "verify")
        if uid is None:
            return None
        service.mark_verified(conn, uid)
        return service.create_session(conn, uid, request.headers.get("user-agent", ""))
    try:
        token = await _db(run)
    except userdb.Unavailable:
        return _unavailable(request)
    if not token:
        return _page(request, "message", 400, heading="That link has expired",
                     message="Confirmation links work once and last 24 hours. Sign in and we'll "
                             "send you a new one.")
    return _signed_in("/account?welcome=1", token)


# ------------------------------------------------------------------ sign in / out

@router.get("/account/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = "/"):
    if web.current_user(request):
        return _redirect(web.safe_next(next))
    return _page(request, "login", next=web.safe_next(next))


@router.post("/account/login", response_class=HTMLResponse)
async def login(request: Request):
    form = await _form(request)
    email, nxt = form.get("email", ""), web.safe_next(form.get("next", "/"))

    def run(conn):
        user, problem = service.authenticate(conn, email, form.get("password", ""))
        if problem:
            return ("error", problem, None)
        if user["email_verified_at"] is None:
            return ("unverified", user["email"], service.issue_token(conn, user["id"], "verify"))
        return ("ok", None, service.create_session(conn, user["id"],
                                                   request.headers.get("user-agent", "")))
    try:
        kind, to, token = await _db(run)
    except userdb.Unavailable:
        return _unavailable(request)
    if kind == "error":
        return _page(request, "login", 400, error=to, email=email, next=nxt)
    if kind == "unverified":
        mail.verify_email(to, _link(request, "/account/verify", token))
        return _page(request, "message", heading="Confirm your email first",
                     message=f"We sent a new confirmation link to {to}.")
    return _signed_in(nxt, token)


@router.post("/account/logout")
async def logout(request: Request):
    await _form(request)
    token = request.cookies.get(web.SID)
    try:
        await _db(service.end_session, token)
    except userdb.Unavailable:
        pass
    resp = _redirect("/")
    web.sign_out(resp)
    return resp


# ------------------------------------------------------------------ password reset

@router.get("/account/forgot", response_class=HTMLResponse)
def forgot_page(request: Request):
    return _page(request, "forgot")


@router.post("/account/forgot", response_class=HTMLResponse)
async def forgot(request: Request):
    form = await _form(request)
    email = form.get("email", "")

    def run(conn):
        try:
            user = service.find_by_email(conn, service.clean_email(email))
        except AccountError:
            return None
        if not user:
            return None
        return user["email"], service.issue_token(conn, user["id"], "reset")
    try:
        found = await _db(run)
    except userdb.Unavailable:
        return _unavailable(request)
    if found:
        mail.reset_password(found[0], _link(request, "/account/reset", found[1]))
    return _page(request, "message", heading="Check your email",
                 message="If an account uses that address, we've sent it a link to choose a "
                         "new password. It works for one hour.")


@router.get("/account/reset", response_class=HTMLResponse)
def reset_page(request: Request, token: str = ""):
    return _page(request, "reset", token=token)


@router.post("/account/reset", response_class=HTMLResponse)
async def reset(request: Request):
    form = await _form(request)
    password = form.get("password", "")

    def run(conn):
        uid = service.consume_token(conn, form.get("token", ""), "reset")
        if uid is None:
            return None
        # Validate before the token counts as used: roll back on a weak password.
        try:
            service.set_password(conn, uid, password)
        except AccountError:
            raise
        service.mark_verified(conn, uid)              # they proved they read the inbox
        service.end_all_sessions(conn, uid)           # anyone signed in with the old one is out
        return service.create_session(conn, uid, request.headers.get("user-agent", ""))
    try:
        token = await _db(run)
    except AccountError as e:
        return _page(request, "reset", 400, token=form.get("token", ""), error=str(e))
    except userdb.Unavailable:
        return _unavailable(request)
    if not token:
        return _page(request, "message", 400, heading="That link has expired",
                     message="Reset links work once and last an hour. Ask for a new one.")
    return _signed_in("/account?reset=1", token)


# ------------------------------------------------------------------ Google

@router.get("/account/google")
def google_start(request: Request, next: str = "/"):
    if not google.configured():
        return _redirect("/account/login")
    url, flow = google.start(_site(request), web.safe_next(next))
    resp = RedirectResponse(url, status_code=303)
    resp.set_cookie(google.FLOW_COOKIE, flow, max_age=google.FLOW_TTL, httponly=True,
                    samesite="lax", secure=web.security.PRODUCTION, path="/account/google")
    return resp


@router.get("/account/google/callback", response_class=HTMLResponse)
async def google_callback(request: Request, state: str = "", code: str = "", error: str = ""):
    if error:
        return _redirect("/account/login")
    try:
        info = await run_in_threadpool(google.finish, _site(request),
                                       request.cookies.get(google.FLOW_COOKIE), state, code)

        def run(conn):
            user = service.google_user(conn, info["sub"], info["email"], info["email_verified"],
                                       info["name"])
            conn.execute("UPDATE users SET last_login_at = now() WHERE id = %s", (user["id"],))
            return service.create_session(conn, user["id"], request.headers.get("user-agent", ""))
        token = await _db(run)
    except (google.GoogleError, AccountError) as e:
        return _page(request, "message", 400, heading="Google sign-in didn't work", message=str(e))
    except userdb.Unavailable:
        return _unavailable(request)
    resp = _signed_in(info["next"], token)
    resp.delete_cookie(google.FLOW_COOKIE, path="/account/google")
    return resp


# ------------------------------------------------------------------ account settings

@router.get("/account", response_class=HTMLResponse)
def account_page(request: Request, welcome: int = 0, reset: int = 0, done: str = ""):
    user = web.require_user(request)
    note = ("You're signed in. Welcome!" if welcome else
            "Password changed. You've been signed out everywhere else." if reset else
            {"password": "Password updated.", "others": "Signed out of every other device."}.get(done, ""))
    return _page(request, "settings", me=service.public(user), note=note)


@router.post("/account/password", response_class=HTMLResponse)
async def change_password(request: Request):
    user = web.require_user(request)
    form = await _form(request)
    keep = request.cookies.get(web.SID)

    def run(conn):
        service.change_password(conn, user["id"], form.get("current", ""), form.get("password", ""))
        service.end_all_sessions(conn, user["id"], keep_token=keep)
    try:
        await _db(run)
    except AccountError as e:
        return _page(request, "settings", 400, me=service.public(user), error=str(e))
    return _redirect("/account?done=password")


@router.post("/account/logout-others")
async def logout_others(request: Request):
    user = web.require_user(request)
    await _form(request)
    await _db(service.end_all_sessions, user["id"], request.cookies.get(web.SID))
    return _redirect("/account?done=others")


@router.get("/account/export.json")
async def export(request: Request):
    user = web.require_user(request)
    data = await _db(service.export, user["id"])
    return Response(json.dumps(data, indent=2), media_type="application/json", headers={
        "Content-Disposition": 'attachment; filename="us-screener-my-data.json"'})


@router.post("/account/delete", response_class=HTMLResponse)
async def delete(request: Request):
    user = web.require_user(request)
    form = await _form(request)
    if (form.get("confirm") or "").strip().lower() != "delete":
        return _page(request, "settings", 400, me=service.public(user),
                     error='Type "delete" to confirm deleting your account.')
    await _db(service.delete_user, user["id"])
    resp = _redirect("/?deleted=1")
    web.sign_out(resp)
    return resp
