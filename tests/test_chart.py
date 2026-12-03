"""
Price chart tests: series fetching, downsampling, the API contract, and the
company page ordering. Run: python tests/test_chart.py
"""

import os
import re
import sys
import tempfile
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from screener import db, quotes, series                     # noqa: E402
from tests.make_fixtures import write_all, seed_db          # noqa: E402

_CACHE = {}


def setup():
    if "client" not in _CACHE:
        tmp = tempfile.mkdtemp()
        fixtures = os.path.join(tmp, "fixtures")
        write_all(fixtures)
        dbpath = os.path.join(tmp, "chart.db")
        conn = db.connect(dbpath)
        db.init(conn)
        seed_db(conn, fixtures)
        os.environ["SCREENER_DB"] = dbpath
        # Pop before *and* after importing the app: web.app loads .env via
        # setdefault, which would otherwise re-inject a local Finnhub key and
        # make these tests hit the network.
        os.environ.pop("FINNHUB_API_KEY", None)
        from fastapi.testclient import TestClient
        from web.app import app
        os.environ.pop("FINNHUB_API_KEY", None)
        _CACHE.update(client=TestClient(app), conn=conn)
    return _CACHE["client"], _CACHE["conn"]


# ------------------------------------------------------------ downsampling

def test_downsample_keeps_last_in_bucket():
    """Last close, not an average.

    A weekly average of daily closes is a price that never traded and it
    smooths away exactly the highs and lows people look at a chart to find.
    """
    rows = [("2024-01-01", 10.0), ("2024-01-02", 11.0), ("2024-01-03", 12.0),
            ("2024-01-08", 20.0), ("2024-01-09", 21.0)]
    weekly = series.downsample(rows, "week")
    assert len(weekly) == 2, f"expected 2 weekly buckets, got {len(weekly)}"
    assert weekly[0] == ("2024-01-03", 12.0), "not the last close of week 1"
    assert weekly[1] == ("2024-01-09", 21.0)
    assert series.downsample(rows, "day") == rows, "day bucket must pass through"
    print("  OK  downsampling keeps the last close per bucket")


def test_downsample_handles_year_boundary():
    """ISO week keys, so late-December and early-January don't collide."""
    rows = [("2024-12-30", 5.0), ("2024-12-31", 6.0), ("2025-01-02", 7.0)]
    out = series.downsample(rows, "week")
    assert len(out) >= 1
    assert out[-1] == ("2025-01-02", 7.0)
    monthly = series.downsample(rows, "month")
    assert len(monthly) == 2, "December and January must be separate months"
    print("  OK  year boundary bucketed correctly")


def test_ranges_reduce_point_count():
    _, conn = setup()
    counts = {}
    for r in ("1y", "5y", "max"):
        pts, meta = series.fetch(conn, "MODT", r, today=date(2025, 6, 30))
        counts[r] = len(pts)
        assert meta["range"] == r
        assert "available_ranges" in meta
        assert "partial" in meta
    # Fixtures span ~4.5y of weekly bars — long enough that max still
    # monthly-buckets and stays no denser than weekly 5y.
    assert counts["max"] <= counts["5y"], (
        f"max ({counts['max']}) should be no denser than 5y ({counts['5y']}) "
        "after monthly bucketing")
    assert all(v > 0 for v in counts.values())
    print(f"  OK  point counts by range: {counts}")


def test_short_history_stays_daily_on_max():
    """Don't monthly-downsample a short MAX — that's denser-looking on 1Y
    and empty-looking on MAX for the same underlying data."""
    assert series.bucket_for_span(280, "month") == "day"
    assert series.bucket_for_span(280, "week") == "day"
    assert series.bucket_for_span(800, "month") == "week"
    assert series.bucket_for_span(2000, "month") == "month"
    assert series.available_ranges(280)["5y"] is False
    assert series.available_ranges(500)["5y"] is True
    print("  OK  adaptive bucketing demotes coarse buckets on short spans")


