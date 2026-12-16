"""
Company page sections: cache, analyst consensus, charts, big-move detection,
timeline filters. No network -- fetchers are replaced with fixed data.
Run: python tests/test_companypage.py
"""

import os
import sys
import tempfile
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from screener import companyinfo, companypage, db              # noqa: E402

_CACHE = {}


def conn():
    if "c" not in _CACHE:
        c = db.connect(os.path.join(tempfile.mkdtemp(), "cp.db"))
        db.init(c)
        _CACHE["c"] = c
    return _CACHE["c"]


# ------------------------------------------------------------------ cache

def test_cache_fetches_once_and_keeps_last_good_copy():
    calls = []

    def fake(ticker):
        calls.append(ticker)
        return {"logo": "https://x/AAA.png", "name": "Aaa"}
    companyinfo.FETCHERS["fh_profile"] = fake
    c = conn()
    v1, _ = companyinfo.get(c, "aaa", "fh_profile")
    v2, _ = companyinfo.get(c, "AAA", "fh_profile")
    assert v1 == v2 and calls == ["AAA"], ("second read must come from the cache", calls)

    # Expire it, then make the source fail: the stale copy is still served.
    c.execute("UPDATE company_info SET fetched_at = '2000-01-01T00:00:00+00:00'")
    companyinfo.FETCHERS["fh_profile"] = lambda t: (_ for _ in ()).throw(OSError("down"))
    v3, _ = companyinfo.get(c, "AAA", "fh_profile")
    assert v3 == v1, "a source outage must not blank a section that had data"
    c.execute("INSERT INTO snapshot (cik, ticker, name, market_cap) VALUES (1, 'AAA', 'Aaa', 1e9)")
    assert companyinfo.logos(c, ["AAA", "ZZZ"]) == {"AAA": "https://x/AAA.png"}
    print("  OK  one fetch, then cache; stale copy survives an outage; logos() never fetches")


# ------------------------------------------------------------------ analysts

def test_consensus_label_follows_the_weighted_score():
    score, label = companypage.consensus(
        {"strong_buy": 25, "buy": 41, "hold": 2, "sell": 1, "strong_sell": 0})
    assert label == "Buy" and 1.5 <= score < 2.5, (score, label)
    assert companypage.consensus({"hold": 10})[1] == "Hold"
    assert companypage.consensus({"strong_sell": 3})[1] == "Strong sell"
    assert companypage.consensus({}) == (None, None), "no ratings is not a Hold"
    print(f"  OK  NVDA-like mix scores {score:.2f} -> Buy; empty -> no label")


def test_target_bar_places_markers_in_order():
    svg = companypage.target_bar({"low": 100, "high": 300, "mean": 200, "current": 150})
    assert "Low $100.00" in svg and "High $300.00" in svg and "Avg $200.00" in svg
    assert companypage.target_bar({"low": 1, "high": 1, "mean": 1}) == "", "degenerate range draws nothing"
    print("  OK  low / avg / high labelled; degenerate range omitted")


def test_firm_grades_fall_into_three_buckets():
    b = companyinfo.grade_bucket
    assert b("Overweight") == b("Sector Outperform") == b("Strong Buy") == "buy"
    assert b("Equal-Weight") == b("Market Perform") == b("Neutral") == "hold"
    assert b("Underweight") == b("Reduce") == b("Moderate Sell") == "sell"
    assert b("Something New") is None and b(None) is None
    print("  OK  each firm's wording maps to buy / hold / sell")


def test_target_scale_stacks_firms_that_would_overlap():
    firms = [{"firm": "A", "target": 200.0, "bucket": "buy"},
             {"firm": "B", "target": 200.0, "bucket": "hold"},
             {"firm": "C", "target": 300.0, "bucket": "sell"},
             {"firm": "D", "target": None}]
    s = companypage.target_scale({"low": 150, "high": 300, "mean": 220, "median": 210,
                                  "current": 180}, firms)
    assert len(s["dots"]) == 3, "a firm without a target gets no dot"
    same = [d for d in s["dots"] if d["target"] == 200.0]
    assert {d["lane"] for d in same} == {0, 1}, "two firms at one price both show"
    assert 0 < s["low"] < s["current"] < s["mean"] < s["high"] < 100
    assert s["gap"] == [s["current"], s["mean"]] and s["upside"] > 0
    assert [t["label"] for t in s["ticks"]] == sorted([t["label"] for t in s["ticks"]], key=lambda x: float(x[1:].replace(",", "")))
    assert companypage.target_scale({"low": 1, "high": 1, "mean": 1}, []) is None
    print(f"  OK  {len(s['ticks'])} axis ticks; equal targets stacked in lanes")


