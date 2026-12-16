"""
Data-vendor names stay off visitor-facing output. Run: python tests/test_vendor_names.py

Yahoo / yfinance / Finnhub are named in exactly one place: the Terms page's
"Data sources" section. Every other page, HTMX panel and JSON response must
not carry the names (markup, text, attributes or JSON values).
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from screener import db, transform                          # noqa: E402
from tests.make_fixtures import write_all, seed_db          # noqa: E402

_CACHE = {}
BANNED = ("finnhub", "yahoo", "yfinance")

PAGES = ["/", "/stocks", "/stocks/AAPL", "/screener", "/news", "/lists", "/data",
         "/methodology", "/about", "/disclaimer", "/privacy", "/changelog", "/does-not-exist"]
PANELS = ["about", "analysts", "analysis", "earnings", "earnings_card", "holders", "news", "timeline"]
JSON_URLS = ["/api/quote?symbols=AAPL,MSFT", "/api/chart/AAPL", "/api/chart/AAPL?range=1y",
             "/api/chart/AAPL?range=5d", "/api/chart/AAPL?range=1d"]


def client():
    if "client" not in _CACHE:
        tmp = tempfile.mkdtemp()
        fixtures = os.path.join(tmp, "fixtures")
        write_all(fixtures)
        dbpath = os.path.join(tmp, "vendor.db")
        conn = db.connect(dbpath)
        db.init(conn)
        seed_db(conn, fixtures)
        transform.build_history(conn, transform.month_ends("2022-03-31", "2025-03-31"))
        conn.close()
        os.environ["SCREENER_DB"] = dbpath
        os.environ.pop("FINNHUB_API_KEY", None)
        from fastapi.testclient import TestClient
        from web.app import app
        _CACHE["client"] = TestClient(app)
    return _CACHE["client"]


def check(path):
    r = client().get(path)
    assert r.status_code < 600, path
    low = r.text.lower()
    for bad in BANNED:
        assert bad not in low, f"{path} ({r.status_code}) names {bad!r}"
    return r


def test_pages_name_no_vendor():
    for p in PAGES:
        check(p)
    print(f"  OK  {len(PAGES)} pages (footer included) are vendor-free")


def test_company_panels_name_no_vendor():
    for n in PANELS:
        check(f"/stocks/AAPL/panel/{n}")
    print(f"  OK  {len(PANELS)} company panels are vendor-free")


def test_json_names_no_vendor():
    for u in JSON_URLS:
        check(u)
    print(f"  OK  {len(JSON_URLS)} JSON endpoints are vendor-free")


def test_quote_json_value_is_neutral():
    from screener import quotes, series
    q = {"price": 112.5, "source": "live", "label": "Near real-time", "as_of": "2026-01-02"}
    assert quotes.LABELS["finnhub"] == "Near real-time"
    _, meta = series.apply_quote([["2026-01-01", 100.0]], {"last_date": "2026-01-01"}, q)
    assert meta["quote_source"] == "live"
    print("  OK  live quotes are tagged 'live', not with a vendor")


def test_terms_names_the_sources():
    r = client().get("/terms")
    assert r.status_code == 200
    assert "Yahoo" in r.text and "Finnhub" in r.text and "Data sources" in r.text
    assert "non-commercial" in r.text
    print("  OK  Terms names the data sources")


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
            import traceback
            print(f"  ERROR {type(e).__name__}: {e}")
            traceback.print_exc()
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
