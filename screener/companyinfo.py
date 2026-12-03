"""Company data that SEC filings don't carry: logo, description, analyst
ratings and price targets, earnings estimates, shareholders.

Sources, chosen by what each gives for free (checked 2026-12-01):
  - Finnhub  profile2 (logo, exchange, IPO date, web URL), recommendation
             trends (analyst rating counts by month). Its price-target and
             ownership endpoints are paid -- 403 on the free key.
  - Yahoo    via yfinance: business description, sector/industry, HQ,
             employees, price targets (mean/median/high/low), ~24 quarters
             of EPS estimate vs actual, forward revenue estimates, major
             holders (insider / institution %), top institutions and funds.

Every kind is cached in `company_info` with its own freshness window, so a
page view reads the database, never an API, once a kind has been fetched;
a failed fetch keeps serving the last good copy. Nothing here invents a
number: a kind the source doesn't have is stored as NULL and the page says
"not available" rather than showing a placeholder.
"""

import json
import math
import os
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

FINNHUB = "https://finnhub.io/api/v1/{path}?{query}&token={key}"

# kind -> days a fetched copy stays fresh
TTL_DAYS = {
    "fh_profile": 30, "yh_profile": 30,
    "analyst": 1, "targets": 1, "firm_ratings": 1, "eps_history": 1, "rev_estimates": 1,
    "holders": 7,
    # The report dates and results around now. Short, because the point is
    # to show a company's numbers within the hour of it posting them.
    "fh_earnings": 1 / 24,
}


def _now():
    return datetime.now(timezone.utc)


def _clean(v):
    """JSON-safe: NaN/inf -> None, numpy/pandas scalars -> Python."""
    if v is None:
        return None
    if hasattr(v, "item"):
        try:
            v = v.item()
        except (ValueError, AttributeError):
            pass
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    if hasattr(v, "isoformat"):
        return v.isoformat()[:10]
    return v


def _finnhub(path, **query):
    key = os.environ.get("FINNHUB_API_KEY")
    if not key:
        return None
    url = FINNHUB.format(path=path, query=urllib.parse.urlencode(query), key=key)
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def _yf(ticker):
    import yfinance as yf                         # optional dependency, imported lazily
    return yf.Ticker(ticker)


# ------------------------------------------------------------------ fetchers
# Each returns a JSON-able value, or None when the source has nothing for
# this ticker. Raising means "couldn't ask" and keeps any older cached copy.

def fetch_fh_profile(ticker):
    p = _finnhub("stock/profile2", symbol=ticker)
    if not p or not p.get("name"):
        return None
    return {"name": p.get("name"), "logo": p.get("logo") or None,
            "exchange": p.get("exchange"), "ipo": p.get("ipo"),
            "website": p.get("weburl"), "country": p.get("country"),
            "industry": p.get("finnhubIndustry")}


EXCHANGES = {"NMS": "Nasdaq Global Select", "NGM": "Nasdaq Global Market",
             "NCM": "Nasdaq Capital Market", "NYQ": "New York Stock Exchange",
             "ASE": "NYSE American", "PCX": "NYSE Arca", "BTS": "Cboe BZX"}


def fetch_yh_profile(ticker):
    info = _yf(ticker).info or {}
    if not info.get("longBusinessSummary") and not info.get("sector"):
        return None
    officers = [{"name": o.get("name"), "title": o.get("title")}
                for o in (info.get("companyOfficers") or [])[:5] if o.get("name")]
    return {
        "summary": info.get("longBusinessSummary"),
        "sector": info.get("sector"), "industry": info.get("industry"),
        "exchange": EXCHANGES.get(info.get("exchange"), info.get("fullExchangeName")),
        "website": info.get("website"), "employees": _clean(info.get("fullTimeEmployees")),
        "city": info.get("city"), "state": info.get("state"), "country": info.get("country"),
        "officers": officers,
    }


def fetch_analyst(ticker):
    """Rating counts per month, newest first (Finnhub recommendation trends)."""
    rows = _finnhub("stock/recommendation", symbol=ticker) or []
    out = [{"period": r.get("period"), "strong_buy": r.get("strongBuy", 0),
            "buy": r.get("buy", 0), "hold": r.get("hold", 0), "sell": r.get("sell", 0),
            "strong_sell": r.get("strongSell", 0)} for r in rows[:6]]
    return out or None


