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
it: "Near real-time" while trades are fresh, "Last trade" once the newest
one is more than 15 minutes old (market closed, halted, thin trading).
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
    "close": "At close",
}
FRESH_SECS = 15 * 60    # newer than this is "Near real-time"

_cache = {}
CACHE_TTL = 30          # seconds; pages poll every 60s, so a poll never sees a quote older than 30s


def provider():
    """finnhub when a key is present, otherwise last close. No config needed."""
    return "finnhub" if os.environ.get("FINNHUB_API_KEY") else "close"


def label():
    return LABELS[provider()]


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
        if time.time() - ts > FRESH_SECS:
            label = LABELS["stale"]
    return {
        "price": float(d["c"]),
        "change": float(d.get("d") or 0.0),
        "change_pct": float(d.get("dp") or 0.0),
        "source": "finnhub",
        "label": label,
        "as_of": as_of,
        "ts": ts,
    }


def get(conn, symbols):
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
        if hit and now - hit[0] < CACHE_TTL:
            out[sym] = hit[1]
            continue

        quote = None
        if key:
            try:
                quote = _finnhub_quote(sym, key)
            except Exception:                       # noqa: BLE001
                quote = None                        # fall through to close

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
