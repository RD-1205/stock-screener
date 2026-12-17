"""
Data-health status, /healthz/data and alert tests. Run: python tests/test_health.py
"""

import os
import sys
import sqlite3
import tempfile
import urllib.error
from datetime import datetime, timezone

os.environ["SCREENER_AUTO_REFRESH"] = "0"
_TMP = tempfile.mkdtemp()
os.environ["SCREENER_HEALTH_FILE"] = os.path.join(_TMP, "health_status.json")
os.environ["FINNHUB_API_KEY"] = "test-key"
os.environ.pop("ALERT_EMAIL", None)
os.environ.pop("HEALTH_TOKEN", None)

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from screener import alerts, db, demo, health, quotes, news   # noqa: E402
from tests.make_fixtures import write_all, seed_db            # noqa: E402

TOKEN = "t" * 40
_CACHE = {}


def reset():
    try:
        os.remove(health.path())
    except OSError:
        pass
    health._last_ok_write.clear()
    alerts.ASYNC = False


def at(s):
    """UTC datetime from 'YYYY-MM-DD HH:MM' New York time."""
    from zoneinfo import ZoneInfo
    return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=ZoneInfo("America/New_York")).astimezone(timezone.utc)


def price_conn(newest):
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE price_latest (ticker TEXT, date TEXT)")
    c.execute("INSERT INTO price_latest VALUES ('AAA', ?)", (newest,))
    return c


def seeded(now, **over):
    """A fully healthy status as of `now`, with overrides per component."""
    t = health._iso(now)
    st = {c: {"last_ok": t, "consecutive_failures": 0} for c in health.COMPONENTS}
    st.update(over)
    return st


def test_store_ok_fail_read():
    reset()
    health.ok("sec")
    s = health.read()["sec"]
    assert s["consecutive_failures"] == 0 and s["last_ok"].endswith("Z")
    health.fail("sec", "ERROR")
    health.fail("sec", "ERROR")
    s = health.read()["sec"]
    assert s["error"] == "ERROR" and s["consecutive_failures"] == 2 and s["last_error"].endswith("Z")
    health.ok("sec")
    assert health.read()["sec"]["consecutive_failures"] == 0
    assert not [f for f in os.listdir(_TMP) if f.endswith(".tmp")], "temp file left behind"
    print("  OK  store: ok/fail/read, atomic write")


def test_health_never_raises():
    reset()
    old = health._write
    health._write = lambda d: (_ for _ in ()).throw(OSError("disk full"))
    try:
        health.ok("news")
        health.fail("news", "ERROR")
    finally:
        health._write = old
    print("  OK  a write failure is swallowed")


def _http_error(code):
    return urllib.error.HTTPError("https://x.invalid/", code, "x", {}, None)


def test_quotes_401_is_auth_failed():
    reset()
    for code, want in ((401, "AUTH_FAILED"), (403, "AUTH_FAILED"), (429, "RATE_LIMITED"), (500, "ERROR")):
        reset()
        old = quotes._finnhub_quote
        quotes._finnhub_quote = lambda sym, key, **kw: (_ for _ in ()).throw(_http_error(code))
        quotes._cache.clear()
        try:
            quotes.get(sqlite3.connect(":memory:"), ["AAA"])
        except Exception:
            pass                                             # the EOD fallback has no tables here
        finally:
            quotes._finnhub_quote = old
        got = health.read().get("quotes", {}).get("error")
        assert got == want, f"{code} -> {got}"
    reset()
    quotes._health("ok")
    assert health.read()["quotes"]["consecutive_failures"] == 0
    print("  OK  quotes: 401/403 AUTH_FAILED, 429 RATE_LIMITED, other ERROR, success ok")


def test_news_failure_codes():
    reset()
    old = news._fetch
    news._fetch = lambda *a, **k: (_ for _ in ()).throw(_http_error(401))
    news._cache.clear()
    try:
        news.general()
    finally:
        news._fetch = old
    assert health.read()["news"]["error"] == "AUTH_FAILED"
    print("  OK  news: 401 -> AUTH_FAILED")


def _client():
    if "c" not in _CACHE:
        fixtures = os.path.join(_TMP, "fx")
        write_all(fixtures)
        dbpath = os.path.join(_TMP, "h.db")
        conn = db.connect(dbpath)
        db.init(conn)
        seed_db(conn, fixtures)
        conn.close()
        os.environ["SCREENER_DB"] = dbpath
        from fastapi.testclient import TestClient
        from web.app import app
        _CACHE["c"] = TestClient(app)
    return _CACHE["c"]


