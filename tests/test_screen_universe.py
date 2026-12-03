"""
Screener engine: index / sector universe, match counts, starting points.
Run: python tests/test_screen_universe.py
"""

import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from screener import db, screen                              # noqa: E402
from tests.make_fixtures import write_all, seed_db           # noqa: E402

_CACHE = {}


def setup():
    if "conn" not in _CACHE:
        tmp = tempfile.mkdtemp()
        fixtures = os.path.join(tmp, "fixtures")
        write_all(fixtures)
        conn = db.connect(os.path.join(tmp, "universe.db"))
        db.init(conn)
        seed_db(conn, fixtures)
        tickers = [r[0] for r in conn.execute("SELECT ticker FROM snapshot ORDER BY ticker")]
        # Two members of a pretend Dow; one of them tagged Energy.
        conn.execute("DELETE FROM index_members")
        for t in tickers[:2]:
            conn.execute("INSERT INTO index_members VALUES ('dow30', 'Dow', ?, '2026-12-01')", (t,))
        conn.execute("INSERT INTO gics (ticker, sector) VALUES (?, 'Energy')", (tickers[0],))
        conn.commit()
        _CACHE["conn"], _CACHE["tickers"] = conn, tickers
    return _CACHE["conn"], _CACHE["tickers"]


def test_index_and_sector_narrow_the_universe():
    conn, tickers = setup()
    assert screen.count(conn, "") == len(tickers)
    assert screen.count(conn, "", index="dow30") == 2
    assert screen.count(conn, "", index="dow30", sector="Energy") == 1
    got = [r["ticker"] for r in screen.run(conn, "", index="dow30", select="ticker")]
    assert sorted(got) == tickers[:2], got
    print(f"  OK  all {len(tickers)} -> dow30 2 -> dow30+Energy 1")


def test_unknown_index_is_a_query_error_not_sql():
    conn, _ = setup()
    try:
        screen.count(conn, "", index="ftse; DROP TABLE x")
    except screen.QueryError:
        print("  OK  unknown index rejected before it reaches SQL")
        return
    raise AssertionError("unknown index accepted")


def test_or_query_stays_inside_the_universe():
    """'a or b' plus an index must mean (a or b) AND index -- not a or (b AND
    index). Unparenthesised, the first branch would leak non-members."""
    conn, tickers = setup()
    everything = "market_cap > 0 or market_cap <= 0"
    assert screen.count(conn, everything) == len(tickers)
    assert screen.count(conn, everything, index="dow30") == 2
    print("  OK  OR query filtered by index returns only members")


def test_starting_points_are_chip_parseable_and_run():
    """screener.js can only show a starting point as chips if it is a plain
    `and` of >= / <= comparisons on fields that have a chip config."""
    conn, _ = setup()
    term = re.compile(r"^[a-z_]+ (>=|<=) -?[\d.]+(k|m|b|t)?$")
    for label, q in screen.STARTING_POINTS:
        for part in q.split(" and "):
            assert term.match(part), f"{label}: {part!r} isn't chip-shaped"
            assert part.split()[0] in screen.METRIC_LABELS, f"{label}: no chip for {part}"
        screen.count(conn, q)                                  # compiles and runs
    print(f"  OK  {len(screen.STARTING_POINTS)} starting points, all chip-shaped and runnable")


def test_presets_are_well_formed():
    for metric, presets in screen.PRESETS.items():
        assert metric in screen.COLUMNS, metric
        for label, lo, hi in presets:
            assert lo is not None or hi is not None, (metric, label)
            assert lo is None or hi is None or lo < hi, (metric, label)
    print(f"  OK  presets for {len(screen.PRESETS)} metrics, every range non-empty")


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
