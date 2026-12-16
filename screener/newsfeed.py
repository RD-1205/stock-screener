"""The News tab's feed: market headlines, company headlines and earnings
results in one stream, every row tagged with the companies and sectors it
is about.

Three sources, merged newest first:
  - Finnhub general market news. No tickers attached, so companies are
    found in the headline text with picker._mentions() -- the same
    deliberately conservative matcher the daily picker uses (a wrong tag is
    worse than a missing one).
  - Finnhub company news for the largest companies we cover (or for the one
    ticker / sector being filtered on). Filed under a ticker, so that tag is
    given, not guessed.
  - Earnings from Finnhub's calendar: reported results (EPS and revenue vs
    estimate) and upcoming report dates.

Same licensing rule as news.py: headline, source, time and link only.
"""

import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from . import browse, news, picker

COMPANY_FEEDS = 30          # largest covered companies whose own news is pulled
MAX_TAGS = 4
_tagger_cache = {}
TAGGER_TTL = 3600

# Release times for sorting earnings rows among headlines: before the open
# and after the close, in UTC (New York is UTC-5 in winter, -4 in summer;
# an hour off only nudges where the row sorts).
_HOUR_UTC = {"bmo": 12, "amc": 21, "dmh": 16}


# ------------------------------------------------------------------ tagging

_STATE_SUFFIX = re.compile(r"\s*/[A-Z]{2,3}/?\s*$")     # "PVH CORP. /DE/"
_KEEP_UPPER = {"inc", "corp", "co", "plc", "ltd", "llc", "lp", "nv", "sa", "ag", "se"}


def display_name(name):
    """SEC filer names are often all caps with a state-of-incorporation
    suffix ("PVH CORP. /DE/"); show them as a reader would write them.
    Mixed-case names (Wikipedia's, or a filer's own) are left alone."""
    if not name:
        return name
    name = _STATE_SUFFIX.sub("", name).strip()
    if name != name.upper():
        return name
    out = []
    for w in name.split():
        core = w.strip(".,").lower()
        if "&" in w or (len(core) <= 3 and core not in _KEEP_UPPER and core.isalpha()):
            out.append(w)                              # PVH, IBM, AT&T stay as written
        else:
            out.append(w.capitalize())
    return " ".join(out)


def tagger(conn):
    """Everything needed to tag a headline, built once an hour: covered
    companies by market cap with their display name and sector."""
    now = time.monotonic()
    hit = _tagger_cache.get("t")
    if hit and now - hit[0] < TAGGER_TTL:
        return hit[1]
    rows = conn.execute(
        "SELECT s.ticker, COALESCE(g.name, s.name) AS name, g.sector, c.sic, s.market_cap "
        "FROM snapshot s LEFT JOIN gics g ON g.ticker = s.ticker "
        "LEFT JOIN companies c ON c.cik = s.cik "
        "WHERE s.ticker IS NOT NULL ORDER BY s.market_cap DESC NULLS LAST").fetchall()
    companies, by_word = [], {}
    for rank, r in enumerate(rows):
        sector = r["sector"] or browse.sector_of(r["sic"])[0]
        c = {"ticker": r["ticker"], "name": r["name"], "display": display_name(r["name"]),
             "sector": sector, "cap": r["market_cap"] or 0, "rank": rank}
        companies.append(c)
        # Every way _mentions() can match starts with the name's first
        # significant word appearing in the headline (or the ticker written
        # as one), so index companies by that word.
        words = picker._sig_words(r["name"])
        if words:
            by_word.setdefault(words[0].lower(), []).append(c)
    t = {"companies": companies,
         "by_ticker": {c["ticker"]: c for c in companies},
         "by_word": by_word,
         "common": picker.common_first_words(conn)}
    _tagger_cache["t"] = (now, t)
    return t


_TICKER_IN_TEXT = re.compile(picker._TICKER_FORM + r"([A-Z][A-Z.\-]{0,5})\b")
_WORD = re.compile(r"[A-Za-z]+")


