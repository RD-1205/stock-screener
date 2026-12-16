"""
Per-period statement and ratio tables for the company page.

Everything here reads `fundamentals`, which already holds one row per
(metric, period_end, period_type). The job is to pivot that into the shape a
reader wants: metrics down the side, periods across the top, with growth.

Two conventions worth stating once:

  Annual  -> YoY against the previous fiscal year.
  Quarter -> YoY against the SAME quarter a year earlier, not the previous
             quarter. Most businesses are seasonal, so sequential quarterly
             growth mostly measures the calendar. QoQ is still computed and
             shown as a secondary column, because for some businesses it's the
             number that matters.
"""

from datetime import date

from . import demo

# Income statement / cash flow, in reading order.
FLOW_ROWS = [
    ("revenue", "Revenue", "money"),
    ("cost_of_revenue", "Cost of revenue", "money"),
    ("gross_profit", "Gross profit", "money"),
    ("operating_income", "Operating income", "money"),
    ("net_income", "Net income", "money"),
    ("eps_diluted", "EPS (diluted)", "num"),
    ("operating_cash_flow", "Operating cash flow", "money"),
    ("capex", "Capex", "money"),
]

# Balance sheet items are instants, so they never carry a period_type of FY/Q.
STOCK_ROWS = [
    ("total_assets", "Total assets", "money"),
    ("total_equity", "Total equity", "money"),
    ("total_liabilities", "Total liabilities", "money"),
    ("cash", "Cash", "money"),
    ("long_term_debt", "Long-term debt", "money"),
]

RATIO_ROWS = [
    ("gross_margin", "Gross margin", "pct"),
    ("operating_margin", "Operating margin", "pct"),
    ("net_margin", "Net margin", "pct"),
    ("roe", "ROE", "pct"),
    ("roa", "ROA", "pct"),
    ("roce", "ROCE", "pct"),
    ("debt_to_equity", "Debt / equity", "num"),
    ("current_ratio", "Current ratio", "num"),
    ("asset_turnover", "Asset turnover", "num"),
]


def _pct_change(curr, prev):
    """Growth, or None when it would be meaningless.

    A sign change makes percentage growth nonsense -- going from -$1M to +$2M
    is not '300% growth', it's a turnaround. Returning None keeps the cell
    honest rather than printing a number nobody can interpret.
    """
    if curr is None or prev is None or prev == 0:
        return None
    if prev < 0:
        return None
    return (curr / prev - 1.0) * 100.0


def _series(conn, cik, metric, period_type):
    rows = conn.execute(
        "SELECT period_end, val FROM fundamentals "
        "WHERE cik=? AND metric=? AND period_type=? ORDER BY period_end DESC",
        (cik, metric, period_type),
    ).fetchall()
    return {r["period_end"]: r["val"] for r in rows}


def periods(conn, cik, period_type, limit=10):
    rows = conn.execute(
        "SELECT DISTINCT period_end FROM fundamentals "
        "WHERE cik=? AND period_type=? ORDER BY period_end DESC LIMIT ?",
        (cik, period_type, limit),
    ).fetchall()
    return [r[0] for r in rows][::-1]          # oldest -> newest for display


def fiscal_quarter_label(period_end, fiscal_year_end=None):
    """'2025-12-27' -> 'Q1 2026' for a company whose fiscal year ends in Sep.

    Calendar quarters (Jan-Mar = Q1, ...) are wrong for a large share of real
    filers -- Apple's fiscal year ends in September, Microsoft's in June,
    Nvidia's and Walmart's in January. `companies.fiscal_year_end` ('MMDD',
    from the SEC submissions API) is exactly the input needed to get this
    right instead of guessing from the calendar.

    period_end is used for the quarter's END, not its start, which is what
    both XBRL and everyday usage mean by e.g. "Q1 2026": the three months
    ending in that quarter, named for the fiscal year they fall in.
    """
    year, month = int(period_end[:4]), int(period_end[5:7])
    fy_end_month = int(fiscal_year_end[:2]) if fiscal_year_end else 12
    fy_start_month = (fy_end_month % 12) + 1

    fiscal_year = year + 1 if month > fy_end_month else year
    quarter = ((month - fy_start_month) % 12) // 3 + 1
    return f"Q{quarter} {fiscal_year}"


