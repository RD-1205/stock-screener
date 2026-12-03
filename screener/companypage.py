"""The company page's lazily loaded sections: About, Analysts, Earnings,
Shareholding, News and the event Timeline.

Each builder returns a plain dict for its template and never raises -- a
section whose source is down renders "not available" on its own while the
rest of the page carries on. Third-party data comes through companyinfo's
cache; our own (prices, SEC fundamentals) straight from the database.
"""

import os
import html
import math
import re
import statistics
from datetime import date, datetime, timedelta
from html import escape

from . import companyinfo, edgar, news, newsfeed


def _safe(fn):
    def wrapped(*a, **k):
        try:
            return fn(*a, **k)
        except Exception as e:                            # noqa: BLE001
            return {"error": f"{type(e).__name__}"}
    wrapped.__name__ = fn.__name__
    return wrapped


# ------------------------------------------------------------------ about

@_safe
def about(conn, ticker):
    yh, _ = companyinfo.get(conn, ticker, "yh_profile")
    fh, _ = companyinfo.get(conn, ticker, "fh_profile")
    gics = conn.execute("SELECT sector, sub_industry FROM gics WHERE ticker = ?", (ticker,)).fetchone()
    members = [r[0] for r in conn.execute(
        "SELECT index_name FROM index_members WHERE ticker = ? ORDER BY index_slug", (ticker,))]
    yh, fh = yh or {}, fh or {}
    hq = ", ".join(x for x in (yh.get("city"), yh.get("state"), yh.get("country")) if x)
    return {
        "summary": yh.get("summary"),
        "sector": (gics[0] if gics else None) or yh.get("sector"),
        "industry": (gics[1] if gics else None) or yh.get("industry") or fh.get("industry"),
        "exchange": yh.get("exchange") or fh.get("exchange"),
        "indexes": members, "hq": hq or None, "employees": yh.get("employees"),
        "ipo": fh.get("ipo"), "website": yh.get("website") or fh.get("website"),
        "officers": yh.get("officers") or [],
        "has_any": bool(yh or fh),
    }


# ------------------------------------------------------------------ analysts

RATINGS = [("strong_buy", "Strong buy"), ("buy", "Buy"), ("hold", "Hold"),
           ("sell", "Sell"), ("strong_sell", "Strong sell")]


def consensus(r):
    """Weighted score 1 (strong buy) .. 5 (strong sell), and its label."""
    weights = {"strong_buy": 1, "buy": 2, "hold": 3, "sell": 4, "strong_sell": 5}
    n = sum(r.get(k, 0) for k in weights)
    if not n:
        return None, None
    score = sum(r.get(k, 0) * w for k, w in weights.items()) / n
    label = ("Strong buy" if score < 1.5 else "Buy" if score < 2.5 else "Hold" if score < 3.5
             else "Sell" if score < 4.5 else "Strong sell")
    return score, label


def ratings_svg(trend, width=420, height=150):
    """Stacked bars of rating counts per month, oldest left."""
    if not trend:
        return ""
    months = list(reversed(trend[:4]))
    top = max(sum(m.get(k, 0) for k, _ in RATINGS) for m in months) or 1
    bw, gap, base = 64, (width - 64 * len(months)) / (len(months) + 1), height - 22
    out = [f'<svg class="ratings-chart" viewBox="0 0 {width} {height}" role="img" '
           f'aria-label="Analyst ratings by month">']
    for i, m in enumerate(months):
        x = gap + i * (bw + gap)
        y = base
        for k, label in reversed(RATINGS):            # strong sell at the bottom
            n = m.get(k, 0)
            if not n:
                continue
            h = n / top * (base - 10)
            y -= h
            out.append(f'<rect class="rt-{k}" x="{x:.1f}" y="{y:.1f}" width="{bw}" height="{h:.1f}">'
                       f'<title>{escape(m.get("period", ""))}: {n} {label}</title></rect>')
            if h >= 13:
                out.append(f'<text class="rt-n" x="{x + bw / 2:.1f}" y="{y + h / 2 + 4:.1f}">{n}</text>')
        out.append(f'<text class="rt-lbl" x="{x + bw / 2:.1f}" y="{height - 6}">'
                   f'{escape(datetime.strptime(m["period"], "%Y-%m-%d").strftime("%b %Y"))}</text>')
    out.append("</svg>")
    return "".join(out)


