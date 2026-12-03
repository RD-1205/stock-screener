"""Index membership: S&P 500, Nasdaq-100, Dow 30.

Source is Wikipedia's constituent tables. No free official feed exists (S&P
and Nasdaq license their lists), and Wikipedia is what the free market sites
themselves are checked against: edited within hours of every change. Each
table also carries the GICS sector, which the heatmap groups by -- SEC SIC
codes are too fine and too old to read as market sectors -- and the S&P table
carries the CIK, which is how a member we have never ingested gets added.

Stored in index_members (who is in which index) and gics (sector per ticker).
`as_of` on every row keeps a stale list visible rather than silently wrong.
"""

import urllib.request
from datetime import date
from html.parser import HTMLParser

INDEXES = {
    "sp500": ("S&P 500", "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"),
    # The member lists moved off the index articles themselves in 2026.
    "nasdaq100": ("Nasdaq-100", "https://en.wikipedia.org/wiki/List_of_NASDAQ-100_companies"),
    "dow30": ("Dow Jones Industrial Average",
              "https://en.wikipedia.org/wiki/List_of_Dow_Jones_Industrial_Average_companies"),
}

# The Nasdaq-100 list uses ICB industries and the Dow list its own sector
# wording; map both onto the 11 GICS sector names the S&P list uses so the
# heatmap has one set of groups. The S&P's own GICS sector always wins for
# a company in both (see store()).
SECTOR_MAP = {
    "technology": "Information Technology",
    "information technology": "Information Technology",
    "telecommunications": "Communication Services",
    "communication services": "Communication Services",
    "media": "Communication Services",
    "health care": "Health Care",
    "healthcare": "Health Care",
    "financials": "Financials",
    "financial services": "Financials",
    "real estate": "Real Estate",
    "consumer discretionary": "Consumer Discretionary",
    "consumer staples": "Consumer Staples",
    "industrials": "Industrials",
    "basic materials": "Materials",
    "materials": "Materials",
    "energy": "Energy",
    "utilities": "Utilities",
}


def _sector(raw):
    if not raw:
        return None
    return SECTOR_MAP.get(raw.split("[")[0].strip().lower(), raw)

# Plausible sizes; a parse that lands far outside means the page layout
# changed, and storing it would silently shrink the index.
EXPECTED = {"sp500": (490, 520), "nasdaq100": (98, 105), "dow30": (30, 30)}

# Generic client name: Wikipedia asks automated clients to identify
# themselves, but this must not carry the owner's personal details.
USER_AGENT = "us-screener/1.0 (index membership refresh)"


