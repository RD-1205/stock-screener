"""Data blocks shared by the home page and the index pages: heatmap,
movers, today's earnings. Each returns something empty rather than raising,
so a failing source never breaks a page."""

from datetime import date

from screener import browse, markets, news
from web.sitewide import logo_url


def heatmap_ctx(conn, slug, width=1200, height=620):
    """Context for the heatmap partial; never raises."""
    try:
        tiles, meta = markets.heatmap_data(conn, slug)
        sectors, laid = markets.layout(tiles, width, height)
        svg = (markets.heatmap_svg(sectors, laid, width, height,
                                   logos={t["ticker"]: logo_url(t["ticker"]) for t in laid})
               if laid else "")
    except Exception:                                   # noqa: BLE001
        svg, meta = "", {"total": 0, "shown": 0, "missing": [], "date": None}
    return {"slug": slug, "label": markets.HEATMAPS[slug], "svg": svg, "meta": meta,
            "width": width, "height": height}


def movers(conn, index, n=6):
    try:
        return {
            "gainers": browse.browse(conn, index=index, sort="gainers", per_page=n)["rows"],
            "losers": browse.browse(conn, index=index, sort="losers", per_page=n)["rows"],
            "active": browse.browse(conn, index=index, sort="active", per_page=n)["rows"],
            "traded": browse.browse(conn, index=index, sort="traded", per_page=n)["rows"],
        }
    except Exception:                                   # noqa: BLE001
        return {"gainers": [], "losers": [], "active": [], "traded": []}


def earnings_today(conn, n=8):
    """Today's reports for companies we cover, biggest first. A company we
    don't cover can't be linked or sized, so it is left out here (the News
    tab lists everything)."""
    today = date.today().isoformat()
    try:
        items = news.earnings(today, today)
    except Exception:                                   # noqa: BLE001
        return []
    caps = {r[0]: (r[1], r[2]) for r in conn.execute(
        "SELECT ticker, name, market_cap FROM snapshot WHERE ticker IS NOT NULL")}
    out = []
    for e in items:
        if e["symbol"] in caps:
            name, cap = caps[e["symbol"]]
            out.append({**e, "name": name, "market_cap": cap or 0})
    out.sort(key=lambda e: -e["market_cap"])
    return out[:n]
