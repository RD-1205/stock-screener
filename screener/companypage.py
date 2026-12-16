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

from . import companyinfo, demo, edgar, news, newsfeed
from . import earnings as reports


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
    if demo.PUBLIC_DEMO:                 # no Yahoo / Finnhub profile: SEC and index facts only
        return _about_sec(conn, ticker)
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


def _about_sec(conn, ticker):
    gics = conn.execute("SELECT sector, sub_industry FROM gics WHERE ticker = ?", (ticker,)).fetchone()
    sic = conn.execute("SELECT sic_description FROM snapshot WHERE ticker = ?", (ticker,)).fetchone()
    members = [r[0] for r in conn.execute(
        "SELECT index_name FROM index_members WHERE ticker = ? ORDER BY index_slug", (ticker,))]
    return {"summary": None, "sector": gics[0] if gics else None,
            "industry": (gics[1] if gics else None) or (sic[0] if sic else None),
            "exchange": None, "indexes": members, "hq": None, "employees": None,
            "ipo": None, "website": None, "officers": [], "has_any": True}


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
    if money and min(vals) > 0:
        # Revenue: start near the lowest quarter, not $0 -- a 1% miss on a
        # $187B quarter is invisible on an axis that starts at zero.
        span = max(vals) - min(vals) or max(vals) * 0.1
        lo = max(0, min(vals) - span * 0.15)
        hi = max(vals) + span * 0.08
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
        last = len(points) - 1
        # every step-th label plus the last, skipping one that would sit on top of the last
        if i == last or (i % step == 0 and last - i >= max(2, step) * 0.75):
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


HOURS = {"bmo": "before the open", "amc": "after the close"}
# Headlines about a results release, not just any story that week.
EARNINGS_RE = re.compile(
    r"\b(earnings|results|quarter(ly)?|Q[1-4]|fiscal|EPS|revenue|sales|profit|guidance|"
    r"outlook|forecast|beats?|miss(es|ed)?|tops?|topped|falls? short|estimates?)\b",
    re.IGNORECASE)


def _surprise(actual, est):
    if actual is None or est is None or not est:
        return None
    return (actual - est) / abs(est) * 100


def _fq(e):
    """Finnhub's quarter/year are the company's FISCAL ones (Salesforce's
    Q3 2027 ended Oct 2026), so say "fiscal"."""
    return f"Fiscal Q{e['quarter']} {e['year']}" if e.get("quarter") and e.get("year") else None


def _previous_fq(day, upcoming):
    """The fiscal quarter a report covered, for a source that doesn't say
    (Yahoo): the quarter before the next scheduled one, provided the two
    reports are one quarter apart (40-120 days) -- otherwise unknown."""
    q, y = upcoming.get("quarter"), upcoming.get("year")
    if not (q and y):
        return None
    gap = (date.fromisoformat(upcoming["date"]) - date.fromisoformat(day)).days
    if not 40 <= gap <= 120:
        return None
    q, y = (q - 1, y) if q > 1 else (4, y - 1)
    return f"Fiscal Q{q} {y}"


def _month(iso):
    return datetime.strptime(iso[:10], "%Y-%m-%d").strftime("%b '%y")


def _revenue_points(conn, ticker, cik, ends, upcoming, revest):
    """Revenue per fiscal quarter, actual from our SEC figures, estimate
    from the reports we've kept (earnings_reports), so beat/miss shows for
    every quarter we have a consensus for. A quarter already reported but
    not yet filed comes from the report itself; the next one is estimate
    only. Returns (points, how many quarters have both)."""
    rows = conn.execute(
        "SELECT period_end, val FROM fundamentals WHERE cik = ? AND metric = 'revenue' "
        "AND period_type = 'Q' ORDER BY period_end DESC LIMIT 16", (cik,)).fetchall()
    rows = list(reversed(rows))
    kept = [r for r in reports.history(conn, ticker) if r["rev_est"] is not None]
    est = {}
    for r in kept:
        end = _quarter_for(ends, r["date"])
        if end:
            est[end] = r["rev_est"]
    points = [{"label": _month(end), "estimate": est.get(end), "actual": val} for end, val in rows]
    last_end = rows[-1][0] if rows else None
    # reported, 10-Q not in yet: the report's own figures
    for r in kept:
        if r["rev"] is not None and last_end and r["date"] > last_end and not _quarter_for(ends, r["date"]):
            guess = (date.fromisoformat(last_end) + timedelta(days=91)).isoformat()
            points.append({"label": _month(guess), "estimate": r["rev_est"], "actual": r["rev"]})
            break
    # the quarter in progress: the next report's consensus, else Yahoo's
    nxt = (upcoming or {}).get("rev_est")
    if not nxt:
        q = next((r for r in (revest or []) if r["period"] == "This quarter" and r.get("avg")), None)
        nxt = q["avg"] if q else None
    if nxt and points:
        points.append({"label": "Next", "estimate": nxt, "actual": None})
    scored = sum(1 for p in points if p["estimate"] is not None and p["actual"] is not None)
    return points, scored


