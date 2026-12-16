"""Curated screens and lists, the results-table column sets, and running a
screen for the screener page, its HTMX partial, the CSV export and the API."""

import re

from screener import demo, screen


EXAMPLES = [
    ("Quality at a fair price", "roe > 15 and pe < 25 and debt_to_equity < 1"),
    ("Cheap and growing", "pe < 20 and revenue_growth > 10"),
    ("High margin compounders", "net_margin > 20 and revenue_growth > 12"),
    ("Deep value", "pb < 1.5 and pe < 12"),
    ("Cash generators", "fcf > 500m and market_cap > 2b"),
]


def slugify(label):
    return label.lower().replace(" ", "-").replace("/", "")


# Curated screens keyed by slug so /screens (gallery) and /screens/{slug}
# (indexable, pre-run page) share one source of truth -- see docs/SITEMAP.md,
# "curated screens live at /screens/{slug} precisely so there's a canonical
# indexable version" of what would otherwise be a noindexed ?q= URL.
SCREENS = {slugify(label): (label, query) for label, query in EXAMPLES}

# Curated "top 50 by metric" pages. Each is one ORDER BY against `snapshot`,
# and the SEO case for them is real -- "highest roe stocks" is a genuine
# search term with no good free answer. `positive` guards ratios where a
# negative value is either meaningless (P/E, P/B) or a negative-equity
# artifact (D/E) rather than a legitimate "lowest".
LISTS = {
    "highest-roe-stocks": {
        "title": "Highest ROE stocks", "column": "roe", "direction": "desc",
        "kind": "pct", "positive": False,
        "blurb": "Ranked by return on equity, trailing twelve months.",
    },
    "lowest-pe-stocks": {
        "title": "Lowest P/E stocks", "column": "pe", "direction": "asc",
        "kind": "num", "positive": True,
        "blurb": "Ranked by price-to-earnings, lowest first. Loss-making "
                 "companies (no meaningful P/E) are excluded, not shown as "
                 "cheapest.",
    },
    "highest-net-margin-stocks": {
        "title": "Highest net margin stocks", "column": "net_margin",
        "direction": "desc", "kind": "pct", "positive": False,
        "blurb": "Ranked by net income as a share of revenue.",
    },
    "highest-revenue-growth-stocks": {
        "title": "Highest revenue growth stocks", "column": "revenue_cagr_3y",
        "direction": "desc", "kind": "pct", "positive": False,
        "blurb": "Ranked by 3-year revenue CAGR.",
    },
    "lowest-debt-to-equity-stocks": {
        "title": "Lowest debt-to-equity stocks", "column": "debt_to_equity",
        "direction": "asc", "kind": "num", "positive": True,
        "blurb": "Ranked by debt-to-equity, lowest first.",
    },
    "largest-companies": {
        "title": "Largest companies by market cap", "column": "market_cap",
        "direction": "desc", "kind": "money", "positive": False,
        "blurb": "Ranked by market capitalization.",
    },
    "highest-fcf-stocks": {
        "title": "Highest free cash flow stocks", "column": "fcf_ttm",
        "direction": "desc", "kind": "money", "positive": False,
        "blurb": "Ranked by trailing twelve-month free cash flow.",
    },
    "lowest-pb-stocks": {
        "title": "Lowest P/B stocks", "column": "pb", "direction": "asc",
        "kind": "num", "positive": True,
        "blurb": "Ranked by price-to-book, lowest first.",
    },
}

TABLE_COLS = [
    ("ticker", "Ticker", "text"),
    ("name", "Company", "text"),
    ("market_cap", "Mkt cap", "money"),
    ("price", "Price", "usd"),
    ("pe", "P/E", "num"),
    ("pb", "P/B", "num"),
    ("roe", "ROE", "pct"),
    ("net_margin", "Net mgn", "pct"),
    ("debt_to_equity", "D/E", "num"),
    ("revenue_cagr_3y", "Rev CAGR", "pct"),
]

# Results-table views: the same matching companies, different columns --
# so the table stays narrow enough to read, and every metric is still one
# tab away. Sort keys are DSL aliases or snapshot columns screen.run accepts.
_T, _N = ("ticker", "Ticker", "text"), ("name", "Company", "text")
TABLE_VIEWS = {
    "overview": ("Overview", TABLE_COLS),
    "valuation": ("Valuation", [_T, _N, ("market_cap", "Mkt cap", "money"),
                                ("price", "Price", "usd"), ("pe", "P/E", "num"),
                                ("pb", "P/B", "num"), ("ps", "P/S", "num"),
                                ("ev", "EV", "money"), ("ev_to_ebit", "EV/EBIT", "num")]),
    "growth": ("Growth", [_T, _N, ("market_cap", "Mkt cap", "money"),
                          ("revenue_ttm", "Revenue", "money"),
                          ("revenue_cagr_3y", "Rev CAGR 3y", "pct"),
                          ("eps_ttm", "EPS", "usd"), ("eps_cagr_3y", "EPS CAGR 3y", "pct")]),
    "profitability": ("Profitability", [_T, _N, ("gross_margin", "Gross mgn", "pct"),
                                        ("operating_margin", "Op mgn", "pct"),
                                        ("net_margin", "Net mgn", "pct"), ("roe", "ROE", "pct"),
                                        ("roa", "ROA", "pct"), ("fcf_ttm", "FCF", "money")]),
    "balance": ("Balance sheet", [_T, _N, ("total_assets", "Assets", "money"),
                                  ("total_debt", "Debt", "money"), ("cash", "Cash", "money"),
                                  ("debt_to_equity", "D/E", "num"),
                                  ("current_ratio", "Current ratio", "num")]),
}

