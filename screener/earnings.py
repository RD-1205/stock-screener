"""
Our own record of earnings reports: EPS and revenue, estimate and actual.

Why keep it: past revenue consensus isn't published free anywhere. Yahoo
gives ~24 quarters of EPS estimates but revenue estimates only for the
quarter in progress, and Finnhub's free earnings calendar only looks back a
month or two (checked 2026-12-03: an October range returns ~1,300 reports, an
August one returns nothing). So we save every report while it's in that
window. Each day adds the new ones, and the revenue beat/miss history grows a
quarter at a time instead of being lost.
"""

from datetime import date, timedelta

from . import companyinfo

FIELDS = ("hour", "quarter", "year", "eps_est", "eps", "rev_est", "rev")


def record(conn, ticker, rows):
    """Keep the reported rows (those with an actual). A later copy fills in
    what an earlier one lacked but never blanks a known figure. Returns how
    many rows it wrote."""
    n = 0
    for e in rows or []:
        if e.get("eps") is None and e.get("rev") is None:
            continue                       # not reported yet: dates still move
        conn.execute(
            "INSERT INTO earnings_reports (ticker, date, hour, quarter, year, eps_est, eps, rev_est, rev) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(ticker, date) DO UPDATE SET "
            + ", ".join(f"{f} = COALESCE(excluded.{f}, {f})" for f in FIELDS),
            (ticker.upper(), e["date"], *(e.get(f) for f in FIELDS)))
        n += 1
    if n:
        conn.commit()
    return n


def history(conn, ticker):
    """Every report we've kept for a company, oldest first."""
    try:
        rows = conn.execute("SELECT date, hour, quarter, year, eps_est, eps, rev_est, rev "
                            "FROM earnings_reports WHERE ticker = ? ORDER BY date",
                            (ticker.upper(),)).fetchall()
    except Exception:                                    # noqa: BLE001
        return []                                        # table not created yet
    return [dict(zip(("date",) + FIELDS, r)) for r in rows]


def step(conn, days=60, chunk=7):
    """Daily: save the whole market's reports from the last `days` days (the
    free calendar's reach), for the companies we cover. One request per week
    of dates."""
    from . import db
    db.init(conn)                                        # creates the table on first run
    covered = {r[0] for r in conn.execute("SELECT ticker FROM snapshot WHERE ticker IS NOT NULL")}
    today = date.today()
    start, saved, seen = today - timedelta(days=days), 0, 0
    while start <= today:
        end = min(start + timedelta(days=chunk - 1), today)
        raw = companyinfo._finnhub("calendar/earnings",
                                   **{"from": start.isoformat(), "to": end.isoformat()})
        if raw is None:
            return "skipped", "needs FINNHUB_API_KEY"
        by = {}
        for e in raw.get("earningsCalendar") or []:
            sym = (e.get("symbol") or "").upper()
            if sym in covered and e.get("date"):
                by.setdefault(sym, []).append({
                    "date": e["date"], "hour": e.get("hour") or "",
                    "quarter": e.get("quarter"), "year": e.get("year"),
                    "eps_est": e.get("epsEstimate"), "eps": e.get("epsActual"),
                    "rev_est": e.get("revenueEstimate"), "rev": e.get("revenueActual")})
        for sym, rows in by.items():
            seen += len(rows)
            saved += record(conn, sym, rows)
        start = end + timedelta(days=1)
    total = conn.execute("SELECT COUNT(*) FROM earnings_reports").fetchone()[0]
    return "ok", f"{saved} reported of {seen} scheduled in the last {days} days; {total:,} kept in all"