def _days_apart(a, b):
    return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)


def _reaction(conn, ticker, day, hour):
    """The stock's move on the first session that could react: the report
    day itself for a before-the-open (or untimed) release, the next session
    for an after-the-close one. None until that session's close is in."""
    op = ">" if hour == "amc" else ">="
    row = conn.execute(f"SELECT date, close FROM prices WHERE ticker = ? AND date {op} ? "
                       "AND close IS NOT NULL ORDER BY date LIMIT 1", (ticker, day)).fetchone()
    if not row:
        return None
    prev = conn.execute("SELECT close FROM prices WHERE ticker = ? AND date < ? "
                        "AND close IS NOT NULL ORDER BY date DESC LIMIT 1", (ticker, row[0])).fetchone()
    if not prev or not prev[0]:
        return None
    return {"date": row[0], "pct": (row[1] / prev[0] - 1) * 100}


def _releases(cik):
    """Earnings press releases on EDGAR: 8-Ks carrying item 2.02 (Results
    of Operations), newest first, as (filed date, document url)."""
    ua = os.environ.get("SEC_USER_AGENT")
    if not (ua and cik):
        return []
    recent = (edgar.fetch_submissions(cik, ua) or {}).get("filings", {}).get("recent", {})
    out = []
    for form, filed, items, acc, doc in zip(
            recent.get("form", []), recent.get("filingDate", []), recent.get("items", []),
            recent.get("accessionNumber", []), recent.get("primaryDocument", [])):
        if form == "8-K" and "2.02" in (items or ""):
            out.append((filed, f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/"
                               f"{acc.replace('-', '')}/{doc}"))
    return out


def _release_for(releases, day):
    """The 8-K filed with a report: from the day before to 3 days after."""
    for filed, url in releases:
        try:
            gap = (date.fromisoformat(filed) - date.fromisoformat(day)).days
        except (TypeError, ValueError):
            continue
        if -1 <= gap <= 3:
            return url
    return None


def earnings_news(conn, ticker, day=None, limit=6):
    """Stories about this company's results: earnings words in the headline,
    published around the report (a day before to five after) when there is
    one, otherwise the most recent such stories in the last month."""
    rows = [r for r in company_news(conn, ticker, days=30).get("rows", [])
            if EARNINGS_RE.search(r["headline"])]
    if day:
        try:
            d = date.fromisoformat(day)
            near = [r for r in rows if r.get("datetime")
                    and -1 <= (r["datetime"].date() - d).days <= 5]
            if near:
                return near[:limit]
        except ValueError:
            pass
    return rows[:limit]


def _earnings_data(conn, ticker):
    """(calendar rows, eps history), each refreshed sooner when a report is
    due or just out, so the page shows new results within the hour."""
    today = date.today().isoformat()
    cal, _ = companyinfo.get(conn, ticker, "fh_earnings")
    cal = cal or []
    # Due today (or overdue) with no actual yet: look again every 15 minutes.
    if any(e["date"] <= today and e["eps"] is None for e in cal):
        cal, _ = companyinfo.get(conn, ticker, "fh_earnings", max_age_days=1 / 96)
        cal = cal or []
    try:
        reports.record(conn, ticker, cal)       # keep it: the free calendar forgets after a month
    except Exception:                           # noqa: BLE001
        pass                                    # table not created yet / DB busy
    eps, _ = companyinfo.get(conn, ticker, "eps_history")
    eps = list(eps or [])
    newest = max((e["date"] for e in cal if e["eps"] is not None), default=None)

    def known(rows):
        return any(_days_apart(newest, e["date"]) <= 3 for e in rows if e["actual"] is not None)
    if newest and not known(eps):
        # Finnhub has a result Yahoo's history doesn't yet: refetch it (at
        # most hourly) and add the new quarter ourselves meanwhile.
        eps, _ = companyinfo.get(conn, ticker, "eps_history", max_age_days=1 / 24)
        eps = list(eps or [])
        if not known(eps):
            c = next(e for e in cal if e["date"] == newest)
            eps = [e for e in eps if _days_apart(newest, e["date"]) > 3]
            eps.append({"date": newest, "estimate": c["eps_est"], "actual": c["eps"],
                        "surprise": _surprise(c["eps"], c["eps_est"])})
            eps.sort(key=lambda e: e["date"])
    return cal, eps