def test_short_range_falls_back_rather_than_drawing_nothing():
    """A ticker with only one bar of real history can't fill any window.

    An empty chart box looks broken. Falling back to the full history is the
    honest degradation — and the response must admit it was a fallback.

    (This used to be tested by asking for MODT's "1m" range as of a `today`
    years past its last fixture price, relying on a stale-vs-today mismatch
    to starve the window. That was actually exercising the bug reported
    live — a stale-but-otherwise-healthy ticker falling back to its ENTIRE
    history instead of its most recent real data — which series.fetch now
    handles by re-anchoring to the ticker's own latest date first. A
    genuinely sparse ticker, below, is the real case this fallback exists
    for.)
    """
    _, conn = setup()
    conn.execute(
        "INSERT INTO prices (ticker, date, close) VALUES (?,?,?)",
        ("SPARSE1", "2025-06-30", 10.0))
    conn.commit()
    pts, meta = series.fetch(conn, "SPARSE1", "1m", today=date(2025, 7, 15))
    assert len(pts) >= 1, "sparse range should fall back to full history"
    assert meta["fell_back"] is True
    assert meta["partial"] is True
    conn.execute("DELETE FROM prices WHERE ticker = 'SPARSE1'")
    conn.commit()
    print("  OK  sparse range falls back instead of rendering an empty chart")


def test_stale_ticker_gets_a_tight_window_not_full_history():
    """The bug reported live: a ticker that HAS plenty of history but whose
    price ingest hasn't run in a few days must still get the tight window it
    asked for, re-anchored to its own latest date — not a dump of its entire
    history just because wall-clock `today` has moved past the last bar."""
    _, conn = setup()
    pts, meta = series.fetch(conn, "MODT", "1m", today=date(2025, 7, 15))
    assert meta["fell_back"] is False, meta
    assert meta["span_days"] <= 35, meta
    assert len(pts) >= 2
    print(f"  OK  MODT '1m' with stale-but-recent data stays tight "
          f"({meta['span_days']} days), not the full {meta['full_span_days']}-day history")


def test_apply_quote_tips_last_point():
    points = [["2025-01-02", 100.0], ["2025-01-03", 110.0]]
    meta = {"first": 100.0, "last": 110.0, "first_date": "2025-01-02",
            "last_date": "2025-01-03", "quote_label": "At close",
            "quote_source": "close"}
    out, m = series.apply_quote(points, meta, {
        "price": 112.5, "source": "finnhub", "label": "Near real-time",
        "as_of": "2025-01-03",
    })
    assert out[-1][1] == 112.5
    assert m["quote_label"] == "Near real-time"
    assert m["live_tip"] is True
    assert abs(m["change"] - 12.5) < 1e-9
    # Close-source quote must not rewrite the series.
    out2, m2 = series.apply_quote(points, meta, {
        "price": 999.0, "source": "close", "label": "At close",
    })
    assert out2[-1][1] == 110.0
    assert m2.get("live_tip") is not True
    print("  OK  finnhub quote tips the chart; close quote leaves it alone")


# ------------------------------------------------------------- API contract

def test_chart_endpoint_shape():
    c, _ = setup()
    d = c.get("/api/chart/MODT?range=1y").json()
    assert isinstance(d["points"], list) and d["points"]
    p = d["points"][0]
    assert isinstance(p, list) and len(p) == 2, (
        "points must be [date, close] arrays -- objects are ~40% larger")
    assert isinstance(p[0], str) and len(p[0]) == 10, "date should be YYYY-MM-DD"
    assert isinstance(p[1], (int, float))
    for key in ("last", "change_pct", "low", "high", "range", "count"):
        assert key in d, f"missing {key}"
    assert d["low"] <= d["last"] <= d["high"]
    print(f"  OK  /api/chart returns {d['count']} array points + summary")


def test_chart_endpoint_bad_inputs():
    c, _ = setup()
    assert c.get("/api/chart/NOSUCHTICKER").status_code == 404
    # An unknown range must not 500 -- it falls back to the default.
    d = c.get("/api/chart/MODT?range=banana").json()
    assert d["range"] == series.DEFAULT_RANGE
    print("  OK  unknown ticker 404s, unknown range falls back to default")