def target_bar(t, width=420):
    """Low—high range with markers for the current price and the mean."""
    lo, hi, cur, mean = t.get("low"), t.get("high"), t.get("current"), t.get("mean")
    if None in (lo, hi, mean) or hi <= lo:
        return ""
    span_lo, span_hi = min(lo, cur or lo), max(hi, cur or hi)
    pad = (span_hi - span_lo) * 0.04
    span_lo, span_hi = span_lo - pad, span_hi + pad

    def x(v):
        return 10 + (v - span_lo) / (span_hi - span_lo) * (width - 20)
    out = [f'<svg class="target-bar" viewBox="0 0 {width} 64" role="img" aria-label="Price target range">',
           f'<rect class="tb-range" x="{x(lo):.1f}" y="26" width="{x(hi) - x(lo):.1f}" height="8" rx="4"/>',
           f'<text class="tb-end" x="{x(lo):.1f}" y="56" text-anchor="start">Low ${lo:,.2f}</text>',
           f'<text class="tb-end" x="{x(hi):.1f}" y="56" text-anchor="end">High ${hi:,.2f}</text>',
           f'<line class="tb-mean" x1="{x(mean):.1f}" x2="{x(mean):.1f}" y1="18" y2="42"/>',
           f'<text class="tb-mean-lbl" x="{x(mean):.1f}" y="13" text-anchor="middle">Avg ${mean:,.2f}</text>']
    if cur:
        out.append(f'<circle class="tb-cur" cx="{x(cur):.1f}" cy="30" r="6"><title>Current ${cur:,.2f}</title></circle>')
    out.append("</svg>")
    return "".join(out)


@_safe
def analysts(conn, ticker):
    trend, _ = companyinfo.get(conn, ticker, "analyst")
    targets, _ = companyinfo.get(conn, ticker, "targets")
    latest = trend[0] if trend else None
    score, label = consensus(latest) if latest else (None, None)
    upside = None
    if targets and targets.get("mean") and targets.get("current"):
        upside = (targets["mean"] / targets["current"] - 1) * 100
    return {"trend": trend or [], "latest": latest, "score": score, "label": label,
            "total": sum(latest.get(k, 0) for k, _ in RATINGS) if latest else 0,
            "targets": targets, "upside": upside, "ratings": RATINGS,
            "ratings_svg": ratings_svg(trend or []), "target_svg": target_bar(targets or {})}


# ------------------------------------------------------- detailed analysis
#
# The Analysis section: every firm's current call and target, and one scale
# that puts today's price, the target range and each firm's target where a
# reader can see them. Positions are percentages of the scale so the HTML
# version stays legible at any width (an SVG's text shrinks with it).

ACTIONS = {"up": "Upgrade", "down": "Downgrade", "init": "Initiated", "main": "Maintained",
           "reit": "Reiterated"}


def _nice_step(span, want=5):
    raw = span / want
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


