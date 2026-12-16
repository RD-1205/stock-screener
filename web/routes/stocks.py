"""Browsing companies, and the company page with its lazily loaded panels."""

import time
from urllib.parse import quote_plus

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from screener import analysis, browse, companypage, markets, quotes, segments
from web import security
from web.charts import annual_history, bar_chart
from web.core import get_conn, templates

router = APIRouter()


@router.get("/company/{ticker}")
def company_legacy(ticker: str):
    """Permanent redirect to the new URL shape.

    /stocks/{ticker} matches how people search and how competitors rank, so
    it's worth the rename -- but the old path has to keep working forever, or
    any link that already exists breaks.
    """
    return RedirectResponse(f"/stocks/{ticker.upper()}", status_code=301)


@router.get("/stocks", response_class=HTMLResponse)
def stocks_index(request: Request, sector: str = "", band: str = "",
                 index: str = "", letter: str = "",
                 sort: str = browse.DEFAULT_SORT, page: int = 1):
    """Browse hub.

    Filters compose -- sector AND size AND index AND letter -- through one
    query rather than a route per combination. Defaults to most active, since
    "what's moving today" is the question people actually arrive with;
    alphabet is a fallback, not the primary axis.
    """
    conn = get_conn()
    try:
        data = browse.browse(conn, sector=sector or None, band=band or None,
                             index=index or None, letter=letter or None,
                             sort=sort, page=page)
        secs, bands, idxs = (browse.sectors(conn), browse.mcap_bands(conn),
                             browse.indexes(conn))
    except Exception:                                   # noqa: BLE001
        data = {"rows": [], "total": 0, "page": 1, "pages": 1}
        secs = bands = idxs = []

    current = {"sector": sector, "band": band, "index": index,
               "letter": letter, "sort": sort, "page": page}

    def url_with(**over):
        """Build a URL preserving the other filters. Keeps every menu link a
        real href, so browsing works without JavaScript and is crawlable."""
        merged = {**current, **over}
        parts = [f"{k}={quote_plus(str(v))}" for k, v in merged.items()
                 if v not in ("", None) and not (k == "page" and v == 1)
                 and not (k == "sort" and v == browse.DEFAULT_SORT)]
        return "/stocks" + ("?" + "&".join(parts) if parts else "")

    labels = {s["slug"]: s["label"] for s in secs}
    labels.update({b["slug"]: b["label"] for b in bands})
    labels.update({i["slug"]: i["label"] for i in idxs})

    chips = []
    for key, val in (("index", index), ("sector", sector), ("band", band),
                     ("letter", letter)):
        if val:
            chips.append((labels.get(val, val), url_with(**{key: "", "page": 1})))

    heading = labels.get(index) or labels.get(sector) or labels.get(band) or "All companies"

    return templates.TemplateResponse(request, "pages/stocks_index.html", {
        "data": data, "sectors": secs, "bands": bands, "indexes": idxs,
        "letters": [chr(c) for c in range(ord("A"), ord("Z") + 1)],
        "sector": sector, "band": band, "index": index, "letter": letter,
        "sort": sort, "sorts": browse.SORTS, "url_with": url_with,
        "active_filters": chips, "heading": heading,
        "subtitle": browse.SORTS.get(sort, ("", ""))[0],
    })


@router.get("/stocks/{ticker}", response_class=HTMLResponse)
def company(request: Request, ticker: str):
    if ticker.upper() in markets.SYMBOL_SLUG and not security.PUBLIC_DEMO:   # an index, e.g. /stocks/^GSPC
        return RedirectResponse(f"/markets/{markets.SYMBOL_SLUG[ticker.upper()]}", status_code=307)
    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM snapshot WHERE ticker = ?", (ticker.upper(),)
    ).fetchone()
    if not row:
        raise HTTPException(404, f"{ticker.upper()} not found")

    fye = conn.execute(
        "SELECT fiscal_year_end FROM companies WHERE cik=?", (row["cik"],)
    ).fetchone()
    fiscal_year_end = fye["fiscal_year_end"] if fye else None

    history = annual_history(conn, row["cik"])
    statement = analysis.financials(conn, row["cik"], "FY", fiscal_year_end=fiscal_year_end)
    tick = row["ticker"]

    # The price chart is the first thing on the page (R3.1), so the header
    # needs a quote and the chart needs to know whether there's anything to
    # draw. Both are cheap; the series itself is fetched by the client.
    quote, has_prices = None, False
    if not security.PUBLIC_DEMO:
        quote = quotes.get(conn, [tick]).get(tick) if tick else None
        has_prices = bool(tick) and conn.execute(
            "SELECT 1 FROM prices WHERE ticker=? LIMIT 1", (tick,)).fetchone() is not None

    return templates.TemplateResponse(request, "company.html", {
        "c": row, "history": history,
        "quote": quote,
        "has_prices": has_prices,
        "statement": statement,
        "revenue_breakdown": segments.breakdown(conn, row["cik"], statement["periods"]),
        "peers": analysis.peers(conn, row["cik"]),
        # The revenue bars keep their place, just further down where they
        # belong -- they answer a different question than the price chart.
        "revenue_chart": bar_chart([(y, h["revenue"]) for y, h in history if h["revenue"]]),
    })