def test_quote_endpoint_labels_its_source():
    """The label is what stops delayed data being presented as live."""
    c, _ = setup()
    d = c.get("/api/quote?symbols=MODT,BANQ").json()
    assert d["provider"] == "close", "no API key set, should fall back to close"
    assert d["label"] == "At close"
    assert "MODT" in d["quotes"]
    q = d["quotes"]["MODT"]
    assert q["price"] > 0 and q["label"] == "At close" and q["as_of"]
    assert c.get("/api/quote").json()["quotes"] == {}
    print("  OK  quotes fall back to close and label the source")


def test_quote_provider_switches_on_key():
    assert quotes.provider() == "close"
    os.environ["FINNHUB_API_KEY"] = "test-key"
    try:
        assert quotes.provider() == "finnhub"
        real_open = quotes.market_open
        quotes.market_open = lambda now=None: True
        assert quotes.label() == "Near real-time"
        quotes.market_open = lambda now=None: False
        assert quotes.label() == "Market closed"
        quotes.market_open = real_open
    finally:
        os.environ.pop("FINNHUB_API_KEY")
    print("  OK  provider switches to finnhub when a key is present")


def test_quote_says_when_it_traded():
    """A fresh trade is 'Near real-time'; one older than 15 minutes while the
    market is open is 'Last trade'; outside market hours it's 'Market closed'.
    Either way the trade time comes along."""
    import json as _json, time as _time, urllib.request as _req
    from web.formatting import et_stamp
    real = _req.urlopen
    real_open = quotes.market_open
    quotes.market_open = lambda now=None: True

    def fake(ts):
        class R:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return _json.dumps({"c": 10.0, "d": 1.0, "dp": 11.1, "t": ts}).encode()
        return lambda *a, **k: R()
    try:
        _req.urlopen = fake(int(_time.time()) - 20)
        q = quotes._finnhub_quote("MODT", "k")
        assert q["label"] == "Near real-time" and q["ts"]
        _req.urlopen = fake(int(_time.time()) - 3600)
        assert quotes._finnhub_quote("MODT", "k")["label"] == "Last trade"
        quotes.market_open = lambda now=None: False
        q = quotes._finnhub_quote("MODT", "k")
        assert q["label"] == "Market closed" and q["ts"]
    finally:
        _req.urlopen = real
        quotes.market_open = real_open
    # 2026-12-02 17:14:05 UTC is 12:14 PM in New York
    assert et_stamp(1796231645) == "Dec 2, 2026 · 12:14 PM ET"
    assert et_stamp(1796231645, False) == "12:14 PM ET" and et_stamp(None) == ""
    print("  OK  fresh / last-trade / market-closed label; New York time stamp")


def test_market_hours_follow_the_nyse_calendar():
    from datetime import date, datetime
    from zoneinfo import ZoneInfo
    ny = ZoneInfo("America/New_York")
    at = lambda *a: datetime(*a, tzinfo=ny)
    assert quotes.market_open(at(2026, 12, 2, 12, 14))            # Wednesday midday
    assert not quotes.market_open(at(2026, 12, 2, 9, 29))         # before the bell
    assert quotes.market_open(at(2026, 12, 2, 9, 30))
    assert not quotes.market_open(at(2026, 12, 2, 16, 0))         # closing bell
    assert not quotes.market_open(at(2026, 12, 5, 12, 0))         # Saturday
    assert not quotes.market_open(at(2026, 11, 26, 12, 0))        # Thanksgiving
    assert not quotes.market_open(at(2026, 4, 3, 12, 0))          # Good Friday
    assert not quotes.market_open(at(2026, 7, 3, 12, 0))          # July 4 on Sat -> Fri
    # Same instant expressed in UTC is still judged in New York time.
    assert quotes.market_open(datetime(2026, 12, 2, 17, 14, tzinfo=ZoneInfo("UTC")))
    h = quotes.nyse_holidays(2027)
    assert date(2027, 12, 24) in h and date(2027, 6, 18) in h      # Christmas/Juneteenth on Sat
    assert date(2027, 1, 18) in h and date(2027, 3, 26) in h       # MLK, Good Friday
    assert all(d.year == 2028 for d in quotes.nyse_holidays(2028))  # Jan 1 2028 is a Sat: not moved back
    print("  OK  market hours: session times, weekends, NYSE holidays")


