"""Index pages: S&P 500, Nasdaq-100, Dow."""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from screener import markets, news
from web.blocks import heatmap_ctx, movers
from web.core import get_conn, templates

router = APIRouter()


@router.get("/markets", include_in_schema=False)
def markets_index():
    return RedirectResponse("/markets/sp500", status_code=307)


@router.get("/markets/{slug}", response_class=HTMLResponse)
def markets_page(request: Request, slug: str):
    if slug not in markets.HEATMAPS:
        raise HTTPException(404)
    conn = get_conn()
    symbol, title, about = markets.INDEX_ABOUT[slug]
    hm = heatmap_ctx(conn, slug, width=1200, height=720)
    try:
        tiles, _meta = markets.heatmap_data(conn, slug)
        sectors = markets.sector_moves(tiles)
        breadth = (sum(t["pct"] > 0 for t in tiles), sum(t["pct"] < 0 for t in tiles))
    except Exception:                                   # noqa: BLE001
        sectors, breadth = [], (0, 0)
    try:
        stats = markets.index_stats(conn, symbol)
    except Exception:                                   # noqa: BLE001
        stats = {}
    quote = next((q for q in markets.index_quotes(wait=False) if q["symbol"] == symbol), None)
    return templates.TemplateResponse(request, "pages/markets.html", {
        "slug": slug, "label": markets.HEATMAPS[slug], "heatmaps": markets.HEATMAPS,
        "symbol": symbol, "title": title, "about": about, "stats": stats, "quote": quote,
        "sectors": sectors, "breadth": breadth, "hm": hm,
        "movers": movers(conn, slug, n=10),
        "has_prices": bool(stats),
    })


@router.get("/partials/market-news", response_class=HTMLResponse, include_in_schema=False)
def market_news_partial(request: Request):
    """Market headlines as picture cards, for the index pages."""
    conn = get_conn()
    try:
        rows = news.general(limit=30)
    except Exception:                                   # noqa: BLE001
        rows = []
    rows = [dict(r) for r in rows]
    need = [r for r in rows[:8] if not r.get("image")]
    if need:
        found = news.article_images(conn, [r.get("source_url") or r["url"] for r in need])
        for r in need:
            r["image"] = found.get(r.get("source_url") or r["url"])
    cards = [r for r in rows[:10] if r.get("image")][:4] or rows[:4]
    rest = [r for r in rows if r not in cards][:10]
    return templates.TemplateResponse(request, "_partials/market_news.html",
                                      {"cards": cards, "rest": rest})
