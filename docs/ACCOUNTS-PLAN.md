# Accounts, personal features, paper trading and deploy — plan

Decided with Rudra, 2026-12-09:

| Question | Decision |
|---|---|
| User data | **Postgres** (accounts, watchlists, settings, paper trading). Market data stays in the SQLite file, opened **read-only** by the web app. *Not yet:* the web process still writes three cache tables (`company_info`, `earnings_reports`, `news_images`) into `screener.db`; those writes move to the worker (or Postgres) in Phase 5 before the file can be opened read-only. |
| Sign-in | **Email + password** (Argon2id) **and Google** (OpenID Connect). |
| Paper trading v1 | **Market, limit and stop orders**, $100,000 virtual cash, long only. |
| Hosting | **Rudra's spare laptop** (i5 10th gen, 16 GB) as a home server, published through a **Cloudflare Tunnel** (HTTPS, no open router ports, home IP hidden). Postgres runs on the same machine. Needs a domain (~$10/yr). |

## How the code is split (encapsulation)

```
web/accounts/      sign-up, sign-in, sessions, CSRF, email tokens, Google
web/personal/      watchlists, saved screens, settings
web/trading/       paper accounts, orders, fills, positions
web/userdb.py      the only module that talks to Postgres (pool, migrations)
migrations/*.sql   numbered schema changes, applied once each, in order
```

- Routes stay thin: they parse the request, call a service function, render.
  SQL lives in the service modules, never in routes or templates.
- Every query on user data is scoped by `user_id` taken from the session,
  never from the URL or form, so one user can't read or change another's
  rows by guessing an id (no IDOR). Public ids are random, not sequential.
- The web process opens `screener.db` with `mode=ro`: even a bug in a
  page can't write market data. Only the refresh job writes it.

## Phase 1 — Postgres foundation  ✅ done (Dec 2026)

- `DATABASE_URL` in `.env`; `web/userdb.py` with a small connection pool.
- `migrations/` with a `schema_migrations` table; applied at start-up.
- A dedicated database role for the app that owns only its own database
  (not the `postgres` superuser).

## Phase 2 — Accounts  ✅ done (Dec 2026): email + password, confirmation and reset links, sessions, CSRF, lockout, Google, settings/export/delete; `tests/test_accounts.py` (12)

- `users`: email (case-insensitive, unique), Argon2id password hash, verified
  time, Google subject id, created time. No plain passwords anywhere, ever.
- Sessions stored server-side: a random 256-bit token in an `HttpOnly`,
  `Secure`, `SameSite=Lax` cookie; only its SHA-256 is in the database, so a
  leaked table can't be replayed. New token at every sign-in (no fixation),
  30-day expiry, sign-out deletes the row, "sign out everywhere" deletes all.
- CSRF token on every form POST, checked server-side.
- Sign-in rate limit per IP and per email; the same error for "no such user"
  and "wrong password", so emails can't be enumerated.
- Email verification and password reset: single-use tokens, hashed in the
  database, 1-hour expiry. Development prints the email to the console;
  production sends through an SMTP provider (Brevo/Resend free tier).
- Google: OIDC authorization-code flow with `state`, `nonce` and PKCE;
  links to an existing account only when Google says the email is verified.
- Account page: change password, sign out everywhere, export my data,
  delete my account.

## Phase 3 — Personal features

- Watchlists (done): several named lists at `/account/watchlists`; a Watch
  control on company pages (screener rows and a ticker tape that follows
  your first list are still to do).
- Saved screens (pending): name a screener query, rerun it later.
- Settings sync (pending): settings now in `localStorage` (theme, home cards) saved to the account
  when signed in, so they follow you across devices.

## Phase 4 — Paper trading

- One paper account per user: $100,000 starting cash, reset any time.
- Orders: market (fills at the current quote, only while NYSE is open),
  limit and stop (rest until the price crosses; day or good-till-cancelled).
- A matcher job checks open orders every minute in market hours.
- Money is stored in integer cents; each fill runs in one transaction that
  locks the account row (`SELECT ... FOR UPDATE`), so two clicks can't spend
  the same cash twice. Each order form carries an idempotency key.
- Pages: portfolio (positions, cost, P&L, vs the S&P 500), order ticket on
  each company page, order history.

## Phase 5 — Security pass before launch

- Re-check every public endpoint for data that shouldn't be public
  (`/api/*`, CSV export, error pages, headers, `robots.txt`).
- Production refuses to start without its secrets (`SESSION_SECRET`,
  `DATABASE_URL`, `SITE_URL` https).
- Logs never contain passwords, tokens, or full emails.
- Dependencies pinned; `pip-audit` before each deploy.

## Phase 6 — Deploy on the home laptop

- Ubuntu Server, power settings to never sleep, BIOS "power on after outage".
- Docker Compose: `web`, `worker` (nightly refresh + order matcher),
  `postgres`, `cloudflared`.
- Nightly `pg_dump` and SQLite backup copied off the machine.
- Domain on Cloudflare; Cloudflare in front gives HTTPS, caching and DDoS
  protection; `SCREENER_TRUST_PROXY=cloudflare`.