# ----------------------------------------------------------- page structure

def test_price_chart_comes_before_the_ratios():
    """R3.1: the share price graph is the first thing on the page."""
    c, _ = setup()
    html = c.get("/stocks/MODT").text
    chart_at = html.index('data-chart="MODT"')
    # Compare against section anchors, not headings -- the sub-nav mentions
    # every section name above the chart by design.
    for sid in ("statements", "provenance"):
        assert chart_at < html.index(f'<section id="{sid}"'), \
            f"price chart must precede the {sid} section"
    # Section index, then the at-a-glance rail directly on the chart.
    nav_at = html.index('class="subnav"')
    rail_at = html.index('class="keystats"')
    assert nav_at < rail_at < chart_at, "order must be: section index, key stats, chart"
    between = html[rail_at:chart_at]
    assert "<nav" not in between and "<section" not in between.replace('<section id="chart"', ""), (
        "nothing may sit between the key stats and the chart")
    print("  OK  section index, key stats, chart, then financials, ratios and balance sheet")


def test_company_header_shows_price_and_source():
    c, _ = setup()
    html = c.get("/stocks/MODT").text
    assert "At close" in html, "price source label missing from header"
    assert "data-chart-legend" in html and "data-chart-canvas" in html
    for r in ("1d", "5d", "1m", "6m", "ytd", "1y", "5y", "max"):
        assert f'data-range="{r}"' in html, f"range {r} missing"
    assert 'data-range="1y"\n                aria-pressed="true"' in html or \
           'aria-pressed="true"' in html, "no default range selected"
    print("  OK  header shows price + label, all 8 ranges present")


def _with_intraday(fake, fn):
    """Run fn with intraday.fetch replaced by `fake`, always restoring it."""
    from screener import intraday
    original = intraday.fetch
    intraday.fetch = fake
    try:
        return fn()
    finally:
        intraday.fetch = original


def _session(day, start_price=100.0):
    """78 five-minute bars, 09:30..15:55."""
    out = []
    price = start_price
    for i in range(78):
        mins = 9 * 60 + 30 + i * 5
        out.append([f"{day}T{mins // 60:02d}:{mins % 60:02d}", price])
        price += 0.1
    return out


def test_one_day_range_uses_intraday_bars_and_previous_close():
    c, conn = setup()
    last_bar = conn.execute(
        "SELECT MAX(date) FROM prices WHERE ticker='MODT'").fetchone()[0]
    session_day = "2030-01-02"
    prev_close = conn.execute(
        "SELECT close FROM prices WHERE ticker='MODT' AND date < ? "
        "ORDER BY date DESC LIMIT 1", (session_day,)).fetchone()[0]
    d = _with_intraday(lambda t, r: _session(session_day, 100.0),
                       lambda: c.get("/api/chart/MODT?range=1d").json())
    assert d["intraday"] is True and d["range"] == "1d"
    assert len(d["points"]) == 78 and d["points"][0][0] == f"{session_day}T09:30"
    assert d["prev_close"] == prev_close and d["baseline"] == prev_close, (
        "the day's move must be measured from the previous close, not the first bar")
    assert abs(d["change"] - (d["last"] - prev_close)) < 1e-9
    assert d["available_ranges"]["1d"] is True
    assert last_bar < session_day
    print(f"  OK  1D: {len(d['points'])} intraday bars, change measured from previous close {prev_close}")


def test_one_day_range_503s_when_intraday_is_unavailable():
    """No end-of-day stand-in exists for a single day, so say so honestly
    instead of drawing a made-up or stale chart."""
    c, _ = setup()
    r = _with_intraday(lambda t, rng: None, lambda: c.get("/api/chart/MODT?range=1d"))
    assert r.status_code == 503, r.status_code
    print("  OK  1D with no intraday data answers 503, not a fake chart")


