# Security and encapsulation audit (2026-12-13, branch `hardening`)

Scope: every route in `web/app.py`, `web/routes/*.py` and
`web/accounts/routes.py`, every template under `web/templates/`, and the static
JS that calls back into the server. "Prod" means `SCREENER_ENV=production`
(`web/security.py: PRODUCTION`). Rate-limit buckets are `security.LIMITS`.

## Routes

| Method | Path | Who uses it | Exposure risk | Action |
|---|---|---|---|---|
| GET | `/` | everyone | low | none |
| GET | `/partials/indexes` | home strip (htmx, polls 60 s) | each covered symbol is a Yahoo call | already whitelisted to covered tickers / known indexes; `pages` bucket |
| GET | `/partials/card-options` | strip picker (app.js) | search over snapshot, 8 rows | search term capped at 100 chars |
| GET | `/partials/home-news`, `/partials/market-news` | home, index pages | outbound fetch of publisher pages | `pages` bucket; noted (F12) |
| GET | `/partials/heatmap/{slug}` | heatmap tabs | slug whitelisted | none |
| GET | `/markets`, `/markets/{slug}` | nav, footer | low | none |
| GET | `/news` | nav | showed env var name `FINNHUB_API_KEY` | prod shows a neutral message |
| GET | `/screener` | nav | `limit` unbounded (see F3) | clamped to 200 |
| GET | `/results` | screener (htmx) | `limit=-1` dumped the whole snapshot as HTML | clamped to 1..200 |
| GET | `/results.csv` | screener "Export" | bulk export | 1..5000 rows, `export` bucket 10 / 10 min (unchanged) |
| GET | `/screens`, `/screens/{slug}` | footer, screener | `limit` unbounded | clamped to 200 |
| GET | `/lists`, `/lists/{slug}` | nav | fixed 50 rows | none |
| GET | `/company/{ticker}` | old links | 301 only | none |
| GET | `/stocks` | nav | fixed 50/page | none |
| GET | `/stocks/{ticker}` | everyone | showed every metric's raw XBRL tag ("data points") | moved to `/data` (Task 1) |
| GET | `/stocks/{ticker}/panel/{name}` | company page (htmx) | name whitelisted; errors show class-free text | none |
| GET | `/stocks/{ticker}/statement` | company page toggle | low | none |
| GET | `/data` (new) | footer "Data points" | public tag/coverage view; `?ticker=` is noindex | new page |
| GET | `/coverage` | was header nav + footer | named `screener/concepts.py`, operator work queue | prod: 301 to `/data`, removed from nav/footer; local unchanged |
| GET | `/search` | header, 404 page | LIKE on user text | term capped at 100 chars, 50 rows |
| GET | `/robots.txt`, `/sitemap.xml`, `/opensearch.xml` | crawlers | low | robots also disallows `/partials/`, `/results`, `/news-img`; sitemap lists `/data` not `/coverage` |
| GET | `/{slug}` (terms, privacy, disclaimer, methodology, about) | footer | low | links updated `/coverage` to `/data` |
| GET | `/api/chart/{ticker}` | chart.js | full price history, downsampled | kept; `api` bucket 60/min (F10 deferred) |
| GET | `/api/quote` | tape.js, app.js | named the quote vendor (`provider`) | kept; `provider` field removed; covered tickers only, 40 max |
| GET | `/api/screen` | no page | whole dataset in ~10 calls; `limit=-1` slipped past `le=500` | prod: not mounted; dev: `ge=1` |
| GET | `/api/company/{ticker}` | no page | full snapshot row + 10y history per call | prod: not mounted |
| GET | `/api/refresh` | no page (tests) | refresh step names/state | prod: not mounted |
| GET | `/api/vintages`, `/api/fields` | no page | schema of the query language | prod: not mounted |
| GET | `/api/docs`, `/api/openapi.json` | dev | full endpoint map | already off in prod (verified by test) |
| GET | `/healthz` | uptime monitor | row counts in dev | already `{"ok": true}` in prod |
| GET | `/news-img` | news cards | signed URLs only; upstream fetch | SSRF guard added (F5) |
| GET | `/logo/{ticker}` | every list | ticker sanitised, only mapped tickers download | SSRF guard on download (F5) |
| GET | `/static/*` | everyone | StaticFiles is traversal-safe; no source maps | none |
| GET/POST | `/account/signup`, `/login`, `/forgot`, `/reset`, `/verify` | visitors | tokens in email-link query strings | `auth` bucket; no-store; tokens redacted in access log (F7) |
| GET | `/account/google`, `/account/google/callback` | Google sign-in | `next` open redirect | already `safe_next`; `code`/`state` redacted in access log |
| GET | `/account` | signed-in user | personal data | already `require_user` + no-store (verified) |
| POST | `/account/password`, `/logout`, `/logout-others`, `/delete` | signed-in user | CSRF | already CSRF + Origin check |
| GET | `/account/export.json` | signed-in user | personal data download | already `require_user` + no-store; now in the `export` bucket |

## Findings