def _newest_first(cols, labels, rows):
    """Flip every table to newest-period-first (leftmost), matching how
    financial statements are conventionally read.

    Growth (yoy/qoq) has to be computed chronologically -- vals[i-1] means
    "the prior period" -- so the calculation above runs oldest-to-newest and
    this reverses everything together only at the very end, keeping each
    row's vals/yoy/qoq aligned with the now-reversed period columns.
    """
    for row in rows:
        row["vals"] = row["vals"][::-1]
        row["yoy"] = row["yoy"][::-1]
        row["qoq"] = row["qoq"][::-1]
    return cols[::-1], labels[::-1], rows


def _nearest_instant(conn, cik, on_or_before):
    """Balance-sheet value closest to a flow period's end date.

    Instants and durations don't share period keys, so a naive join drops the
    balance sheet entirely. Matching on date is what lets ROE and D/E appear
    in a table whose columns are fiscal years.
    """
    return conn.execute(
        "SELECT metric, val FROM fundamentals WHERE cik=? AND period_type='INSTANT' "
        "AND period_end <= ? AND period_end >= date(?, '-120 days') "
        "ORDER BY period_end DESC",
        (cik, on_or_before, on_or_before),
    ).fetchall()


def instants_at(conn, cik, period_end):
    out = {}
    for r in _nearest_instant(conn, cik, period_end):
        out.setdefault(r["metric"], r["val"])
    return out


def statement(conn, cik, period_type="FY", limit=10, fiscal_year_end=None):
    """Metrics x periods, with YoY (and QoQ for quarters)."""
    cols = periods(conn, cik, period_type, limit)
    if not cols:
        return {"periods": [], "rows": []}

    series = {m: _series(conn, cik, m, period_type) for m, _, _ in FLOW_ROWS}
    step = 4 if period_type == "Q" else 1        # same quarter last year

    rows = []
    for metric, label, kind in FLOW_ROWS:
        vals = [series[metric].get(p) for p in cols]
        if all(v is None for v in vals):
            continue

        yoy, qoq = [], []
        for i, p in enumerate(cols):
            yoy.append(_pct_change(vals[i], vals[i - step]) if i >= step else None)
            qoq.append(_pct_change(vals[i], vals[i - 1]) if i >= 1 else None)

        rows.append({"metric": metric, "label": label, "kind": kind,
                     "vals": vals, "yoy": yoy, "qoq": qoq})

    if period_type == "Q":
        labels = [fiscal_quarter_label(p, fiscal_year_end) for p in cols]
    else:
        labels = [p[:4] for p in cols]
    cols, labels, rows = _newest_first(cols, labels, rows)

    return {"periods": cols, "period_labels": labels, "rows": rows,
            "period_type": period_type}


def balance_sheet(conn, cik, limit=10):
    """Instants, one column per year-end."""
    all_dates = [r[0] for r in conn.execute(
        "SELECT DISTINCT period_end FROM fundamentals "
        "WHERE cik=? AND period_type='INSTANT' ORDER BY period_end DESC", (cik,))]
    # One per calendar year, the latest in each.
    by_year, cols = {}, []
    for d in all_dates:
        by_year.setdefault(d[:4], d)
    cols = [by_year[y] for y in sorted(by_year)][-limit:]
    if not cols:
        return {"periods": [], "rows": []}

    series = {m: _series(conn, cik, m, "INSTANT") for m, _, _ in STOCK_ROWS}
    rows = []
    for metric, label, kind in STOCK_ROWS:
        vals = [series[metric].get(p) for p in cols]
        if all(v is None for v in vals):
            continue
        yoy = [_pct_change(vals[i], vals[i - 1]) if i else None
               for i in range(len(cols))]
        rows.append({"metric": metric, "label": label, "kind": kind,
                     "vals": vals, "yoy": yoy, "qoq": [None] * len(cols)})
    cols, labels, rows = _newest_first(cols, [p[:4] for p in cols], rows)
    return {"periods": cols, "period_labels": labels,
            "rows": rows, "period_type": "INSTANT"}


