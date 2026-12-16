"""The landing page and the partials it loads after first paint."""

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from screener import browse, markets, news, sentiment
from web import security
from web.blocks import earnings_today, heatmap_ctx, movers
from web.catalog import screen_cards
from web.charts import mood_gauge_svg
from web.core import get_conn, templates

router = APIRouter()
# The price / news partials the landing page loads after first paint. Not
# mounted at all in the public demo (see app.py).
partials = APIRouter()


@router.get("/", response_class=HTMLResponse)
def home(request: Request):
    """Landing page: index strip, S&P 500 heatmap, movers, earnings, mood,
    headlines. Everything shown is real data -- no placeholder numbers; each
    block hides or says so honestly when its source is unavailable."""
    conn = get_conn()
    try:
        total = conn.execute("SELECT COUNT(*) FROM snapshot").fetchone()[0]
    except Exception:                                   # noqa: BLE001
        total = 0
    if security.PUBLIC_DEMO:
        # SEC-only home: search, ready-made screens, the biggest companies by revenue.
        try:
            largest = browse.browse(conn, per_page=8)["rows"]
            cards = screen_cards(conn)
        except Exception:                               # noqa: BLE001
            largest, cards = [], []
        return templates.TemplateResponse(request, "pages/home_demo.html", {
            "total": total, "largest": largest, "cards": cards})
    mood = mood_svg = None
    try:
        mood = sentiment.latest(conn)
        if mood:
            mood_svg = mood_gauge_svg(mood["composite"])
    except Exception:                                   # noqa: BLE001
        mood = mood_svg = None            # never break the landing page over this
    return templates.TemplateResponse(request, "pages/home.html", {
        "total": total, "mood": mood, "mood_svg": mood_svg,
        "heatmap": heatmap_ctx(conn, "sp500"),
        "movers": movers(conn, "sp500"),
        "earnings": earnings_today(conn),
        "heatmaps": markets.HEATMAPS,
    })


# How the three market cards look:
#   "stacked" -- name and price on top, the day's chart along the bottom edge
#   "classic" -- the earlier card: figures left, small sharp sparkline right
# Change this one word to switch back; both are kept in the template.
STRIP_STYLE = "stacked"
# The stacked card's line: "sharp" -- every 5-minute close, straight
# segments; "smooth" -- 15-minute closes joined by a curve.
STRIP_LINE = "sharp"


def strip_cards(conn, cards: str):
    """The visitor's chosen strip, as (symbol, name, slug, href, title).

    `cards` is their comma-separated pick, kept in their browser. Only
    the listed indexes and tickers we cover are accepted -- each symbol is a
    request to Yahoo -- and an unusable pick falls back to the default for
    that place, so the strip always has three cards.
    """
    picked = [s.strip().upper() for s in cards.split(",")][:markets.MAX_CARDS]
    picked += [""] * (markets.MAX_CARDS - len(picked))
    out, seen = [], set()
    for i, sym in enumerate(picked):
        card = _card(conn, sym) if sym and sym not in seen else None
        if card is None:
            sym = next(d for d in [markets.DEFAULT_CARDS[i], *markets.DEFAULT_CARDS]
                       if d not in seen)
            card = _card(conn, sym)
        seen.add(card[0])
        out.append(card)
    return out


def _card(conn, sym):
    if sym in markets.INDEX_CHOICES:
        name, slug = markets.INDEX_CHOICES[sym]
        return (sym, name, slug, f"/markets/{slug}" if slug else None, name)
    row = conn.execute("SELECT ticker, name FROM snapshot WHERE ticker = ?", (sym,)).fetchone()
    if not row:
        return None
    return (row[0], row[0], None, f"/stocks/{row[0]}", row[1] or row[0])


@partials.get("/partials/indexes", response_class=HTMLResponse, include_in_schema=False)
def partial_indexes(request: Request, active: str = "", cards: str = "", style: str = ""):
    """The strip of three market cards, loaded after the page so a slow
    quote never delays it, and re-polled every minute. `cards` is the
    visitor's own choice of indexes / tickers; empty means the defaults."""
    chosen = strip_cards(get_conn(), cards)
    slot = {c[0]: i for i, c in enumerate(chosen)}
    style = style if style in ("stacked", "classic") else STRIP_STYLE   # ?style= to compare
    if style == "stacked":
        draw = markets.smooth_path if STRIP_LINE == "smooth" else markets.edge_path
    else:
        draw = markets.sparkline_path
    quotes_ = [dict(q, path=draw(q["points"]), slot=slot[q["symbol"]],
                    href=chosen[slot[q["symbol"]]][3], title=chosen[slot[q["symbol"]]][4])
               for q in markets.quotes_for([c[:3] for c in chosen])]
    return templates.TemplateResponse(request, "_partials/index_strip.html", {
        "quotes": quotes_, "active": active, "style": style,
        "cards": ",".join(c[0] for c in chosen),
    })


@partials.get("/partials/card-options", include_in_schema=False)
def card_options(q: str = ""):
    """What the strip's picker offers for a search: matching indexes, then
    covered companies, biggest first."""
    term = q.strip()[:100]
    low = term.lower()
    opts = [{"symbol": s, "name": n, "kind": "Index"}
            for s, (n, _slug) in markets.INDEX_CHOICES.items()
            if not term or low in n.lower() or low in s.lower()]
    if term:
        rows = get_conn().execute(
            "SELECT ticker, name FROM snapshot WHERE ticker LIKE ? OR name LIKE ? "
            "ORDER BY CASE WHEN ticker = ? THEN 0 WHEN ticker LIKE ? THEN 1 ELSE 2 END, "
            "market_cap DESC LIMIT 8",
            (f"%{term}%", f"%{term}%", term.upper(), f"{term.upper()}%")).fetchall()
        opts += [{"symbol": r[0], "name": r[1] or r[0], "kind": "Stock"} for r in rows]
    return {"options": opts}


@partials.get("/partials/home-news", response_class=HTMLResponse, include_in_schema=False)
def partial_home_news(request: Request):
    """Market headlines as picture cards in a sideways carousel: four in
    view, the rest a swipe or arrow away. Loaded after the page, since
    finding each article's picture can mean a request to its publisher
    (cached after the first time)."""
    try:
        rows = [dict(r) for r in news.general(limit=30)]
    except Exception:                                   # noqa: BLE001
        rows = []
    need = [r for r in rows[:20] if not r.get("image")]
    if need:
        try:
            found = news.article_images(get_conn(), [r.get("source_url") or r["url"] for r in need])
        except Exception:                               # noqa: BLE001
            found = {}
        for r in need:
            r["image"] = found.get(r.get("source_url") or r["url"])
    # pictures first, in feed order; a story without one still counts
    cards = ([r for r in rows[:20] if r.get("image")] + [r for r in rows[:20] if not r.get("image")])[:16]
    return templates.TemplateResponse(request, "_partials/news_carousel.html", {"cards": cards})


@partials.get("/partials/heatmap/{slug}", response_class=HTMLResponse, include_in_schema=False)
def partial_heatmap(request: Request, slug: str):
    if slug not in markets.HEATMAPS:
        raise HTTPException(404)
    return templates.TemplateResponse(request, "_partials/heatmap.html",
                                      {"hm": heatmap_ctx(get_conn(), slug),
                                       "heatmaps": markets.HEATMAPS})
