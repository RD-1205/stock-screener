# us-screener

**A US stock research site built straight from SEC filings — and the only free
screener that can tell you what a screen would have returned on any past date.**

1,136 companies · ten years of financials · prices back to the 1920s ·
live quotes every minute · 260 tests

---

## Why this exists

Every free screener rebuilds history from *today's* numbers. Ask one which
stocks had ROE above 20% in March 2019 and it answers with figures that were
restated years later, and with companies that hadn't even listed yet. Its
backtests look better than reality ever was.

This one keeps the **filing date on every single datapoint**. Run any screen
`--as-of 2019-03-31` and you get exactly what an investor could have known that
day: only filings already on file, the closing price that day, and only
companies that existed. Restatements land where they actually happened.

That can't be bolted onto a pipeline that overwrites old values — it has to be
there from the first row. Here it is.

```bash
python -m screener.cli screen "roe > 20 and pe < 15" --as-of 2019-03-31
```

---

## What's in it

### The screener
- **Plain-English queries** — `roe > 20 and pe < 15 and market_cap > 10b`,
  with `k / m / b / t` suffixes and a field picker
- **Time travel** — pick any past date and replay the screen honestly
- **Ready-made screens and lists** for the usual questions, plus CSV export

### Company pages, in five tabs
| Tab | What you get |
|---|---|
| **Overview** | Price chart (1D to all-time), key stats, live price that refreshes every minute with the trade's time ("Market closed" outside NYSE hours and holidays), business profile and leadership, analyst consensus at a glance, the latest earnings result, a timeline of big moves with the news behind them, company news |
| **Financials** | One table with switchable views — **Key stats, Income, Balance sheet, Cash flow, Ratios** — annual or quarterly, growth under every figure, and revenue that **breaks down by product and by region** straight from the 10-K |
| **Earnings** | The latest result and the next report date, EPS and revenue against estimates, the market's reaction, the 8-K press release, news about the result, and every past report linked to that quarter in Financials |
| **Shareholding** | Institutions, funds and insiders, with the top holders and how their stakes changed |
| **Analysis** | Every analyst firm's latest call and price target, upgrades and downgrades, and a price-target scale showing where each firm sits against today's price |

### The home page
- **Market mood** gauge in the top corner, built from our own price data
- **Your three markets** — pick any indexes or stocks for the top cards
- **Market heatmap** for the S&P 500, Nasdaq-100 and Dow 30
- **Movers** — gainers, losers, most active and most traded by dollar volume
- **Earnings today** — who reported, beat or missed, each linked to its Earnings tab
- **Market news** carousel with pictures
- A live **ticker tape** that follows your watchlist

### Keeps itself current
A daily refresh pulls new prices, checks the SEC for new 10-Ks and 10-Qs,
re-reads only the companies that filed, and recomputes every ratio. It also
saves every earnings report's estimate and actual as it comes out: past
revenue consensus isn't published free anywhere, so the record builds up here. The footer
always says how fresh the data is.

---

## The hard part (why "free SEC data" isn't easy)

XBRL standardizes the *format* of filings, not the *meaning*. Three traps
return numbers that look right and aren't:

1. **Every company names revenue differently.** Apple, Ford and a 2013 10-K
   use three different tags for the same line. Screen on one and half the
   market quietly drops out. [`screener/concepts.py`](screener/concepts.py)
   maps them all to one canonical set.
2. **Nobody files a Q4.** Companies file three 10-Qs and a 10-K, so the fourth
   quarter has to be derived — "sum the last four quarters" is about 7% off.
3. **Cash flow is year-to-date.** A 10-Q's cash flow covers 6 or 9 months;
   real quarters come from differencing.

On top of that: restatements (every version is kept and resolved by filing
date), stock splits, fiscal years that end in September, banks with no cost
of revenue, and companies with negative equity — all covered by tests built on
synthetic filings that reproduce each quirk.

---

## Run it

**30-second demo** — no SEC account, no API keys, no network:

```bash
pip install -r requirements.txt
python -m screener.cli --db demo.db demo      # seeds synthetic companies
python -m screener.cli --db demo.db serve     # http://127.0.0.1:8000
```

**Real data:**

```bash
pip install -r requirements.txt yfinance
export SEC_USER_AGENT="Your Name your-email@example.com"   # the SEC requires a contact

python -m screener.cli init
python -m screener.cli tickers                       # every SEC-registered ticker
python -m screener.cli ingest --limit 50             # XBRL filings
python -m screener.cli prices --provider yfinance --limit 50
python -m screener.cli normalize                     # tags -> canonical metrics
python -m screener.cli snapshot                      # ratios
python -m screener.cli history --since 2018-01-01    # point-in-time vintages
python -m screener.cli serve
```

Optional: set `FINNHUB_API_KEY` (free at finnhub.io) for live quotes, news and
analyst consensus. Without it the site still works on closing prices.

Other commands: `segments` (revenue breakdowns), `splits`, `profiles`,
`indexes`, `sentiment`, `refresh` (the whole daily update in one go),
`screen`, `company`.

### Tests

```bash
for t in tests/test_*.py; do python "$t"; done
```

250+ tests across the pipeline, the screener, every page and the APIs. No
network needed.

---

## How it's built

```
SEC EDGAR XBRL ─┐
                ├─► facts ─► fundamentals ─► ratios ─┬─► snapshot          (today)
Prices ─────────┘  (every    (canonical               └─► snapshot_history  (every past date)
                    version)  metrics)                              │
                                          FastAPI + Jinja + HTMX ◄──┘
```

- **Pipeline:** pure Python standard library — no dependency can break the
  nightly ingest
- **Database:** SQLite
- **Web:** FastAPI, server-rendered Jinja templates, HTMX for interactivity.
  No build step, no framework, a strict Content-Security-Policy
- **JSON API** under `/api` runs through the same code as the pages

```
screener/     data pipeline: SEC client, ingest, normalization, ratios,
              point-in-time vintages, screen query parser, revenue segments
web/          FastAPI app: routes, templates, static CSS/JS
tests/        synthetic filings + tests for every layer
scripts/      daily refresh jobs
docs/         design notes and roadmap
```

---

## Data sources

| Data | Source | Terms |
|---|---|---|
| Financials, filings, revenue segments | SEC EDGAR | Public domain |
| Quotes, news, analyst consensus | Finnhub | Free tier: personal use |
| Price history, analyst targets, ownership | Yahoo Finance via `yfinance` | Personal use |

Not investment advice. Figures are parsed automatically and can be wrong —
check the original filing before acting on anything.

## License

MIT for the code. SEC data is public domain; other providers' data is subject
to their own terms.