def fetch_targets(ticker):
    t = _yf(ticker).analyst_price_targets or {}
    out = {k: _clean(t.get(k)) for k in ("current", "mean", "median", "high", "low")}
    return out if out.get("mean") else None


# Every firm words its rating its own way; three buckets are what a reader
# compares. Anything unrecognised stays None and shows as written, uncoloured.
_GRADE_BUCKET = {}
for _bucket, _names in {
    "buy": ("strong buy", "buy", "long-term buy", "overweight", "outperform", "market outperform",
            "sector outperform", "positive", "accumulate", "add", "top pick", "conviction buy",
            "speculative buy", "moderate buy"),
    "hold": ("hold", "neutral", "equal-weight", "equal weight", "market perform", "sector perform",
             "peer perform", "perform", "in-line", "sector weight", "mixed", "market weight"),
    "sell": ("sell", "strong sell", "underweight", "underperform", "reduce", "negative",
             "sector underperform", "market underperform", "moderate sell"),
}.items():
    for _n in _names:
        _GRADE_BUCKET[_n] = _bucket


def grade_bucket(grade):
    return _GRADE_BUCKET.get((grade or "").strip().lower())


def fetch_firm_ratings(ticker, days=365):
    """Each firm's latest rating and price target from the last year, newest
    first (Yahoo upgrades/downgrades). A firm that re-rated five times shows
    once, as it stands now."""
    df = _yf(ticker).upgrades_downgrades
    if df is None or df.empty:
        return None
    cutoff = _now().date() - timedelta(days=days)
    out, seen = [], set()
    for when, r in df.sort_index(ascending=False).iterrows():
        day = when.date() if hasattr(when, "date") else None
        if day is None or day < cutoff:
            continue
        firm = (r.get("Firm") or "").strip()
        if not firm or firm.lower() in seen:
            continue
        seen.add(firm.lower())
        target, prior = _clean(r.get("currentPriceTarget")), _clean(r.get("priorPriceTarget"))
        to = (r.get("ToGrade") or "").strip()
        out.append({
            "firm": firm, "date": day.isoformat(), "grade": to or None,
            "from_grade": (r.get("FromGrade") or "").strip() or None,
            "bucket": grade_bucket(to), "action": r.get("Action") or None,
            "target": target if target else None, "prior_target": prior if prior else None,
            "target_action": (r.get("priceTargetAction") or "").strip() or None,
        })
    return out or None


def fetch_eps_history(ticker):
    """Past and next quarters' EPS estimate vs reported, oldest first."""
    df = _yf(ticker).get_earnings_dates(limit=32)
    if df is None or df.empty:
        return None
    rows = []
    for ts, r in df.iterrows():
        # Yahoo stamps the release time (New York): 16:00 or later is after
        # the close, before 9:30 is before the open.
        hm = ts.hour * 60 + ts.minute
        hour = "amc" if hm >= 16 * 60 else "bmo" if 0 < hm < 9 * 60 + 30 else ""
        rows.append({"date": ts.strftime("%Y-%m-%d"), "hour": hour,
                     "estimate": _clean(r.get("EPS Estimate")),
                     "actual": _clean(r.get("Reported EPS")),
                     "surprise": _clean(r.get("Surprise(%)"))})
    rows = [r for r in rows if r["estimate"] is not None or r["actual"] is not None]
    rows.sort(key=lambda r: r["date"])
    return rows or None


def fetch_fh_earnings(ticker):
    """This company's recent and upcoming reports from Finnhub's earnings
    calendar: date, timing, fiscal quarter, and EPS + revenue estimate and
    actual. Free tier only looks back about two months, so this is "the
    latest result and the next date"; the long EPS history is Yahoo's."""
    from datetime import date
    today = date.today()
    r = _finnhub("calendar/earnings", symbol=ticker,
                 **{"from": (today - timedelta(days=75)).isoformat(),
                    "to": (today + timedelta(days=120)).isoformat()})
    if r is None:
        return None
    rows = [{
        "date": e.get("date"), "hour": e.get("hour") or "",
        "quarter": e.get("quarter"), "year": e.get("year"),
        "eps_est": _clean(e.get("epsEstimate")), "eps": _clean(e.get("epsActual")),
        "rev_est": _clean(e.get("revenueEstimate")), "rev": _clean(e.get("revenueActual")),
    } for e in r.get("earningsCalendar") or [] if e.get("date")]
    rows.sort(key=lambda e: e["date"])
    return rows or None


