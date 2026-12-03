"""
Index membership + heatmap tests. Run: python tests/test_markets.py

No network: the Wikipedia parser is fed fixed HTML, and the heatmap is built
from the shared fixture DB.
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from screener import db, indexes, markets                   # noqa: E402
from tests.make_fixtures import write_all, seed_db          # noqa: E402

_CACHE = {}


def setup():
    if "conn" not in _CACHE:
        tmp = tempfile.mkdtemp()
        fixtures = os.path.join(tmp, "fixtures")
        write_all(fixtures)
        conn = db.connect(os.path.join(tmp, "markets.db"))
        db.init(conn)
        seed_db(conn, fixtures)
        _CACHE["conn"] = conn
    return _CACHE["conn"]


# ------------------------------------------------------------ membership

PAGE = """
<table class="wikitable"><tr><th>Year</th><th>Close</th></tr>
  <tr><td>2024</td><td>1</td></tr></table>
<table class="wikitable sortable" id="mw123">
  <tr><th>Symbol</th><th>Security</th><th>GICS Sector</th><th>GICS Sub-Industry</th><th>CIK</th></tr>
  <tr><td><a href="#">BRK.B</a></td><td>Berkshire Hathaway</td><td>Financials</td>
      <td>Multi-Sector Holdings</td><td>0001067983</td></tr>
  <tr><td>AAPL</td><td>Apple Inc.</td><td>Information Technology</td>
      <td>Technology Hardware</td><td>0000320193</td></tr>
  <tr><td>XYZ</td><td>Has a <table><tr><td>nested</td></tr></table> table</td>
      <td>Industrials</td><td>Machinery</td><td>42</td></tr>