def test_analysis_counts_each_firm_once():
    c = conn()
    firms = [{"firm": "JP Morgan", "date": "2026-11-03", "grade": "Overweight", "from_grade": "Overweight",
              "bucket": "buy", "action": "main", "target": 355.0, "prior_target": 360.0},
             {"firm": "UBS", "date": "2026-11-03", "grade": "Neutral", "from_grade": "Sell",
              "bucket": "hold", "action": "up", "target": 340.0, "prior_target": 296.0}]
    saved = dict(companyinfo.FETCHERS)
    companyinfo.FETCHERS.update({
        "analyst": lambda t: [{"period": "2026-11-01", "strong_buy": 3, "buy": 5, "hold": 2,
                               "sell": 0, "strong_sell": 0}],
        "targets": lambda t: {"current": 350.0, "mean": 347.5, "median": 347.5, "high": 355.0, "low": 340.0},
        "firm_ratings": lambda t: firms})
    try:
        d = companypage.analysis(c, "ANLZ")
    finally:
        companyinfo.FETCHERS.clear()
        companyinfo.FETCHERS.update(saved)
    assert "error" not in d, d
    assert d["calls"] == {"buy": 1, "hold": 1, "sell": 0}
    assert d["moves"] == {"up": 1, "down": 0, "raised": 1, "lowered": 1}
    jpm = d["firms"][0]
    assert jpm["target_move"] == "down" and round(jpm["vs_now"], 2) == 1.43
    assert [s["key"] for s in d["stats"]] == ["low", "median", "mean", "high"]
    print("  OK  buy/hold/sell, upgrades and target moves counted per firm")


# ------------------------------------------------------------------ earnings chart

def test_est_vs_actual_marks_beats_and_misses():
    pts = [{"label": "Q1", "estimate": 1.0, "actual": 1.2},
           {"label": "Q2", "estimate": 1.5, "actual": 1.4},
           {"label": "Next", "estimate": 1.6, "actual": None}]
    svg = companypage.est_actual_svg(pts)
    assert svg.count('class="ea-act ea-beat"') == 1 and svg.count('class="ea-act ea-miss"') == 1
    assert svg.count('class="ea-est"') == 3, "upcoming quarter shows its estimate"
    assert "(+20.0%)" in svg and "(-6.7%)" in svg, "hover carries the exact surprise"
    assert companypage.est_actual_svg(pts[:1]) == "", "one point isn't a history"
    print("  OK  beat/miss coloured, upcoming estimate drawn, exact surprise on hover")


# ------------------------------------------------------------------ timeline

def test_big_moves_are_relative_to_the_stocks_own_volatility():
    c = conn()
    start = date(2026, 1, 1)
    price, rows = 100.0, []
    for i in range(120):
        move = 0.01 if i % 2 else -0.01                     # calm: +/-1% a day
        if i == 60:
            move = 0.12                                      # one real event
        if i == 90:
            move = 0.04                                      # big-ish, but under 5%
        price *= 1 + move
        rows.append(("CALM", (start + timedelta(days=i)).isoformat(), price))
    c.executemany("INSERT INTO prices (ticker, date, close) VALUES (?, ?, ?)", rows)
    c.commit()
    moves = companypage.big_moves(c, "CALM", "2025-12-01")
    assert len(moves) == 1 and abs(moves[0][1] - 0.12) < 1e-9, moves
    print(f"  OK  only the 12% day qualifies (on {moves[0][0]}); a 4% day doesn't")


def test_product_filter_needs_a_whole_verb():
    r = companypage.PRODUCT_RE
    assert r.search("Nvidia unveils Rubin chips")
    assert r.search("Apple launches new iPhone")
    assert not r.search("Gigabyte denies introducing her to Jensen Huang")
    assert not r.search("Relaunch talk swirls")
    print("  OK  'unveils'/'launches' count; 'introducing her' and 'relaunch' don't")


def test_holders_split_adds_to_100():
    companyinfo.FETCHERS["holders"] = lambda t: {
        "major": {"insidersPercentHeld": 0.04, "institutionsPercentHeld": 0.716,
                  "institutionsCount": 7816},
        "institutions": [{"holder": "Blackrock", "pct": 0.0805, "change": -0.001}],
        "funds": [], "insiders": []}
    d = companypage.holders(conn(), "HOLD")
    total = sum(p for _l, p, _c in d["split"])
    assert abs(total - 100) < 1e-6, total
    assert abs(d["institutions"][0]["pct"] - 8.05) < 1e-9, "fractions shown as percent"
    assert d["sub"][0][0] == "Blackrock" and abs(sum(p for _l, p, _c in d["sub"]) - 71.6) < 1e-6, (
        "sub-pie: named holders plus 'other institutions' make up the institutional share")
    assert 'data-own-drill="inst"' in d["split_svg"] and d["sub_svg"].count("<path") == 2
    print("  OK  institutions + insiders + retail = 100%; institutions drill into holders")