def fetch_rev_estimates(ticker):
    """Consensus revenue for the current and next quarter/year (Yahoo only
    publishes forward estimates; there is no free history of past ones)."""
    df = _yf(ticker).revenue_estimate
    if df is None or df.empty:
        return None
    labels = {"0q": "This quarter", "+1q": "Next quarter", "0y": "This fiscal year",
              "+1y": "Next fiscal year"}
    out = []
    for period, r in df.iterrows():
        out.append({"period": labels.get(period, period), "avg": _clean(r.get("avg")),
                    "low": _clean(r.get("low")), "high": _clean(r.get("high")),
                    "analysts": _clean(r.get("numberOfAnalysts")),
                    "growth": _clean(r.get("growth"))})
    return out


def _table(df, cols):
    if df is None or getattr(df, "empty", True):
        return []
    out = []
    for _, r in df.iterrows():
        out.append({k: _clean(r.get(src)) for k, src in cols.items()})
    return out


def fetch_holders(ticker):
    t = _yf(ticker)
    major = {}
    mh = t.major_holders
    if mh is not None and not mh.empty:
        for name, r in mh.iterrows():
            major[str(name)] = _clean(r.iloc[0])
    cols = {"holder": "Holder", "shares": "Shares", "value": "Value", "pct": "pctHeld",
            "change": "pctChange", "date": "Date Reported"}
    institutions = _table(t.institutional_holders, cols)
    funds = _table(t.mutualfund_holders, cols)
    insiders = _table(t.insider_roster_holders, {
        "holder": "Name", "title": "Position", "shares": "Shares Owned Directly",
        "date": "Latest Transaction Date", "last": "Most Recent Transaction"})
    if not major and not institutions:
        return None
    return {"major": major, "institutions": institutions, "funds": funds, "insiders": insiders}


FETCHERS = {
    "fh_profile": fetch_fh_profile, "yh_profile": fetch_yh_profile,
    "analyst": fetch_analyst, "targets": fetch_targets, "firm_ratings": fetch_firm_ratings,
    "eps_history": fetch_eps_history, "rev_estimates": fetch_rev_estimates,
    "holders": fetch_holders, "fh_earnings": fetch_fh_earnings,
}


# ------------------------------------------------------------------ cache

def _read(conn, ticker, kind):
    try:
        return conn.execute("SELECT fetched_at, data FROM company_info WHERE ticker = ? AND kind = ?",
                            (ticker, kind)).fetchone()
    except Exception:                                    # noqa: BLE001
        return None                                      # table not created yet


def _fresh(row, kind, max_age_days=None):
    if not row:
        return False
    try:
        at = datetime.fromisoformat(row[0])
    except (TypeError, ValueError):
        return False
    days = TTL_DAYS.get(kind, 1) if max_age_days is None else max_age_days
    return _now() - at < timedelta(days=days)


def get(conn, ticker, kind, fetch=True, max_age_days=None):
    """The cached value for one kind, fetching it first if stale.

    Returns (value, fetched_at). value is None when the source has nothing
    or nothing could be fetched yet; a stale copy beats no copy when the
    source is down. `max_age_days` overrides the kind's usual freshness
    window for one call (e.g. "results are due today, look again sooner").
    """
    ticker = ticker.upper()
    row = _read(conn, ticker, kind)
    if _fresh(row, kind, max_age_days) or not fetch:
        return (json.loads(row[1]) if row and row[1] else None), (row[0] if row else None)
    try:
        value = FETCHERS[kind](ticker)
    except Exception:                                    # noqa: BLE001
        return (json.loads(row[1]) if row and row[1] else None), (row[0] if row else None)
    at = _now().isoformat(timespec="seconds")
    try:
        conn.execute("INSERT OR REPLACE INTO company_info (ticker, kind, fetched_at, data) "
                     "VALUES (?, ?, ?, ?)",
                     (ticker, kind, at, json.dumps(value) if value is not None else None))
        conn.commit()
    except Exception:                                    # noqa: BLE001
        pass            # couldn't cache it (DB busy); the value is still good to show
    return value, at


