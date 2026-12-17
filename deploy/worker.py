#!/usr/bin/env python3
"""Scheduler for the data refresh. Runs in the `worker` container, instead of
inside the web process (the web side runs with SCREENER_AUTO_REFRESH=0).

No dependencies beyond the app itself: a loop that wakes every 30 seconds,
asks "is a job due?", and runs it. Times are America/New_York.

  full refresh   weekdays, from 18:30 New York (after the US close):
                 prices -> index levels -> snapshot -> sentiment -> earnings
                 -> index membership -> SEC filings -> normalize -> breakdowns
                 (screener.refresh.run, the same pipeline the Windows task ran)
  filings check  every day from 06:30 New York: SEC submissions only, then
                 normalize / snapshot / breakdowns for companies that filed.
                 Covers weekends; no vendor price calls.

Catch-up: a job is "done for the day" once its date is in the state file
(/cache/worker_state.json). If the container was down at 18:30 the job runs
as soon as it is back up that same evening. A restart never repeats a job.

There is deliberately no intraday quote job. Quotes are fetched by the web
process on demand and cached in its own memory (30 s per symbol, Finnhub
call per cache miss), so a separate process cannot warm that cache.

Env: SCREENER_DB, SEC_USER_AGENT (required for the filings steps),
     WORKER_STATE (state file), WORKER_RUN_ON_START = none | filings | full.
"""

import json
import os
import sys
import time
import traceback
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

NY = ZoneInfo("America/New_York")
FULL_AT = dtime(18, 30)
FILINGS_AT = dtime(6, 30)
POLL_SECONDS = 30


def log(*a):
    print(datetime.now(NY).strftime("%Y-%m-%d %H:%M:%S %Z"), *a, flush=True)


def due_job(now, state):
    """'full', 'filings' or None for the New York time `now`.
    state = {"full": "YYYY-MM-DD", "filings": "YYYY-MM-DD"} last completed days."""
    today = now.date().isoformat()
    weekday = now.weekday() < 5
    if weekday and now.time() >= FULL_AT and state.get("full") != today:
        return "full"
    if now.time() >= FILINGS_AT and state.get("filings") != today and state.get("full") != today:
        return "filings"
    return None


def load_state(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(path, state):
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f)
        os.replace(tmp, path)
    except OSError as e:
        log(f"warning: could not write state file: {e}")


def _health(component, good):
    try:
        from screener import health
        health.ok(component) if good else health.fail(component, "ERROR")
    except Exception:                                         # noqa: BLE001
        pass


QUOTE_CANARY_EVERY = 15 * 60
NEWS_CANARY_EVERY = 3 * 3600
CANARY_TICKER = "AAPL"


def canary_due(now, last_quote, last_news, env=None):
    """('quotes'|'news', ...) checks due at `now` (New York datetime).
    last_* are epoch seconds of the previous run, or None. Off in the public
    demo and without FINNHUB_API_KEY. Quotes: market hours only."""
    env = os.environ if env is None else env
    if env.get("SCREENER_PUBLIC_DEMO", "").strip().lower() in ("1", "on", "true", "yes") \
            or not env.get("FINNHUB_API_KEY"):
        return []
    from screener.quotes import market_open
    t = now.timestamp()
    due = []
    if market_open(now) and (last_quote is None or t - last_quote >= QUOTE_CANARY_EVERY):
        due.append("quotes")
    if last_news is None or t - last_news >= NEWS_CANARY_EVERY:
        due.append("news")
    return due


def run_canary(kind, db_path):
    """Same functions the site uses, uncached, so health.ok/fail (and the
    AUTH_FAILED alert) fire from the worker even with no visitors."""
    try:
        if kind == "quotes":
            from screener import db, quotes
            conn = db.connect(db_path)
            try:
                quotes.get(conn, [CANARY_TICKER], fresh=True)
            finally:
                conn.close()
        else:
            from screener import news
            news.general(1, fresh=True)
    except Exception as e:                                    # noqa: BLE001
        log(f"canary {kind} crashed: {type(e).__name__}")


def run_full(db_path, ua):
    from screener import refresh
    refresh.run(db_path=db_path, ua=ua, log=log)


def run_filings(db_path, ua):
    """The tail of screener.refresh.run: SEC check, then rebuild what changed."""
    from screener import refresh
    changed = refresh._timed("filings", lambda c: refresh.step_filings(c, log, ua),
                             db_path, log) or []
    if changed:
        refresh._timed("normalize",
                       lambda c: ("ok", f"{refresh.transform.normalize_all(c, ciks=changed):,} rows "
                                        f"for {len(changed)} companies"), db_path, log)
        refresh._timed("snapshot (after filings)", refresh._snapshot, db_path, log)
        refresh._timed("breakdowns", lambda c: refresh.step_breakdowns(c, log, ua, changed),
                       db_path, log)


def main():
    db_path = os.environ.get("SCREENER_DB", "screener.db")
    ua = os.environ.get("SEC_USER_AGENT")
    state_path = os.environ.get("WORKER_STATE", "/cache/worker_state.json")
    jobs = {"full": run_full, "filings": run_filings}
    if not ua or "@" not in ua:
        log("warning: SEC_USER_AGENT is not set (needs a contact email); filings steps will be skipped")
    if not os.path.exists(db_path):
        log(f"warning: {db_path} not found yet -- upload it (see deploy/DEPLOY.md); waiting")

    state = load_state(state_path)
    first = os.environ.get("WORKER_RUN_ON_START", "none").strip().lower()
    log(f"worker up. state={state} run_on_start={first}")
    pending = first if first in jobs else None

    last_canary = {"quotes": None, "news": None}
    while True:
        if os.path.exists(db_path):
            for kind in canary_due(datetime.now(NY), last_canary["quotes"], last_canary["news"]):
                last_canary[kind] = time.time()
                run_canary(kind, db_path)
        job = pending or due_job(datetime.now(NY), state)
        pending = None
        if job and os.path.exists(db_path):
            log(f"== starting {job} job")
            t0 = time.monotonic()
            try:
                jobs[job](db_path, ua)
                if job == "filings":
                    _health("refresh", True)           # run_full records its own via refresh.run
            except Exception:                                 # noqa: BLE001
                log("job crashed:\n" + traceback.format_exc())
                _health("refresh", False)
            today = datetime.now(NY).date().isoformat()
            state[job] = today
            if job == "full":
                state["filings"] = today          # the full run includes the filings check
            save_state(state_path, state)
            log(f"== {job} job finished in {time.monotonic() - t0:.0f}s")
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