def test_donut_handles_a_full_ring_and_empty_input():
    svg = companypage.donut_svg([("All", 100.0, "inst")])
    assert svg.count("<path") == 1 and svg.count(" A") == 4, "a 100% slice is drawn as two half arcs"
    assert companypage.donut_svg([("None", 0, "inst")]) == ""
    print("  OK  full ring drawn; nothing to draw -> empty")


# ------------------------------------------------------------------ article images

def test_og_image_is_read_from_meta_tags_and_cached():
    from screener import news
    page = ('<head><meta name="twitter:image" content="https://t/x.jpg">'
            '<meta content="https://img/a.jpg?w=1&amp;h=2" property="og:image"></head>')
    assert news.og_image_from_html(page) == "https://img/a.jpg?w=1&h=2", "og:image wins, entities decoded"
    assert news.og_image_from_html('<meta property="og:image" content="http://insecure/x.jpg">') is None
    calls = []

    def fake(url, timeout=6):
        calls.append(url)
        if url == "u-down":
            raise OSError("unreachable")
        return "https://img/" + url if url != "u-none" else None
    orig, news._fetch_og_image = news._fetch_og_image, fake
    try:
        c = conn()
        got = news.article_images(c, ["u1", "u-none", "u-down"])
        again = news.article_images(c, ["u1", "u-none", "u-down"])
    finally:
        news._fetch_og_image = orig
    assert got == again == {"u1": "https://img/u1"}, (got, again)
    assert calls.count("u1") == 1 and calls.count("u-none") == 1, "found and not-found are both cached"
    assert calls.count("u-down") == 2, "an unreachable page is asked again next time"
    print("  OK  og:image parsed; hits and misses cached, outages retried")


# ------------------------------------------------------------------ index pages

def test_index_stats_and_sector_moves():
    from screener import markets
    c = conn()
    rows = [("^TEST", (date(2025, 1, 1) + timedelta(days=i)).isoformat(), 100.0 + i) for i in range(500)]
    c.executemany("INSERT INTO prices (ticker, date, close) VALUES (?, ?, ?)", rows)
    st = markets.index_stats(c, "^TEST")
    assert st["last"] == 599 and st["prev"] == 598 and st["ath"] == 599 and st["off_ath"] == 0
    assert st["y5"] is None, "no 5-year return from 16 months of history"
    assert abs(st["ytd"] - (599 / 464 - 1) * 100) < 1e-9, st["ytd"]   # 2025-12-31 close = 100 + 364
    tiles = [{"sector": "Tech", "market_cap": 300, "pct": 2.0}, {"sector": "Tech", "market_cap": 100, "pct": -2.0},
             {"sector": "Energy", "market_cap": 100, "pct": 1.0}]
    sm = markets.sector_moves(tiles)
    assert sm[0]["sector"] == "Tech" and abs(sm[0]["pct"] - 1.0) < 1e-9 and abs(sm[0]["weight"] - 80) < 1e-9
    assert (sm[0]["up"], sm[0]["down"]) == (1, 1)
    print("  OK  index returns from stored closes; sectors cap-weighted, biggest first")


def test_news_image_proxy_only_serves_signed_urls():
    from screener import imageproxy
    u = "https://img.example/a.jpg"
    assert imageproxy.valid(u, imageproxy.sign(u))
    assert not imageproxy.valid("https://evil.example/x", imageproxy.sign(u)), "signature is per URL"
    assert not imageproxy.valid(u, "") and imageproxy.get("http://insecure/x.jpg") is None
    print("  OK  signed URLs only; https only")


def test_price_latest_keeps_each_tickers_last_two_closes():
    from screener import latest
    c = conn()
    c.executemany("INSERT INTO prices (ticker, date, close, volume) VALUES (?, ?, ?, ?)", [
        ("LAST", "2026-11-26", 50.0, 1), ("LAST", "2026-11-27", 100.0, 2),
        ("LAST", "2026-11-30", 110.0, 3), ("LAST", "2026-12-01", None, 4),   # no close yet
        ("ONE", "2026-12-01", 7.0, 1)])
    latest.rebuild(c, ["LAST", "ONE"])
    r = c.execute("SELECT * FROM price_latest WHERE ticker = 'LAST'").fetchone()
    assert (r["date"], r["prev_date"]) == ("2026-11-30", "2026-11-27"), "a row with no close is skipped"
    assert abs(r["change_pct"] - 10.0) < 1e-9
    one = c.execute("SELECT * FROM price_latest WHERE ticker = 'ONE'").fetchone()
    assert one["prev_close"] is None and one["change_pct"] is None, "one close has no move"
    print("  OK  last two closes per ticker; move is close vs previous close")