def ratios(conn, cik, limit=10):
    """Ratio history: one column per fiscal year.

    Computed per period from that period's own inputs, not from today's
    snapshot -- otherwise every year would show the same number.
    """
    cols = periods(conn, cik, "FY", limit)
    if not cols:
        return {"periods": [], "rows": []}

    flows = {m: _series(conn, cik, m, "FY")
             for m in ("revenue", "gross_profit", "cost_of_revenue",
                       "operating_income", "net_income")}

    computed = {name: [] for name, _, _ in RATIO_ROWS}
    for p in cols:
        inst = instants_at(conn, cik, p)
        rev = flows["revenue"].get(p)
        gp = flows["gross_profit"].get(p)
        cogs = flows["cost_of_revenue"].get(p)
        if gp is None and rev is not None and cogs is not None:
            gp = rev - cogs
        oi = flows["operating_income"].get(p)
        ni = flows["net_income"].get(p)

        assets = inst.get("total_assets")
        equity = inst.get("total_equity")
        cur_l = inst.get("current_liabilities")
        cur_a = inst.get("current_assets")
        debt = (inst.get("short_term_debt") or 0) + (inst.get("long_term_debt") or 0) \
            if (inst.get("short_term_debt") is not None
                or inst.get("long_term_debt") is not None) else None

        def div(a, b, scale=1.0):
            if a is None or not b or b <= 0:
                return None
            return a / b * scale

        # Capital employed = total assets less current liabilities. ROCE is the
        # return on what the business actually has tied up, which is why it's
        # the ratio operators use where ROE flatters leveraged balance sheets.
        capital_employed = None
        if assets is not None and cur_l is not None:
            capital_employed = assets - cur_l

        vals = {
            "gross_margin": div(gp, rev, 100),
            "operating_margin": div(oi, rev, 100),
            "net_margin": div(ni, rev, 100),
            "roe": div(ni, equity, 100),
            "roa": div(ni, assets, 100),
            "roce": div(oi, capital_employed, 100),
            "debt_to_equity": div(debt, equity),
            "current_ratio": div(cur_a, cur_l),
            "asset_turnover": div(rev, assets),
        }
        for k, v in vals.items():
            computed[k].append(v)

    rows = []
    for name, label, kind in RATIO_ROWS:
        vals = computed[name]
        if all(v is None for v in vals):
            continue
        rows.append({"metric": name, "label": label, "kind": kind,
                     "vals": vals,
                     "yoy": [None] * len(cols), "qoq": [None] * len(cols)})
    cols, labels, rows = _newest_first(cols, [p[:4] for p in cols], rows)
    return {"periods": cols, "period_labels": labels,
            "rows": rows, "period_type": "FY"}


def peers(conn, cik, limit=8):
    """Same industry, closest by size.

    Industry comes from the SIC description on the filing. Crude compared to
    a real classification, but it's free, it's on every filer, and 'nearest
    market cap in the same SIC' is a defensible peer set.
    """
    size = demo.SIZE_COLUMN
    me = conn.execute(
        f"SELECT ticker, sic_description, {size} FROM snapshot WHERE cik=?",
        (cik,)).fetchone()
    if not me or not me["sic_description"]:
        return []
    # In the public demo there are no price metrics: peers are sized by revenue.
    cols = ("ticker, name, revenue_ttm, roe, net_margin, revenue_cagr_3y" if demo.PUBLIC_DEMO else
            "ticker, name, market_cap, pe, pb, roe, net_margin, revenue_cagr_3y")
    return conn.execute(
        f"SELECT {cols} "
        f"FROM snapshot WHERE sic_description = ? AND cik != ? AND ticker IS NOT NULL "
        f"ORDER BY ABS(COALESCE({size},0) - ?) LIMIT ?",
        (me["sic_description"], cik, me[size] or 0, limit),
    ).fetchall()


# ------------------------------------------------- one table, several views
#
# The company page shows every statement in ONE table whose columns are the
# same fiscal years (or quarters) throughout; a switch picks which rows are
# showing. Balance-sheet items are read at each column's period end, so the
# 2026 column holds the 2026 balance sheet next to the 2026 income statement.