def test_five_day_range_falls_back_to_five_daily_closes():
    c, conn = setup()
    # The fixture's MODT is weekly, so give this test a ticker with daily bars.
    conn.executemany(
        "INSERT INTO prices (ticker, date, close) VALUES (?,?,?)",
        [("DAILY1", f"2025-06-{day:02d}", 10.0 + day) for day in range(2, 28)
         if date(2025, 6, day).weekday() < 5])
    conn.commit()
    try:
        d = _with_intraday(lambda t, rng: None,
                           lambda: c.get("/api/chart/DAILY1?range=5d").json())
    finally:
        conn.execute("DELETE FROM prices WHERE ticker = 'DAILY1'")
        conn.commit()
    assert d.get("intraday") is not True
    assert len(d["points"]) == 5, f"5D must be five trading days, got {len(d['points'])}"
    assert d["partial"] is False, "5 bars for a 5-day range is not 'all available'"
    print("  OK  5D without intraday data falls back to exactly five daily closes")


def test_intraday_ranges_404_for_unknown_ticker_without_hitting_the_network():
    c, _ = setup()
    called = []

    def spy(t, r):
        called.append(t)
        return None
    r = _with_intraday(spy, lambda: c.get("/api/chart/NOSUCHTICKER?range=1d"))
    assert r.status_code == 404, r.status_code
    assert not called, "an unknown ticker must not trigger a yfinance call"
    print("  OK  unknown ticker -> 404 before any intraday fetch")


def test_chart_script_only_on_company_pages():
    """The library is ~45 KB. Other routes shouldn't pay for it."""
    c, _ = setup()
    assert "js/chart.js" in c.get("/stocks/MODT").text
    for path in ("/", "/screener", "/stocks", "/screens"):
        assert "js/chart.js" not in c.get(path).text, f"{path} loads chart.js"
    print("  OK  chart.js loads only on company pages")


def test_missing_prices_degrades_gracefully():
    """A company with no price history must explain itself, not render an
    empty chart frame."""
    c, conn = setup()
    conn.execute("UPDATE companies SET ticker='NOPX' WHERE cik=100003")
    conn.execute("UPDATE snapshot SET ticker='NOPX' WHERE cik=100003")
    conn.commit()
    html = c.get("/stocks/NOPX").text
    assert "No price history yet" in html
    assert 'data-chart="NOPX"' not in html, "should not render an empty chart"
    conn.execute("UPDATE companies SET ticker='DEPR' WHERE cik=100003")
    conn.execute("UPDATE snapshot SET ticker='DEPR' WHERE cik=100003")
    conn.commit()
    print("  OK  missing price history shows an explanation, not an empty frame")


# ------------------------------------------------ company page restructure

def test_metric_boxes_replaced_by_dense_rail():
    c, _ = setup()
    html = c.get("/stocks/MODT").text
    assert 'class="stat"' not in html, "old metric card grid still present"
    assert html.count('class="keystat"') >= 6, "at-a-glance rail missing"
    for label in ("Mkt cap", "P/E", "P/B", "EPS"):
        assert f">{label}<" in html, f"{label} not in the at-a-glance rail"
    print("  OK  metric boxes replaced by a dense key-stat rail")


def test_growth_shown_against_figures():
    c, _ = setup()
    html = c.get("/stocks/MODT").text
    assert re.search(r'class="g (up|down|flat)"', html), "no growth cells"
    assert "year on year" in html, "growth basis not explained"
    print("  OK  YoY growth rendered inside value cells")


def test_ratio_history_is_per_period():
    """Each column must be computed from that year's own inputs. If ratios were
    read off today's snapshot every column would be identical."""
    _, conn = setup()
    from screener import analysis
    r = analysis.ratios(conn, 100001)
    names = [row["metric"] for row in r["rows"]]
    for wanted in ("roe", "roce", "debt_to_equity", "net_margin"):
        assert wanted in names, f"{wanted} missing from ratio history"
    assert len(r["periods"]) >= 3, "need multiple year columns"
    assert all(len(row["vals"]) == len(r["periods"]) for row in r["rows"])
    print(f"  OK  ratio history: {len(names)} ratios x {len(r['periods'])} years")