def target_scale(targets, firms):
    """Geometry for the price target scale, or None without a range.

    Every value becomes `pct` (0-100 across the scale). Firm dots that would
    overlap are lifted into lanes, like a beeswarm, so two firms at $350 are
    both visible."""
    t = targets or {}
    lo, hi, cur, mean, med = (t.get(k) for k in ("low", "high", "current", "mean", "median"))
    if None in (lo, hi, mean) or hi <= lo:
        return None
    pts = [p for p in (lo, hi, cur, mean) if p] + [f["target"] for f in firms if f.get("target")]
    a, b = min(pts), max(pts)
    pad = (b - a) * 0.06 or 1
    a, b = a - pad, b + pad

    def pct(v):
        return round((v - a) / (b - a) * 100, 2)
    step = _nice_step(b - a)
    first = math.ceil(a / step) * step
    ticks = []
    v = first
    while v <= b:
        ticks.append({"pct": pct(v), "label": f"${v:,.0f}"})
        v += step

    dots, lanes = [], []                         # lanes: last pct used per lane
    for i, f in sorted(enumerate(firms), key=lambda x: x[1].get("target") or 0):
        if not f.get("target"):
            continue
        p = pct(f["target"])
        lane = next((n for n, last in enumerate(lanes) if p - last >= 1.6), None)
        if lane is None:
            lane = len(lanes)
            lanes.append(p)
        else:
            lanes[lane] = p
        dots.append({"i": i, "pct": p, "lane": lane, "firm": f["firm"], "grade": f.get("grade"),
                     "bucket": f.get("bucket"), "target": f["target"]})
    upside = (mean / cur - 1) * 100 if cur else None
    return {
        "ticks": ticks, "dots": dots, "lanes": max(1, len(lanes)),
        "low": pct(lo), "high": pct(hi), "mean": pct(mean),
        "median": pct(med) if med else None, "current": pct(cur) if cur else None,
        "gap": (sorted((pct(cur), pct(mean))) if cur else None), "upside": upside,
    }


@_safe
def analysis(conn, ticker):
    trend, _ = companyinfo.get(conn, ticker, "analyst")
    targets, _ = companyinfo.get(conn, ticker, "targets")
    firms, _ = companyinfo.get(conn, ticker, "firm_ratings")
    firms = firms or []
    latest = trend[0] if trend else None
    score, label = consensus(latest) if latest else (None, None)
    cur = (targets or {}).get("current")
    for f in firms:
        f["vs_now"] = (f["target"] / cur - 1) * 100 if f.get("target") and cur else None
        f["action_label"] = ACTIONS.get(f.get("action"), "")
        f["target_move"] = (None if not (f.get("target") and f.get("prior_target"))
                            else "up" if f["target"] > f["prior_target"]
                            else "down" if f["target"] < f["prior_target"] else "same")
    calls = {k: sum(1 for f in firms if f.get("bucket") == k) for k in ("buy", "hold", "sell")}
    stats = []
    if targets:
        for k, name in (("low", "Lowest"), ("median", "Median"), ("mean", "Average"), ("high", "Highest")):
            v = targets.get(k)
            stats.append({"key": k, "label": name, "val": v,
                          "vs": (v / cur - 1) * 100 if v and cur else None})
    moves = {"up": sum(1 for f in firms if f.get("action") == "up"),
             "down": sum(1 for f in firms if f.get("action") == "down"),
             "raised": sum(1 for f in firms if f.get("target_move") == "up"),
             "lowered": sum(1 for f in firms if f.get("target_move") == "down")}
    return {"trend": trend or [], "latest": latest, "score": score, "label": label,
            "total": sum(latest.get(k, 0) for k, _ in RATINGS) if latest else 0,
            "ratings": RATINGS, "ratings_svg": ratings_svg(trend or []),
            "targets": targets, "stats": stats, "scale": target_scale(targets, firms),
            "firms": firms, "calls": calls, "moves": moves}

# ------------------------------------------------------------------ earnings

def _fmt(v, money):
    if v is None:
        return "—"
    if money:
        for d, u in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
            if abs(v) >= d:
                return f"${v / d:,.2f}{u}"
        return f"${v:,.0f}"
    return f"${v:,.2f}"