| # | Sev | What | Where | Status |
|---|---|---|---|---|
| F1 | Med | Five JSON endpoints no page calls (`/api/screen`, `/api/company`, `/api/refresh`, `/api/vintages`, `/api/fields`) were public: the whole dataset in a few hundred requests | `web/routes/api.py:27-127` | **Fixed**: moved to `dev_router`, mounted only outside prod (`web/app.py:204`) |
| F2 | Med | "Data points" (metric ← raw us-gaap tag pills) on every company page | `web/templates/company.html` (old `#provenance`), `web/routes/stocks.py` (`sources` query) | **Fixed**: removed; one-line source note (`company.html:196`); new `/data` page (`web/routes/site.py:52`, `pages/data.html`) linked from footer |
| F3 | Med | `limit=-1` (SQLite "no limit") returned every row via `/results`, `/screener`, `/screens/{slug}` and `/api/screen`; HTML limit had no cap at all | `web/catalog.py:121-144`, `web/routes/screener.py:90,135`, `web/routes/api.py:32` | **Fixed**: `clamp()` 1..200 for pages, 1..5000 for anything (CSV) |
| F4 | Med | Malformed query params (`/stocks?page=abc`) returned FastAPI's 422 JSON naming parameters and types | `web/app.py:166` | **Fixed**: HTML 400 error page; `/api` gets `{"error":"bad request"}` |
| F5 | Med | Image proxy / logo download followed redirects anywhere and had no private-address check: a publisher's `og:image` could point the server at localhost or cloud metadata | `screener/imageproxy.py:35-70`, `screener/companyinfo.py` `download_logo` | **Fixed**: `public_https()` on the URL and on every redirect |
| F6 | Med | Without `SMTP_HOST`, mail printed recipient + reset/verify link to stdout, in prod too | `web/accounts/mail.py:29` | **Fixed**: prod drops it with a warning naming neither; `config_problems()` says so (`web/security.py:50`) |
| F7 | Low | One-time tokens (`?token=`, Google `code`/`state`) land in uvicorn access logs | `web/security.py:138` | **Fixed**: logging filter on `uvicorn.access`, attached in `web/app.py:44` |
| F8 | Low | `/coverage` (operator work queue, names `screener/concepts.py`) in header nav and footer | `web/routes/site.py:38`, `web/sitewide.py`, footer | **Fixed**: prod 301 to `/data`; nav/footer link local only |
| F9 | Low | Operator hints on public pages: `FINNHUB_API_KEY`, `python -m screener.cli ...`, footer "updating (prices)…" step name | `pages/news.html`, `_partials/company/news.html`, `company.html`, `index.html`, `_partials/heatmap.html`, `footer.html:27` | **Fixed**: shown only when not prod |
| F10 | Low | `/api/quote` response named the vendor (`provider`) | `web/routes/api.py:100` | **Fixed**: field dropped (JS never read it) |
| F11 | Low | `server: uvicorn` header | `screener/cli.py` `cmd_serve` | **Fixed** for `cli serve` (`server_header=False`); if you launch `uvicorn` directly, add `--no-server-header` |
| F12 | Low | `/partials/*-news` fetch publisher article pages server-side to find a picture (URLs come from the news feed) | `screener/news.py` `article_images` | **Deferred**: only reads the page for an `og:image`, rate-limited; route through `imageproxy.fetch` when next touched |
| F13 | Low | `/api/chart` serves up to full history (weekly/monthly downsampled) to anyone at 60 req/min | `web/routes/api.py:53` | **Deferred**: the page needs it; capping anonymous history is a licensing decision (LAUNCH-PLAN E2) |
| F14 | Low | `/news-img?u=` shows the upstream image URL | `web/formatting.py:62` | **Deferred**: publisher URLs only, no keys (Finnhub keys never reach templates); opaque IDs would need shared state across workers |
| F15 | Info | Rate limits are per process | `web/security.py` | **Deferred**: as before; Cloudflare is the first line |
| F16 | Info | Error pages: 404/403/500 never show tracebacks (no `debug=True`, 500 page is static HTML); Jinja `{# #}` comments don't reach HTML; no source maps; no CORS middleware; CSP with nonce, frame-ancestors `none`, Referrer-Policy, Permissions-Policy, COOP, HSTS in prod | `web/app.py`, `web/security.py` | Verified, no change |
| F17 | Info | `/account/export.json` was in the general `pages` bucket | `web/security.py:80` | **Fixed**: `export` bucket |

## Tests added / changed

- `tests/test_web.py`: company page has no raw tags but has the source note;
  `/data` and `/data?ticker=`; footer links `/data`; HTML 400 for bad params;
  row caps.
- `tests/test_security.py`: in a production process, dev API is 404, page
  APIs are 200, `/coverage` 301s to `/data`, no nav/API-docs links, unsent
  mail is neither kept nor printed; `config_problems()` flags missing SMTP;
  access-log redaction; image fetch refuses private / non-https URLs.
- `tests/test_chart.py`: `/api/quote` no longer names the provider; chart
  order test no longer expects the provenance section.

Full suite after these changes: 26 files, **279/279 passed** (accounts
included, against Postgres).
