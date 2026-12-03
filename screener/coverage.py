"""How much of the universe resolves for each metric -- the /coverage page.

Every low number is a missing entry in concepts.py, and you cannot find those
by reading filings by hand: there are 14,000 us-gaap tags and companies pick
freely.

Computed in a single pass over `fundamentals` and `fact_concepts`, with the
counting done here rather than in one SQL query per metric. The per-metric SQL
version re-ran "every company with facts" and "every boilerplate tag" inside
each of ~30 queries over a 5M-row table and took minutes.
"""

from collections import Counter, defaultdict

from screener.concepts import METRICS


def report(conn, metrics=METRICS):
    """(rows, total): one row per metric, thinnest coverage first.

    total is the number of companies with any XBRL facts ingested."""
    ingested = {r[0] for r in conn.execute("SELECT DISTINCT cik FROM facts")}
    total = conn.execute(
        "SELECT COUNT(*) FROM companies WHERE cik IN (SELECT DISTINCT cik FROM facts)"
    ).fetchone()[0] or 1

    # Which companies have each metric, and from which raw tag. DISTINCT
    # leaves ~35k rows of 1.8M for Python to touch; SQLite does the rest
    # without holding the interpreter lock, so a busy refresh thread in the
    # same process doesn't stretch this out.
    have = defaultdict(set)                      # metric -> {cik}
    by_tag = defaultdict(lambda: defaultdict(set))  # metric -> tag -> {cik}
    for cik, metric, tag in conn.execute(
            "SELECT DISTINCT cik, metric, source_concept FROM fundamentals"):
        have[metric].add(cik)
        by_tag[metric][tag].add(cik)

    # Tags each company reports. A tag reported by more than half the
    # universe is 10-K boilerplate (Assets, NetIncomeLoss, ...) and would top
    # every thin metric's candidate list without meaning anything, so it is
    # left out -- as is anything outside us-gaap.
    filers = defaultdict(set)                    # concept -> {cik}, any taxonomy
    gaap = defaultdict(list)                     # cik -> [us-gaap concept]
    for cik, taxonomy, concept in conn.execute(
            "SELECT cik, taxonomy, concept FROM fact_concepts"):
        filers[concept].add(cik)
        if taxonomy == "us-gaap" and cik in ingested:
            gaap[cik].append(concept)
    boilerplate = {c for c, ciks in filers.items() if len(ciks) > total // 2}

    rows = []
    for m in metrics:
        got = len(have.get(m.name, ()))
        tags = sorted(((t, len(c)) for t, c in by_tag.get(m.name, {}).items()),
                      key=lambda x: (-x[1], x[0] or ""))[:4]
        missing_tags = []
        if got < total:
            # Among companies that have fundamentals but NOT this metric,
            # which tags (not already candidates) do they carry? A tag with a
            # high count here is a real gap in concepts.py.
            skip = boilerplate | set(m.concepts)
            counts = Counter()
            for cik in ingested - have.get(m.name, set()):
                counts.update(c for c in gaap.get(cik, ()) if c not in skip)
            missing_tags = sorted(counts.items(), key=lambda x: (-x[1], x[0]))[:6]
        rows.append({
            "metric": m.name, "kind": m.kind, "got": got, "total": total,
            "pct": 100.0 * got / total,
            "tags": tags,
            "candidates": len(m.concepts),
            "missing_tags": missing_tags,
        })
    rows.sort(key=lambda r: r["pct"])
    return rows, total