def test_page_is_five_groups():
    """Overview (chart to news, with small consensus and earnings cards),
    then Financials, Earnings, Shareholding and Analysis -- the section bar
    lists just those."""
    c, _ = setup()
    html = c.get("/stocks/MODT").text
    nav = html[html.index('class="subnav"'):html.index("</nav>", html.index('class="subnav"'))]
    assert [x.split('"')[0] for x in nav.split('href="#')[1:]] ==         ["overview", "financials", "earnings", "shareholding", "analysis"]
    assert "data-page-tabs" in nav, "the bar switches tabs, it doesn't scroll"
    at = [html.index(m) for m in ('id="overview"', 'data-chart="MODT"', 'id="analysts"',
                                  'id="earnings-summary"', 'id="company-news"', 'id="financials"',
                                  'id="statements"', 'id="earnings"', 'id="earnings-detail"',
                                  'id="shareholding"', 'id="holders"', 'id="analysis"',
                                  'id="analysis-detail"')]
    assert at == sorted(at), "sections out of order"
    assert html.count('class="page-group"') == 5
    # each tab is its own container: Financials isn't inside Overview
    ov = html[html.index('id="overview"'):html.index('id="financials"')]
    assert 'id="statements"' not in ov and "data-chart=" in ov
    assert 'panel/analysis" hx-trigger="tab-shown once"' in html, "loads when its tab opens"
    assert 'panel/earnings" hx-trigger="tab-shown once"' in html
    assert 'panel/earnings_card" hx-trigger="revealed"' in ov, "small earnings card on Overview"
    print("  OK  five tabs: Overview, Financials, Earnings, Shareholding, Analysis")


def test_financials_is_one_table_with_views():
    """Key stats, income, balance sheet, cash flow and ratios share one set of
    year columns; the page has one table with tabs, not three sections."""
    c, conn = setup()
    from screener import analysis
    f = analysis.financials(conn, 100001)
    keys = [k for k, _ in f["views"]]
    assert keys[0] == "key", "Key stats comes first"
    assert {"income", "balance", "ratios"} <= set(keys)
    assert all(len(r["vals"]) == len(f["periods"]) for r in f["rows"])
    assert f["periods"] == sorted(f["periods"], reverse=True)
    q = analysis.financials(conn, 100001, "Q", limit=8)
    roe = [r for r in q["rows"] if r["metric"] == "roe"]
    assert not roe, "a quarter's profit over a year's equity is not ROE"
    html = c.get("/stocks/MODT").text
    assert 'class="fin-tabs"' in html and 'data-fin-show="key"' in html
    assert 'id="ratios"' not in html and 'id="balance"' not in html
    assert html.count('class="fin-table"') == 1
    print(f"  OK  one table, views {keys}")


def test_quarterly_toggle_returns_a_fragment():
    c, _ = setup()
    r = c.get("/stocks/MODT/statement?period=Q")
    assert r.status_code == 200
    assert "<!DOCTYPE" not in r.text, "toggle must return a bare fragment"
    assert "<table" in r.text
    assert c.get("/stocks/NOSUCH/statement").status_code == 404
    print("  OK  annual/quarterly toggle returns an HTMX fragment")


def test_quarterly_growth_compares_year_over_year():
    """Sequential quarterly growth mostly measures seasonality, so the YoY
    column must look back four quarters, not one.

    Tables display newest-period-first (index 0 = most recent quarter), but
    the *oldest* periods are the ones without 4 prior quarters to compare
    against -- so the None gap sits at the END of these newest-first arrays,
    not the start.
    """
    _, conn = setup()
    from screener import analysis
    q = analysis.statement(conn, 100001, "Q", limit=8)
    rev = next(r for r in q["rows"] if r["metric"] == "revenue")
    assert all(g is None for g in rev["yoy"][-4:]), "YoY should need 4 prior quarters"
    assert any(g is not None for g in rev["yoy"][:4]), "no YoY computed"
    assert any(g is not None for g in rev["qoq"][:-1]), "QoQ not computed"
    print("  OK  quarterly YoY looks back 4 quarters, QoQ looks back 1")


