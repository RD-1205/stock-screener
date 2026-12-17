"""The JSON API under /api, and the health check.

Two routers:
  router      /healthz. Always on, rate-limited ("api" bucket in
              security.LIMITS).
  price_router what our own pages call (chart.js -> /api/chart, tape.js and
              app.js -> /api/quote). Not mounted in the public demo.
  dev_router  the rest of the JSON API (screen, company, vintages, fields,
              refresh status). No page uses it -- it was built for a future
              frontend and would hand anyone the whole dataset in a few
              hundred requests -- so app.py mounts it only outside production.
"""

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse

import hmac
import os

from screener import health, quotes, refresh, screen, series
from web import security
from web.catalog import run_screen
from web.charts import annual_history
from web.core import get_conn
from web.sitewide import _fresh_cache, data_freshness

router = APIRouter()
price_router = APIRouter()      # /api/chart and /api/quote: Yahoo / Finnhub data, off in the public demo
dev_router = APIRouter()


@dev_router.get("/api/screen")
def api_screen(q: str = Query("", description="e.g. 'roe > 15 and pe < 25'"),
               as_of: str = Query("", description="vintage date, YYYY-MM-DD"),
               order: str = "market_cap",
               dir: str = "desc",
               limit: int = Query(50, ge=1, le=500)):
    conn = get_conn()
    try:
        rows = run_screen(conn, q, as_of, order, dir, limit)
    except screen.QueryError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return {"query": q, "as_of": as_of or None, "count": len(rows),
            "results": [dict(r) for r in rows]}


@dev_router.get("/api/company/{ticker}")
def api_company(ticker: str):
    conn = get_conn()
    row = conn.execute("SELECT * FROM snapshot WHERE ticker = ?",
                       (ticker.upper(),)).fetchone()
    if not row:
        raise HTTPException(404, f"{ticker.upper()} not found")
    return {"snapshot": dict(row),
            "annual": [{"year": y, **h} for y, h in annual_history(conn, row["cik"])]}


@price_router.get("/api/chart/{ticker}")
def api_chart(ticker: str, range: str = series.DEFAULT_RANGE):
    """Price series for the chart island.

    Points are arrays, not objects: [["2024-01-02", 185.64], ...] is about 40%
    smaller than the object form over a few thousand rows, and costs one map()
    on the client. At 10 years of history that's a real saving.

    When Finnhub is configured, the last point is tipped to the delayed quote
    so the chart end matches the company header.

    1D and 5D come from intraday bars (points are ["YYYY-MM-DDTHH:MM", close]).
    If those can't be had, 1D answers 503 -- there is no honest end-of-day
    stand-in for a single day -- while 5D falls back to the last five daily
    closes.
    """
    conn = get_conn()
    if range in series.INTRADAY_RANGES:
        if not conn.execute("SELECT 1 FROM prices WHERE ticker = ? LIMIT 1",
                            (ticker.upper(),)).fetchone():
            raise HTTPException(404, f"No price history for {ticker.upper()}")
        got = series.fetch_intraday(conn, ticker, range)
        if got:
            return {"points": got[0], **got[1]}
        if range == "1d":
            raise HTTPException(503, "Intraday prices are unavailable right now")
    points, meta = series.fetch(conn, ticker, range)
    if not points:
        raise HTTPException(404, f"No price history for {ticker.upper()}")
    quote = quotes.get(conn, [ticker.upper()]).get(ticker.upper())
    points, meta = series.apply_quote(points, meta, quote)
    return {"points": points, **meta}


@dev_router.get("/api/refresh")
def api_refresh():
    """What the startup refresh is doing, or did last, and how fresh the data is.

    In production only the state and freshness are shown: step details carry
    error messages and timings that are nobody's business but the operator's."""
    _fresh_cache["at"] = 0.0                 # reflect a just-finished run immediately
    status = refresh.status()
    if security.PRODUCTION:
        status = {"state": status.get("state"), "finished": status.get("finished")}
    return {"refresh": status, "freshness": data_freshness()}


@price_router.get("/api/quote")
def api_quote(symbols: str = Query("", description="comma-separated tickers")):
    """Quotes for the ticker tape. Delayed or at-close depending on config."""
    syms = [s.strip().upper() for s in symbols.split(",") if s.strip()][:40]
    if not syms:
        return {"label": quotes.label(), "quotes": {}}
    # Only tickers we cover: each unknown symbol would otherwise be one
    # request to the quote provider on our key, for anyone who asks.
    conn = get_conn()
    covered = [s for s in syms if conn.execute(
        "SELECT 1 FROM snapshot WHERE ticker = ? LIMIT 1", (s,)).fetchone()]
    return {
        "label": quotes.label(),
        "quotes": quotes.get(conn, covered),
    }


@dev_router.get("/api/vintages")
def api_vintages():
    return {"vintages": screen.available_vintages(get_conn())}


@dev_router.get("/api/fields")
def api_fields():
    return {"fields": sorted(set(screen.COLUMNS)),
            "operators": sorted(screen.OPERATORS),
            "suffixes": screen.SUFFIXES}


@router.get("/healthz")
def healthz():
    conn = get_conn()
    if security.PRODUCTION:                  # uptime checks need a yes, not our row counts
        conn.execute("SELECT 1").fetchone()
        return {"ok": True}
    return {"ok": True,
            "companies": conn.execute("SELECT COUNT(*) FROM snapshot").fetchone()[0],
            "vintages": len(screen.available_vintages(conn))}


@router.get("/healthz/data", include_in_schema=False)
def healthz_data(request: Request, token: str = ""):
    """Private data-health line for the owner's uptime monitor. Without a
    matching HEALTH_TOKEN (32+ chars) it is the site's ordinary 404 page."""
    want = os.environ.get("HEALTH_TOKEN", "")
    got = request.headers.get("x-health-token") or token or ""
    if len(want) < 32 or not hmac.compare_digest(got.encode(), want.encode()):
        raise HTTPException(404)
    line = health.summary_line(health.evaluate(get_conn()))
    return PlainTextResponse(line, headers={"Cache-Control": "no-store"})
