"""Each ticker's last two closes, kept in a small table.

`prices` holds the full daily history (10M+ rows). Pages that only need
"where did each stock close, and how much did it move" -- movers, the
heatmaps, the stock lists -- used to derive that from the whole history on
every request, which cost several seconds per page. `price_latest` holds one
row per ticker instead, rebuilt whenever prices change (the refresh's price
steps, the price ingest command, and once at web startup if it's empty).

Rebuilding is one index seek per ticker: about a second for ~1,200 tickers.
"""

import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS price_latest (
    ticker     TEXT PRIMARY KEY,
    date       TEXT NOT NULL,
    close      REAL NOT NULL,
    volume     REAL,
    prev_date  TEXT,
    prev_close REAL,
    change_pct REAL
)
"""
_lock = threading.Lock()


def _ensure_table(conn):
    conn.execute(SCHEMA)


def rebuild(conn, tickers=None):
    """Recompute rows for these tickers (all priced tickers when None).
    Returns the number of rows written."""
    with _lock:
        _ensure_table(conn)
        if tickers is None:
            tickers = [r[0] for r in conn.execute("SELECT DISTINCT ticker FROM prices")]
        rows = []
        for t in tickers:
            got = conn.execute(
                "SELECT date, close, volume FROM prices WHERE ticker = ? AND close IS NOT NULL "
                "ORDER BY date DESC LIMIT 2", (t,)).fetchall()
            if not got:
                continue
            d, close, vol = got[0][0], got[0][1], got[0][2]
            pd, pc = (got[1][0], got[1][1]) if len(got) > 1 else (None, None)
            pct = (close / pc - 1) * 100 if pc else None
            rows.append((t, d, close, vol, pd, pc, pct))
        conn.executemany("INSERT OR REPLACE INTO price_latest "
                         "(ticker, date, close, volume, prev_date, prev_close, change_pct) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
        conn.commit()
        return len(rows)


def ensure(conn):
    """Build the table if it doesn't exist or is empty. Cheap when it's there."""
    try:
        if conn.execute("SELECT 1 FROM price_latest LIMIT 1").fetchone():
            return False
    except Exception:                                    # noqa: BLE001
        pass
    rebuild(conn)
    return True