def tags_for(headline, t, given=()):
    """[{ticker, name, sector}] for a headline, given tickers first, then the
    largest companies the text names, at most MAX_TAGS.

    Matching itself is picker._mentions(); this only narrows which of ~1,000
    companies are worth asking about, so a 500-headline feed tags in well
    under a second instead of running every company's regexes on every line.
    """
    out, seen = [], set()
    candidates = {}
    # A ticker Finnhub filed the story under is only a candidate too: its
    # per-company feed includes loosely related stories ("Here's What Would
    # Make Me Sour on IBM Stock" filed under NVDA), so it must be named.
    for tk in given:
        c = t["by_ticker"].get(tk)
        if c:
            candidates[c["ticker"]] = c
    for w in {w.lower() for w in _WORD.findall(headline)}:
        for c in t["by_word"].get(w, ()):
            candidates[c["ticker"]] = c
    for tk in set(_TICKER_IN_TEXT.findall(headline)) | set(_UPPER_WORD.findall(headline)):
        c = t["by_ticker"].get(tk.replace(".", "-"))
        if c:
            candidates[c["ticker"]] = c
    for c in sorted(candidates.values(), key=lambda c: c["rank"]):   # biggest first
        if len(out) >= MAX_TAGS:
            break
        if c["ticker"] in seen:
            continue
        if (picker._mentions(c["ticker"], c["name"], [headline], t["common"])
                or _named_by_ticker(c, headline)
                or (c["ticker"] in given and _bare_ticker(c["ticker"], headline))):
            out.append(c)
            seen.add(c["ticker"])
    return out


_UPPER_WORD = re.compile(r"\b[A-Z]{2,5}\b")


def _bare_ticker(ticker, headline):
    """The ticker as a whole upper-case word ("NVDA Stock Faces..."). Only
    trusted when Finnhub filed the story under that same ticker: two
    independent signals agreeing, so an acronym collision can't tag it."""
    return re.search(r"\b" + re.escape(ticker) + r"\b", headline) is not None


def _named_by_ticker(c, headline):
    """A bare ticker counts only when it IS the company's name -- IBM, not
    CTO or LNG. _mentions() can't see these: the name is one short word."""
    words = picker._sig_words(c["name"])
    return (len(words) == 1 and words[0].upper() == c["ticker"]
            and re.search(r"\b" + re.escape(c["ticker"]) + r"\b", headline) is not None)


def _sectors(tags):
    return sorted({c["sector"] for c in tags if c.get("sector")})


# ------------------------------------------------------------------ earnings

def _money(v):
    if v is None:
        return None
    a = abs(v)
    for div, unit in ((1e12, "T"), (1e9, "B"), (1e6, "M")):
        if a >= div:
            return f"${v / div:,.2f}{unit}"
    return f"${v:,.0f}"


def _surprise(actual, est):
    if actual is None or est is None or est == 0:
        return None
    return (actual - est) / abs(est) * 100


def earnings_row(e, t):
    """An earnings calendar entry as a feed row, or None for a company we
    don't cover (it couldn't be linked or tagged)."""
    c = t["by_ticker"].get(e["symbol"])
    if not c:
        return None
    try:
        d = date.fromisoformat(e["date"])
    except (TypeError, ValueError):
        return None
    when = datetime(d.year, d.month, d.day, _HOUR_UTC.get(e["hour"], 14), tzinfo=timezone.utc)
    # Finnhub's quarter/year are the company's fiscal ones (PVH's Q3 2027
    # ends in October 2026), so say so rather than imply a calendar quarter.
    q = (f"fiscal Q{e['quarter']} {e['year']}" if e.get("quarter") and e.get("year")
         else "quarterly")
    row = {"kind": "earnings", "datetime": when, "url": f"/stocks/{c['ticker']}#earnings",
           "source": "Earnings", "tags": [c], "sectors": _sectors([c]),
           "reported": e["reported"], "company": c["display"], "ticker": c["ticker"]}
    if e["reported"]:
        eps_s = _surprise(e["eps"], e["eps_est"])
        rev_s = _surprise(e["rev"], e["rev_est"])
        row["beat"] = None if eps_s is None else eps_s >= 0
        row["headline"] = f"{c['display']} reported {q} results"
        parts = [f"EPS ${e['eps']:.2f}"
                 + (f" vs ${e['eps_est']:.2f} est ({eps_s:+.1f}%)" if eps_s is not None else "")]
        if e.get("rev") is not None:
            parts.append(f"revenue {_money(e['rev'])}"
                         + (f" vs {_money(e['rev_est'])} est ({rev_s:+.1f}%)" if rev_s is not None else ""))
        row["detail"] = " · ".join(parts)
    else:
        hour = {"bmo": "before the open", "amc": "after the close"}.get(e["hour"], "")
        row["beat"] = None
        row["headline"] = f"{c['display']} reports {q} results {hour}".rstrip()
        est = []
        if e.get("eps_est") is not None:
            est.append(f"EPS est ${e['eps_est']:.2f}")
        if e.get("rev_est") is not None:
            est.append(f"revenue est {_money(e['rev_est'])}")
        row["detail"] = " · ".join(est)
    return row


