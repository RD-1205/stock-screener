"""The News tab."""

import os

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from screener import newsfeed
from web.core import get_conn, templates

router = APIRouter()


NEWS_VIEWS = [("all", "All news"), ("earnings", "Earnings results"),
              ("upcoming", "Upcoming earnings")]


@router.get("/news", response_class=HTMLResponse)
def news_page(request: Request, view: str = "all", sector: str = "", ticker: str = ""):
    """Market + company headlines and earnings in one tagged stream. Every
    filter is a plain query parameter, so any view is a shareable link."""
    if view not in dict(NEWS_VIEWS):
        view = "all"
    conn = get_conn()
    try:
        rows = newsfeed.feed(conn, view=view, sector=sector or None, ticker=ticker or None)
        sectors = newsfeed.sector_options(conn)
    except Exception:                                   # noqa: BLE001
        rows, sectors = [], []                          # never 500 over a news outage
    return templates.TemplateResponse(request, "pages/news.html", {
        "rows": rows, "view": view, "views": NEWS_VIEWS, "sector": sector,
        "ticker": ticker.upper(), "sectors": sectors,
        "has_key": bool(os.environ.get("FINNHUB_API_KEY")),
        # Filtered views have unbounded combinations; only the bare tab is indexable.
        "noindex": bool(sector or ticker or view != "all"),
    })
