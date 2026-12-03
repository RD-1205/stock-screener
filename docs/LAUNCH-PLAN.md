# Launch plan — from local app to a public website

Written 2026-12-01. Builds on `PRODUCT-PLAN.md` (positioning, tiers, legal
§2.6) — this document is the concrete "what has to change before strangers
can use it" list, plus the design for accounts, new asset classes and paper
trading.

Order of the sections is the order of the work: **nothing in §4–§6 should be
built on the current single-machine setup**, and **nothing should go public
before §1 is settled**, because it decides what the site may legally show.

---

## 0. Where we are today

Works well, locally:

- SEC fundamentals for ~1,150 companies, point-in-time vintages, screener DSL.
- Daily prices (10.5M rows), index pages, heatmaps, movers, news, company
  pages with analysts / earnings / timeline / shareholding.
- Nightly refresh + daily status commit via Windows Task Scheduler.
- 227 tests.

Not ready for the internet:

| Area | Today | Problem in public |
|---|---|---|
| Data rights | Yahoo (yfinance), Finnhub free key, hotlinked logos / thumbnails | Personal-use licences; see §1 |
| Database | 2 GB+ SQLite file inside OneDrive | One writer, no backups, sync conflicts |
| Jobs | Refresh runs **inside the web process** at startup + Windows task | Every web worker would run it; tied to this laptop |
| State | In-memory caches (panels, logo map, quotes, image-signing key) | Lost on restart, not shared between workers |
| Exposure | Every `/api/*` route open, no rate limits, OpenAPI docs public | Scraping, quota burn — §2 |
| Identity | None | No accounts, watchlists, saved screens |

---

## 1. Data licensing — the first decision, because it sets the budget

Rule of thumb from every vendor checked: **free tiers are personal-use only;
showing data to the public ("display rights") is a paid commercial licence.**