# ------------------------------------------------------------------ earnings tab

def _fake_earnings(cal, eps, news_rows=()):
    """Swap the sources the Earnings tab reads for fixed data."""
    real = (companyinfo.get, companypage.company_news, companypage._releases)

    def get(conn, ticker, kind, fetch=True, max_age_days=None):
        get.calls.append((kind, max_age_days))
        return {"fh_earnings": cal, "eps_history": eps, "rev_estimates": None}.get(kind), "now"
    get.calls = []
    companyinfo.get = get
    companypage.company_news = lambda conn, t, days=30: {"rows": list(news_rows)}
    companypage._releases = lambda cik: [("2026-12-02", "https://sec.example/crm-8k.htm")]

    def restore():
        companyinfo.get, companypage.company_news, companypage._releases = real
    return get, restore


def test_earnings_tab_shows_the_full_latest_result():
    from datetime import datetime, timezone
    today = date.today()
    day = (today - timedelta(days=1)).isoformat()
    cal = [{"date": day, "hour": "amc", "quarter": 3, "year": 2027, "eps_est": 3.47, "eps": 4.14,
            "rev_est": 11.58e9, "rev": 11.63e9},
           {"date": (today + timedelta(days=80)).isoformat(), "hour": "amc", "quarter": 4, "year": 2027,
            "eps_est": 3.58, "eps": None, "rev_est": 12.47e9, "rev": None}]
    eps = [{"date": day, "estimate": 3.45, "actual": 4.14, "surprise": 20.0}]
    news_rows = [
        {"headline": "Salesforce Q3 profit beats, soft outlook", "url": "u1", "source": "X",
         "datetime": datetime.now(timezone.utc)},
        {"headline": "Salesforce names new board member", "url": "u2", "source": "X",
         "datetime": datetime.now(timezone.utc)},
    ]
    get, restore = _fake_earnings(cal, eps, news_rows)
    try:
        companypage._releases = lambda cik: [(day, "https://sec.example/8k.htm")]
        d = companypage.earnings(conn(), "CRM", 1108524)
    finally:
        restore()
    assert "error" not in d, d
    l = d["latest"]
    assert l["fq"] == "Fiscal Q3 2027" and l["hour"] == "after the close"
    assert l["beat"] is True and round(l["eps_surprise"], 1) == 19.3 and round(l["rev_surprise"], 2) == 0.43
    assert l["release"] == "https://sec.example/8k.htm", "press release linked"
    assert d["upcoming"]["fq"] == "Fiscal Q4 2027" and d["upcoming"]["days"] == 80
    assert [n["url"] for n in d["news"]] == ["u1"], "only stories about the results"
    print("  OK  latest result with EPS + revenue surprise, release, next date, results news")


def test_earnings_tab_still_shows_a_short_result():
    """No calendar entry (older than the free window): EPS alone from
    Yahoo's history is still a result worth showing."""
    eps = [{"date": "2026-08-01", "estimate": 1.5, "actual": 1.4, "surprise": None},
           {"date": "2026-11-02", "estimate": 1.98, "actual": 2.10, "surprise": None}]
    get, restore = _fake_earnings([], eps)
    try:
        d = companypage.earnings(conn(), "AAPL", 320193)
    finally:
        restore()
    l = d["latest"]
    assert l["date"] == "2026-11-02" and l["source"] == "third-party data" and l["rev"] is None
    assert l["beat"] is True and d["upcoming"] is None
    assert [r["date"] for r in d["table"]] == ["2026-11-02", "2026-08-01"], "newest first"
    print("  OK  EPS-only result from the history when the calendar has nothing")


def test_a_result_posted_today_shows_before_yahoo_has_it():
    today = date.today().isoformat()
    cal = [{"date": today, "hour": "bmo", "quarter": 1, "year": 2027, "eps_est": 1.0, "eps": 1.1,
            "rev_est": None, "rev": None}]
    eps = [{"date": "2026-08-01", "estimate": 0.9, "actual": 0.95, "surprise": None}]
    get, restore = _fake_earnings(cal, eps)
    try:
        d = companypage.earnings(conn(), "NEW", 1)
    finally:
        restore()
    assert d["table"][0]["date"] == today and d["table"][0]["actual"] == 1.1, "new quarter added"
    assert ("eps_history", 1 / 24) in get.calls, "Yahoo's history is asked again, hourly at most"
    print("  OK  today's result joins the history at once; Yahoo re-asked hourly")