def est_actual_svg(points, money=False, width=760, height=240):
    """Estimate (hollow) vs actual (filled; green beat / red miss) per quarter.

    points: [{label, estimate, actual}] oldest first. A quarter with only an
    estimate is upcoming; one with only an actual has no consensus on record.
    """
    vals = [v for p in points for v in (p.get("estimate"), p.get("actual")) if v is not None]
    if len(points) < 2 or not vals:
        return ""
    lo, hi = min(vals + [0]), max(vals)
    if hi == lo:
        hi = lo + 1
    left, right, top, bottom = 64, 14, 16, 34
    pw = (width - left - right) / len(points)

    def y(v):
        return top + (hi - v) / (hi - lo) * (height - top - bottom)
    out = [f'<svg class="ea-chart" viewBox="0 0 {width} {height}" role="img" '
           f'aria-label="Estimate versus actual by quarter">']
    for i in range(5):                                   # gridlines + axis labels
        v = lo + (hi - lo) * i / 4
        out.append(f'<line class="ea-grid" x1="{left}" x2="{width - right}" y1="{y(v):.1f}" y2="{y(v):.1f}"/>'
                   f'<text class="ea-axis" x="{left - 8}" y="{y(v) + 4:.1f}">{escape(_fmt(v, money))}</text>')
    if lo < 0:
        out.append(f'<line class="ea-zero" x1="{left}" x2="{width - right}" y1="{y(0):.1f}" y2="{y(0):.1f}"/>')
    step = max(1, len(points) // 12)
    for i, p in enumerate(points):
        cx = left + pw * (i + 0.5)
        est, act = p.get("estimate"), p.get("actual")
        tip = f'{p["label"]}: actual {_fmt(act, money)}, estimate {_fmt(est, money)}'
        if est is not None and act is not None and est:
            tip += f" ({(act - est) / abs(est) * 100:+.1f}%)"
        out.append(f'<g class="ea-q" tabindex="0"><title>{escape(tip)}</title>'
                   f'<rect class="ea-hit" x="{cx - pw / 2:.1f}" y="{top}" width="{pw:.1f}" height="{height - top - bottom}"/>')
        if est is not None and act is not None:
            out.append(f'<line class="ea-gap" x1="{cx:.1f}" x2="{cx:.1f}" y1="{y(est):.1f}" y2="{y(act):.1f}"/>')
        if est is not None:
            out.append(f'<circle class="ea-est" cx="{cx:.1f}" cy="{y(est):.1f}" r="5.5"/>')
        if act is not None:
            cls = "beat" if est is None or act >= est else "miss"
            out.append(f'<circle class="ea-act ea-{cls if est is not None else "na"}" cx="{cx:.1f}" cy="{y(act):.1f}" r="5.5"/>')
        out.append("</g>")
        if i % step == 0 or i == len(points) - 1:
            out.append(f'<text class="ea-x" x="{cx:.1f}" y="{height - 12}">{escape(p["label"])}</text>')
    out.append("</svg>")
    return "".join(out)


def _qlabel(d):
    """'2026-11-17' -> "Nov '26": report dates, not fiscal quarters --
    fiscal calendars differ by company, a report date doesn't."""
    try:
        return datetime.strptime(d[:10], "%Y-%m-%d").strftime("%b '%y")
    except (TypeError, ValueError):
        return d or ""


@_safe
def earnings(conn, ticker, cik):
    eps, _ = companyinfo.get(conn, ticker, "eps_history")
    revest, _ = companyinfo.get(conn, ticker, "rev_estimates")
    eps = [e for e in (eps or [])][-24:]
    eps_points = [{"label": _qlabel(e["date"]), "estimate": e["estimate"], "actual": e["actual"]}
                  for e in eps]
    rows = conn.execute(
        "SELECT period_end, val FROM fundamentals WHERE cik = ? AND metric = 'revenue' "
        "AND period_type = 'Q' ORDER BY period_end DESC LIMIT 16", (cik,)).fetchall()
    rev_points = [{"label": datetime.strptime(r[0], "%Y-%m-%d").strftime("%b '%y"),
                   "estimate": None, "actual": r[1]} for r in reversed(rows)]
    # Forward consensus for the quarter in progress, as an estimate-only point.
    nxt = next((r for r in (revest or []) if r["period"] == "This quarter" and r.get("avg")), None)
    if nxt and rev_points:
        rev_points.append({"label": "Next", "estimate": nxt["avg"], "actual": None})
    beats = [e for e in eps if e["estimate"] is not None and e["actual"] is not None]
    return {
        "eps_svg": est_actual_svg(eps_points), "rev_svg": est_actual_svg(rev_points, money=True),
        "eps_rows": list(reversed(eps)), "rev_estimates": revest or [],
        "beat_rate": (sum(e["actual"] >= e["estimate"] for e in beats), len(beats)) if beats else None,
    }


# ------------------------------------------------------------------ holders

def _pct(v):
    return None if v is None else v * 100 if v <= 1 else v


def _arc(cx, cy, r_out, r_in, a0, a1):
    """SVG path for a donut segment from angle a0 to a1 (radians, 0 = 12 o'clock)."""
    import math as _m
    if a1 - a0 >= 2 * _m.pi - 1e-9:                    # a full ring: two halves
        mid = a0 + _m.pi
        return _arc(cx, cy, r_out, r_in, a0, mid) + " " + _arc(cx, cy, r_out, r_in, mid, a1)
    pt = lambda r, a: (cx + r * _m.sin(a), cy - r * _m.cos(a))   # noqa: E731
    large = 1 if a1 - a0 > _m.pi else 0
    (x0, y0), (x1, y1) = pt(r_out, a0), pt(r_out, a1)
    (x2, y2), (x3, y3) = pt(r_in, a1), pt(r_in, a0)
    return (f"M{x0:.2f},{y0:.2f} A{r_out},{r_out} 0 {large} 1 {x1:.2f},{y1:.2f} "
            f"L{x2:.2f},{y2:.2f} A{r_in},{r_in} 0 {large} 0 {x3:.2f},{y3:.2f} Z")


def donut_svg(slices, size=240, drill=None, whole=False):
    """Donut chart of [(label, pct, cls)], pct out of 100 (a remainder up to
    100 stays empty, unless whole=True scales the slices to a full ring). The slice whose cls == drill gets data-own-drill so a
    click can open its breakdown."""
    import math as _m
    total = sum(p for _l, p, _c in slices if p and p > 0)
    if not total:
        return ""
    scale = 100 / (total if whole else max(100, total))
    c, r_out, r_in = size / 2, size / 2 - 4, size / 2 * 0.58
    a, parts = 0.0, []
    for label, pct, cls in slices:
        if not pct or pct <= 0:
            continue
        sweep = 2 * _m.pi * pct * scale / 100
        attrs = f' data-own-drill="{cls}" tabindex="0" role="button"' if cls == drill else ""
        parts.append(f'<path class="pie-{cls}{" pie-drill" if attrs else ""}" d="{_arc(c, c, r_out, r_in, a, a + sweep)}"'
                     f'{attrs}><title>{html.escape(str(label))}: {pct:.1f}%</title></path>')
        a += sweep
    return (f'<svg class="own-pie" viewBox="0 0 {size} {size}" width="{size}" height="{size}" '
            f'role="img" aria-label="Ownership breakdown">{"".join(parts)}</svg>')


@_safe
def holders(conn, ticker):
    h, at = companyinfo.get(conn, ticker, "holders")
    if not h:
        return {"none": True}
    m = h.get("major", {})
    inst = _pct(m.get("institutionsPercentHeld"))
    ins = _pct(m.get("insidersPercentHeld"))
    split = None
    if inst is not None and ins is not None:
        retail = max(0.0, 100 - inst - ins)
        split = [("Institutions", inst, "inst"), ("Insiders", ins, "ins"),
                 ("Retail & other", retail, "ret")]
    for group in ("institutions", "funds"):
        for r in h.get(group, []):
            r["pct"] = _pct(r.get("pct"))
            r["change"] = _pct(r.get("change"))
    sub = None
    named = [r for r in h.get("institutions", []) if r.get("pct")]
    if inst and named:
        top = sorted(named, key=lambda r: r["pct"], reverse=True)[:10]
        sub = [(r["holder"], r["pct"], f"sub{i}") for i, r in enumerate(top)]
        rest = max(0.0, inst - sum(r["pct"] for r in top))
        if rest > 0.05:
            sub.append(("Other institutions", rest, "subo"))
    return {"split": split, "count": m.get("institutionsCount"), "sub": sub,
            "split_svg": donut_svg(split, drill="inst" if sub else None) if split else "",
            "sub_svg": donut_svg(sub, size=200, whole=True) if sub else "",
            "institutions": h.get("institutions", []), "funds": h.get("funds", []),
            "insiders": h.get("insiders", []), "as_of": (at or "")[:10]}


# ------------------------------------------------------------------ news

@_safe
def company_news(conn, ticker, days=30):
    """Stories about this company only: filed under its ticker by Finnhub
    AND naming it in the headline (the News tab's precision rule)."""
    t = newsfeed.tagger(conn)
    today = date.today()
    items = news.company(ticker, (today - timedelta(days=days)).isoformat(), today.isoformat())
    rows, seen = [], set()
    for it in items:
        key = it["headline"].strip().lower()
        if key in seen:
            continue
        tags = newsfeed.tags_for(it["headline"], t, given=[ticker])
        if any(c["ticker"] == ticker for c in tags):
            seen.add(key)
            rows.append({**it, "tags": tags})
    rows.sort(key=lambda r: r["datetime"] or datetime.min, reverse=True)
    # Cards: the four newest stories, preferring ones with a real picture
    # among the latest dozen -- an image-less card is just a grey box.
    recent = rows[:12]
    # Most stories arrive without a picture: read the article's own lead
    # image (og:image) for the newest ones that lack it.
    need = [r for r in recent[:8] if not r.get("image")]
    if need:
        found = news.article_images(conn, [r["url"] for r in need])
        for r in need:
            r["image"] = found.get(r["url"])
    cards = [r for r in recent if r.get("image")][:4]
    cards += [r for r in recent if r not in cards][:4 - len(cards)]
    cards.sort(key=lambda r: r["datetime"] or datetime.min, reverse=True)
    rest = [r for r in rows if r not in cards]
    return {"rows": rows, "cards": cards, "rest": rest,
            "has_key": bool(os.environ.get("FINNHUB_API_KEY"))}


# ------------------------------------------------------------------ timeline

# 8-K items worth a line on the timeline, in plain words.
ITEMS_8K = {
    "5.02": ("leadership", "Leadership change",
             "Director or officer departure, election or appointment (8-K item 5.02)"),
    "2.01": ("deal", "Acquisition or sale completed", "Completed acquisition or disposal of assets (8-K item 2.01)"),
    "1.01": ("deal", "Material agreement", "Entered a material definitive agreement (8-K item 1.01)"),
    "5.07": ("admin", "Shareholder vote", "Results of a shareholder vote (8-K item 5.07)"),
    "5.03": ("admin", "Bylaws or fiscal year change", "Amendment to articles, bylaws or fiscal year (8-K item 5.03)"),
}
# Whole verbs a company uses about its own product, not stems: "introduc"
# matched "Denies Introducing Her to...". Present/past tense only.
PRODUCT_RE = re.compile(r"\b(launch(es|ed)?|unveil(s|ed)?|debut(s|ed)?|introduces|introduced|"
                        r"rolls? out|rolled out|releases|released|announces new|unveiling)\b",
                        re.IGNORECASE)


def big_moves(conn, ticker, since):
    """Days whose close-to-close move was unusually large for this stock:
    at least 5% and at least 2.5 standard deviations of its own daily moves
    over the window, so a volatile stock's ordinary day doesn't qualify."""
    rows = conn.execute("SELECT date, close FROM prices WHERE ticker = ? AND date >= ? "
                        "AND close IS NOT NULL ORDER BY date", (ticker, since)).fetchall()
    moves = [(rows[i][0], rows[i][1] / rows[i - 1][1] - 1, rows[i][1])
             for i in range(1, len(rows)) if rows[i - 1][1]]
    if len(moves) < 30:
        return []
    sd = statistics.pstdev(m[1] for m in moves)
    out = [m for m in moves if abs(m[1]) >= max(0.05, 2.5 * sd)]
    out.sort(key=lambda m: -abs(m[1]))
    return out[:10]


def _why(conn, ticker, day, t):
    """The headline that most plausibly explains a move: stories about this
    company published from the day before through the day itself."""
    d = date.fromisoformat(day)
    items = news.company(ticker, (d - timedelta(days=1)).isoformat(), d.isoformat())
    for it in items:
        tags = newsfeed.tags_for(it["headline"], t, given=[ticker])
        if any(c["ticker"] == ticker for c in tags):
            return it
    return None


@_safe
def timeline(conn, ticker, cik):
    today = date.today()
    since = (today - timedelta(days=365)).isoformat()
    t = newsfeed.tagger(conn)
    events = []

    for day, move, close in big_moves(conn, ticker, since):
        why = _why(conn, ticker, day, t)
        events.append({"date": day, "kind": "move", "up": move > 0,
                       "title": f"Stock {'jumped' if move > 0 else 'fell'} {abs(move) * 100:.1f}% to ${close:,.2f}",
                       "detail": why["headline"] if why else "No company headline found for that day.",
                       "url": why["url"] if why else None, "source": why["source"] if why else None})

    eps, _ = companyinfo.get(conn, ticker, "eps_history")
    for e in eps or []:
        if e["date"] < since or e["date"] > today.isoformat():
            continue
        if e["actual"] is None:
            continue
        beat = e["estimate"] is None or e["actual"] >= e["estimate"]
        detail = f"EPS ${e['actual']:.2f}"
        if e["estimate"] is not None:
            detail += f" vs ${e['estimate']:.2f} expected"
        events.append({"date": e["date"], "kind": "results", "up": beat,
                       "title": "Quarterly results " + ("beat" if beat else "missed") + " estimates"
                       if e["estimate"] is not None else "Quarterly results reported",
                       "detail": detail, "url": None, "source": None})

    ua = os.environ.get("SEC_USER_AGENT")
    if ua and cik:
        try:
            recent = edgar.fetch_submissions(cik, ua).get("filings", {}).get("recent", {})
            for form, filed, items, acc, doc in zip(
                    recent.get("form", []), recent.get("filingDate", []), recent.get("items", []),
                    recent.get("accessionNumber", []), recent.get("primaryDocument", [])):
                if form != "8-K" or filed < since:
                    continue
                for code in (items or "").split(","):
                    hit = ITEMS_8K.get(code.strip())
                    if hit:
                        url = (f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/"
                               f"{acc.replace('-', '')}/{doc}")
                        events.append({"date": filed, "kind": hit[0], "up": None, "title": hit[1],
                                       "detail": hit[2], "url": url, "source": "SEC filing"})
        except Exception:                                 # noqa: BLE001
            pass                                          # EDGAR down: other events still show

    news_rows = company_news(conn, ticker, days=30).get("rows", [])
    for it in news_rows:
        h = it["headline"].lower()
        if PRODUCT_RE.search(h) and it.get("datetime"):
            events.append({"date": it["datetime"].strftime("%Y-%m-%d"), "kind": "product", "up": None,
                           "title": "Product news", "detail": it["headline"], "url": it["url"],
                           "source": it["source"]})
            if sum(e["kind"] == "product" for e in events) >= 5:
                break

    # One line per (date, kind, title): an 8-K often lists two items.
    uniq = {}
    for e in events:
        uniq.setdefault((e["date"], e["kind"], e["title"]), e)
    events = sorted(uniq.values(), key=lambda e: e["date"], reverse=True)
    return {"events": events, "since": since, "sec": bool(ua)}
