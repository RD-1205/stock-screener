"""Index quotes and index heatmaps for the home page and /markets.

Index levels (S&P 500, Nasdaq Composite, Dow) come live from yfinance,
because they are not companies and have no place in `prices`. Heatmaps are
built from our own data: membership from index_members, sector from gics,
market cap from snapshot, and the day's move from the last two closes in
prices -- so a tile's colour and size are numbers this site can show its
work for, not a third party's.
"""

import threading
import time

from . import latest

INDEX_QUOTES = [
    # (symbol, display name, heatmap slug for the matching member list)
    ("^GSPC", "S&P 500", "sp500"),
    ("^IXIC", "Nasdaq", "nasdaq100"),
    ("^DJI", "Dow Jones", "dow30"),
]

# Index page slug -> (symbol, page title, about). The slugs are the
# heatmap slugs so /markets/<slug> is one page per index.
INDEX_ABOUT = {
    "sp500": ("^GSPC", "S&P 500",
              "500 of the largest US-listed companies, weighted by the value of their freely traded "
              "shares. The usual yardstick for \"the US stock market\"; about 80% of its total value."),
    "nasdaq100": ("^IXIC", "Nasdaq Composite",
                  "Every stock listed on the Nasdaq exchange, weighted by market value -- tech-heavy. "
                  "The members below are the Nasdaq-100, its 100 largest non-financial companies."),
    "dow30": ("^DJI", "Dow Jones Industrial Average",
              "30 large US blue-chip companies, weighted by share price rather than size: a $400 "
              "stock moves it more than a $40 one, whatever either company is worth."),
}
SYMBOL_SLUG = {sym: slug for slug, (sym, _t, _a) in INDEX_ABOUT.items()}


def index_stats(conn, symbol, today=None):
    """Levels and returns for an index from its stored daily closes.

    {last, last_date, prev, change, pct, hi52, lo52, ytd, y1, y5, ath, ath_date}
    -- returns in percent. Empty dict when the index hasn't been priced.
    """
    from datetime import date as _date, timedelta as _td
    rows = conn.execute("SELECT date, close FROM prices WHERE ticker = ? AND close IS NOT NULL "
                        "ORDER BY date", (symbol,)).fetchall()
    if len(rows) < 2:
        return {}
    dates = [r[0] for r in rows]
    closes = [r[1] for r in rows]
    last, last_date = closes[-1], dates[-1]
    anchor = _date.fromisoformat(last_date) if today is None else today

    def close_on_or_before(iso):
        import bisect
        i = bisect.bisect_right(dates, iso) - 1
        return closes[i] if i >= 0 else None

    def ret(base):
        return (last / base - 1) * 100 if base else None

    year_ago = (anchor - _td(days=365)).isoformat()
    window = [c for d, c in zip(dates, closes) if d > year_ago]
    ath = max(closes)
    return {
        "last": last, "last_date": last_date, "prev": closes[-2],
        "change": last - closes[-2], "pct": ret(closes[-2]),
        "hi52": max(window), "lo52": min(window),
        "ytd": ret(close_on_or_before(f"{anchor.year - 1}-12-31")),
        "y1": ret(close_on_or_before(year_ago)),
        "y5": ret(close_on_or_before((anchor - _td(days=5 * 365)).isoformat())) if dates[0] <= (anchor - _td(days=5 * 365)).isoformat() else None,
        "ath": ath, "ath_date": dates[closes.index(ath)],
        "off_ath": (last / ath - 1) * 100,
        "since": dates[0],
    }


def sector_moves(tiles):
    """Per-sector cap-weighted day move and weight, biggest sector first.

    [{sector, weight (% of the members' cap), pct, up, down, count}]
    """
    total = sum(t["market_cap"] for t in tiles) or 1
    by = {}
    for t in tiles:
        s = by.setdefault(t["sector"], {"sector": t["sector"], "cap": 0.0, "w": 0.0,
                                        "up": 0, "down": 0, "count": 0})
        s["cap"] += t["market_cap"]
        s["w"] += t["market_cap"] * t["pct"]
        s["count"] += 1
        s["up"] += t["pct"] > 0
        s["down"] += t["pct"] < 0
    out = [{"sector": s["sector"], "weight": s["cap"] / total * 100, "pct": s["w"] / s["cap"],
            "up": s["up"], "down": s["down"], "count": s["count"]}
           for s in by.values() if s["cap"]]
    return sorted(out, key=lambda r: r["weight"], reverse=True)


