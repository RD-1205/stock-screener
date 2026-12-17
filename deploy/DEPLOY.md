# Deploying us-screener (Oracle Always Free + Cloudflare Tunnel)

Stack (all in `deploy/docker-compose.yml`): `web` (FastAPI), `worker` (scheduled
data refresh), `postgres` (accounts/watchlists), `cloudflared` (the only way in),
`backup` (nightly dump). The 3.3 GB market database `screener.db` stays a file on
the server and is mounted into `web` and `worker`.

Placeholders: `<domain>` = your site, `<ip>` = the VM's public IP, `<key>` = your SSH private key.

## 1. Create the VM (Oracle Cloud)
Compute > Instances > Create: image **Ubuntu 24.04**, shape **VM.Standard.A1.Flex**
(ARM, 4 OCPU, 24 GB), boot volume 100-200 GB, add your SSH public key, give it a
public IPv4. Keep the default security list (only port 22 open). Do **not** open
80/443: the tunnel connects outbound.

## 2. SSH in
`ssh -i <key> ubuntu@<ip>`

## 3. Get the code on the server
Either (a) push the `deploy` branch to GitHub first, then on the server:
`sudo mkdir -p /opt && sudo chown $USER /opt && git clone -b deploy <repo-url> /opt/us-screener`
or (b) from Windows: `scp -i <key> -r <repo-folder-without-screener.db> ubuntu@<ip>:/opt/us-screener`
(do not copy `screener.db` this way; step 7 does it properly). Pick one.

## 4. Server setup (once)
`cd /opt/us-screener && sudo bash deploy/server-setup.sh`, then **log out and back in**.
It installs Docker, ufw (SSH only), fail2ban, auto security updates, key-only SSH
and creates `/srv/us-screener/{data,backups,cache}`.

## 5. Cloudflare Tunnel
Your domain must already be on Cloudflare. Zero Trust dashboard > Networks > Tunnels >
Create tunnel > Cloudflared > name it > copy the **token** (the long string after
`--token`; ignore the install command, compose runs cloudflared). Under *Public hostnames*
add: hostname `<domain>` (and `www.<domain>` if wanted), service **HTTP** `web:8000`.

## 6. Configure `.env`
```
cd /opt/us-screener/deploy
cp env.production.example .env && chmod 600 .env && nano .env
```
Fill in: `SITE_URL=https://<domain>`, `SCREENER_IMG_KEY` and `SESSION_SECRET`
(each `openssl rand -hex 32`), `POSTGRES_PASSWORD` (`openssl rand -hex 24`),
`TUNNEL_TOKEN`, `SEC_USER_AGENT` (your name + real email), `FINNHUB_API_KEY`.
Email/Google come in steps 10-11; until `SMTP_HOST` is set the site logs a
warning and sign-up emails are dropped.

## 7. Upload the market database
On Windows (PowerShell, from the repo): 
`powershell -File deploy\upload-db.ps1 -Server ubuntu@<ip> -Key <key>`
It takes a safe snapshot with SQLite's backup API, uploads it (~3.3 GB), and deletes the temp copy.
Then on the server: `sudo chown 10001:10001 /srv/us-screener/data/screener.db`

## 8. Start
`cd /opt/us-screener/deploy && docker compose up -d --build`
The first build takes a few minutes (arm64 wheels for pandas etc.).

## 9. Check
- `docker compose ps` : web, postgres, cloudflared, worker, backup all `Up`; web/postgres `healthy`.
- `docker compose logs -f web` : look for `WARNING (production config)` lines; none should appear.
  Migrations run at web start (`web/userdb.py migrate()`, advisory-locked).
- `docker compose exec web python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8000/healthz').read())"`
- `docker compose logs cloudflared | tail` : "Registered tunnel connection".
- Open `https://<domain>`. Sign up, add a watchlist item.
- `docker compose logs worker` : "worker up" and the next job runs on schedule (see below).