def _quarter_ends(conn, cik):
    """Every fiscal quarter end we hold figures for, oldest first."""
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT period_end FROM fundamentals WHERE cik = ? AND period_type = 'Q' "
        "AND metric = 'revenue' ORDER BY period_end", (cik,))]


def _quarter_for(ends, day):
    """The quarter a report covered: the latest quarter end in the 100 days
    before it. None when that quarter's 10-Q/10-K isn't in yet."""
    try:
        lo = (date.fromisoformat(day) - timedelta(days=100)).isoformat()
    except (TypeError, ValueError):
        return None
    hits = [e for e in ends if lo < e < day]
    return hits[-1] if hits else None


def _sec_quarter(conn, cik, day):
    """The quarter a report covers, from our own SEC figures: the latest
    quarter ending in the 100 days before the report date. Revenue and net
    income with growth on the same quarter a year earlier. None until the
    10-Q/10-K is filed and ingested (usually days to weeks after the release)."""
    lo = (date.fromisoformat(day) - timedelta(days=100)).isoformat()
    row = conn.execute("SELECT MAX(period_end) FROM fundamentals WHERE cik = ? AND period_type = 'Q' "
                       "AND metric = 'revenue' AND period_end > ? AND period_end < ?",
                       (cik, lo, day)).fetchone()
    if not row or not row[0]:
        return None
    end = row[0]
    out = {"period_end": end}
    for m in ("revenue", "net_income", "eps_diluted"):
        cur = conn.execute("SELECT val FROM fundamentals WHERE cik = ? AND period_type = 'Q' "
                           "AND metric = ? AND period_end = ?", (cik, m, end)).fetchone()
        ago = conn.execute("SELECT val FROM fundamentals WHERE cik = ? AND period_type = 'Q' "
                           "AND metric = ? AND period_end BETWEEN date(?, '-375 days') AND date(?, '-355 days') "
                           "ORDER BY period_end DESC LIMIT 1", (cik, m, end, end)).fetchone()
        v = cur[0] if cur else None
        out[m] = v
        out[m + "_yoy"] = ((v / ago[0] - 1) * 100) if v is not None and ago and ago[0] and ago[0] > 0 else None
    return out