# ------------------------------------------------------------------ feed

def _headline_row(item, t, given=()):
    tags = tags_for(item["headline"], t, given)
    return {"kind": "news", "headline": item["headline"], "url": item["url"], "source_url": item.get("source_url"),
            "source": item["source"], "datetime": item["datetime"],
            "image": item.get("image"), "tags": tags, "sectors": _sectors(tags)}


def feed(conn, view="all", sector=None, ticker=None, limit=80, today=None):
    """Rows for the News tab, newest first.

    view: 'all' | 'earnings' (reported results) | 'upcoming' (report dates
    ahead, soonest first). sector / ticker narrow every view.
    """
    t = tagger(conn)
    today = today or date.today()
    ticker = (ticker or "").upper() or None

    rows = []
    if view in ("all", "earnings"):
        for e in news.earnings((today - timedelta(days=7)).isoformat(), today.isoformat()):
            if e["reported"]:
                r = earnings_row(e, t)
                if r:
                    rows.append(r)
    if view == "upcoming":
        for e in news.earnings(today.isoformat(), (today + timedelta(days=7)).isoformat()):
            if not e["reported"]:
                r = earnings_row(e, t)
                if r:
                    rows.append(r)

    if view == "all":
        for item in news.general(limit=100):
            rows.append(_headline_row(item, t))
        if ticker:
            symbols = [ticker]
        else:
            pool = t["companies"]
            if sector:
                pool = [c for c in pool if c["sector"] == sector]
            symbols = [c["ticker"] for c in pool[:COMPANY_FEEDS]]
        frm = (today - timedelta(days=3)).isoformat()
        with ThreadPoolExecutor(max_workers=8) as ex:
            results = list(ex.map(lambda s: news.company(s, frm, today.isoformat()), symbols))
        for sym, items in zip(symbols, results):
            for item in items[:15]:
                rows.append(_headline_row(item, t, given=[item.get("related") or sym]))

    if ticker:
        rows = [r for r in rows if any(c["ticker"] == ticker for c in r["tags"])]
    if sector:
        rows = [r for r in rows if sector in r["sectors"]]

    # The same story reaches us from several feeds; keep the most-tagged copy.
    best = {}
    for r in rows:
        key = r["url"] if r["kind"] == "earnings" else r["headline"].strip().lower()
        if key not in best or len(r["tags"]) > len(best[key]["tags"]):
            best[key] = r
    rows = list(best.values())
    epoch = datetime.min.replace(tzinfo=timezone.utc)
    rows.sort(key=lambda r: r["datetime"] or epoch, reverse=(view != "upcoming"))
    return rows[:limit]


def sector_options(conn):
    """The GICS sectors, for the filter chips. Companies outside the three
    indexes carry a finer SIC-based label as their tag, but eleven chips is
    the most a filter row can hold and stay readable."""
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT sector FROM gics WHERE sector IS NOT NULL ORDER BY sector")]