</table>
"""


def test_parser_picks_the_members_table_by_header_not_id():
    """The Nasdaq-100 and Dow pages carry generated ids that change between
    edits, so the table is found by its Symbol column, skipping the others."""
    rows = indexes.parse_constituents(PAGE, (1, 10))
    assert [r["symbol"] for r in rows] == ["BRK.B", "AAPL", "XYZ"], rows
    print("  OK  members table found by header among several wikitables")


def test_normalize_matches_our_ticker_and_sector_conventions():
    m = indexes.normalize("sp500", indexes.parse_constituents(PAGE, (1, 10)))
    assert m[0]["ticker"] == "BRK-B", "share classes use a dash, like SEC and our DB"
    assert m[0]["cik"] == 1067983 and m[0]["sector"] == "Financials"
    icb = indexes.normalize("nasdaq100", [{"ticker": "ASML", "company": "ASML",
                                           "icb industry[2]": "Technology"}])
    assert icb[0]["sector"] == "Information Technology", icb
    print("  OK  BRK.B -> BRK-B, CIK parsed, ICB 'Technology' -> GICS sector")


def test_sp500_sector_wins_over_other_lists():
    conn = setup()
    indexes.store(conn, "sp500", [{"ticker": "ZZZ", "name": "Z", "sector": "Industrials",
                                   "sub_industry": None, "cik": None}])
    indexes.store(conn, "nasdaq100", [{"ticker": "ZZZ", "name": "Z", "sector": "Financials",
                                       "sub_industry": None, "cik": None}])
    got = conn.execute("SELECT sector FROM gics WHERE ticker = 'ZZZ'").fetchone()[0]
    assert got == "Industrials", got
    conn.execute("DELETE FROM index_members WHERE ticker = 'ZZZ'")
    conn.execute("DELETE FROM gics WHERE ticker = 'ZZZ'")
    conn.commit()
    print("  OK  the S&P's GICS sector is not overwritten by the Nasdaq list")


# ------------------------------------------------------------ treemap

def test_squarify_preserves_area_and_stays_in_bounds():
    vals = [30, 20, 15, 10, 10, 8, 4, 2, 1]
    scale = 96 * 50 / sum(vals)
    rects = markets.squarify([v * scale for v in vals], 0, 0, 96, 50)
    assert len(rects) == len(vals)
    for (x, y, w, h), v in zip(rects, vals):
        assert abs(w * h - v * scale) < 1e-6, "tile area must equal its share"
        assert x >= -1e-9 and y >= -1e-9 and x + w <= 96 + 1e-9 and y + h <= 50 + 1e-9
    print(f"  OK  {len(rects)} tiles, areas exact, all inside the box")


def test_color_scale_is_symmetric_around_flat():
    cases = {-5: -3, -2.5: -2, -1: -1, 0: 0, 0.1: 0, 1: 1, 2.5: 2, 7: 3}
    for pct, step in cases.items():
        assert markets.color_step(pct) == step, (pct, markets.color_step(pct))
    print("  OK  -3..+3 colour steps, flat in the middle")


# ------------------------------------------------------------ heatmap data

def test_heatmap_counts_uncovered_members_instead_of_guessing():
    """A member with no fundamentals can't be sized; it must be listed as
    missing, never drawn with an invented market cap."""
    conn = setup()
    tickers = [r[0] for r in conn.execute("SELECT ticker FROM snapshot LIMIT 3")]
    members = [{"ticker": t, "name": t, "sector": "Industrials", "sub_industry": None,
                 "cik": None} for t in tickers + ["NOPE"]]
    indexes.store(conn, "dow30", members)
    tiles, meta = markets.heatmap_data(conn, "dow30", min_priced=1)
    assert meta["total"] == 4 and "NOPE" in meta["missing"], meta
    assert all(t["market_cap"] > 0 for t in tiles)
    sectors, laid = markets.layout(tiles, 400, 200)
    svg = markets.heatmap_svg(sectors, laid, 400, 200)
    for t in tiles:
        assert f'href="/stocks/{t["ticker"]}"' in svg, "every tile links to its company"
    print(f"  OK  {meta['shown']} drawn, missing listed: {meta['missing']}")


# ------------------------------------------------------------ home strip

def test_strip_cards_accepts_indexes_and_covered_tickers_only():
    from web.routes.home import strip_cards
    conn = setup()
    assert [c[0] for c in strip_cards(conn, "")] == markets.DEFAULT_CARDS
    cards = strip_cards(conn, "^rut,modt,^GSPC")
    assert [c[0] for c in cards] == ["^RUT", "MODT", "^GSPC"]
    assert cards[0][3] is None, "an index without a page of ours isn't a link"
    assert cards[1][3] == "/stocks/MODT" and cards[1][4] == "Modern Tagger Inc"
    assert cards[2][3] == "/markets/sp500"
    # unknown, duplicate and extra symbols fall back to a default per place
    got = [c[0] for c in strip_cards(conn, "NOPE,^RUT,^RUT,MODT")]
    assert got == ["^GSPC", "^RUT", "^DJI"], got
    assert len(set(c[0] for c in strip_cards(conn, "^IXIC,^IXIC,^IXIC"))) == 3
    print("  OK  only listed indexes / covered tickers; bad picks fall back")


def test_quotes_for_keeps_order_and_per_card_names_without_network():
    calls = []

    def fake(sym, name, slug):
        calls.append(sym)
        q = {"symbol": sym, "name": name, "slug": slug, "last": 2.0, "prev": 1.0,
             "change": 1.0, "pct": 100.0, "points": [], "session": "2026-12-01"}
        markets._cache[sym] = (markets.time.monotonic(), q)
        return None if sym == "BAD" else q

    real, markets._fetch_one = markets._fetch_one, fake
    markets._cache.clear()
    try:
        cards = [("MODT", "MODT", None), ("BAD", "BAD", None), ("^GSPC", "S&P 500", "sp500")]
        out = markets.quotes_for(cards)
        assert [q["symbol"] for q in out] == ["MODT", "^GSPC"], "a failed symbol is left out"
        calls.clear()
        again = markets.quotes_for([("^GSPC", "Mine", None)])
        assert calls == [] and again[0]["name"] == "Mine", "cached, labelled by the caller"
    finally:
        markets._fetch_one = real
        markets._cache.clear()
    print("  OK  order kept, failures dropped, cached quote reused")


def test_smooth_path_never_leaves_the_real_range():
    import re
    import random
    rnd = random.Random(7)
    closes = [100 + rnd.uniform(-3, 3) for _ in range(78)]
    path = markets.smooth_path(closes, width=200, height=44, top=3, bottom=1)
    ys = [float(y) for y in re.findall(r"[\d.]+,([\d.]+)", path)]
    # control points included: none may go above the high (y=3) or below the low (y=43)
    assert ys and min(ys) >= 3 - 1e-6 and max(ys) <= 43 + 1e-6, (min(ys), max(ys))
    assert path.count("C") <= 30, "a small card draws ~30 real closes, not every tick"
    assert path.rstrip().endswith(f"{200:.1f},{ys[-1]:.1f}"), "the latest close is always drawn"
    assert markets.smooth_path([5]) == ""
    print("  OK  smooth line stays inside the day's real high and low")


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