| Data | Source now | Public OK? | What to do |
|---|---|---|---|
| Fundamentals (XBRL), filings, 8-K items, 13F, N-PORT | SEC EDGAR | **Yes** — public domain | Keep. This is the moat. Set `SEC_USER_AGENT` to a project contact address, not a personal one. |
| Index membership | Wikipedia | Yes, CC BY-SA | Add attribution on the index pages. |
| Daily prices, intraday bars, index levels | Yahoo via yfinance | **No** — Yahoo's terms; yfinance itself says personal/research use | Replace with a licensed vendor before launch. |
| News headlines, earnings calendar, analyst trends, logos | Finnhub free key | **No** — free plan is "Personal Use" | Paid Finnhub plan with display rights, or a different vendor. |
| Price targets, EPS history, holders, profiles | Yahoo via yfinance | **No** | Same vendor as prices, or derive: EPS actuals from SEC, holders from 13F (SEC, free). |
| News thumbnails | Publishers' og:image, proxied | Grey area (copyright) | Show headline + source only until a news licence covers images, or keep link-preview style with a takedown process. |
| Company logos | Finnhub CDN, cached | Grey area (trademarks are usually fine for identification; the *files* come under Finnhub's terms) | Covered by the paid vendor's licence, or switch to a logo service with commercial terms. |

**Vendors to price out** (all quoted from third-party summaries — verify on
the vendors' own pages before committing):

- *Massive (formerly Polygon.io)* — stocks, options, indices, forex, crypto.
  Display rights only on the Business tier (reported ≈ $2,499/mo).
- *marketdata.app* — stocks, ETFs, options; a "Commercial" plan with a
  business-wide display licence (reported ≈ $333/mo ramping to $999/mo).
- *Finnhub* — paid tiers; redistribution through an Enterprise agreement.
- Databento, Tiingo, Intrinio, EODHD — not yet checked for display terms.

**Cheaper ways to launch while the budget is small:**

1. **SEC-only public beta.** Fundamentals, screener, vintages, filings, 13F
   holders, insider data — all free to show. Prices only as *end-of-day,
   licensed* from the cheapest vendor whose display terms allow it.
2. **Accounts-only for licensed data.** Some vendors price "display to
   logged-in users" lower than public display — ask.
3. **Delayed, not real-time.** Real-time US quotes also carry exchange
   (UTP/CTA/OPRA) fees per user; 15-minute delayed data usually does not.
   Everything in this plan assumes delayed or end-of-day.

> Decision needed (D1): monthly data budget, and whether launch v1 is the
> SEC-only beta or the full site with a commercial data licence.

---

## 2. Encapsulation — what is exposed today and how to close it

Found by auditing the routes in `web/app.py` (2026-12-01):

| # | Exposure | Risk | Fix |
|---|---|---|---|
| E1 | `/api/quote?symbols=` forwards up to 40 arbitrary symbols to Finnhub per call | Anyone can burn the API quota / get the key rate-limited | Only allow covered tickers; serve from a shared cache; rate-limit per IP |
| E2 | `/api/chart/{t}`, `/api/company/{t}`, `/api/screen` open, unthrottled | Whole price history scrapeable — a licence breach once prices are licensed | Rate limits; cap history length for anonymous users; API keys for programmatic use |
| E3 | `/results.csv` returns up to 5,000 rows to anyone | Bulk export of licensed data | Accounts only; fundamentals-only columns for free tier; daily quota |
| E4 | `/api/docs`, `/api/openapi.json` public | Maps every endpoint for scrapers | Disable in production, or publish only the intended public API |
| E5 | `/api/refresh` shows step names, timings, error messages; `/healthz` shows counts | Internal details, error text can leak paths | `/healthz` → `{"ok": true}` only; refresh status behind an admin login |
| E6 | Startup refresh runs in the web process | Each worker re-runs ingest; a crash in ingest affects the site | Separate worker process / scheduled job (§3) |
| E7 | Secrets in `.env` on the laptop; personal email as SEC user agent | Key sprawl | Host's secret store; project contact email; rotate the Finnhub and EODHD keys (both were pasted into chat before) |
| E8 | htmx loaded from unpkg CDN without integrity hash | Supply-chain risk; also a slow third-party request | Self-host `htmx.min.js` |
| E9 | No security headers | Clickjacking, mixed content, XSS blast radius | CSP, HSTS, X-Frame-Options/frame-ancestors, Referrer-Policy, Permissions-Policy |
| E10 | No CSRF protection (nothing posts yet) | Required the moment accounts add forms | Per-session CSRF token on every POST, SameSite=Lax cookies |
| E11 | Image-signing key random per process | Signed thumbnail URLs break across workers/restarts | `SCREENER_IMG_KEY` from secrets |
| E12 | `/logo/{t}` and `/news-img` fetch from the internet on a cache miss | Slow-loris style amplification | Pre-warm in the worker; web only serves files; per-IP limits |
| E13 | No request logging / error tracking | Blind in production | Structured access logs, Sentry (or similar), uptime monitor |

**Progress (2026-12-01, `web/security.py`):** done — E1 (quotes only for
covered tickers), E2/E3/E12 (per-client rate limits: API 60/min, CSV 10 per
10 min, pages 300/min, media 1,500/min; per process until Redis), E4 (docs
off in production), E5 (bare `/healthz`, trimmed refresh status in
production), E6 (auto-refresh off by default in production), E9 (CSP with a
per-request nonce and no inline script, nosniff, frame denial, referrer and
permissions policies, COOP, HSTS in production), E11 (production warns at
start without `SCREENER_IMG_KEY`). Also: versioned static files cached for a
year. E8 done too: htmx 1.9.12 is served from `web/static/js/vendor/`
(checked identical on unpkg and jsDelivr), so the CSP allows scripts from
our own origin only. Open — E7 (rotate keys, project contact email: yours
to do), E10 (CSRF, with the first POST form), E13 (logging and
error tracking).

Already fine: the screener DSL allowlists fields and binds values (no SQL
injection); `ORDER BY` columns are allowlisted; company panels only run for
covered tickers; Jinja auto-escapes; the image proxy only serves signed URLs.

**Code organisation** (encapsulation in the engineering sense): `web/app.py`
is ~1,450 lines holding routes, formatters, caches and data prep. Before
adding accounts, split it into routers (`web/routes/{pages,stocks,markets,
news,api,auth,me}.py`), a `web/deps.py` for the DB session / current user,
and move caches behind one interface (Redis later, in-memory locally).

*Done 2026-12-01:* `web/app.py` is now ~160 lines of wiring (app, startup,
middleware, static files, error pages). Routes are in `web/routes/`
(`media, home, news, markets, screener, stocks, api, site`; `site` is
included last for the `/{slug}` catch-all). Shared code is in `web/core.py`
(paths, .env, templates, DB connection), `formatting.py`, `sitewide.py`
(nav, logos, tape, freshness), `catalog.py` (screens, lists, columns),
`charts.py` and `blocks.py`. Same 39 routes, same behaviour. Still to come
with accounts: `auth`/`me` routers, `web/deps.py`, the cache interface.

---

## 3. Production architecture

Recommended first deployment — one small cloud VM, Docker Compose, boring:

```
Cloudflare (DNS, TLS, CDN for /static, WAF + rate limits, bot fight)
        │
   Caddy (reverse proxy, HTTPS to origin)
        │
   web  ── FastAPI/uvicorn, 2–4 workers, read-mostly
   worker ─ scheduled jobs: prices, filings, snapshot, logos, news images, alerts, paper-trade fills
   Postgres ─ managed, or in the compose stack with nightly dumps to object storage
   Redis ─ shared cache, rate-limit counters, sessions, job locks
```

Steps:

1. **Postgres migration.** The schema is already Postgres-portable by
   design. Add Alembic migrations; port the few SQLite-isms (`INSERT OR
   REPLACE` → `ON CONFLICT`, `NULLS LAST` is fine, `executescript`).
   Partition or BRIN-index `prices` by date. Keep SQLite for tests.
2. **Jobs out of the web process.** One `worker` container with a scheduler
   (APScheduler, or plain cron calling `python -m screener.cli ...`). Job
   locks in Postgres/Redis so two runs never overlap. The Windows task and
   the daily DATA-STATUS commit stay on the laptop for the git-activity
   purpose, or move to a GitHub Action.
3. **Config by environment.** `SCREENER_ENV=production` turns off docs,
   auto-refresh-on-start, debug and verbose errors.
4. **CI/CD.** GitHub Actions: tests on every PR, build image, deploy `main`
   to production after the merge (manual approval at first).
5. **Backups and restore drill.** Nightly `pg_dump` to object storage, keep
   30 days, and actually restore one once.
6. **Observability.** Uptime check on `/healthz`, error tracking, a log of
   job runs (the refresh `steps` table already exists — persist it).

Rough monthly cost before data licences: VM + managed Postgres + object
storage + domain ≈ $25–80 (verify with the chosen host). The data licence in
§1 dominates everything else.

---

## 4. Accounts and personal features

### 4.1 Authentication

- Email + password (Argon2id hashing), email verification, password reset
  by signed one-time link. Optional "Sign in with Google" via OIDC.
- Server-side sessions (random ID in an HttpOnly, Secure, SameSite=Lax
  cookie; session row in Postgres/Redis). No JWTs in the browser.
- Rate-limit login, signup and reset; lock out after repeated failures.
- Account page: change email/password, export my data, **delete my account**
  (hard delete within 30 days).
- Alternative to building it: a hosted auth provider (Auth0, Clerk,
  Supabase Auth). Faster and safer, but another vendor and less to show on a
  résumé. Recommendation: build it — the scope above is small and
  well-understood — unless launch date matters more than the learning.

### 4.2 Features, in build order

1. **Watchlists** — several named lists; add from any company / ETF / index
   page with a star; list view with price, day move, P/E, market cap; sort
   and CSV for the owner.
2. **Saved screens** — save the screener query + view + index/sector; rerun
   from a menu; "new matches since last visit" badge (point-in-time vintages
   make this honest).
3. **Alerts** — price crosses a level, % move in a day, new 10-K/10-Q/8-K
   filed, earnings date, a saved screen gains/loses a member. Delivered by
   email (needs CAN-SPAM/CASL-compliant unsubscribe) and an in-app inbox.
   Evaluated by the worker after each price/filing run.
4. **Recently viewed + personal home** — the logged-in home shows the
   user's watchlist movers and upcoming earnings first.
5. **Notes** — private notes per company.
6. **Portfolio tracker** (manual holdings, cost basis, P&L) — shares most of
   its model with paper trading (§6), so build it after that.

### 4.3 Data model (new tables)

```
users(id, email UNIQUE, email_verified_at, password_hash, created_at, deleted_at)
sessions(id, user_id, created_at, expires_at, ip, user_agent)
oauth_identities(user_id, provider, subject)
watchlists(id, user_id, name, position)
watchlist_items(watchlist_id, instrument_id, added_at, position)
saved_screens(id, user_id, name, query, view, index_slug, sector, created_at, last_run_at)
alerts(id, user_id, kind, instrument_id, params JSON, active, last_fired_at)
notifications(id, user_id, alert_id, created_at, read_at, payload JSON)
notes(user_id, instrument_id, body, updated_at)
```

### 4.4 Legal pages needed for accounts

Terms of use, privacy policy (what is stored, cookies, retention, deletion),
"not investment advice" on every page (already the plan in PRODUCT-PLAN
§2.6), contact address. You are in Canada — PIPEDA applies to the personal
data you collect, and CASL to marketing email; US users bring CAN-SPAM and,
for California residents, CCPA basics.

---

## 5. More instruments: ETFs, leveraged funds, metals, futures, options

### 5.1 The prerequisite: one `instruments` table

Today everything is keyed on a company (CIK + ticker). Generalise first:

```
instruments(id, symbol, type, name, exchange, currency, cik NULL,
            underlying_id NULL, leverage NULL, expense_ratio NULL,
            expiry NULL, strike NULL, option_right NULL, multiplier NULL,
            active, listed_at, delisted_at)
type ∈ {stock, etf, etn, index, future, option, commodity_spot, fx, crypto}
```

`prices` gets an `instrument_id` (or keeps `symbol` with a type-aware
loader); watchlists, alerts and paper trading all point at `instrument_id`,
so every new asset class works with them automatically. The index work done
this session (`^GSPC` in `prices`) is the first small step in this
direction.

### 5.2 ETFs (incl. sector, bond, international) — highest value, cheapest

- **List:** SEC publishes ETF/fund tickers; N-CEN identifies ETFs.
- **Holdings:** SEC **Form N-PORT** — every fund's full holdings, quarterly,
  public domain. Same EDGAR pipeline we already have. Gives "top holdings",
  sector and country breakdown, and the reverse view on company pages:
  "ETFs that hold NVDA, and how much".
- **Prices:** the licensed vendor (§1).
- **Page:** chart, AUM, expense ratio, holdings table + pie (reuse the
  shareholding donut), sector bars, overlap with another ETF.
- **Screener:** an ETF mode (expense ratio, AUM, 1Y return, holdings
  count, leverage, asset class).

### 5.3 Leveraged and inverse funds (e.g. 2×/3× single-stock and index ETFs)

Just ETFs with extra fields: `leverage` (+2, +3, −1, −3…), `underlying_id`,
daily reset. Worth adding:

- a **"leveraged products on this stock"** box on company pages;
- a **decay explainer** computed from our own prices: the fund's actual
  return vs. leverage × the underlying's return over 1M/6M/1Y — the most
  misunderstood thing about these products, and a strong SEO page;
- a prominent risk banner (they are designed for one-day holding).

### 5.4 Gold, silver and other commodities

- Easiest honest version: the big physically backed ETFs/trusts (gold,
  silver, platinum) as ETF instruments — prices from the same vendor.
- Spot prices (XAU/USD, XAG/USD) need an FX/metals feed; LBMA benchmark
  prices are themselves licensed. Futures (COMEX GC/SI) see §5.5.
- Page: chart, gold/silver ratio, real (inflation-adjusted) price using CPI
  from FRED (public domain), largest holders among ETFs.

### 5.5 Futures

- Data: CME Group data is licensed and comparatively expensive to display;
  delayed is cheaper than real-time. Many vendors only sell futures on
  higher tiers — check which vendor from §1 includes them.
- Model: each contract is an instrument with expiry and multiplier, plus a
  "continuous front month" series per root (ES, NQ, YM, GC, SI, CL).
- v1 scope: index, metals and crude front-month charts and a futures
  overview page ("where futures are pointing before the open"). No order
  book.

### 5.6 Options

- Data: OPRA-sourced chains (expiries, strikes, bid/ask, volume, open
  interest, implied volatility, greeks). Large — store only snapshots for
  covered underlyings; fetch chains on demand and cache.
- Pages: option chain (calls | strike | puts), expiry selector, IV term
  structure, max-pain and open-interest by strike, a payoff diagram builder
  (pure maths — no data needed for the diagram itself).
- Build after paper trading for stocks, because paper options trading is
  the main reason to have chains at all.

---

## 6. Paper trading

A simulated brokerage account per user. No real money, no broker, clearly
labelled "simulation — not real trades".

### 6.1 Rules (decide once, show users)

- Starting cash (e.g. $100,000), optional resets, several portfolios per
  user (e.g. "long-term", "options practice").
- Order types v1: market, limit, stop; time in force day / GTC.
- **Fills use the same delayed quote everyone sees, never a later price:**
  market orders fill at the quote at submission; limit/stop orders are
  checked by the worker against each new bar and fill at the limit or at
  the bar's price, whichever is fair (document it).
- Outside market hours: queue until the next open; fill at the open.
- Commissions zero by default; optional slippage setting.
- Shorting and margin: off in v1; on later with a simple margin model.
- Options (after §5.6): buy/sell calls and puts, fill at the mid of the
  delayed bid/ask, expiry settles at intrinsic value, assignment simplified.

### 6.2 Model

```
paper_accounts(id, user_id, name, starting_cash, cash, created_at, reset_at)
paper_orders(id, account_id, instrument_id, side, qty, type, limit_price, stop_price,
             tif, status, submitted_at, filled_at, fill_price, reject_reason)
paper_fills(id, order_id, qty, price, at)
paper_positions(account_id, instrument_id, qty, avg_cost)        -- derived, cached
paper_equity(account_id, date, equity)                           -- daily, for the curve
```

### 6.3 Screens

Trade ticket (from any instrument page), positions with live P&L, order
history, equity curve vs. S&P 500 (we already store `^GSPC`), allocation
donut (reuse), performance stats (return, max drawdown, win rate).
Optional later: public opt-in leaderboards — moderate them, and keep the
"not advice" framing.

### 6.4 Why it is also a good portfolio piece

It exercises transactions and concurrency (cash and positions must stay
consistent under simultaneous orders — use DB transactions with row locks),
an event-driven worker, and a clear test matrix (every order type × market
state). Worth heavy tests.

---

## 7. Phased roadmap

| Phase | Scope | Rough effort* | Gate to next phase |
|---|---|---|---|
| **P0 — Decide** | D1 data budget & launch scope, D2 domain/name, D3 host | days | Decisions made |
| **P1 — Harden** | §2 fixes E1–E13, split `app.py`, production config, self-host htmx | 1–2 wks | Security checklist passes; tests green |
| **P2 — Move off the laptop** | Postgres + migrations, worker container, Redis, CI/CD, backups, monitoring; licensed price feed wired in | 2–3 wks | Staging site runs a week of nightly jobs unattended |
| **P3 — Public beta** | Domain, Cloudflare, legal pages, analytics (privacy-friendly), sitemap submitted | 1 wk | Live |
| **P4 — Accounts** | Auth, watchlists, saved screens, alerts (email), account deletion | 3–4 wks | |
| **P5 — Instruments** | `instruments` table, ETFs + N-PORT holdings, leveraged funds, metals ETFs | 3–4 wks | |
| **P6 — Paper trading** | Stocks/ETFs first | 3–4 wks | |
| **P7 — Derivatives** | Futures overview, options chains, options paper trading | 4–6 wks | Depends on data licence |
| **P8 — Money** (optional) | Pro tier (see PRODUCT-PLAN §2.1), Stripe, API keys | | Only after legal review |

\* Evenings-and-weekends estimates for one developer with this codebase;
treat as order-of-magnitude.

**What can start right now without any decision:** P1 (hardening and the
`app.py` split) and the Postgres migration work in P2 — both are needed
whatever the data choice is, and neither changes what the site shows.

---

## 8. Open decisions

- **D1 — Data:** budget per month for a commercial data licence, and
  whether v1 launches as the SEC-only beta or the full site.
- **D2 — Name and domain.**
- **D3 — Hosting:** single VM + Docker Compose (recommended, cheapest,
  most to learn) vs. a PaaS (Render/Fly/Railway: less ops, more per month).
- **D4 — Auth:** build it (recommended) vs. a hosted provider.
- **D5 — Order of P5 vs P6:** instruments first (more SEO pages) or paper
  trading first (more engagement).
- **D6 — Free vs paid:** confirm everything in this plan is free at launch
  and payments wait for P8.