## 10. Google sign-in
Google Cloud Console > APIs & Services > Credentials > OAuth client (Web application).
Authorized redirect URI: `https://<domain>/account/google/callback` (exact; from
`web/accounts/routes.py`). Put the client ID/secret in `.env`, then `docker compose up -d web`.

## 11. Email via Resend
Resend dashboard > Domains > add `<domain>`; add the DNS records it shows in Cloudflare
(DNS only, grey cloud). Create an API key. In `.env`: `SMTP_HOST=smtp.resend.com`,
`SMTP_PORT=587`, `SMTP_USER=resend`, `SMTP_PASSWORD=<api key>`,
`MAIL_FROM="us-screener <no-reply@<domain>>"`. Then `docker compose up -d web`.

## 12. Updating
`cd /opt/us-screener && git pull && cd deploy && docker compose up -d --build`
(only changed services restart; Postgres data and the SQLite file are untouched).

## 13. Kill switch (third-party data off)
In `.env` set `SCREENER_PUBLIC_DEMO=1`, then `docker compose up -d web worker`.
The site shows SEC data only: no Yahoo/Finnhub prices, charts, news, logos or analyst
data, and the worker skips every vendor step. Set it back to `0` to restore.

## 14. Backups and restore
- Accounts/watchlists: the `backup` service writes `/srv/us-screener/backups/users-YYYYMMDD-HHMMSS.dump`
  at 03:15 UTC (and once at first start), keeping 14 days. Copy that folder off the
  server now and then (`scp -r`).
- Restore: `cd deploy && docker compose exec -T postgres pg_restore -U screener -d screener --clean --if-exists < /srv/us-screener/backups/<file>.dump`
- `screener.db` is not backed up here: it is rebuilt by the worker, and your PC has a copy.

## 15. Troubleshooting
- **Yahoo blocks cloud IPs.** Symptoms: worker log shows `prices: error` / empty batches,
  1D/5D charts empty, index strip (S&P/Nasdaq/Dow) missing. Stored history and fundamentals
  still work, and stock/tape quotes keep working because they use Finnhub, falling back
  to the last stored close if Finnhub also fails. Fix later (another price source or a
  proxy); the site stays up meanwhile.
- **502 / site down:** `docker compose ps`; `docker compose logs --tail 100 web cloudflared`.
  Tunnel hostname must point at `http://web:8000` (not localhost).
- **Wrong visitor IP in rate limits:** the app reads `CF-Connecting-IP` (`SCREENER_TRUST_PROXY=cloudflare`).
  Only correct while the tunnel is the sole entry; never publish port 8000.
- **web unhealthy at first start:** the DB must exist at `/srv/us-screener/data/screener.db`
  and be owned by 10001 (`ls -ln /srv/us-screener/data`).
- **Postgres password changed in `.env` has no effect:** it applies only on first init.
  Either change it inside Postgres or `docker compose down` and `docker volume rm us-screener_pgdata` (loses accounts).
- **Memory/disk:** `docker stats --no-stream`, `df -h /srv`.

## 16. Monitoring
Set in `.env` (see `env.production.example`): `HEALTH_TOKEN` (`openssl rand -hex 32`) and
`ALERT_EMAIL` (your address; uses the SMTP settings from section 11), then `docker compose up -d`.

Free monitor (UptimeRobot or Better Stack), email alerts to you:
1. **Up check:** HTTPS status 200 on `https://<domain>/healthz`, every 5 min.
2. **Data check:** keyword `ALL_OK` on `https://<domain>/healthz/data?token=<HEALTH_TOKEN>`, every 15 min.
   (Without the token, or with a wrong one, that URL is an ordinary 404.)

The data line looks like `DEGRADED quotes=AUTH_FAILED prices=ok news=ok sec=ok refresh=ok`
(`off` = switched off by the kill switch / no key, not a failure):