def test_endpoint_hidden_without_token():
    c = _client()
    missing = c.get("/no-such-page-xyz")
    assert "<title>404" in missing.text
    os.environ.pop("HEALTH_TOKEN", None)
    for url, hdr in (("/healthz/data", {}), (f"/healthz/data?token={TOKEN}", {}), ("/healthz/data", {"X-Health-Token": TOKEN})):
        r = c.get(url, headers=hdr)
        assert r.status_code == 404, f"unset token: {url} -> {r.status_code}"
        assert "<title>404" in r.text and "ALL_OK" not in r.text, "not the normal 404 page"
    os.environ["HEALTH_TOKEN"] = TOKEN
    for url, hdr in (("/healthz/data", {}), ("/healthz/data?token=wrong", {}), ("/healthz/data", {"X-Health-Token": "x" * 40})):
        assert c.get(url, headers=hdr).status_code == 404, url
    os.environ["HEALTH_TOKEN"] = "short"
    assert c.get("/healthz/data?token=short").status_code == 404, "short tokens must be refused"
    print("  OK  endpoint: 404 (normal page) without/wrong/short/unset token")


def test_endpoint_with_token():
    reset()
    c = _client()
    os.environ["HEALTH_TOKEN"] = TOKEN
    r = c.get(f"/healthz/data?token={TOKEN}")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain")
    assert r.headers["cache-control"] == "no-store"
    assert r.text.split()[0] in ("ALL_OK", "DEGRADED") and "refresh=" in r.text
    r2 = c.get("/healthz/data", headers={"X-Health-Token": TOKEN})
    assert r2.status_code == 200
    print(f"  OK  endpoint with token: {r.text[:60]!r}")


def test_all_ok_and_degraded_lines():
    now = at("2026-12-16 11:00")                              # Wednesday, market open
    conn = price_conn("2026-12-15")
    st = seeded(now)
    states = health.evaluate(conn, now, st)
    assert health.summary_line(states) == "ALL_OK quotes=ok prices=ok news=ok sec=ok refresh=ok", health.summary_line(states)
    st["quotes"] = {"last_ok": health._iso(now), "last_error": health._iso(now), "error": "AUTH_FAILED", "consecutive_failures": 2}
    line = health.summary_line(health.evaluate(conn, now, st))
    assert line == "DEGRADED quotes=AUTH_FAILED prices=ok news=ok sec=ok refresh=ok", line
    for k, bad in (("news", {"last_ok": "2026-12-16T09:00:00Z"}), ("sec", {"last_ok": "2026-12-14T00:00:00Z"}),
                   ("refresh", {"last_ok": "2026-12-10T00:00:00Z"})):
        s = seeded(now, **{k: bad})
        assert health.evaluate(conn, now, s)[k] == "STALE", k
    s = seeded(now, quotes={"last_ok": health._iso(at("2026-12-16 10:00")), "consecutive_failures": 0})
    assert health.evaluate(conn, now, s)["quotes"] == "STALE"
    s = seeded(at("2026-12-16 20:30"), quotes={"last_ok": health._iso(at("2026-12-16 10:00")), "consecutive_failures": 0})
    assert health.evaluate(conn, at("2026-12-16 20:30"), s)["quotes"] == "ok", "market closed: quotes not stale"
    assert health.evaluate(conn, now, {})["quotes"] == "ok", "never attempted is not stale"
    print("  OK  ALL_OK / DEGRADED output and staleness rules")


def test_weekend_and_holiday_prices():
    st_for = lambda now: seeded(now)
    # Saturday 2026-12-19: newest close Friday 12-18 is current
    n = at("2026-12-19 12:00")
    assert health.evaluate(price_conn("2026-12-18"), n, st_for(n))["prices"] == "ok"
    # Sunday night too
    n = at("2026-12-20 23:00")
    assert health.evaluate(price_conn("2026-12-18"), n, st_for(n))["prices"] == "ok"
    # Monday 12-21 morning (before 20:00): Friday's close is still fine
    n = at("2026-12-21 09:00")
    assert health.evaluate(price_conn("2026-12-18"), n, st_for(n))["prices"] == "ok"
    # Monday after 20:00 without Monday's close: stale
    n = at("2026-12-21 21:00")
    assert health.evaluate(price_conn("2026-12-18"), n, st_for(n))["prices"] == "STALE"
    # Christmas Friday 2026-12-25 is a holiday: Saturday 12-26 expects Thursday 12-24
    n = at("2026-12-26 12:00")
    assert health.evaluate(price_conn("2026-12-24"), n, st_for(n))["prices"] == "ok"
    # Weekday evening, today's close missing: stale
    n = at("2026-12-16 20:30")
    assert health.evaluate(price_conn("2026-12-15"), n, st_for(n))["prices"] == "STALE"
    # refresh over a weekend is allowed to be ~2.5 days old
    n = at("2026-12-20 12:00")
    s = seeded(n, refresh={"last_ok": health._iso(at("2026-12-18 18:40")), "consecutive_failures": 0})
    assert health.evaluate(price_conn("2026-12-18"), n, s)["refresh"] == "ok"
    print("  OK  weekends and holidays do not mark prices/refresh stale")