def test_a_due_report_is_checked_every_15_minutes():
    today = date.today().isoformat()
    cal = [{"date": today, "hour": "amc", "quarter": 1, "year": 2027, "eps_est": 1.0, "eps": None,
            "rev_est": None, "rev": None}]
    get, restore = _fake_earnings(cal, [])
    try:
        d = companypage.earnings(conn(), "DUE", 1)
    finally:
        restore()
    assert ("fh_earnings", 1 / 96) in get.calls
    assert d["upcoming"]["days"] == 0 and d["latest"] is None
    print("  OK  due today and not out yet: calendar re-checked every 15 minutes")


def test_latest_names_its_quarter_and_the_nearer_report_leads():
    """Yahoo's history doesn't say which quarter; the one before the next
    scheduled report does. And once the next report is nearer than the last
    is old, it comes first."""
    today = date.today()
    last = (today - timedelta(days=83)).isoformat()
    nxt = (today + timedelta(days=2)).isoformat()
    cal = [{"date": nxt, "hour": "bmo", "quarter": 1, "year": 2027, "eps_est": 1.2, "eps": None,
            "rev_est": None, "rev": None}]
    eps = [{"date": last, "estimate": 1.0, "actual": 1.1, "surprise": None}]
    get, restore = _fake_earnings(cal, eps)
    try:
        d = companypage.earnings(conn(), "OLD", 1)
    finally:
        restore()
    assert d["latest"]["fq"] == "Fiscal Q4 2026", "Q1 2027 next, so the last was Q4 2026"
    assert d["next_first"] is True
    up = {"date": nxt, "quarter": 3, "year": 2027}
    assert companypage._previous_fq((today - timedelta(days=200)).isoformat(), up) is None, \
        "two quarters apart: can't tell which"
    print("  OK  quarter inferred from the next report; nearer report shown first")


def test_each_report_points_at_the_quarter_it_covered():
    ends = ["2025-10-31", "2026-01-31", "2026-04-30", "2026-07-31"]
    q = companypage._quarter_for
    assert q(ends, "2026-08-26") == "2026-07-31", "Q2 reported a month after it ended"
    assert q(ends, "2026-03-04") == "2026-01-31", "Q4 too (derived from the 10-K)"
    assert q(ends, "2026-12-02") is None, "Oct 2026 quarter: 10-Q not in yet, so no link"
    assert q(ends, "2026-07-31") == "2026-04-30", "a quarter can't be reported the day it ends"
    print("  OK  report -> quarter end; no link until that quarter's filing is in")


def test_revenue_history_scores_quarters_from_kept_reports():
    """Revenue beat/miss needs the consensus at each report; we keep it as
    reports come out, and the chart reads it back per fiscal quarter."""
    from screener import earnings as kept
    c = conn()
    cik = 777
    for end, val in (("2026-01-31", 100.0), ("2026-04-30", 110.0), ("2026-07-31", 120.0)):
        c.execute("INSERT INTO fundamentals (cik, metric, period_type, period_end, val) "
                  "VALUES (?, 'revenue', 'Q', ?, ?)", (cik, end, val))
    kept.record(c, "REVQ", [
        {"date": "2026-08-27", "eps": 1.0, "rev_est": 118.0, "rev": 120.5},   # Jul quarter: beat
        {"date": "2026-12-02", "eps": 1.1, "rev_est": 130.0, "rev": 128.0},   # Oct, 10-Q not in: miss
        {"date": "2027-03-01", "eps": None, "rev_est": 140.0, "rev": None},   # not reported: not kept
    ])
    kept.record(c, "REVQ", [{"date": "2026-08-27", "eps": 1.0, "rev_est": None, "rev": None}])
    assert kept.history(c, "REVQ")[0]["rev_est"] == 118.0, "a later copy never blanks a known figure"
    assert len(kept.history(c, "REVQ")) == 2
    ends = companypage._quarter_ends(c, cik)
    pts, scored = companypage._revenue_points(c, "REVQ", cik, ends, {"rev_est": 140.0}, None)
    got = [(p["label"], p["estimate"], p["actual"]) for p in pts]
    assert got == [("Jan '26", None, 100.0), ("Apr '26", None, 110.0), ("Jul '26", 118.0, 120.0),
                   ("Oct '26", 130.0, 128.0), ("Next", 140.0, None)], got
    assert scored == 2
    print("  OK  kept reports score revenue per quarter; unfiled quarter from the report; next estimate")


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
