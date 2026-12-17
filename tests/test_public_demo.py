"""
Public-demo switch tests. Run: python tests/test_public_demo.py

SCREENER_PUBLIC_DEMO=1 must leave only SEC data on the site: no prices,
quotes, charts, news, logos or price-derived metrics, no route that serves
them, and no mention of the licensed sources (Yahoo, Finnhub). Fundamentals
screens keep working.
"""

import os
import re
import sys
import tempfile

# Before anything imports the app: the flag is read once, at import.
os.environ["SCREENER_PUBLIC_DEMO"] = "1"
os.environ["SCREENER_AUTO_REFRESH"] = "0"
os.environ.pop("FINNHUB_API_KEY", None)

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from screener import db                                     # noqa: E402
from tests.make_fixtures import write_all, seed_db          # noqa: E402

_CACHE = {}

# Markup that only exists for price / quote / news / tape / heatmap features
BANNED_MARKUP = ("finnhub", "yahoo", 'class="tape', "data-tape", "heatmap", "data-live-quote",
                 "data-chart=", "data-chart-canvas", "index-strip", "mood-card", "news-img", "chart-panel",
                 "/api/quote", "/api/chart", "/logo/", "tape.js", "chart.js")


def setup():
    if "client" not in _CACHE:
        tmp = tempfile.mkdtemp()
        fixtures = os.path.join(tmp, "fixtures")
        write_all(fixtures)
        dbpath = os.path.join(tmp, "demo.db")
        conn = db.connect(dbpath)
        db.init(conn)
        seed_db(conn, fixtures)
        os.environ["SCREENER_DB"] = dbpath
        from fastapi.testclient import TestClient
        from web.app import app
        os.environ.pop("FINNHUB_API_KEY", None)
        _CACHE.update(client=TestClient(app), conn=conn)
    return _CACHE["client"], _CACHE["conn"]


def clean(c, path, status=200):
    r = c.get(path)
    assert r.status_code == status, f"{path}: {r.status_code}"
    low = r.text.lower()
    for bad in BANNED_MARKUP:
        assert bad not in low, f"{path} still has {bad!r}"
    return r.text


def test_flag_is_on():
    from web import security
    assert security.PUBLIC_DEMO is True
    c, _ = setup()
    html = clean(c, "/")
    assert "off in this public demo" in html
    assert "Data: SEC EDGAR" in html
    print("  OK  switch is on and the notice + credit show")


def test_home_is_sec_only():
    c, _ = setup()
    html = clean(c, "/")
    assert "Ready-made screens" in html and "Largest companies by revenue" in html
    assert "Market map" not in html and "Market mood" not in html
    assert "Earnings today" not in html and "Market news" not in html
    nav = re.search(r'<nav class="site-nav".*?</nav>', html, re.S).group(0)
    assert "/news" not in nav
    print("  OK  home: hero, notice, screens, largest by revenue; no market blocks")


def test_company_page():
    c, _ = setup()
    html = clean(c, "/stocks/MODT")
    assert "Revenue TTM" in html and "Financials" in html
    for gone in ("Mkt cap", "P/E", "P/B", "P/S", "Analyst consensus", "Shareholding",
                 "range-tab", "Loading news"):
        assert gone not in html, gone
    assert "off in this public demo" in html
    assert clean(c, "/stocks/MODT/panel/timeline")
    assert clean(c, "/stocks/MODT/panel/about")
    for name in ("analysts", "analysis", "earnings", "earnings_card", "holders", "news"):
        assert c.get(f"/stocks/MODT/panel/{name}").status_code == 404, name
    print("  OK  company page: SEC figures only, price panels are 404")


def test_screener_and_lists():
    c, _ = setup()
    html = clean(c, "/screener")
    for gone in ("Mkt cap", "P/E", "Valuation", "P/B"):
        assert gone not in html, gone
    clean(c, "/screens")
    from web.collections_catalog import COLLECTIONS
    index = clean(c, "/lists")
    assert "/lists/lowest-pe-stocks" not in index
    for slug in COLLECTIONS:
        page = clean(c, "/lists/" + slug)
        assert all(label not in page for label in ("Mkt cap", "P/E", "P/B"))
    clean(c, "/stocks")
    clean(c, "/stocks?sort=gainers&band=mega&index=sp500")
    clean(c, "/search?q=Modern")
    clean(c, "/data")
    clean(c, "/methodology")
    for slug in ("highest-roe-stocks", "largest-companies-by-revenue"):
        clean(c, f"/lists/{slug}")
    assert c.get("/lists/lowest-pe-stocks").status_code == 404
    assert c.get("/screens/deep-value").status_code == 404
    print("  OK  screener, screens, lists, stocks, search, data render without price data")


def test_fundamentals_screen_returns_rows():
    c, _ = setup()
    html = clean(c, "/results?q=net_margin+%3E+5+and+roe+%3E+0")
    assert "match" in html and "MODT" in html or "LEGC" in html
    r = c.get("/results?q=pe+%3C+20")
    assert "unknown field" in r.text, "price field must not parse"
    r = c.get("/results?q=net_margin+%3E+1&order=market_cap")
    assert "cannot order" in r.text
    assert clean(c, "/screens/high-margin-compounders")
    csv = c.get("/results.csv?q=net_margin+%3E+1")
    assert csv.status_code == 200 and "Mkt cap" not in csv.text and "Price" not in csv.text
    print("  OK  fundamentals screens run; price fields and ordering are refused")


def test_price_routes_are_404():
    c, _ = setup()
    for path in ("/news", "/news?view=upcoming", "/news-img?u=x&s=y", "/markets", "/markets/sp500",
                 "/logo/MODT", "/partials/indexes", "/partials/heatmap/sp500",
                 "/partials/home-news", "/partials/market-news", "/partials/card-options"):
        r = c.get(path)
        assert r.status_code == 404, f"{path}: {r.status_code}"
    for path in ("/api/quote?symbols=MODT", "/api/chart/MODT", "/api/chart/MODT?range=1d"):
        assert c.get(path).status_code == 404, path
    page = c.get("/news")
    assert "text/html" in page.headers["content-type"] and "find that page" in page.text
    assert c.get("/healthz").status_code == 200
    print("  OK  news, images, markets, quotes and charts are not served")


def test_robots_and_sitemap():
    c, _ = setup()
    robots = c.get("/robots.txt").text
    assert "news-img" not in robots
    sm = c.get("/sitemap.xml").text
    assert "/stocks/MODT" in sm and "/news" not in sm and "/markets" not in sm
    assert "lowest-pe" not in sm
    print("  OK  sitemap and robots list only live routes")


def test_refresh_skips_licensed_sources():
    from screener import refresh
    called = []
    for name in ("step_prices", "step_index_levels", "_sentiment"):
        setattr(refresh, name, lambda *a, _n=name, **k: called.append(_n) or ("ok", ""))
    refresh.earnings.step = lambda *a, **k: called.append("earnings") or ("ok", "")
    refresh.step_filings = lambda *a, **k: ("skipped", "", [])
    refresh.indexes.refresh_all = lambda *a, **k: {}
    setup()
    refresh.run(db_path=os.environ["SCREENER_DB"], ua=None)
    assert not called, called
    print("  OK  refresh makes no Yahoo / Finnhub steps")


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