| State | Meaning | What to do |
|---|---|---|
| `AUTH_FAILED` (quotes, news) | the data key was revoked or is invalid (HTTP 401/403) | check/rotate the key; if it cannot be fixed fast, use the kill switch (section 13) |
| `RATE_LIMITED` | the provider is returning 429 | usually clears alone; if constant, lower traffic or upgrade the plan |
| `ERROR` | the last call failed some other way | `docker compose logs --tail 100 web worker` |
| `STALE` prices | newest close is older than the last finished session (checked after 20:00 NY) | most likely the cloud IP is blocked by the price source (section 15); force a run with `WORKER_RUN_ON_START=full` |
| `STALE` quotes | market open and no successful quote for 30 min | the worker canary (one AAPL quote every 15 min in market hours) failed or the worker is down; check `docker compose logs worker` |
| `STALE` news | no successful news fetch for 6 h | the worker canary (general news every 3 h) failed or the worker is down |
| `STALE` sec / refresh | no success for 36 h (refresh: 3.5 days over a weekend, longer after a holiday) | check the worker: `docker compose logs --tail 200 worker`, `SEC_USER_AGENT` set? |

Email alerts (`ALERT_EMAIL`): sent at once the first time quotes/news get `AUTH_FAILED`, and when
prices/refresh fail twice in a row; at most one email per subject per 6 hours. Each one carries the
kill-switch line. If SMTP is not configured the app logs `alert not sent` instead.

Status is kept in `/srv/us-screener/cache/health_status.json` (codes and UTC times only).

**Off-server backup copy** (the server dies with the VM; `backups/` alone is not enough). Cloudflare R2
free tier with rclone (Oracle Object Storage works the same way with its S3-compatible endpoint):
1. Cloudflare dashboard -> R2 -> create bucket `us-screener-backups`; create an API token limited to that bucket (Object Read & Write).
2. On the server: `sudo apt install rclone`, then `rclone config` -> new remote `r2`, type `s3`, provider `Cloudflare`,
   paste the token's access key / secret and the endpoint `https://<account-id>.r2.cloudflarestorage.com`.
3. Test: `rclone copy /srv/us-screener/backups r2:us-screener-backups`.
4. Cron (`crontab -e`): `30 3 * * * rclone copy /srv/us-screener/backups r2:us-screener-backups --max-age 3d`
   (the dump runs at 03:15 UTC). Keep the rclone credentials out of the repo.

**Monthly restore test:** `cd deploy && ./restore-test.sh` restores the newest dump into a throwaway
database inside the postgres container, compares row counts of users, sessions, watchlists and
watchlist_items with the live database, drops the throwaway, and prints PASS or FAIL.

**After every deploy or DNS/Cloudflare change:** `./verify.sh <domain>` (add `HEALTH_TOKEN=... ` in the
environment to also check the data endpoint). Then check manually:
SSL Labs https://www.ssllabs.com/ssltest/ , securityheaders.com , Mozilla Observatory https://observatory.mozilla.org/ .

## How the worker schedules things (America/New_York)
- Weekdays from 18:30: full refresh (prices, index levels, snapshot, sentiment, earnings,
  index membership, SEC filings, normalize, breakdowns).
- Every day from 06:30: SEC filings check only (+ normalize/snapshot/breakdowns for companies that filed).
- Missed runs catch up when the container returns; a restart never repeats a finished job
  (state in `/srv/us-screener/cache/worker_state.json`). Force a run:
  set `WORKER_RUN_ON_START=full` in `.env`, `docker compose up -d worker`, then remove the line again.
- No intraday job: live quotes are fetched by `web` on demand (Finnhub, 30 s cache per
  symbol, in the web process). Visitors do trigger Finnhub calls; with 1 web worker
  the cache is shared, which keeps usage low. Watch for Finnhub 429s in `docker compose logs web`.

## Notes
- `WEB_WORKERS=1` on purpose: rate limits and quote caches are per process. Two workers
  work (migrations are lock-protected) but double Finnhub calls and halve rate-limit strictness.
- SQLite is opened in WAL mode with a 30 s busy timeout everywhere (`screener/db.py`), so
  web reads and worker writes coexist. `/data` is mounted as a folder so the -wal/-shm files can exist.