HEATMAPS = {
    "sp500": "S&P 500",
    "nasdaq100": "Nasdaq-100",
    "dow30": "Dow 30",
}

# Indexes a visitor can put on the home strip besides any covered ticker:
# symbol -> (display name, /markets slug or None when there's no page).
INDEX_CHOICES = {sym: (name, slug) for sym, name, slug in INDEX_QUOTES}
INDEX_CHOICES.update({
    "^NDX": ("Nasdaq-100", None),
    "^RUT": ("Russell 2000", None),
    "^VIX": ("VIX", None),
})
DEFAULT_CARDS = [sym for sym, _n, _s in INDEX_QUOTES]
MAX_CARDS = 3

QUOTE_TTL = 60
_cache = {}                     # symbol -> (monotonic time, quote dict)
_lock = threading.Lock()
_inflight = set()


def index_quotes(wait=True):
    """Quotes for the three default indexes; see quotes_for."""
    return quotes_for([(sym, name, slug) for sym, name, slug in INDEX_QUOTES], wait=wait)


def quotes_for(cards, wait=True):
    """[{symbol, name, slug, last, change, pct, prev, points, session}] for
    `cards`, a list of (symbol, display name, slug or None), in that order.

    `points` is the latest session's 5-minute closes for a sparkline. Never
    raises; a symbol Yahoo won't serve is simply left out, and an empty list
    means the strip is hidden rather than showing invented numbers.

    Asking Yahoo takes ~1.3s a symbol, so a page never waits once there is
    a copy: a stale copy is returned at once and refreshed in the
    background. Symbols never fetched before are fetched now, side by side,
    when wait=True, otherwise in the background.
    """
    now = time.monotonic()
    with _lock:
        hits = {sym: _cache.get(sym) for sym, _n, _s in cards}
    stale = [c for c in cards if hits[c[0]] and now - hits[c[0]][0] >= QUOTE_TTL]
    missing = [c for c in cards if not hits[c[0]]]
    if stale or (missing and not wait):
        _refresh_async(stale + ([] if wait else missing))
    if missing and wait:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=len(missing)) as pool:
            for c, q in zip(missing, pool.map(lambda c: _fetch_one(*c), missing)):
                hits[c[0]] = (now, q) if q else None
    out = []
    for sym, name, slug in cards:
        if hits[sym]:
            # the name and link are the caller's: one cached quote serves
            # a ticker whether or not it's shown under another label
            out.append(dict(hits[sym][1], name=name, slug=slug))
    return out


def refresh_quotes_async():
    """Warm the default indexes on a background thread."""
    _refresh_async([(sym, name, slug) for sym, name, slug in INDEX_QUOTES])


def _refresh_async(cards):
    with _lock:
        todo = [c for c in cards if c[0] not in _inflight]
        _inflight.update(c[0] for c in todo)
    if not todo:
        return

    def run():
        for c in todo:
            try:
                _fetch_one(*c)
            finally:
                with _lock:
                    _inflight.discard(c[0])
    threading.Thread(target=run, daemon=True, name="index-quotes").start()


def _fetch_one(sym, name, slug):
    """One symbol's quote from Yahoo, cached; None when it can't be had."""
    try:
        import yfinance as yf
        t = yf.Ticker(sym)
        daily = t.history(period="5d", interval="1d", auto_adjust=False)
        intra = t.history(period="1d", interval="5m", auto_adjust=False)
    except Exception:                                        # noqa: BLE001
        return None
    if daily is None or len(daily) < 2:
        return None
    closes = [float(c) for c in daily["Close"] if c == c]
    if len(closes) < 2:
        return None
    session = daily.index[-1].strftime("%Y-%m-%d")
    points = []
    if intra is not None and not intra.empty:
        points = [float(c) for c in intra["Close"] if c == c]
        # Yahoo's last daily bar is the live session while it trades.
        if intra.index[-1].strftime("%Y-%m-%d") != session:
            points = []
    last, prev = closes[-1], closes[-2]
    q = {
        "symbol": sym, "name": name, "slug": slug,
        "last": last, "prev": prev,
        "change": last - prev, "pct": (last / prev - 1) * 100 if prev else None,
        "points": points, "session": session,
    }
    with _lock:
        _cache[sym] = (time.monotonic(), q)
    return q


