"""
News tab feed tests. Run: python tests/test_newsfeed.py

No network: Finnhub's general, company and earnings calls are replaced
with fixed data for the whole file.
"""

import os
import sys
import types
from datetime import date, datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from screener import newsfeed                                # noqa: E402

TODAY = date(2026, 12, 1)


def _t(companies):
    """A tagger built by hand, so tagging is tested without a database."""
    by_word = {}
    for rank, c in enumerate(companies):
        c.setdefault("display", newsfeed.display_name(c["name"]))
        c.setdefault("cap", 1e9)
        c["rank"] = rank
        words = newsfeed.picker._sig_words(c["name"])
        by_word.setdefault(words[0].lower(), []).append(c)
    return {"companies": companies, "by_ticker": {c["ticker"]: c for c in companies},
            "by_word": by_word, "common": set()}


T = _t([
    {"ticker": "NVDA", "name": "Nvidia", "sector": "Information Technology"},
    {"ticker": "MCD", "name": "McDonald's", "sector": "Consumer Discretionary"},
    {"ticker": "IBM", "name": "IBM", "sector": "Information Technology"},
    {"ticker": "LNG", "name": "Cheniere Energy", "sector": "Energy"},
    {"ticker": "DE", "name": "Deere & Company", "sector": "Industrials"},
])


def _dt(h):
    return datetime(2026, 12, 1, h, tzinfo=timezone.utc)


# Fakes go on a stand-in that only newsfeed sees: patching the real `news`
# module at import time would leak into test_news.py under pytest.
news = types.SimpleNamespace()


def _install_fakes():
    news.general = lambda limit=10: [
        {"headline": "Nvidia just had its best day since 2003", "url": "u1",
         "source": "Yahoo", "datetime": _dt(5)},
        {"headline": "Oil edges higher on supply worries", "url": "u2",
         "source": "Reuters", "datetime": _dt(4)},
    ][:limit]
    news.company = lambda sym, frm, to: [
        # Same story as the general feed: must be de-duplicated.
        {"headline": "Nvidia just had its best day since 2003", "url": "u1b",
         "source": "Yahoo", "datetime": _dt(5), "related": sym},
        # Filed under the ticker but about someone else: must not get the tag.
        {"headline": "Here's what would make me sour on IBM stock", "url": "u3",
         "source": "Motley", "datetime": _dt(3), "related": sym},
    ] if sym == "NVDA" else []
    news.earnings = lambda frm, to: [
        {"symbol": "DE", "date": "2026-11-25", "hour": "bmo", "quarter": 4, "year": 2026,
         "eps_est": 4.17, "eps": 3.89, "rev_est": 10.68e9, "rev": 10.51e9, "reported": True},
        {"symbol": "ZZZZ", "date": "2026-11-25", "hour": "amc", "quarter": 1, "year": 2026,
         "eps_est": 1, "eps": 2, "rev_est": None, "rev": None, "reported": True},
        {"symbol": "MCD", "date": "2026-12-03", "hour": "amc", "quarter": 4, "year": 2026,
         "eps_est": 3.1, "eps": None, "rev_est": 7e9, "rev": None, "reported": False},
    ]
    newsfeed.news = news
    newsfeed.tagger = lambda conn: T


_install_fakes()


# ------------------------------------------------------------------ tagging

def test_tags_are_conservative():
    tags = lambda h, g=(): [c["ticker"] for c in newsfeed.tags_for(h, T, g)]  # noqa: E731
    assert tags("McDonald's is selling holiday socks") == ["MCD"], "camel-case names match"
    assert tags("Here's what would make me sour on IBM stock") == ["IBM"], "one-word brand = ticker"
    assert tags("The new CTO of LNG markets said") == [], "bare acronym-like ticker is not a tag"
    assert tags("NVDA stock faces a $150 test") == [], "bare ticker alone is not enough"
    assert tags("NVDA stock faces a $150 test", ["NVDA"]) == ["NVDA"], "...unless Finnhub filed it there"
    assert tags("Here's what would make me sour on IBM stock", ["NVDA"]) == ["IBM"], (
        "a ticker Finnhub filed it under is dropped when the headline doesn't name it")
    print("  OK  McDonald's, IBM, $-less NVDA only with Finnhub's tag; no CTO/LNG false hit")


def test_display_names_read_naturally():
    assert newsfeed.display_name("PVH CORP. /DE/") == "PVH Corp."
    assert newsfeed.display_name("INTERNATIONAL BUSINESS MACHINES CORP") == \
        "International Business Machines Corp"
    assert newsfeed.display_name("AT&T INC.") == "AT&T Inc."
    assert newsfeed.display_name("Apple Inc.") == "Apple Inc.", "mixed case is left alone"
    print("  OK  SEC all-caps names cleaned, mixed-case names untouched")


# ------------------------------------------------------------------ earnings

def test_earnings_row_states_beat_or_miss_with_numbers():
    r = newsfeed.earnings_row(news.earnings("", "")[0], T)
    assert r["beat"] is False and "Deere" in r["headline"] and "fiscal Q4 2026" in r["headline"]
    assert "EPS $3.89 vs $4.17 est (-6.7%)" in r["detail"], r["detail"]
    assert "revenue $10.51B vs $10.68B est (-1.6%)" in r["detail"] or \
           "revenue $10.51B vs $10.68B est (-1.5%)" in r["detail"], r["detail"]
    assert newsfeed.earnings_row(news.earnings("", "")[1], T) is None, (
        "a company we don't cover can't be linked or tagged")
    print(f"  OK  {r['headline']} | {r['detail']}")


# ------------------------------------------------------------------ feed

def test_feed_merges_dedupes_and_sorts():
    rows = newsfeed.feed(None, today=TODAY)
    heads = [r["headline"] for r in rows]
    assert heads.count("Nvidia just had its best day since 2003") == 1, "same story kept once"
    assert any(r["kind"] == "earnings" for r in rows), "reported results are in the stream"
    times = [r["datetime"] for r in rows]
    assert times == sorted(times, reverse=True), "newest first"
    print(f"  OK  {len(rows)} rows, de-duplicated, newest first")


def test_filters():
    nv = newsfeed.feed(None, ticker="nvda", today=TODAY)
    assert nv and all(any(c["ticker"] == "NVDA" for c in r["tags"]) for r in nv)
    ind = newsfeed.feed(None, sector="Industrials", today=TODAY)
    assert [r["ticker"] for r in ind] == ["DE"], ind
    up = newsfeed.feed(None, view="upcoming", today=TODAY)
    assert [r["ticker"] for r in up] == ["MCD"] and "after the close" in up[0]["headline"]
    print("  OK  ticker, sector and upcoming views filter correctly")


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
