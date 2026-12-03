"""
The /coverage report: counts per metric, and the "missing tag" work queue.
Run: python tests/test_coverage.py
"""

import os
import sys
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from screener import coverage, db                              # noqa: E402


def _db():
    conn = db.connect(":memory:")
    db.init(conn)
    return conn


def test_missing_tags_skip_candidates_boilerplate_and_other_taxonomies():
    conn = _db()
    ciks = [1, 2, 3, 4, 5]
    for cik in ciks:
        conn.execute("INSERT INTO companies (cik, name) VALUES (?, ?)", (cik, f"Co {cik}"))
        conn.execute("INSERT INTO facts (cik, taxonomy, concept, unit, period_start, period_end, "
                     "filed, accn, val) VALUES (?, 'us-gaap', 'X', 'USD', '', '2024-12-31', "
                     "'2025-02-01', 'a', 1)", (cik,))
    # Company 1 has revenue, from the candidate tag.
    conn.execute("INSERT INTO fundamentals (cik, metric, period_end, period_type, val, "
                 "source_concept) VALUES (1, 'revenue', '2024-12-31', 'FY', 10, 'Revenues')")
    rows = []
    for cik in ciks:
        rows.append((cik, "us-gaap", "Assets"))            # everyone: boilerplate
        rows.append((cik, "us-gaap", "Revenues"))          # already a candidate
    rows += [(2, "us-gaap", "SalesOfStuff"), (3, "us-gaap", "SalesOfStuff"),
             (4, "us-gaap", "OddRevenueTag"), (4, "dei", "SalesInDei"), (5, "dei", "SalesInDei")]
    conn.executemany("INSERT INTO fact_concepts (cik, taxonomy, concept, n_facts) "
                     "VALUES (?, ?, ?, 1)", rows)

    metric = SimpleNamespace(name="revenue", kind="flow", concepts=["Revenues"])
    out, total = coverage.report(conn, [metric])
    r = out[0]
    assert total == 5
    assert (r["got"], r["pct"]) == (1, 20.0), r
    assert r["tags"] == [("Revenues", 1)], r["tags"]
    assert r["missing_tags"] == [("SalesOfStuff", 2), ("OddRevenueTag", 1)], r["missing_tags"]
    print("  OK  missing tags: candidates, boilerplate and non-us-gaap tags left out")


def test_fully_covered_metric_has_no_work_queue_and_sorting_is_thinnest_first():
    conn = _db()
    for cik in (1, 2):
        conn.execute("INSERT INTO companies (cik, name) VALUES (?, ?)", (cik, f"Co {cik}"))
        conn.execute("INSERT INTO facts (cik, taxonomy, concept, unit, period_start, period_end, "
                     "filed, accn, val) VALUES (?, 'us-gaap', 'X', 'USD', '', '2024-12-31', "
                     "'2025-02-01', 'a', 1)", (cik,))
        conn.execute("INSERT INTO fundamentals (cik, metric, period_end, period_type, val, "
                     "source_concept) VALUES (?, 'cash', '2024-12-31', 'INSTANT', 1, 'Cash')", (cik,))
        conn.execute("INSERT INTO fact_concepts VALUES (?, 'us-gaap', 'Something', 1)", (cik,))
    out, _ = coverage.report(conn, [SimpleNamespace(name="cash", kind="stock", concepts=["Cash"]),
                                    SimpleNamespace(name="eps", kind="flow", concepts=["Eps"])])
    assert [r["metric"] for r in out] == ["eps", "cash"], "thinnest coverage first"
    assert out[1]["missing_tags"] == [] and out[1]["pct"] == 100.0
    assert out[0]["missing_tags"] == [], "a tag everyone carries is boilerplate, not a candidate"
    print("  OK  full coverage has no work queue; thinnest metric listed first")


if __name__ == "__main__":
    failed = 0
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        print(f"{t.__name__}:")
        try:
            t()
        except AssertionError as e:
            failed += 1
            print(f"  FAIL  {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