def sparkline_path(points, width=120, height=32, pad=2):
    """SVG path for a list of closes; '' when there's nothing to draw."""
    if len(points) < 2:
        return ""
    lo, hi = min(points), max(points)
    span = (hi - lo) or 1.0
    step = (width - 2 * pad) / (len(points) - 1)
    return "M" + " L".join(
        f"{pad + i * step:.1f},{pad + (height - 2 * pad) * (1 - (p - lo) / span):.1f}"
        for i, p in enumerate(points))


def smooth_path(points, width=200, height=44, top=3, bottom=1, most=30):
    """A curved SVG path through closes, edge to edge, with no padding at
    the sides. Monotone cubic (Fritsch-Carlson): the curve never rises above
    a real high or dips below a real low, so smoothing can't invent a price.
    '' when there's nothing to draw.

    At most ~`most` points are drawn: every k-th real close plus the last
    one (5-minute closes become 15-minute closes), so a small card shows
    the day's shape instead of every tick, without averaging anything."""
    lo, hi = (min(points), max(points)) if points else (0.0, 0.0)   # every close, before thinning
    if len(points) > most:
        k = -(-len(points) // most)
        points = points[::k] if (len(points) - 1) % k == 0 else points[::k] + [points[-1]]
    n = len(points)
    if n < 2:
        return ""
    span = (hi - lo) or 1.0
    xs = [i * width / (n - 1) for i in range(n)]
    ys = [top + (height - top - bottom) * (1 - (p - lo) / span) for p in points]
    d = [(ys[i + 1] - ys[i]) / (xs[i + 1] - xs[i]) for i in range(n - 1)]
    m = [d[0]] + [0.0 if d[i - 1] * d[i] <= 0 else (d[i - 1] + d[i]) / 2
                  for i in range(1, n - 1)] + [d[-1]]
    for i in range(n - 1):
        if d[i] == 0:
            m[i] = m[i + 1] = 0.0
            continue
        a, b = m[i] / d[i], m[i + 1] / d[i]
        if a * a + b * b > 9:
            k = 3 / (a * a + b * b) ** 0.5
            m[i], m[i + 1] = k * a * d[i], k * b * d[i]
    out = [f"M{xs[0]:.1f},{ys[0]:.1f}"]
    for i in range(n - 1):
        h = (xs[i + 1] - xs[i]) / 3
        out.append(f"C{xs[i] + h:.1f},{ys[i] + m[i] * h:.1f} "
                   f"{xs[i + 1] - h:.1f},{ys[i + 1] - m[i + 1] * h:.1f} "
                   f"{xs[i + 1]:.1f},{ys[i + 1]:.1f}")
    return " ".join(out)


def edge_path(points, width=200, height=44, top=3, bottom=1):
    """Like smooth_path's frame (edge to edge, no side padding) but a plain
    line through every close: each 5-minute tick shown as it happened."""
    n = len(points)
    if n < 2:
        return ""
    lo, hi = min(points), max(points)
    span = (hi - lo) or 1.0
    return "M" + " L".join(
        f"{i * width / (n - 1):.1f},{top + (height - top - bottom) * (1 - (p - lo) / span):.1f}"
        for i, p in enumerate(points))


# ------------------------------------------------------------------ heatmap

def heatmap_data(conn, slug, min_priced=100):
    """Members of one index with sector, market cap and the day's move.

    The "day" is the latest date with at least `min_priced` tickers priced:
    a run that only caught a handful of tickers for today must not turn
    every other tile grey.

    Returns (tiles, meta). A member we can't size or colour -- no
    fundamentals ingested yet, or no price on the last session -- is counted
    in meta['missing'] and listed by ticker, not drawn with a guessed size.
    """
    # One row per ticker from price_latest (screener/latest.py) instead of
    # scanning the full price history and querying each member twice.
    latest.ensure(conn)
    day_row = conn.execute(
        "SELECT date FROM price_latest GROUP BY date HAVING COUNT(*) >= ? "
        "ORDER BY date DESC LIMIT 1", (min_priced,)).fetchone()
    if day_row is None:
        return [], {"total": 0, "shown": 0, "missing": [], "date": None}
    day = day_row[0]

    members = conn.execute(
        # COALESCE: a second share class (GOOG, FOX, NWS) has no companies
        # row of its own, but the index list carries its company's CIK --
        # size it from its company's snapshot.
        "SELECT im.ticker, g.sector, g.name AS gname, "
        "       COALESCE(s1.name, s2.name) AS name, "
        "       COALESCE(s1.market_cap, s2.market_cap) AS market_cap, "
        "       pl.date, pl.close, pl.prev_date, pl.change_pct "
        "FROM index_members im "
        "LEFT JOIN gics g ON g.ticker = im.ticker "
        "LEFT JOIN companies c ON c.ticker = im.ticker "
        "LEFT JOIN snapshot s1 ON s1.ticker = im.ticker "
        "LEFT JOIN snapshot s2 ON s1.ticker IS NULL AND s2.cik = COALESCE(c.cik, g.cik) "
        "LEFT JOIN price_latest pl ON pl.ticker = im.ticker "
        "WHERE im.index_slug = ? GROUP BY im.ticker ORDER BY im.ticker", (slug,)).fetchall()

    tiles, missing, prevs = [], [], {}
    for m in members:
        if (not m["market_cap"] or m["date"] != day or m["change_pct"] is None):
            missing.append(m["ticker"])
            continue
        prevs[m["prev_date"]] = prevs.get(m["prev_date"], 0) + 1
        tiles.append({
            "ticker": m["ticker"],
            "name": m["name"] or m["gname"] or m["ticker"],
            "sector": m["sector"] or "Other",
            "market_cap": float(m["market_cap"]),
            "price": float(m["close"]),
            "pct": float(m["change_pct"]),
        })
    prev = max(prevs, key=prevs.get) if prevs else None
    # The same company listed twice (GOOG + GOOGL) would double its area;
    # split the company's cap across its classes instead.
    by_name = {}
    for t in tiles:
        by_name.setdefault((t["name"], t["market_cap"]), []).append(t)
    for group in by_name.values():
        if len(group) > 1:
            for t in group:
                t["market_cap"] /= len(group)
    return tiles, {"total": len(members), "shown": len(tiles),
                   "missing": missing, "date": day, "prev": prev}


def _worst_ratio(row, side):
    s = sum(row)
    return max(max(side * side * r / (s * s), (s * s) / (side * side * r)) for r in row)


def squarify(values, x, y, w, h):
    """Squarified treemap (Bruls, Huizing & van Wijk 2000).

    values must be sorted descending and sum to w*h. Returns [(x, y, w, h)]
    in the same order. Keeps tiles close to square, which is what makes a
    ticker label fit inside its tile.
    """
    rects = []
    values = list(values)
    while values:
        side = min(w, h)
        row = [values[0]]
        i = 1
        while i < len(values) and _worst_ratio(row + [values[i]], side) <= _worst_ratio(row, side):
            row.append(values[i])
            i += 1
        values = values[i:]
        s = sum(row)
        if w >= h:                                   # lay the row as a column on the left
            cw = s / h if h else 0
            cy = y
            for r in row:
                rh = r / cw if cw else 0
                rects.append((x, cy, cw, rh))
                cy += rh
            x, w = x + cw, w - cw
        else:                                        # lay the row along the top
            rh = s / w if w else 0
            cx = x
            for r in row:
                rw = r / rh if rh else 0
                rects.append((cx, y, rw, rh))
                cx += rw
            y, h = y + rh, h - rh
    return rects


def layout(tiles, width, height):
    """Two-level treemap: sectors first, then companies inside each sector.

    Returns (sectors, tiles) with x/y/w/h filled in. Sector boxes are laid
    out by total cap so the biggest sector sits top-left, as readers expect.
    """
    sectors = {}
    for t in tiles:
        sectors.setdefault(t["sector"], []).append(t)
    groups = sorted(sectors.items(), key=lambda kv: -sum(t["market_cap"] for t in kv[1]))
    total = sum(t["market_cap"] for t in tiles) or 1.0
    area = width * height
    boxes = squarify([sum(t["market_cap"] for t in g) / total * area for _, g in groups],
                     0, 0, width, height)
    out_sectors, out_tiles = [], []
    for (name, members), (sx, sy, sw, sh) in zip(groups, boxes):
        cap = sum(t["market_cap"] for t in members)
        move = sum(t["pct"] * t["market_cap"] for t in members) / cap
        out_sectors.append({"name": name, "x": sx, "y": sy, "w": sw, "h": sh,
                            "pct": move, "count": len(members)})
        header = 14 if sh > 40 and sw > 60 else 0   # room for the sector label
        members = sorted(members, key=lambda t: -t["market_cap"])
        inner = (sw - 2) * (sh - header - 2)
        rects = squarify([t["market_cap"] / cap * inner for t in members],
                         sx + 1, sy + header + 1, sw - 2, sh - header - 2)
        for t, (x, y, w, h) in zip(members, rects):
            out_tiles.append({**t, "x": x, "y": y, "w": w, "h": h})
    return out_sectors, out_tiles


# Colour scale, same idea as every market heatmap: deep red at -3% or worse,
# neutral at 0, deep green at +3% or better. Returned as a step 0..6 that the
# stylesheet maps to theme tokens, so no colour is hardcoded here.
def color_step(pct):
    """-3..+3 bucket for a % move; 0 is flat."""
    if pct is None:
        return 0
    if pct <= -3:
        return -3
    if pct <= -2:
        return -2
    if pct <= -0.25:
        return -1
    if pct < 0.25:
        return 0
    if pct < 2:
        return 1
    if pct < 3:
        return 2
    return 3


def _money(v):
    for div, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if v >= div:
            return f"${v / div:,.2f}{unit}"
    return f"${v:,.0f}"


def heatmap_svg(sectors, tiles, width, height, logos=None):
    """The heatmap as one SVG. Every tile is a link to its company page and
    carries its exact numbers in data-* attributes (shown by the hover card
    in heatmap.js) and in a <title> for keyboards and screen readers."""
    from html import escape
    out = [f'<svg class="heatmap" viewBox="0 0 {width} {height}" '
           f'preserveAspectRatio="none" role="img" aria-label="Index heatmap">']
    for s in sectors:
        out.append(f'<rect class="hm-sector" x="{s["x"]:.1f}" y="{s["y"]:.1f}" '
                   f'width="{s["w"]:.1f}" height="{s["h"]:.1f}"/>')
    for t in tiles:
        step = color_step(t["pct"])
        cls = f"hm-{'n' if step < 0 else 'p'}{abs(step)}" if step else "hm-0"
        tip = (f'{t["ticker"]} · {t["name"]} — {t["price"]:,.2f} '
               f'({t["pct"]:+.2f}%), market cap {_money(t["market_cap"])}')
        out.append(
            f'<a href="/stocks/{escape(t["ticker"])}" class="hm-tile" '
            f'data-ticker="{escape(t["ticker"])}" data-name="{escape(t["name"])}" '
            f'data-sector="{escape(t["sector"])}" data-price="{t["price"]:.2f}" '
            f'data-pct="{t["pct"]:.2f}" data-cap="{_money(t["market_cap"])}" '
            f'data-logo="{escape((logos or {}).get(t["ticker"]) or "")}">'
            f'<title>{escape(tip)}</title>'
            f'<rect class="{cls}" x="{t["x"]:.1f}" y="{t["y"]:.1f}" '
            f'width="{max(t["w"], 0):.1f}" height="{max(t["h"], 0):.1f}"/>')
        w, h = t["w"], t["h"]
        if w >= 26 and h >= 16:
            size = max(9.0, min(26.0, min(w / max(len(t["ticker"]), 2) * 1.1, h / 2.6)))
            cx, cy = t["x"] + w / 2, t["y"] + h / 2
            show_pct = h >= size * 2.4
            ty = cy - (size * 0.15 if show_pct else -size * 0.35)
            out.append(f'<text class="hm-label" x="{cx:.1f}" y="{ty:.1f}" '
                       f'font-size="{size:.1f}">{escape(t["ticker"])}</text>')
            if show_pct:
                out.append(f'<text class="hm-pct" x="{cx:.1f}" y="{ty + size * 1.05:.1f}" '
                           f'font-size="{size * 0.62:.1f}">{t["pct"]:+.2f}%</text>')
        out.append('</a>')
    for s in sectors:
        if s["h"] > 40 and s["w"] > 60:
            out.append(f'<text class="hm-sector-label" x="{s["x"] + 4:.1f}" '
                       f'y="{s["y"] + 11:.1f}">{escape(s["name"].upper())} '
                       f'{s["pct"]:+.2f}%</text>')
    out.append('</svg>')
    return "".join(out)