def test_statement_shows_newest_period_first():
    """Financial tables read newest-to-oldest, left to right -- the
    convention every real statement viewer uses, and the opposite of the
    chronological order the growth math is computed in internally."""
    _, conn = setup()
    from screener import analysis
    q = analysis.statement(conn, 100001, "Q", limit=8)
    assert q["periods"] == sorted(q["periods"], reverse=True), (
        "periods should run newest -> oldest, left to right")
    print(f"  OK  newest quarter first: {q['periods'][0]} .. {q['periods'][-1]}")


def test_growth_refuses_sign_changes():
    from screener import analysis
    assert analysis._pct_change(2.0, -1.0) is None, "growth across a sign change"
    assert analysis._pct_change(2.0, 0) is None
    assert abs(analysis._pct_change(115.0, 100.0) - 15.0) < 1e-9
    print("  OK  growth returns None across sign changes and zero bases")


def test_fiscal_quarter_label_respects_fiscal_year_end():
    """Calendar quarters (Jan-Mar = Q1) are wrong for most real filers.

    Apple's fiscal year ends in September, so its fiscal Q1 covers
    Oct-Dec -- a period ending in December is Apple's Q1 of the *following*
    fiscal year, not calendar Q4. Verified against Apple's real, publicly
    reported quarter names.
    """
    from screener import analysis
    aapl_fye = "0926"
    assert analysis.fiscal_quarter_label("2024-09-28", aapl_fye) == "Q4 2024"
    assert analysis.fiscal_quarter_label("2024-12-28", aapl_fye) == "Q1 2025"
    assert analysis.fiscal_quarter_label("2025-03-29", aapl_fye) == "Q2 2025"
    assert analysis.fiscal_quarter_label("2025-06-28", aapl_fye) == "Q3 2025"

    wmt_fye = "0131"
    assert analysis.fiscal_quarter_label("2025-01-31", wmt_fye) == "Q4 2025"
    assert analysis.fiscal_quarter_label("2025-04-30", wmt_fye) == "Q1 2026"

    # No fiscal_year_end on file -> assume calendar year, don't crash.
    assert analysis.fiscal_quarter_label("2025-06-30", None) == "Q2 2025"
    print("  OK  fiscal quarter labels match real Apple/Walmart quarter names")


def test_peers_are_same_industry():
    """Same SIC gets ranked as a peer; a different SIC never does.

    This test was silently never running (see the note by the `if __name__`
    block) until it was, at which point it failed for real: the 6 shared
    fixtures are deliberately spread across 6 *different* SIC codes --
    browse.py's sector tests need that diversity -- so none of them has a
    natural same-industry peer among the others. Borrow LEGC's SIC for one
    query to actually exercise the matching logic, then put it back so
    later tests still see the original 6-way split.
    """
    _, conn = setup()
    from screener import analysis
    mine = conn.execute(
        "SELECT sic_description FROM snapshot WHERE cik=100001").fetchone()[0]
    original = conn.execute(
        "SELECT sic_description FROM snapshot WHERE cik=100002").fetchone()[0]
    conn.execute("UPDATE snapshot SET sic_description=? WHERE cik=100002", (mine,))
    conn.commit()
    try:
        peers = analysis.peers(conn, 100001)
        assert peers, "no peers found"
        assert all(p["ticker"] != "MODT" for p in peers), "company is its own peer"
        assert "LEGC" in [p["ticker"] for p in peers], "borrowed-SIC peer missing"
        print(f"  OK  peers: {[p['ticker'] for p in peers][:5]}")
    finally:
        conn.execute("UPDATE snapshot SET sic_description=? WHERE cik=100002", (original,))
        conn.commit()


if __name__ == "__main__":
    # Must stay at the end of the file -- globals() only sees functions the
    # interpreter has already executed past. A runner defined mid-file
    # silently drops every test below it; this file had 8 tests doing
    # exactly that (never run, ever) before this got moved.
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