def test_demo_mode_is_off():
    now = at("2026-12-16 11:00")
    old = demo.PUBLIC_DEMO
    demo.PUBLIC_DEMO = True
    try:
        s = health.evaluate(price_conn("2020-01-01"), now, {"quotes": {"error": "AUTH_FAILED", "last_error": "2026-12-16T00:00:00Z"}})
    finally:
        demo.PUBLIC_DEMO = old
    assert (s["quotes"], s["prices"], s["news"]) == ("off", "off", "off"), s
    print("  OK  demo mode: quotes/prices/news report off")


def test_alert_rate_limit_and_triggers():
    reset()
    sent = []
    old_send, os.environ["ALERT_EMAIL"] = alerts._send, "owner@example.com"
    alerts._send = lambda to, subject, body: sent.append((to, subject, body)) or True
    try:
        health.fail("quotes", "AUTH_FAILED")
        health.fail("quotes", "AUTH_FAILED")                    # same outage: no second mail
        assert len(sent) == 1, sent
        to, subject, body = sent[0]
        assert to == "owner@example.com" and "finnhub" not in subject.lower() and "yahoo" not in subject.lower()
        assert "Kill switch: set SCREENER_PUBLIC_DEMO=1" in body and "AUTH_FAILED" in body
        health.fail("news", "ERROR")                            # not an auth failure: no mail
        assert len(sent) == 1
        health.fail("prices", "ERROR")
        assert len(sent) == 1, "1st prices failure must not alert"
        health.fail("prices", "ERROR")
        assert len(sent) == 2, "2nd consecutive prices failure alerts"
        health.fail("refresh", "ERROR")
        health.fail("refresh", "ERROR")
        assert len(sent) == 3
        # rate limit: the same subject again after 1h is suppressed, after 7h allowed
        base = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
        assert alerts.notify("us-screener alert: x", "b", base) is True
        assert alerts.notify("us-screener alert: x", "b", base.replace(hour=13)) is False
        assert alerts.notify("us-screener alert: x", "b", base.replace(hour=19)) is True
        os.environ.pop("ALERT_EMAIL")
        assert alerts.notify("us-screener alert: y", "b", base) is False
    finally:
        alerts._send = old_send
        os.environ.pop("ALERT_EMAIL", None)
    print("  OK  alerts: triggers, vendor-free subject, kill-switch line, 6h rate limit")


def test_worker_canary_schedule():
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "deploy"))
    import worker
    env = {"FINNHUB_API_KEY": "k"}
    t = lambda s: at(s)
    mid = t("2026-12-16 11:00")
    assert worker.canary_due(mid, None, None, env) == ["quotes", "news"]
    assert worker.canary_due(mid, mid.timestamp() - 600, mid.timestamp() - 600, env) == []
    assert worker.canary_due(mid, mid.timestamp() - 901, mid.timestamp() - 600, env) == ["quotes"]
    assert worker.canary_due(mid, mid.timestamp() - 600, mid.timestamp() - 3 * 3600, env) == ["news"]
    for s in ("2026-12-16 08:00", "2026-12-16 16:30", "2026-12-19 11:00", "2026-12-25 11:00"):
        assert worker.canary_due(t(s), None, None, env) == ["news"], s     # no quote canary off-hours
    assert worker.canary_due(mid, None, None, {**env, "SCREENER_PUBLIC_DEMO": "1"}) == []
    assert worker.canary_due(mid, None, None, {}) == []
    print("  OK  canary: quotes in market hours only, news every 3h, off in demo / without key")


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for t in tests:
        print(f"{t.__name__}:")
        try:
            t()
        except AssertionError as e:
            failed += 1
            print(f"  FAIL  {e}")
        except Exception as e:                              # noqa: BLE001
            failed += 1
            print(f"  ERROR {type(e).__name__}: {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