VIEWS = [
    ("key", "Key stats"),
    ("income", "Income"),
    ("balance", "Balance sheet"),
    ("cash", "Cash flow"),
    ("ratios", "Ratios"),
]

# (metric, label, kind, show growth?) per view, in reading order.
VIEW_ROWS = {
    "key": [
        ("revenue", "Revenue", "money", True),
        ("net_income", "Net income", "money", True),
        ("eps_diluted", "EPS (diluted)", "num", True),
        ("free_cash_flow", "Free cash flow", "money", True),
        ("operating_margin", "Operating margin", "pct", False),
        ("net_margin", "Net margin", "pct", False),
        ("roe", "ROE", "pct", False),
        ("debt_to_equity", "Debt / equity", "num", False),
        ("cash", "Cash", "money", True),
        ("shares_diluted", "Shares (diluted)", "count", True),
    ],
    "income": [
        ("revenue", "Revenue", "money", True),
        ("cost_of_revenue", "Cost of revenue", "money", True),
        ("gross_profit", "Gross profit", "money", True),
        ("operating_income", "Operating income", "money", True),
        ("interest_expense", "Interest expense", "money", True),
        ("pretax_income", "Pre-tax income", "money", True),
        ("tax_expense", "Income tax", "money", True),
        ("net_income", "Net income", "money", True),
        ("eps_basic", "EPS (basic)", "num", True),
        ("eps_diluted", "EPS (diluted)", "num", True),
        ("shares_diluted", "Shares (diluted)", "count", True),
    ],
    "balance": [
        ("cash", "Cash", "money", True),
        ("short_term_investments", "Short-term investments", "money", True),
        ("receivables", "Receivables", "money", True),
        ("inventory", "Inventory", "money", True),
        ("current_assets", "Current assets", "money", True),
        ("total_assets", "Total assets", "money", True),
        ("current_liabilities", "Current liabilities", "money", True),
        ("short_term_debt", "Short-term debt", "money", True),
        ("long_term_debt", "Long-term debt", "money", True),
        ("total_liabilities", "Total liabilities", "money", True),
        ("total_equity", "Total equity", "money", True),
        ("shares_outstanding", "Shares outstanding", "count", True),
    ],
    "cash": [
        ("operating_cash_flow", "Operating cash flow", "money", True),
        ("capex", "Capital expenditure", "money", True),
        ("free_cash_flow", "Free cash flow", "money", True),
        ("depreciation_amortization", "Depreciation & amortization", "money", True),
        ("buybacks", "Share buybacks", "money", True),
        ("dividends_paid", "Dividends paid", "money", True),
    ],
    "ratios": [
        ("gross_margin", "Gross margin", "pct", False),
        ("operating_margin", "Operating margin", "pct", False),
        ("net_margin", "Net margin", "pct", False),
        ("fcf_margin", "FCF margin", "pct", False),
        ("roe", "ROE", "pct", False),
        ("roa", "ROA", "pct", False),
        ("roce", "ROCE", "pct", False),
        ("tax_rate", "Effective tax rate", "pct", False),
        ("interest_coverage", "Interest coverage", "num", False),
        ("debt_to_equity", "Debt / equity", "num", False),
        ("current_ratio", "Current ratio", "num", False),
        ("asset_turnover", "Asset turnover", "num", False),
    ],
}

_FLOWS = ("revenue", "cost_of_revenue", "gross_profit", "operating_income", "interest_expense",
          "pretax_income", "tax_expense", "net_income", "eps_basic", "eps_diluted",
          "shares_diluted", "operating_cash_flow", "capex", "depreciation_amortization",
          "buybacks", "dividends_paid")
_INSTANTS = ("cash", "short_term_investments", "receivables", "inventory", "current_assets",
             "total_assets", "current_liabilities", "short_term_debt", "long_term_debt",
             "total_liabilities", "total_equity", "shares_outstanding")
