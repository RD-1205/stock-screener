"""
Data-health status: which feeds worked last, recorded without extra vendor calls.

One small JSON file in the writable cache dir, shared by the web and worker
containers (both mount /cache):

    {"quotes": {"last_ok": "...Z", "last_error": "...Z", "error": "AUTH_FAILED",
                "consecutive_failures": 3}, "prices": {...}, ...}

Components: quotes, prices, news, sec, refresh. `error` is a short CODE
(AUTH_FAILED, RATE_LIMITED, ERROR, ...), never a vendor name or a message.

Every public function swallows its own errors: a health-write problem must
never break a page or a refresh. `evaluate()` turns the file (plus the price
table's newest date) into the one-line text the private /healthz/data serves.

Path: SCREENER_HEALTH_FILE, else next to SCREENER_LOGO_DIR (/cache in the
containers), else next to screener.db.
"""

import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
COMPONENTS = ("quotes", "prices", "news", "sec", "refresh")

_lock = threading.Lock()
_last_ok_write = {}           # component -> monotonic time of the last ok() write
OK_WRITE_EVERY = 30           # quotes succeed many times a minute; write at most this often


def _now():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(s):
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def path():
    p = os.environ.get("SCREENER_HEALTH_FILE")
    if p:
        return p
    logo = os.environ.get("SCREENER_LOGO_DIR")
    base = os.path.dirname(os.path.abspath(logo)) if logo else \
        os.path.dirname(os.path.abspath(os.environ.get("SCREENER_DB", "screener.db")))
    return os.path.join(base, "health_status.json")


def read():
    """The whole status dict; {} when missing or unreadable."""
    try:
        with open(path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(data):
    p = path()
    tmp = f"{p}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, p)


def update_raw(fn):
    """Read-modify-write the file under the lock. Used by alerts for its own keys."""
    with _lock:
        data = read()
        fn(data)
        _write(data)


def code_for(exc):
    """Short code for an exception from an HTTP call (urllib HTTPError .code,
    httpx/requests .status_code or .response.status_code)."""
    status = getattr(exc, "code", None) or getattr(exc, "status_code", None) \
        or getattr(getattr(exc, "response", None), "status_code", None)
    if status in (401, 403):
        return "AUTH_FAILED"
    if status == 429:
        return "RATE_LIMITED"
    return "ERROR"


def ok(component):
    try:
        mono = time.monotonic()
        prev = _last_ok_write.get(component)
        if prev is not None and mono - prev < OK_WRITE_EVERY and \
                not (read().get(component) or {}).get("consecutive_failures"):
            return
        with _lock:
            data = read()
            c = data.setdefault(component, {})
            c["last_ok"] = _iso(_now())
            c["consecutive_failures"] = 0
            _write(data)
        _last_ok_write[component] = mono
    except Exception:                                   # noqa: BLE001
        pass


def fail(component, code):
    try:
        with _lock:
            data = read()
            c = data.setdefault(component, {})
            prev = c.get("error") if c.get("consecutive_failures") else None
            c["last_error"] = _iso(_now())
            c["error"] = str(code)[:32]
            c["consecutive_failures"] = int(c.get("consecutive_failures") or 0) + 1
            n = c["consecutive_failures"]
            _write(data)
        _last_ok_write.pop(component, None)
        try:
            from . import alerts
            alerts.on_failure(component, str(code), n, prev)
        except Exception:                               # noqa: BLE001
            pass
    except Exception:                                   # noqa: BLE001
        pass


def fail_exc(component, exc):
    fail(component, code_for(exc))


# --------------------------------------------------------------- staleness

def _holidays(year):
    from .quotes import nyse_holidays          # the one NYSE calendar the app already has
    return nyse_holidays(year)


def is_trading_day(d):
    return d.weekday() < 5 and d not in _holidays(d.year)


def expected_price_date(now_ny):
    """Newest session whose close we should hold by `now_ny`: a day D counts
    once it is 20:00 New York on D (the worker runs at 18:30)."""
    d = now_ny.date()
    if now_ny.hour < 20:
        d -= timedelta(days=1)
    while not is_trading_day(d):
        d -= timedelta(days=1)
    return d


def latest_price_date(conn):
    for sql in ("SELECT MAX(date) FROM price_latest", "SELECT MAX(date) FROM prices"):
        try:
            v = conn.execute(sql).fetchone()[0]
            if v:
                return str(v)[:10]
        except Exception:                               # noqa: BLE001
            continue
    return None


def _age(entry, now):
    t = _parse((entry or {}).get("last_ok"))
    return (now - t) if t else None


def _failed_now(entry):
    """The last event was a failure: its code, else None."""
    e = entry or {}
    err, ok_t, err_t = e.get("error"), _parse(e.get("last_ok")), _parse(e.get("last_error"))
    if err and err_t and (not ok_t or err_t >= ok_t):
        return err
    return None


def _refresh_limit(now_ny):
    wd = now_ny.date().weekday()
    hours = 84 if wd in (5, 6, 0) else 36          # Fri evening run -> Tue morning
    if any(not is_trading_day(now_ny.date() - timedelta(days=i)) and (now_ny.date() - timedelta(days=i)).weekday() < 5
           for i in range(1, 4)):
        hours = 108                                # a weekday holiday in the last 3 days
    return timedelta(hours=hours)


def evaluate(conn=None, now=None, status=None):
    """{component: 'ok' | 'off' | CODE | 'STALE'} for the five components."""
    from . import demo
    now = (now or _now()).astimezone(timezone.utc)
    now_ny = now.astimezone(NY)
    st = read() if status is None else status
    out = {}
    live_feeds = not demo.PUBLIC_DEMO and bool(os.environ.get("FINNHUB_API_KEY"))

    # prices
    if demo.PUBLIC_DEMO:
        out["prices"] = "off"
    else:
        code = _failed_now(st.get("prices"))
        newest = latest_price_date(conn) if conn is not None else None
        if code:
            out["prices"] = code
        elif newest is None or newest < expected_price_date(now_ny).isoformat():
            out["prices"] = "STALE"
        else:
            out["prices"] = "ok"

    # quotes: live-quote feed; only judged once quotes have been attempted
    if demo.PUBLIC_DEMO or not live_feeds:
        out["quotes"] = "off"
    else:
        from .quotes import market_open
        e = st.get("quotes")
        age = _age(e, now)
        out["quotes"] = (_failed_now(e) or
                         ("STALE" if market_open(now_ny) and age is not None and age > timedelta(minutes=30)
                          else "ok"))

    # news: stale when nothing succeeded for 6 hours (only once attempted)
    if demo.PUBLIC_DEMO or not live_feeds:
        out["news"] = "off"
    else:
        e = st.get("news")
        age = _age(e, now)
        out["news"] = (_failed_now(e) or
                       ("STALE" if age is not None and age > timedelta(hours=6) else "ok"))

    # sec / refresh: no success on record counts as stale
    for comp, limit in (("sec", timedelta(hours=36)), ("refresh", _refresh_limit(now_ny))):
        e = st.get(comp)
        age = _age(e, now)
        out[comp] = _failed_now(e) or ("STALE" if age is None or age > limit else "ok")
    return out


def summary_line(states):
    bad = [v for v in states.values() if v not in ("ok", "off")]
    pairs = " ".join(f"{k}={states[k]}" for k in COMPONENTS)
    return f"{'DEGRADED' if bad else 'ALL_OK'} {pairs}"