def logos(conn, tickers):
    """{ticker: logo url} for whichever of these we have a cached profile
    for. Never fetches: list pages show many companies and must not make
    one API call each. `cli profiles` fills the cache in the background."""
    tickers = [t.upper() for t in tickers if t]
    if not tickers:
        return {}
    out = {}
    try:
        for i in range(0, len(tickers), 500):
            chunk = tickers[i:i + 500]
            rows = conn.execute(
                f"SELECT ticker, data FROM company_info WHERE kind = 'fh_profile' "
                f"AND data IS NOT NULL AND ticker IN ({','.join('?' * len(chunk))})", chunk)
            for t, data in rows:
                logo = json.loads(data).get("logo")
                if logo:
                    out[t] = logo
    except Exception:                                    # noqa: BLE001
        return {}
    return out


# ------------------------------------------------------------------ logo files
# Logos are downloaded once and served from our own origin: no third-party
# request per page view, no broken images when the CDN hiccups, and the
# browser can cache them for a month.

LOGO_DIR = os.environ.get("SCREENER_LOGO_DIR") or os.path.join(
    os.path.dirname(os.path.abspath(os.environ.get("SCREENER_DB", "screener.db"))), "logo_cache")
LOGO_MAX_BYTES = 512 * 1024
LOGO_TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp",
              "image/svg+xml": ".svg", "image/gif": ".gif"}


def logo_path(ticker):
    """Path of the stored logo file for a ticker, or None if not downloaded."""
    t = "".join(ch for ch in (ticker or "").upper() if ch.isalnum() or ch in "-.")
    if not t:
        return None
    for ext in LOGO_TYPES.values():
        p = os.path.join(LOGO_DIR, t + ext)
        if os.path.isfile(p):
            return p
    return None


def download_logo(ticker, url):
    """Fetch one logo into LOGO_DIR. Returns the path, or None when the URL
    isn't an https image under LOGO_MAX_BYTES. Never raises."""
    t = "".join(ch for ch in (ticker or "").upper() if ch.isalnum() or ch in "-.")
    if not t or not url or not url.startswith("https://"):
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "us-screener"})
        with urllib.request.urlopen(req, timeout=10) as r:
            ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            body = r.read(LOGO_MAX_BYTES + 1)
        ext = LOGO_TYPES.get(ctype)
        if not ext or not body or len(body) > LOGO_MAX_BYTES:
            return None
        os.makedirs(LOGO_DIR, exist_ok=True)
        path = os.path.join(LOGO_DIR, t + ext)
        tmp = path + ".part"
        with open(tmp, "wb") as f:
            f.write(body)
        os.replace(tmp, path)
        return path
    except Exception:                                    # noqa: BLE001
        return None


def cache_logos(conn, tickers=None, pause=0.05):
    """Download every cached logo URL that has no local file yet.
    Returns (downloaded, failed)."""
    if tickers is None:
        tickers = [r[0] for r in conn.execute(
            "SELECT ticker FROM company_info WHERE kind = 'fh_profile' AND data IS NOT NULL")]
    import time
    got = failed = 0
    for t, url in logos(conn, tickers).items():
        if logo_path(t):
            continue
        if download_logo(t, url):
            got += 1
        else:
            failed += 1
        time.sleep(pause)
    return got, failed


def missing_profiles(conn, limit=None):
    """Covered tickers with no Finnhub profile fetched yet, biggest first."""
    q = ("SELECT s.ticker FROM snapshot s WHERE s.ticker IS NOT NULL AND s.ticker NOT IN "
         "(SELECT ticker FROM company_info WHERE kind = 'fh_profile') "
         "ORDER BY s.market_cap DESC NULLS LAST")
    if limit:
        q += f" LIMIT {int(limit)}"
    return [r[0] for r in conn.execute(q)]