@_safe
def earnings(conn, ticker, cik):
    """Everything for the Earnings tab: the latest result (as much of it as
    is known -- EPS alone is still worth showing), the stock's reaction,
    the press release on EDGAR, stories about the results, the next date,
    and the estimate-vs-actual history."""
    today = date.today().isoformat()
    cal, eps = _earnings_data(conn, ticker)
    revest, _ = companyinfo.get(conn, ticker, "rev_estimates")
    try:
        releases = _releases(cik)
    except Exception:                                     # noqa: BLE001
        releases = []                                     # EDGAR down: the rest still shows

    latest = None
    rep = [e for e in cal if e["eps"] is not None or e["rev"] is not None]
    if rep:
        e = rep[-1]
        latest = {"date": e["date"], "hour": HOURS.get(e["hour"], ""), "raw_hour": e["hour"],
                  "fq": _fq(e), "eps": e["eps"], "eps_est": e["eps_est"],
                  "rev": e["rev"], "rev_est": e["rev_est"], "source": "third-party data"}
    else:
        past = [e for e in eps if e["actual"] is not None and e["date"] <= today]
        if past:
            e = past[-1]
            latest = {"date": e["date"], "hour": HOURS.get(e.get("hour"), ""),
                      "raw_hour": e.get("hour") or "", "fq": None,
                      "eps": e["actual"], "eps_est": e["estimate"], "rev": None, "rev_est": None,
                      "source": "third-party data"}
    if latest:
        latest["eps_surprise"] = _surprise(latest["eps"], latest["eps_est"])
        latest["rev_surprise"] = _surprise(latest["rev"], latest["rev_est"])
        s = latest["eps_surprise"]
        latest["beat"] = None if s is None else s >= 0
        latest["reaction"] = _reaction(conn, ticker, latest["date"], latest["raw_hour"])
        latest["release"] = _release_for(releases, latest["date"])
        latest["days_ago"] = (date.today() - date.fromisoformat(latest["date"])).days
        latest["sec_q"] = _sec_quarter(conn, cik, latest["date"])

    upcoming = None
    nxt = [e for e in cal if e["eps"] is None and e["rev"] is None and e["date"] >= today]
    if nxt:
        e = nxt[0]
        upcoming = {"date": e["date"], "hour": HOURS.get(e["hour"], ""), "fq": _fq(e),
                    "quarter": e.get("quarter"), "year": e.get("year"),
                    "eps_est": e["eps_est"], "rev_est": e["rev_est"]}
    else:
        fut = [e for e in eps if e["actual"] is None and e["date"] >= today]
        if fut:
            upcoming = {"date": fut[0]["date"], "hour": "", "fq": None,
                        "eps_est": fut[0]["estimate"], "rev_est": None}
    if upcoming:
        upcoming["days"] = (date.fromisoformat(upcoming["date"]) - date.today()).days
    if latest and not latest["fq"] and upcoming:
        latest["fq"] = _previous_fq(latest["date"], upcoming)
    # The next report leads once it is nearer than the last one is old:
    # by then the last quarter's numbers are the background, not the news.
    d_next_first = bool(latest and upcoming and upcoming["days"] < latest["days_ago"])

    hist = eps[-24:]
    eps_points = [{"label": _qlabel(e["date"]), "estimate": e["estimate"], "actual": e["actual"]}
                  for e in hist]
    ends = _quarter_ends(conn, cik)
    rev_points, rev_scored = _revenue_points(conn, ticker, cik, ends, upcoming, revest)
    beats = [e for e in hist if e["estimate"] is not None and e["actual"] is not None]
    table = [{**e, "surprise": _surprise(e["actual"], e["estimate"]),
              "release": _release_for(releases, e["date"]),
              "period_end": _quarter_for(ends, e["date"])}
             for e in reversed(hist) if e["actual"] is not None]
    return {
        "latest": latest, "upcoming": upcoming, "next_first": d_next_first,
        "news": earnings_news(conn, ticker, latest["date"] if latest else None),
        "eps_svg": est_actual_svg(eps_points), "rev_svg": est_actual_svg(rev_points, money=True),
        "rev_scored": rev_scored,
        "table": table[:12], "rev_estimates": revest or [],
        "beat_rate": (sum(e["actual"] >= e["estimate"] for e in beats), len(beats)) if beats else None,
        "sec": bool(os.environ.get("SEC_USER_AGENT")), "cik": cik,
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
        found = news.article_images(conn, [r.get("source_url") or r["url"] for r in need])
        for r in need:
            r["image"] = found.get(r.get("source_url") or r["url"])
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
    t = None if demo.PUBLIC_DEMO else newsfeed.tagger(conn)
    events = []

    sec_only = demo.PUBLIC_DEMO          # 8-K filings only: no price moves, news or estimates
    for day, move, close in ([] if sec_only else big_moves(conn, ticker, since)):
        why = _why(conn, ticker, day, t)
        events.append({"date": day, "kind": "move", "up": move > 0,
                       "title": f"Stock {'jumped' if move > 0 else 'fell'} {abs(move) * 100:.1f}% to ${close:,.2f}",
                       "detail": why["headline"] if why else "No company headline found for that day.",
                       "url": why["url"] if why else None, "source": why["source"] if why else None})

    eps = [] if sec_only else companyinfo.get(conn, ticker, "eps_history")[0]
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

    news_rows = [] if sec_only else company_news(conn, ticker, days=30).get("rows", [])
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