class _TableParser(HTMLParser):
    """Collects the rows of every top-level `wikitable` on the page.

    Tables are told apart by their headers, not their id: the S&P page has
    id="constituents" but the Nasdaq-100 and Dow pages carry generated ids
    that change between edits.
    """

    def __init__(self):
        super().__init__()
        self.depth = 0          # nesting depth inside the current wikitable
        self.tables, self.row, self.cell = [], None, None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            if self.depth:
                self.depth += 1
            elif "wikitable" in (dict(attrs).get("class") or ""):
                self.depth = 1
                self.tables.append([])
            return
        if self.depth != 1:
            return
        if tag == "tr":
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []

    def handle_endtag(self, tag):
        if tag == "table" and self.depth:
            self.depth -= 1
            return
        if self.depth != 1:
            return
        if tag in ("td", "th") and self.cell is not None:
            self.row.append(" ".join("".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            if self.row:
                self.tables[-1].append(self.row)
            self.row = None

    def handle_data(self, data):
        if self.depth == 1 and self.cell is not None:
            self.cell.append(data)


def parse_constituents(html, expected=(1, 10_000)):
    """[{header: value}] from the first table with a symbol/ticker column
    and a plausible number of rows."""
    p = _TableParser()
    p.feed(html)
    for rows in p.tables:
        if not rows:
            continue
        head = [h.lower() for h in rows[0]]
        if not any(h.startswith(("symbol", "ticker")) for h in head):
            continue
        body = [dict(zip(head, r)) for r in rows[1:] if len(r) == len(head)]
        if expected[0] <= len(body) <= expected[1]:
            return body
    return []


def _pick(row, *names):
    for n in names:
        for k, v in row.items():
            if k.startswith(n):
                return v.strip()
    return ""


def normalize(slug, rows):
    """[{ticker, name, sector, sub_industry, cik}] in a common shape."""
    out = []
    for r in rows:
        ticker = _pick(r, "symbol", "ticker").upper()
        if not ticker:
            continue
        cik = _pick(r, "cik")
        out.append({
            # Wikipedia writes share classes with a dot (BRK.B); SEC and our
            # companies table use a dash (BRK-B).
            "ticker": ticker.replace(".", "-"),
            "name": _pick(r, "security", "company"),
            "sector": _sector(_pick(r, "gics sector", "sector", "icb industry")),
            "sub_industry": _pick(r, "gics sub-industry", "icb subsector", "industry") or None,
            "cik": int(cik) if cik.isdigit() else None,
        })
    return out


def fetch(slug, timeout=30):
    url = INDEXES[slug][1]
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        html = r.read().decode("utf-8", errors="replace")
    lo, hi = EXPECTED[slug]
    members = normalize(slug, parse_constituents(html, (lo, hi)))
    if not lo <= len(members) <= hi:
        raise ValueError(f"{slug}: parsed {len(members)} members, expected {lo}-{hi}; "
                         "the page layout probably changed")
    return members


def store(conn, slug, members, as_of=None):
    """Replace one index's membership. The S&P 500 list is the GICS
    authority and overwrites a ticker's sector; the other lists only fill a
    sector in where none is known yet."""
    as_of = as_of or date.today().isoformat()
    name = INDEXES[slug][0]
    conn.execute("DELETE FROM index_members WHERE index_slug = ?", (slug,))
    conn.executemany(
        "INSERT OR REPLACE INTO index_members (index_slug, index_name, ticker, as_of) "
        "VALUES (?, ?, ?, ?)", [(slug, name, m["ticker"], as_of) for m in members])
    conn.executemany(
        "INSERT INTO gics (ticker, name, sector, sub_industry, cik, as_of) "
        "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(ticker) DO UPDATE SET "
        + ("name = COALESCE(excluded.name, name), "
           "sector = COALESCE(excluded.sector, sector), "
           "sub_industry = COALESCE(excluded.sub_industry, sub_industry), "
           if slug == "sp500" else
           "name = COALESCE(name, excluded.name), "
           "sector = COALESCE(sector, excluded.sector), "
           "sub_industry = COALESCE(sub_industry, excluded.sub_industry), ")
        + "cik = COALESCE(excluded.cik, cik), as_of = excluded.as_of",
        [(m["ticker"], m["name"] or None, m["sector"], m["sub_industry"], m["cik"], as_of)
         for m in members])
    conn.commit()
    return len(members)


def refresh_all(conn, log=print):
    """Fetch and store every index; one failing page leaves the others and
    that index's previous list in place."""
    counts = {}
    for slug in INDEXES:
        try:
            counts[slug] = store(conn, slug, fetch(slug))
        except Exception as e:                            # noqa: BLE001
            log(f"  indexes: {slug} failed -- {e}")
    return counts


def missing(conn):
    """Index members with no fundamentals: [(ticker, cik or None)].

    A second share class (GOOG next to GOOGL, FOX next to FOXA) shares its
    company's CIK, so it counts as covered once that CIK has a snapshot.
    """
    return [tuple(r) for r in conn.execute(
        "SELECT DISTINCT im.ticker, COALESCE(c.cik, g.cik) AS cik FROM index_members im "
        "LEFT JOIN gics g ON g.ticker = im.ticker "
        "LEFT JOIN companies c ON c.ticker = im.ticker "
        "WHERE im.ticker NOT IN (SELECT ticker FROM snapshot WHERE ticker IS NOT NULL) "
        "AND COALESCE(c.cik, g.cik, -1) NOT IN (SELECT cik FROM snapshot) "
        "ORDER BY im.ticker")]


def add_companies(conn, members):
    """Insert companies rows for members the SEC ticker file didn't give us
    (new listings), using the CIK from the S&P table. Skips CIKs already
    present under another ticker -- that's a second share class."""
    added = 0
    for ticker, cik in members:
        if not cik:
            continue
        if conn.execute("SELECT 1 FROM companies WHERE cik = ? OR ticker = ?",
                        (cik, ticker)).fetchone():
            continue
        name = conn.execute("SELECT name FROM gics WHERE ticker = ?", (ticker,)).fetchone()
        conn.execute("INSERT INTO companies (cik, ticker, name) VALUES (?, ?, ?)",
                     (cik, ticker, name[0] if name else None))
        added += 1
    conn.commit()
    return added
