"""The public-demo switch.

SCREENER_PUBLIC_DEMO=1 makes the site show only data that came from SEC
EDGAR (plus the Wikipedia index lists): no prices, quotes, charts, news,
logos, analyst or ownership data, and nothing derived from a price (market
cap, P/E, P/B, P/S, EV...). Yahoo and Finnhub free-tier data is licensed for
personal use, so a public deployment must not display it.

This is the one place the variable is read; web/security.py re-exports it
as `security.PUBLIC_DEMO` for the web layer, and the query engine and
browse module use it here to drop price-based metrics at the source.
"""

import os

PUBLIC_DEMO = os.environ.get("SCREENER_PUBLIC_DEMO", "").strip().lower() in ("1", "on", "true", "yes")

# snapshot / snapshot_history columns whose value depends on a price
PRICE_COLUMNS = frozenset({"price", "market_cap", "pe", "pb", "ps", "ev", "ev_to_ebit"})

# The column that stands in for "size" when ordering company lists
SIZE_COLUMN = "revenue_ttm" if PUBLIC_DEMO else "market_cap"

NOTE = ("Prices, charts and news are off in this public demo for data-licensing reasons.")
DEMO_URL = "https://rd-1205.github.io/portfolio/#screener-demo"
