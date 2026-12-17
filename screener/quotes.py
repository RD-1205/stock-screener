"""
Intraday quotes: the price header on a company page and the ticker tape.

A thin adapter with a fallback:

  finnhub   Last trade, seconds old during market hours (measured 2026-12:
            ~10-20s behind). Free tier, 60 req/min. The free tier is for
            personal, non-commercial use -- a public launch needs a licensed
            feed or deliberately delayed prices (docs/DESIGN-SPEC.md §7.1).
  close     Last close from our own `prices` table. Always available, needs
            nothing.

Every quote carries a `label` and, from Finnhub, `ts` (the trade's unix
time), so the UI always says how current a figure is rather than implying
it: "Near real-time" while trades are fresh, "Market closed" outside NYSE
hours (nights, weekends, holidays), and "Last trade" when the market is open
but the newest trade is over 15 minutes old (halted, thin trading).
"""

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

FINNHUB_URL = "https://finnhub.io/api/v1/quote?symbol={sym}&token={key}"

LABELS = {
    "finnhub": "Near real-time",
    "stale": "Last trade",
    "closed": "Market closed",
    "close": "At close",
}
FRESH_SECS = 15 * 60    # newer than this is "Near real-time"

_cache = {}
CACHE_TTL = 30          # seconds; pages poll every 60s, so a poll never sees a quote older than 30s


def _nth_weekday(year, month, weekday, n):
    """The nth (1-based; -1 = last) given weekday (Mon=0) of a month."""
    from datetime import date, timedelta
    if n > 0:
        d = date(year, month, 1)
        d += timedelta(days=(weekday - d.weekday()) % 7)
        return d + timedelta(weeks=n - 1)
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    d = nxt - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def _easter(year):
    """Gregorian Easter Sunday (anonymous algorithm)."""
    from datetime import date
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    return date(year, month, (h + l - 7 * m + 114) % 31 + 1)


def nyse_holidays(year):
    """Full-day NYSE closures. Fixed-date holidays on a Saturday are observed
    the Friday before, on a Sunday the Monday after -- except New Year's Day,
    which the NYSE does not move back into the previous year."""
    from datetime import date, timedelta

    def observed(d, back=True):
        if d.weekday() == 5:
            return d - timedelta(days=1) if back else None
        if d.weekday() == 6:
            return d + timedelta(days=1)
        return d

    days = {
        observed(date(year, 1, 1), back=False),
        _nth_weekday(year, 1, 0, 3),               # Martin Luther King Jr. Day
        _nth_weekday(year, 2, 0, 3),               # Washington's Birthday
        _easter(year) - timedelta(days=2),         # Good Friday
        _nth_weekday(year, 5, 0, -1),              # Memorial Day
        observed(date(year, 6, 19)),               # Juneteenth
        observed(date(year, 7, 4)),                # Independence Day
        _nth_weekday(year, 9, 0, 1),               # Labor Day
        _nth_weekday(year, 11, 3, 4),              # Thanksgiving
        observed(date(year, 12, 25)),              # Christmas
    }
    days.discard(None)
    return days


def market_open(now=None):
    """True during the NYSE regular session: 9:30-16:00 New York time on a
    weekday that isn't a market holiday. (Half-day early closes are treated
    as full days; a quote then just reads "Last trade" for those hours.)"""
    from datetime import datetime, time as dtime
    from zoneinfo import ZoneInfo
    ny = ZoneInfo("America/New_York")
    t = (now or datetime.now(ny)).astimezone(ny)
    if t.weekday() >= 5 or t.date() in nyse_holidays(t.year):
        return False
    return dtime(9, 30) <= t.time() < dtime(16, 0)


def provider():
    """finnhub when a key is present, otherwise last close. No config needed."""
    return "finnhub" if os.environ.get("FINNHUB_API_KEY") else "close"


def label():
    p = provider()
    if p == "finnhub" and not market_open():
        return LABELS["closed"]
    return LABELS[p]


def _finnhub_quote(symbol, key, timeout=8):
    from datetime import datetime, timezone

    url = FINNHUB_URL.format(sym=urllib.parse.quote(symbol.upper()), key=key)
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read())
    # Finnhub: c=current, d=change, dp=change %, pc=previous close, t=unix ts.
    # An unknown symbol returns zeros rather than a 404, so treat 0 as absent.
    if not d or not d.get("c"):
        return None
    as_of, ts, label = None, None, LABELS["finnhub"]
    if d.get("t"):
        ts = int(d["t"])
        as_of = datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat()
    if not market_open():
        label = LABELS["closed"]
    elif ts and time.time() - ts > FRESH_SECS:
        label = LABELS["stale"]
    return {
        "price": float(d["c"]),
        "change": float(d.get("d") or 0.0),
        "change_pct": float(d.get("dp") or 0.0),
        "source": "live",
        "label": label,
        "as_of": as_of,
        "ts": ts,
    }


def _health(kind, exc=None):
    """One-line health record; can never break a page."""
    try:
        from . import health
        health.ok("quotes") if kind == "ok" else health.fail_exc("quotes", exc)
    except Exception:                               # noqa: BLE001
        pass


def get(conn, symbols, fresh=False):
    """Return {symbol: quote} for a list of tickers.

    Never raises. A dead provider degrades to last close rather than taking
    the whole landing page down with it -- a ticker tape is decoration and
    must not be able to break the page it sits on.
    """
    from . import series

    out = {}
    key = os.environ.get("FINNHUB_API_KEY")
    now = time.monotonic()

    for sym in symbols:
        sym = sym.upper()
        hit = _cache.get(sym)
        if hit and not fresh and now - hit[0] < CACHE_TTL:
            out[sym] = hit[1]
            continue

        quote = None
        if key:
            try:
                quote = _finnhub_quote(sym, key)
                _health("ok")
            except Exception as e:                  # noqa: BLE001
                quote = None                        # fall through to close
                _health("fail", e)

        if quote is None:
            eod = series.latest_change(conn, sym)
            if eod:
                quote = {
                    "price": eod["price"],
                    "change": eod["change"],
                    "change_pct": eod["change_pct"],
                    "source": "close",
                    "label": LABELS["close"],
                    "as_of": eod["date"],
                }

        if quote:
            _cache[sym] = (now, quote)
            out[sym] = quote

    return out
