"""Server-rendered SVG charts and the history data behind them."""

import html
import math

from screener import sentiment
from web.formatting import fmt_money


HISTORY_METRICS = ["revenue", "gross_profit", "operating_income", "net_income",
                   "eps_diluted", "operating_cash_flow", "total_assets",
                   "total_equity"]


def annual_history(conn, cik, limit_years=10):
    rows = conn.execute(
        "SELECT period_end, metric, val FROM fundamentals "
        "WHERE cik=? AND period_type IN ('FY','INSTANT') ORDER BY period_end",
        (cik,),
    ).fetchall()
    by_year = {}
    for r in rows:
        if r["metric"] not in HISTORY_METRICS:
            continue
        by_year.setdefault(r["period_end"][:4], {})[r["metric"]] = r["val"]
    years = sorted(by_year)[-limit_years:]
    return [(y, {m: by_year[y].get(m) for m in HISTORY_METRICS}) for y in years]


def bar_chart(pairs, width=560, height=160):
    """Server-rendered SVG. No JS-required-to-render, no chart library, no
    CDN -- every value is a real text label baked into the markup, visible
    with zero interaction. A small amount of JS (app.js) additionally makes
    each bar clickable/tappable/focusable, showing the exact underlying
    number (no B/M/K rounding) in a caption the template renders alongside
    this -- same interaction pattern as the mood gauge's zone bands, so a
    hover/press/keyboard-focus habit learned on one chart works on both.
    """
    pairs = [(y, v) for y, v in pairs if v is not None]
    if not pairs:
        return ""
    top = max(v for _, v in pairs) or 1
    n = len(pairs)
    bw = width / max(n, 1) * 0.6
    gap = width / max(n, 1)
    bars = []
    for i, (year, val) in enumerate(pairs):
        h = max(2.0, (val / top) * (height - 46))
        x = i * gap + (gap - bw) / 2
        y = height - h - 16
        label = fmt_money(val)
        exact = f"{val:,.0f}"
        bars.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{h:.1f}" '
            f'rx="2" class="bar chart-bar" tabindex="0" '
            f'data-label="{year}" data-value="{label}" data-exact="{exact}">'
            f'<title>{year}: {label} ({exact})</title></rect>'
            f'<text x="{x + bw/2:.1f}" y="{max(y - 6, 11):.1f}" class="val-lbl">{label}</text>'
            f'<text x="{x + bw/2:.1f}" y="{height - 3}" class="lbl">{year}</text>'
        )
    return (f'<svg viewBox="0 0 {width} {height}" class="chart" '
            f'preserveAspectRatio="none">{"".join(bars)}</svg>')


# score 0-100 -> zone slug, matching screener.sentiment.ZONES exactly so the
# arc segments and the text label always agree with each other.
_MOOD_ZONE_SLUGS = [z[2] for z in sentiment.ZONES]


def _polar(cx, cy, r, score):
    """A point on the gauge arc for a 0-100 score.

    Score 0 sits at the left end of the semicircle (180 deg, math
    convention), 100 at the right end (0 deg), 50 straight up (90 deg) --
    left-to-right reads fear-to-greed the way the linear bar already did.
    SVG y grows downward, so the y term is subtracted rather than added.
    """
    angle = math.radians(180 - (score / 100.0) * 180)
    return cx + r * math.cos(angle), cy - r * math.sin(angle)


def mood_gauge_svg(composite, width=300, height=180):
    """Server-rendered semicircle dial: 5 coloured zone bands, a needle at
    the current score. No chart library -- same approach as bar_chart()
    above. Each band carries its label/description as data attributes
    (`web/static/js/app.js` reads them) so hovering or tapping a colour
    explains what it means, and a plain `<title>` covers browsers/inputs
    that skip the JS tooltip entirely."""
    cx, cy = width / 2, height - 20
    r_out, r_in = height - 40, height - 75

    bands = []
    for i, (_lo, _hi, slug, label, desc) in enumerate(sentiment.ZONES):
        lo, hi = i * 20, (i + 1) * 20
        x1o, y1o = _polar(cx, cy, r_out, lo)
        x2o, y2o = _polar(cx, cy, r_out, hi)
        x1i, y1i = _polar(cx, cy, r_in, lo)
        x2i, y2i = _polar(cx, cy, r_in, hi)
        label_esc, desc_esc = html.escape(label), html.escape(desc)
        bands.append(
            f'<path class="mood-arc mood-arc-{slug}" tabindex="0" '
            f'data-zone-label="{label_esc}" data-zone-desc="{desc_esc}" d="'
            f'M {x1o:.1f} {y1o:.1f} '
            f'A {r_out:.1f} {r_out:.1f} 0 0 1 {x2o:.1f} {y2o:.1f} '
            f'L {x2i:.1f} {y2i:.1f} '
            f'A {r_in:.1f} {r_in:.1f} 0 0 0 {x1i:.1f} {y1i:.1f} Z">'
            f'<title>{label_esc}: {desc_esc}</title></path>'
        )

    score = max(0.0, min(100.0, composite))
    nx, ny = _polar(cx, cy, r_out + 8, score)
    needle = (
        f'<line x1="{cx}" y1="{cy}" x2="{nx:.1f}" y2="{ny:.1f}" class="mood-needle"/>'
        f'<circle cx="{cx}" cy="{cy}" r="6" class="mood-needle-hub"/>'
    )

    return (f'<svg viewBox="0 0 {width} {height}" class="mood-dial" '
            f'role="img" aria-label="Market mood: {score:.0f} out of 100">'
            f'{"".join(bands)}{needle}</svg>')
