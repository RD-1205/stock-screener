"""
FastAPI + HTMX web app.

One process, no build step, no CORS. Every page is server-rendered HTML; the
interactive bits (running a screen, sorting, switching vintage) swap an HTML
fragment in via HTMX rather than shipping a client-side app.

The JSON API under /api is the same data through the same code paths. Only
the endpoints our own pages call (/api/chart, /api/quote) are mounted in
production; the rest (web/routes/api.py dev_router) exist locally only.

This file is only the wiring: the app, its startup, middleware, static
files and error pages. Routes live in web/routes/ (one module per area),
shared helpers in web/core.py, formatting.py, sitewide.py, catalog.py,
charts.py and blocks.py.

Run:  python -m screener.cli serve
      uvicorn web.app:app --reload
Docs: http://127.0.0.1:8000/api/docs (not in production)
"""

import contextlib
import os
import sys
import threading

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from screener import markets, refresh                         # noqa: E402
from web import security                                      # noqa: E402
from web.core import HERE, templates                          # noqa: E402
# Imported for what they register with the template engine (filters and
# layout globals) as much as for their names.
from web import formatting, sitewide                          # noqa: E402,F401
from web.routes import api, home, markets as markets_pages, media, news, screener, site, stocks  # noqa: E402
from web import userdb                                        # noqa: E402
from web.accounts import routes as account_routes, web as account_web  # noqa: E402
from web.personal import routes as personal_routes  # noqa: E402

security.redact_access_log()

templates.env.globals.update(current_user=account_web.current_user,
                             csrf_field=account_web.csrf_field,
                             watch_state=personal_routes.watch_state,
                             accounts_on=userdb.configured())


@contextlib.asynccontextmanager
async def lifespan(_app):
    """Bring everything up to date every time the platform starts: latest
    prices, the market-mood gauge, any SEC filings we haven't ingested, and
    the metrics derived from all of it (see screener/refresh.py for the
    steps and their order).

    Runs in a background thread so the site is up immediately; until a step
    lands, pages show the last stored figures, and the footer says an update
    is in progress. SCREENER_AUTO_REFRESH=0 turns it off (offline work).
    Nothing in the refresh can stop the site from starting."""
    _app.state.refresh_thread = None
    for problem in security.config_problems():
        print(f"WARNING (production config): {problem}")
    if userdb.configured():
        try:
            userdb.migrate()
        except Exception as e:                                # noqa: BLE001
            print(f"WARNING: user database not ready, accounts are offline: {type(e).__name__}")
    # In production the data jobs run in a separate worker; the web process
    # only serves pages. Locally it keeps refreshing on start, as before.
    if os.environ.get("SCREENER_AUTO_REFRESH", "0" if security.PRODUCTION else "1") != "0":
        _app.state.refresh_thread = threading.Thread(
            target=refresh.run, name="refresh", daemon=True,
            kwargs=dict(db_path=os.environ.get("SCREENER_DB", "screener.db"),
                        ua=os.environ.get("SEC_USER_AGENT"), log=print))
        _app.state.refresh_thread.start()
        if not security.PUBLIC_DEMO:         # no Yahoo calls in the public demo
            markets.refresh_quotes_async()   # index strip has numbers by the first visit
    yield


app = FastAPI(
    title="us-screener",
    description="US equity fundamentals screener on free SEC EDGAR XBRL data.",
    # The interactive API docs map every endpoint; off on the public site.
    docs_url=None if security.PRODUCTION else "/api/docs",
    openapi_url=None if security.PRODUCTION else "/api/openapi.json",
    redoc_url=None,
    lifespan=lifespan,
)

# Registered before `harden`, so it runs inside it: a rate-limited request is
# refused before it costs a session lookup.
app.middleware("http")(account_web.middleware)


@app.middleware("http")
async def harden(request: Request, call_next):
    """Per-client rate limits, a CSP nonce for the one inline script, and
    security headers on every response."""
    if security.RATE_LIMIT:
        ok, retry, bucket = security.limiter.hit(request.url.path, security.client_ip(request))
        if not ok:
            msg = ("Too many requests -- please slow down and try again shortly."
                   if bucket != "export" else
                   "Export limit reached: 10 CSV downloads per 10 minutes.")
            return PlainTextResponse(msg, status_code=429, headers={
                "Retry-After": str(retry), **security.security_headers(security.new_nonce())})
    request.state.csp_nonce = security.new_nonce()
    response = await call_next(request)
    for k, v in security.security_headers(request.state.csp_nonce).items():
        response.headers.setdefault(k, v)
    return response