# One quarter's profit over a whole balance sheet reads as a quarter of the
# real return, so these stay annual-only.
_ANNUAL_ONLY = ("roe", "roa", "roce", "asset_turnover")


def _ratio(a, b, scale=1.0):
    if a is None or b is None or b <= 0:
        return None
    return a / b * scale


def _column(flows, inst, p, quarterly):
    """Every figure for one period column: reported, derived, and ratios."""
    v = {m: flows[m].get(p) for m in _FLOWS}
    v.update({m: inst.get(m) for m in _INSTANTS})
    if v["gross_profit"] is None and v["revenue"] is not None and v["cost_of_revenue"] is not None:
        v["gross_profit"] = v["revenue"] - v["cost_of_revenue"]
    v["free_cash_flow"] = (v["operating_cash_flow"] - v["capex"]
                           if v["operating_cash_flow"] is not None and v["capex"] is not None
                           else None)
    debt = None
    if v["short_term_debt"] is not None or v["long_term_debt"] is not None:
        debt = (v["short_term_debt"] or 0) + (v["long_term_debt"] or 0)
    employed = (v["total_assets"] - v["current_liabilities"]
                if v["total_assets"] is not None and v["current_liabilities"] is not None else None)
    rev = v["revenue"]
    v.update({
        "gross_margin": _ratio(v["gross_profit"], rev, 100),
        "operating_margin": _ratio(v["operating_income"], rev, 100),
        "net_margin": _ratio(v["net_income"], rev, 100),
        "fcf_margin": _ratio(v["free_cash_flow"], rev, 100),
        "roe": _ratio(v["net_income"], v["total_equity"], 100),
        "roa": _ratio(v["net_income"], v["total_assets"], 100),
        "roce": _ratio(v["operating_income"], employed, 100),
        "tax_rate": _ratio(v["tax_expense"], v["pretax_income"], 100),
        "interest_coverage": _ratio(v["operating_income"], v["interest_expense"]),
        "debt_to_equity": _ratio(debt, v["total_equity"]),
        "current_ratio": _ratio(v["current_assets"], v["current_liabilities"]),
        "asset_turnover": _ratio(rev, v["total_assets"]),
    })
    if quarterly:
        for m in _ANNUAL_ONLY:
            v[m] = None
    return v


def financials(conn, cik, period_type="FY", limit=10, fiscal_year_end=None):
    """Every view's rows over one shared set of period columns.

    Returns {periods, period_labels, period_type, views: [(key, title)], rows};
    each row is shaped like statement()'s plus a `view` key. Columns run
    newest first. Growth is year on year -- for quarters, against the same
    quarter a year earlier -- in `yoy`, period on period in `qoq`.
    """
    cols = periods(conn, cik, period_type, limit)
    if not cols:
        return {"periods": [], "period_labels": [], "period_type": period_type,
                "views": [], "rows": []}
    quarterly = period_type == "Q"
    flows = {m: _series(conn, cik, m, period_type) for m in _FLOWS}
    values = [_column(flows, instants_at(conn, cik, p), p, quarterly) for p in cols]

    step = 4 if quarterly else 1
    rows = []
    for view, _title in VIEWS:
        for metric, label, kind, grows in VIEW_ROWS[view]:
            vals = [v.get(metric) for v in values]
            if all(x is None for x in vals):
                continue
            none = [None] * len(cols)
            yoy = ([_pct_change(vals[i], vals[i - step]) if i >= step else None
                    for i in range(len(cols))] if grows else none)
            qoq = ([_pct_change(vals[i], vals[i - 1]) if i >= 1 else None
                    for i in range(len(cols))] if grows else list(none))
            rows.append({"view": view, "metric": metric, "label": label, "kind": kind,
                         "vals": vals, "yoy": yoy, "qoq": qoq})
    labels = ([fiscal_quarter_label(p, fiscal_year_end) for p in cols] if quarterly
              else [p[:4] for p in cols])
    cols, labels, rows = _newest_first(cols, labels, rows)
    present = {r["view"] for r in rows}
    return {"periods": cols, "period_labels": labels, "period_type": period_type,
            "views": [(k, t) for k, t in VIEWS if k in present], "rows": rows}