COMPANY_PANELS = {
    "about": lambda conn, t, cik: companypage.about(conn, t),
    "analysts": lambda conn, t, cik: companypage.analysts(conn, t),
    "analysis": lambda conn, t, cik: companypage.analysis(conn, t),
    "earnings": lambda conn, t, cik: companypage.earnings(conn, t, cik),
    "earnings_card": lambda conn, t, cik: companypage.earnings(conn, t, cik),
    "holders": lambda conn, t, cik: companypage.holders(conn, t),
    "news": lambda conn, t, cik: companypage.company_news(conn, t),
    "timeline": lambda conn, t, cik: companypage.timeline(conn, t, cik),
}
if security.PUBLIC_DEMO:     # only the SEC-based panels exist; the rest were Yahoo / Finnhub
    COMPANY_PANELS = {k: v for k, v in COMPANY_PANELS.items() if k in ("about", "timeline")}
PANEL_SHARED = {"earnings_card": "earnings"}
_panel_cache = {}
PANEL_TTL = 900


@router.get("/stocks/{ticker}/panel/{name}", response_class=HTMLResponse, include_in_schema=False)
def company_panel(request: Request, ticker: str, name: str):
    """One lazily loaded company-page section (HTMX, on scroll). Cached in
    memory for 15 minutes on top of companyinfo's database cache: the
    timeline asks the news API once per big price move."""
    if name not in COMPANY_PANELS:
        raise HTTPException(404)
    conn = get_conn()
    row = conn.execute("SELECT ticker, cik, name FROM snapshot WHERE ticker = ?",
                       (ticker.upper(),)).fetchone()
    if not row:
        raise HTTPException(404)
    # The Overview earnings card and the Earnings tab share one copy, kept
    # only 5 minutes so a just-posted result shows up quickly.
    shared = PANEL_SHARED.get(name, name)
    ttl = 300 if shared == "earnings" else PANEL_TTL
    key, now = (row["ticker"], shared), time.monotonic()
    hit = _panel_cache.get(key)
    if hit and now - hit[0] < ttl:
        data = hit[1]
    else:
        data = COMPANY_PANELS[name](conn, row["ticker"], row["cik"])
        if "error" not in data:
            if len(_panel_cache) > 2000:
                _panel_cache.clear()
            _panel_cache[key] = (now, data)
    return templates.TemplateResponse(request, f"_partials/company/{name}.html",
                                      {"d": data, "ticker": row["ticker"], "name": row["name"]})


@router.get("/stocks/{ticker}/statement", response_class=HTMLResponse)
def company_statement(request: Request, ticker: str, period: str = "FY"):
    """HTMX partial: the annual/quarterly toggle swaps just the table."""
    conn = get_conn()
    row = conn.execute(
        "SELECT c.cik, co.fiscal_year_end FROM snapshot c "
        "JOIN companies co ON co.cik = c.cik WHERE c.ticker=?",
        (ticker.upper(),)).fetchone()
    if not row:
        raise HTTPException(404, f"{ticker.upper()} not found")
    period = "Q" if period.upper() == "Q" else "FY"
    data = analysis.financials(conn, row["cik"], period,
                              limit=12 if period == "Q" else 10,
                              fiscal_year_end=row["fiscal_year_end"])
    # Breakdowns come from 10-Ks, so only the annual view has them.
    breakdown = segments.breakdown(conn, row["cik"], data["periods"]) if period == "FY" else []
    return templates.TemplateResponse(request, "_partials/_statement.html",
                                      {"statement": data, "revenue_breakdown": breakdown})