class RevalidatingStaticFiles(StaticFiles):
    """Force a conditional GET on every static-asset request.

    Plain StaticFiles sends Last-Modified/ETag but no Cache-Control, which
    leaves the browser to guess a freshness window (RFC 7234's "heuristic
    caching" -- roughly 10% of the file's age). That guess can span minutes
    to hours, so a JS/CSS edit can silently keep serving the pre-edit file
    to an already-open tab with no error, no cache-bust needed to explain
    it. `no-cache` still lets the browser cache the body, it just always
    revalidates first -- a cheap 304 when unchanged, so this costs a round
    trip, not a re-download.
    """
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if b"v=" in scope.get("query_string", b""):
            # Templates add ?v=<mtime>: the URL changes whenever the file
            # does, so a versioned URL can be cached for good.
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-cache"
        return response


app.mount("/static", RevalidatingStaticFiles(directory=os.path.join(HERE, "static")), name="static")


# --------------------------------------------------------------- error pages

@app.exception_handler(404)
async def not_found(request: Request, exc):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"error": "not found"}, status_code=404)
    return templates.TemplateResponse(request, "pages/error.html", {
        "code": 404,
        "heading": "We couldn't find that page",
        "message": "The link may be wrong, or the company may not be in our "
                   "universe yet. Try a search.",
        "noindex": True,
    }, status_code=404)


@app.exception_handler(403)
async def forbidden(request: Request, exc):
    detail = getattr(exc, "detail", None) or "You can't do that."
    return templates.TemplateResponse(request, "pages/error.html", {
        "code": 403, "heading": "That didn't go through", "message": detail, "noindex": True,
    }, status_code=403)


@app.exception_handler(RequestValidationError)
async def bad_request(request: Request, exc):
    """A malformed query parameter (?page=abc). FastAPI's default answer is
    JSON naming every parameter and its type; outside /api that is an ugly
    page for a person and a map of our inputs for a scraper."""
    if request.url.path.startswith("/api/"):
        return JSONResponse({"error": "bad request"}, status_code=400)
    return templates.TemplateResponse(request, "pages/error.html", {
        "code": 400,
        "heading": "That link doesn't look right",
        "message": "Part of the address isn't something we understand. "
                   "Try going back, or start from the home page.",
        "noindex": True,
    }, status_code=400)


@app.exception_handler(500)
async def server_error(request: Request, exc):
    """Deliberately does not touch the database -- an error page that queries
    the DB fails exactly when the DB is what broke."""
    return HTMLResponse(
        "<!doctype html><meta charset=utf-8><title>Something went wrong</title>"
        "<style>body{background:#0c0b09;color:#efe9de;font-family:system-ui;"
        "display:grid;place-items:center;height:100vh;margin:0;text-align:center}"
        "a{color:#e0a83c}</style>"
        "<div><h1>Something went wrong</h1>"
        "<p>We've been notified. Try again in a moment.</p>"
        "<p><a href='/'>Back to the home page</a></p></div>",
        status_code=500,
    )


# ------------------------------------------------------------------ routes
# Order matters only for the last one: `site` ends with the one-segment
# /{slug} catch-all, which would swallow /healthz, /robots.txt and friends
# if it were matched earlier.

# Routes that only serve Yahoo / Finnhub data are not mounted at all in the
# public demo, so they answer with the normal 404 page: whole modules for
# news, images and the index pages; the landing page's partials and
# /api/chart + /api/quote as separate routers.
PRICE_MODULES = (media, news, markets_pages)

for module in (media, home, news, markets_pages, screener, stocks, api, account_routes, personal_routes, site):
    if module is site and not security.PRODUCTION:
        app.include_router(api.dev_router)      # JSON API no page uses: local only
    if not (security.PUBLIC_DEMO and module in PRICE_MODULES):
        app.include_router(module.router)
    if module is home and not security.PUBLIC_DEMO:
        app.include_router(home.partials)
    if module is api and not security.PUBLIC_DEMO:
        app.include_router(api.price_router)
