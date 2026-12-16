"""What every page's layout shows: navigation, logos, the ticker tape, the
footer and how fresh the data is. Registered as template globals, and cached
because they render on every request."""

import os
import time
from datetime import date
from urllib.parse import quote_plus

from screener import companyinfo, demo, quotes, refresh, sentiment
from web import security
from web.core import SITE_NAME, SITE_URL, get_conn, templates


NAV = [
    ("/screener", "Screener"),
    ("/news", "News"),
    ("/stocks", "Stocks"),
    ("/lists", "Lists"),
]
if security.PUBLIC_DEMO:                    # News is Finnhub's feed
    NAV = [n for n in NAV if n[0] != "/news"]
if not security.PRODUCTION:                 # the operator's work queue; /data is the public view
    NAV.append(("/coverage", "Coverage"))


_logo_cache = {"at": 0.0, "map": {}}


def logo_url(ticker):
    """Cached logo URL for a ticker, or None. One query every five minutes
    loads them all (~1k short rows), so list pages that show dozens of
    companies never query, let alone call an API, per logo."""
    if security.PUBLIC_DEMO:                            # logos come from Finnhub
        return None
    now = time.monotonic()
    if now - _logo_cache["at"] > 300:
        try:
            conn = get_conn()
            tickers = [r[0] for r in conn.execute("SELECT ticker FROM snapshot WHERE ticker IS NOT NULL")]
            _logo_cache["map"] = companyinfo.logos(conn, tickers)
        except Exception:                               # noqa: BLE001
            pass
        _logo_cache["at"] = now
    t = (ticker or "").upper()
    return f"/logo/{quote_plus(t)}" if t in _logo_cache["map"] else None


templates.env.globals["logo_url"] = logo_url
templates.env.globals["zone_description"] = sentiment.zone_description


# ---- template globals -----------------------------------------------------
# Static values go straight in. `footer_tickers` is a callable so it can be
# cached -- the footer renders on every page and a per-request query for a list
# that changes nightly would be wasteful.

_ticker_cache = {"at": 0.0, "value": []}
FOOTER_TICKER_TTL = 300


def footer_tickers(limit=12):
    now = time.monotonic()
    if now - _ticker_cache["at"] < FOOTER_TICKER_TTL and _ticker_cache["value"]:
        return _ticker_cache["value"]
    try:
        rows = get_conn().execute(
            f"SELECT ticker FROM snapshot WHERE ticker IS NOT NULL "
            f"AND {demo.SIZE_COLUMN} IS NOT NULL ORDER BY {demo.SIZE_COLUMN} DESC LIMIT ?", (limit,)
        ).fetchall()
        value = [r[0] for r in rows]
    except Exception:                                   # noqa: BLE001
        value = []                                      # DB not initialised yet
    _ticker_cache.update(at=now, value=value)
    return value


_tape_cache = {"at": 0.0, "value": []}
TAPE_TTL = 30
TAPE_SIZE = 14


def tape_items():
    """Symbols + quotes for the belt under the header.

    Server-rendered so the strip is populated on first paint and works with
    JavaScript off. tape.js then swaps in the user's watchlist if they have
    one and refreshes prices in place.

    Cached because this renders on EVERY page -- an uncached quote lookup in
    the layout would put a provider round-trip on the critical path of the
    whole site.
    """
    if security.PUBLIC_DEMO:                            # no quotes in the demo
        return []
    now = time.monotonic()
    if now - _tape_cache["at"] < TAPE_TTL and _tape_cache["value"]:
        return _tape_cache["value"]

    items = []
    try:
        conn = get_conn()
        syms = [r[0] for r in conn.execute(
            "SELECT ticker FROM snapshot WHERE ticker IS NOT NULL "
            "AND market_cap IS NOT NULL ORDER BY market_cap DESC LIMIT ?",
            (TAPE_SIZE,))]
        quoted = quotes.get(conn, syms)
        for s in syms:
            q = quoted.get(s)
            if q:
                items.append({"ticker": s, "price": q["price"],
                              "change_pct": q.get("change_pct"), "ts": q.get("ts")})
    except Exception:                                   # noqa: BLE001
        items = []                                      # never break the layout

    _tape_cache.update(at=now, value=items)
    return items


_fresh_cache = {"at": 0.0, "value": None}
FRESHNESS_TTL = 30


def data_freshness():
    """How current the data on screen is, for the footer and /api/refresh.

    Prices are read for one large, always-priced ticker rather than
    MAX(date) over the whole table, which is millions of rows.
    """
    now = time.monotonic()
    cached = _fresh_cache["value"]
    run = refresh.status()
    if cached and now - _fresh_cache["at"] < FRESHNESS_TTL:
        return {**cached, "running": run["state"] == "running", "step": run["step"]}

    value = {"prices_through": None, "filings_checked": None}
    try:
        if security.PUBLIC_DEMO:
            raise LookupError                               # no price dates to show
        conn = get_conn()
        row = conn.execute(
            "SELECT MAX(p.date) FROM prices p WHERE p.ticker = "
            "(SELECT ticker FROM snapshot WHERE ticker IS NOT NULL "
            "ORDER BY market_cap DESC LIMIT 1)").fetchone()
        value["prices_through"] = row[0] if row else None
    except Exception:                                       # noqa: BLE001
        pass
    try:
        row = get_conn().execute("SELECT MAX(checked_at) FROM filing_check").fetchone()
        value["filings_checked"] = row[0] if row else None
    except Exception:                                       # table not created yet
        pass
    _fresh_cache.update(at=now, value=value)
    return {**value, "running": run["state"] == "running", "step": run["step"]}


templates.env.globals.update(
    site_name=SITE_NAME,
    site_url=SITE_URL,
    production=security.PRODUCTION,
    public_demo=security.PUBLIC_DEMO,
    demo_note=demo.NOTE,
    demo_url=demo.DEMO_URL,
    # optional: the footer shows Contact only when this is set
    contact_email=os.environ.get("CONTACT_EMAIL") or None,
    nav_items=NAV,
    data_freshness=data_freshness,
    footer_tickers=footer_tickers,
    tape_items=tape_items,
    tape_label=quotes.label,
    year=date.today().year,
)
