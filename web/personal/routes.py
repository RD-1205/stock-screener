"""Watchlist pages under /account/watchlists (so the account middleware's
no-store header applies). Thin: parse, call the service, render, redirect."""

from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool

from screener import browse, demo, latest
from web import security, userdb
from web.accounts import web
from web.core import get_conn, templates
from . import watchlists as svc
from .watchlists import NotFound, WatchlistError

router = APIRouter()


def _db(fn, *args):
    def run():
        with userdb.connection() as conn:
            return fn(conn, *args)
    return run_in_threadpool(run)


def _redirect(path):
    return RedirectResponse(path, status_code=303)


def _back(list_id, **q):
    parts = [f"{k}={quote(str(v))}" for k, v in q.items() if v]
    return f"/account/watchlists?list={list_id}" + ("".join("&" + p for p in parts))


async def _form(request):
    form = await request.form()
    web.check_csrf(request, form)
    return form


def _next(form, fallback):
    nxt = form.get("next") or ""
    return web.safe_next(nxt) if nxt.startswith("/") else fallback


def _id(form, key="list_id"):
    return form.get(key) or ""


def watch_state(request, ticker):
    """For the add-to-watchlist control on a page: None when signed out or the
    user database is down, else {lists, have}. Runs in the page's own thread."""
    user = web.current_user(request)
    if not user:
        return None
    try:
        with userdb.connection() as conn:
            return svc.membership(conn, user["id"], ticker)
    except userdb.Unavailable:
        return None


def _rows(tickers):
    """Fundamentals (and, outside the public demo, price and day change) for
    each ticker, in list order. A ticker we no longer hold keeps its row."""
    if not tickers:
        return []
    conn = get_conn()
    marks = ",".join("?" * len(tickers))
    if demo.PUBLIC_DEMO:
        sql = (f"SELECT s.ticker, s.name, c.sic, s.revenue_ttm, s.net_margin, s.roe, "
               f"s.revenue_cagr_3y FROM snapshot s JOIN companies c USING (cik) "
               f"WHERE s.ticker IN ({marks})")
    else:
        latest.ensure(conn)
        sql = (f"SELECT s.ticker, s.name, c.sic, s.revenue_ttm, s.net_margin, s.roe, "
               f"s.revenue_cagr_3y, s.price, px.change_pct FROM snapshot s "
               f"JOIN companies c USING (cik) LEFT JOIN price_latest px ON px.ticker = s.ticker "
               f"WHERE s.ticker IN ({marks})")
    by = {r["ticker"]: dict(r, sector=browse.sector_of(r["sic"])[0])
          for r in conn.execute(sql, tickers)}
    return [by.get(t, {"ticker": t}) for t in tickers]


def _page_data(conn, user_id, list_id):
    ls = svc.lists(conn, user_id)
    active = svc.get(conn, user_id, list_id) if list_id else ls[0]
    return ls, active, svc.tickers(conn, user_id, active["id"])


@router.get("/account/watchlists", response_class=HTMLResponse)
async def watchlists_page(request: Request, list: str = "", e: str = "", ok: str = ""):
    user = web.require_user(request)
    try:
        ls, active, tickers = await _db(_page_data, user["id"], list)
    except NotFound:
        raise HTTPException(404, "That list doesn't exist.") from None
    except userdb.Unavailable:
        return templates.TemplateResponse(request, "account/message.html", {
            "noindex": True, "heading": "Watchlists are offline",
            "message": "Accounts aren't available right now. The rest of the site works as usual."},
            status_code=503)
    rows = await run_in_threadpool(_rows, tickers)
    return templates.TemplateResponse(request, "personal/watchlists.html", {
        "noindex": True, "lists": ls, "active": active, "rows": rows,
        "error": svc.MESSAGES.get(e, ""), "note": "Saved." if ok else "",
        "show_prices": not security.PUBLIC_DEMO,
        "max_lists": svc.MAX_LISTS, "max_tickers": svc.MAX_TICKERS})


async def _act(fn, *args, back, next_ok=None):
    """Run a write; on a rule violation, go back with a short error code."""
    try:
        await _db(fn, *args)
    except NotFound:
        raise HTTPException(404, "That list doesn't exist.") from None
    except WatchlistError as e:
        return _redirect(back(e.code))
    return _redirect(next_ok or back(""))


@router.post("/account/watchlists/new")
async def create_list(request: Request):
    user = web.require_user(request)
    form = await _form(request)
    try:
        new_id = await _db(svc.create, user["id"], form.get("name", ""))
    except WatchlistError as e:
        return _redirect(f"/account/watchlists?e={e.code}")
    return _redirect(f"/account/watchlists?list={new_id}")


@router.post("/account/watchlists/rename")
async def rename_list(request: Request):
    user = web.require_user(request)
    form = await _form(request)
    lid = _id(form)
    return await _act(svc.rename, user["id"], lid, form.get("name", ""),
                      back=lambda e: _back(lid, e=e, ok="" if e else "1"))


@router.post("/account/watchlists/delete")
async def delete_list(request: Request):
    user = web.require_user(request)
    form = await _form(request)
    lid = _id(form)
    return await _act(svc.delete, user["id"], lid,
                      back=lambda e: _back(lid, e=e) if e else "/account/watchlists",
                      next_ok="/account/watchlists")


@router.post("/account/watchlists/add")
async def add_ticker(request: Request):
    """Add a ticker to the chosen list (or the first one) -- from the list page
    or the star on a company page, which sends `next` to come back."""
    user = web.require_user(request)
    form = await _form(request)
    lid = _id(form) or await _db(svc.first_list_id, user["id"])
    try:
        await _db(svc.add, user["id"], lid, form.get("ticker", ""))
    except NotFound:
        raise HTTPException(404, "That list doesn't exist.") from None
    except WatchlistError as e:
        return _redirect(_next(form, _back(lid, e=e.code)))
    return _redirect(_next(form, _back(lid)))


@router.post("/account/watchlists/remove")
async def remove_ticker(request: Request):
    user = web.require_user(request)
    form = await _form(request)
    lid = _id(form)
    try:
        await _db(svc.remove, user["id"], lid, form.get("ticker", ""))
    except NotFound:
        raise HTTPException(404, "That list doesn't exist.") from None
    return _redirect(_next(form, _back(lid)))