if demo.PUBLIC_DEMO:
    # Price-based screens, lists and columns go; fundamentals-only ones stay.
    def _priced(query):
        return any(n in demo.PRICE_COLUMNS or screen.COLUMNS.get(n) in demo.PRICE_COLUMNS
                   or n in ("mcap", "ev_ebit", "market_cap")
                   for n in re.findall(r"[a-zA-Z_]+", query))
    EXAMPLES = [(l, q) for l, q in EXAMPLES if not _priced(q)] + [
        ("Quality and low debt", "roe > 15 and debt_to_equity < 1 and net_margin > 10"),
        ("Profitable cash generators", "fcf > 500m and net_margin > 5"),
        ("Fast growers", "revenue_growth > 25 and gross_margin > 40"),
    ]
    SCREENS = {slugify(l): (l, q) for l, q in EXAMPLES}
    LISTS = {k: v for k, v in LISTS.items() if v["column"] not in demo.PRICE_COLUMNS}
    LISTS["largest-companies-by-revenue"] = {
        "title": "Largest companies by revenue", "column": "revenue_ttm", "direction": "desc",
        "kind": "money", "positive": False,
        "blurb": "Ranked by trailing twelve-month revenue from SEC filings."}
    TABLE_COLS = [("ticker", "Ticker", "text"), ("name", "Company", "text"),
                  ("revenue_ttm", "Revenue", "money"), ("roe", "ROE", "pct"),
                  ("net_margin", "Net mgn", "pct"), ("debt_to_equity", "D/E", "num"),
                  ("revenue_cagr_3y", "Rev CAGR", "pct")]
    TABLE_VIEWS = {
        "overview": ("Overview", TABLE_COLS),
        "growth": ("Growth", [c for c in TABLE_VIEWS["growth"][1] if c[0] != "market_cap"]),
        "profitability": TABLE_VIEWS["profitability"],
        "balance": TABLE_VIEWS["balance"],
    }

SELECT = ", ".join(c[0] for c in TABLE_COLS)
ALL_SELECT = ", ".join(dict.fromkeys(c[0] for _l, cols in TABLE_VIEWS.values() for c in cols))


def view_cols(view):
    return TABLE_VIEWS.get(view, TABLE_VIEWS["overview"])[1]


# Row caps. SQLite reads LIMIT -1 as "no limit", so every caller's number is
# clamped here: a results page or HTMX fragment never shows more than
# PAGE_MAX rows, and nothing (the CSV export included) more than EXPORT_MAX.
PAGE_MAX = 200
EXPORT_MAX = 5000


def clamp(limit, top):
    return max(1, min(int(limit), top))


def run_screen(conn, q, as_of, order, direction, limit, index="", sector=""):
    return screen.run(
        conn, q or "", order_by=order, desc=(direction == "desc"),
        limit=clamp(limit, EXPORT_MAX), select=ALL_SELECT, as_of=as_of or None,
        index=index or None, sector=sector or None,
    )


def results_ctx(conn, q, as_of, order, dir, limit, index, sector, view):
    """Everything the results table needs; shared by the page, the HTMX
    partial and the CSV export so the three can never disagree."""
    error, rows, matched = None, [], 0
    limit = clamp(limit, PAGE_MAX)
    try:
        rows = run_screen(conn, q, as_of, order, dir, limit, index, sector)
        matched = screen.count(conn, q or "", as_of or None, index or None, sector or None)
    except screen.QueryError as e:
        error = str(e)
    view = view if view in TABLE_VIEWS else "overview"
    return {"rows": rows, "error": error, "matched": matched, "q": q, "as_of": as_of,
            "order": order, "dir": dir, "limit": limit, "index": index, "sector": sector,
            "view": view, "cols": view_cols(view),
            "views": [(k, v[0]) for k, v in TABLE_VIEWS.items()]}


def screen_cards(conn):
    """Curated screens with live match counts -- shared by the screener
    page's "ready-made" section and the standalone /screens gallery. Two
    jobs: onboarding for people who don't know what to type, and (via
    /screens/{slug}) indexable landing pages. Live counts make them feel
    alive rather than static.
    """
    cards = []
    for slug, (label, query) in SCREENS.items():
        try:
            count = len(screen.run(conn, query, limit=500, select="ticker"))
        except Exception:                               # noqa: BLE001
            count = None
        cards.append({"label": label, "query": query, "count": count, "slug": slug})
    return cards
