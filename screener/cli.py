#!/usr/bin/env python3
"""
Command line for the pipeline. Run `python -m screener.cli --help`.

Typical first run:
    export SEC_USER_AGENT="Your Name your-email@example.com"
    python -m screener.cli init
    python -m screener.cli tickers
    python -m screener.cli ingest --limit 50
    python -m screener.cli prices --limit 50
    python -m screener.cli normalize
    python -m screener.cli snapshot
    python -m screener.cli screen "roe > 15 and pe < 25 and market_cap > 1b"
"""

import argparse
import os
import sys
from datetime import date

from . import (companyinfo, db, edgar, indexes, ingest, news, picker, prices, refresh,
               screen, sentiment, splits, transform)


def _load_dotenv():
    """Same helper as web.core — keep CLI and server reading one .env."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(root, ".env")
    if not os.path.isfile(path):
        return
    try:
        with open(path, encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                key = key.strip()
                val = val.strip().strip('"').strip("'")
                if key:
                    os.environ.setdefault(key, val)
    except OSError:
        return


_load_dotenv()


def _ua():
    ua = os.environ.get("SEC_USER_AGENT")
    if not ua:
        sys.exit(
            "Set SEC_USER_AGENT first, e.g.\n"
            '  export SEC_USER_AGENT="Your Name you@example.com"\n'
            "The SEC returns 403 without a contact address in the header."
        )
    return ua


def cmd_init(args):
    conn = db.connect(args.db)
    db.init(conn)
    print(f"schema ready in {args.db}")


def cmd_tickers(args):
    conn = db.connect(args.db)
    rows = edgar.fetch_tickers(_ua())
    n = ingest.upsert_companies(conn, rows)
    print(f"{n:,} companies loaded")


def cmd_ingest(args):
    conn = db.connect(args.db)

    if args.zip:
        total = ingest_bulk(conn, args)
        print(f"{total:,} facts from {args.zip}")
        return
    if args.dir:
        total = ingest.ingest_dir(conn, args.dir, args.limit)
        print(f"{total:,} facts from {args.dir}")
        return

    ua = _ua()
    params = []
    q = "SELECT cik, ticker FROM companies WHERE ticker IS NOT NULL"
    if args.tickers:
        wanted = [t.strip().upper() for t in args.tickers.split(",") if t.strip()]
        q += f" AND ticker IN ({','.join('?' * len(wanted))})"
        params = wanted
    elif not args.refresh:
        # 'empty' means we already tried and confirmed there's genuinely no
        # XBRL to find -- a closed-end fund filing N-CSR, a foreign ADR on
        # 20-F/6-K, a utility subsidiary whose facts live under its parent's
        # CIK. Retrying it returns empty again, forever. Found the hard way:
        # --limit 20 kept re-selecting the same 45 already-confirmed-empty,
        # lowest-CIK companies every single run and never making progress.
        # 'error' (a transient fetch failure) is NOT excluded here, so it's
        # still retried automatically -- only a confirmed non-result should
        # stop being retried without --refresh asking for it explicitly.
        q += " AND cik NOT IN (SELECT cik FROM ingest_log WHERE status IN ('ok','empty'))"
    q += " ORDER BY cik"
    if args.limit and not args.tickers:
        q += f" LIMIT {int(args.limit)}"

    targets = conn.execute(q, params).fetchall()
    print(f"ingesting {len(targets):,} companies (~{len(targets)*0.25:.0f}s at SEC rate limit)")
    total = 0
    for i, row in enumerate(targets, 1):
        try:
            total += ingest.ingest_company(conn, row["cik"], ua)
        except Exception as e:                  # noqa: BLE001
            print(f"  ! {row['ticker']}: {e}")
        if i % 25 == 0:
            print(f"  {i}/{len(targets)}  {total:,} facts")
    print(f"done: {total:,} facts")


def ingest_bulk(conn, args):
    return ingest.ingest_bulk_zip(conn, args.zip, args.limit, progress=print)


def cmd_prices(args):
    conn = db.connect(args.db)

    if args.unpriced and not args.tickers:
        # Ranked, not alphabetical -- see screener/picker.py. News is best
        # effort: no key or a dead provider just means no news bonus.
        try:
            headlines = [h["headline"] for h in news.general(limit=50)]
        except Exception:                       # noqa: BLE001
            headlines = []
        picks = picker.pick(conn, limit=args.limit or 20, headlines=headlines)
        for t, name, reason in picks:
            print(f"  {t:<8} {name or '':<38} {reason}")
        tickers = [t for t, _n, _r in picks]
        if args.dry_run:
            print(f"(dry run: {len(tickers)} tickers picked, nothing fetched)")
            return
    else:
        params = []
        q = "SELECT DISTINCT ticker FROM companies WHERE ticker IS NOT NULL"
        if args.tickers:
            wanted = [t.strip().upper() for t in args.tickers.split(",") if t.strip()]
            q += f" AND ticker IN ({','.join('?' * len(wanted))})"
            params = wanted
        elif args.only_ingested:
            q += " AND cik IN (SELECT cik FROM facts)"
        q += " ORDER BY ticker"
        if args.limit and not args.tickers:
            q += f" LIMIT {int(args.limit)}"
        tickers = [r[0] for r in conn.execute(q, params)]

    total = 0
    if args.provider == "yfinance":
        # One batched call beats one-request-per-ticker by roughly 30x in
        # practice (all 805 of this project's own tickers, 5y each, in
        # ~25s) -- see screener/prices.py's module docstring for the
        # measurement this is based on. Store as each chunk completes
        # (on_chunk), not after the whole run -- a full-universe backfill
        # can run long enough that losing 100% of the progress to a crash
        # 90% of the way through would be a real cost, not just an
        # inconvenience.
        seen = set()

        def _store_chunk(chunk_result):
            nonlocal total
            for t, rows in chunk_result.items():
                seen.add(t)
                total += prices.store(conn, rows)

        prices.fetch_yfinance_batch(
            tickers, on_chunk=_store_chunk,
            progress=lambda done, n: print(f"  fetched {done}/{n}  {total:,} bars so far"))
        for t in tickers:
            if t not in seen:
                print(f"  ! {t}: no data returned")
    else:
        fetch = prices.fetch_eodhd if args.provider == "eodhd" else prices.fetch_stooq
        for i, t in enumerate(tickers, 1):
            try:
                total += prices.store(conn, fetch(t))
            except Exception as e:              # noqa: BLE001
                print(f"  ! {t}: {e}")
            if i % 25 == 0:
                print(f"  {i}/{len(tickers)}  {total:,} bars")
    print(f"{total:,} price bars")

    # Market cap, P/E, P/B and P/S are price times (or over) a fundamental, and
    # live in `snapshot`, so new prices are not visible anywhere until it is
    # rebuilt. Do it here rather than relying on someone remembering.
    if total:
        print(f"snapshot rebuilt for {transform.build_snapshot(conn):,} companies")


def cmd_refresh(args):
    """The same run the web app does at startup (see screener/refresh.py)."""
    result = refresh.run(db_path=args.db, ua=os.environ.get("SEC_USER_AGENT"), log=print)
    if any(s["state"] == "error" for s in result["steps"]):
        sys.exit(1)


def cmd_indexes(args):
    """Refresh S&P 500 / Nasdaq-100 / Dow 30 membership; with --ingest, pull
    SEC fundamentals and prices for every member we don't cover yet, so the
    heatmaps have no holes."""
    conn = db.connect(args.db)
    db.init(conn)
    counts = indexes.refresh_all(conn)
    print("  " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    gap = indexes.missing(conn)
    print(f"{len(gap)} members without fundamentals")
    if not args.ingest or not gap:
        if gap:
            print("  " + " ".join(t for t, _ in gap[:40]) + (" ..." if len(gap) > 40 else ""))
        return
    ua = _ua()
    print(f"  {indexes.add_companies(conn, gap)} new companies added from the S&P CIK column")
    ciks = sorted({r[0] for t, _ in gap for r in conn.execute(
        "SELECT cik FROM companies WHERE ticker = ?", (t,))})
    print(f"ingesting {len(ciks)} companies (~{len(ciks) * 0.25:.0f}s at SEC rate limit)")
    total = 0
    for i, cik in enumerate(ciks, 1):
        try:
            total += ingest.ingest_company(conn, cik, ua)
        except Exception as e:                          # noqa: BLE001
            print(f"  ! CIK {cik}: {e}")
        if i % 25 == 0:
            print(f"  {i}/{len(ciks)}  {total:,} facts")
    print(f"done: {total:,} facts; normalizing")
    print(f"  {transform.normalize_all(conn, ciks=ciks):,} rows")

    tickers = [r[0] for r in conn.execute(
        f"SELECT ticker FROM companies WHERE cik IN ({','.join('?' * len(ciks))})", ciks)]
    have = {r[0] for r in conn.execute("SELECT DISTINCT ticker FROM prices")}
    need = [t for t in tickers if t and t not in have]
    if need:
        print(f"pulling full price history for {len(need)} tickers")

        def _store(chunk):
            for rows in chunk.values():
                prices.store(conn, rows)
        prices.fetch_yfinance_batch(need, period="max", on_chunk=_store, keep=False)
    print(f"snapshot rebuilt for {transform.build_snapshot(conn):,} companies")
    left = indexes.missing(conn)
    print(f"{len(left)} members still without fundamentals"
          + (": " + " ".join(t for t, _ in left) if left else ""))


def cmd_profiles(args):
    """Fetch Finnhub company profiles (logo, exchange, IPO date) for every
    covered company that has none yet, biggest first. Paced at ~55 calls a
    minute: the free key allows 60, shared with news and quotes."""
    import time
    conn = db.connect(args.db)
    db.init(conn)
    todo = companyinfo.missing_profiles(conn, args.limit)
    print(f"fetching {len(todo)} profiles (~{len(todo) * 1.1 / 60:.0f} min)")
    got = 0
    for i, t in enumerate(todo, 1):
        value, _ = companyinfo.get(conn, t, "fh_profile")
        got += bool(value and value.get("logo"))
        if i % 50 == 0:
            print(f"  {i}/{len(todo)}  {got} logos", flush=True)
        time.sleep(1.1)
    print(f"done: {got} logos for {len(todo)} companies")
    saved, failed = companyinfo.cache_logos(conn)
    print(f"logo files: {saved} downloaded, {failed} failed -> {companyinfo.LOGO_DIR}")


def cmd_segments(args):
    """Revenue breakdowns (by product / type, by region) from each company's
    latest 10-Ks. Filings already read are skipped, so it is safe to re-run;
    the nightly refresh keeps it current for companies that file."""
    from screener import segments
    conn = db.connect(args.db)
    segments.ensure(conn)
    if args.tickers:
        marks = ",".join("?" * len(args.tickers))
        ciks = [r[0] for r in conn.execute(
            f"SELECT cik FROM snapshot WHERE ticker IN ({marks})",
            [t.upper() for t in args.tickers])]
    elif args.redo:
        ciks = segments.inconsistent_ciks(conn)
    else:
        ciks = [r[0] for r in conn.execute(
            "SELECT cik FROM snapshot WHERE cik NOT IN (SELECT cik FROM segment_filings) "
            "ORDER BY market_cap DESC")]
        if args.limit:
            ciks = ciks[:args.limit]
    ua = _ua()
    print(f"breakdowns for {len(ciks)} companies, last {args.filings} 10-Ks each")
    total = 0
    for i, cik in enumerate(ciks, 1):
        try:
            total += segments.ingest_company(conn, cik, ua, limit=args.filings,
                                             log=lambda *_: None, redo=args.redo)
        except Exception as e:                           # noqa: BLE001
            print(f"  {cik}: {type(e).__name__}: {e}")
        if i % 25 == 0:
            print(f"  {i}/{len(ciks)}  {total:,} figures", flush=True)
    print(f"done: {total:,} breakdown figures")


def cmd_splits(args):
    """Backfill screener/splits.py detection for already-ingested companies.

    New ingests detect splits automatically; this is only needed once, for
    companies loaded before that wiring existed.
    """
    conn = db.connect(args.db)
    ciks = [r[0] for r in conn.execute("SELECT DISTINCT cik FROM facts")]
    n_events = splits.refresh_all(conn, ciks)
    print(f"{len(ciks):,} companies scanned, {n_events:,} split events found")


def cmd_census(args):
    """Backfill the raw-tag census (screener/edgar.census_companyfacts) for
    companies ingested before that wiring existed.

    New ingests build this for free from the document they already fetch --
    this re-fetches per company, since parse_companyfacts() never kept the
    non-allowlisted tags to build it from after the fact.
    """
    conn = db.connect(args.db)
    ua = _ua()
    ciks = [r[0] for r in conn.execute(
        "SELECT DISTINCT cik FROM facts WHERE cik NOT IN "
        "(SELECT DISTINCT cik FROM fact_concepts)"
    )]
    print(f"census for {len(ciks):,} companies (~{len(ciks)*0.12:.0f}s at SEC rate limit)")
    total = 0
    for i, cik in enumerate(ciks, 1):
        try:
            doc = edgar.fetch_companyfacts(cik, ua)
            total += len(ingest._store_census(conn, doc))
        except Exception as e:                  # noqa: BLE001
            print(f"  ! cik {cik}: {e}")
        if i % 25 == 0:
            conn.commit()
            print(f"  {i}/{len(ciks)}")
    conn.commit()
    print(f"census built for {len(ciks):,} companies, {total:,} tag rows")


def cmd_normalize(args):
    conn = db.connect(args.db)
    n = transform.normalize_all(conn)
    print(f"{n:,} normalized fundamental rows")


def cmd_snapshot(args):
    conn = db.connect(args.db)
    n = transform.build_snapshot(conn)
    print(f"snapshot rebuilt for {n:,} companies")


def cmd_sentiment(args):
    conn = db.connect(args.db)
    row = sentiment.compute(conn)
    if not row:
        print(f"not enough priced companies yet (need >= {sentiment.MIN_UNIVERSE})")
        return
    sentiment.store(conn, row)
    zslug, zlabel = sentiment.zone_for(row["composite"])
    print(f"{row['date']}  composite={row['composite']:.1f} ({zlabel})  "
         f"momentum={row['momentum']}  strength={row['strength']}  "
         f"breadth={row['breadth']}  universe={row['universe_size']}")


def cmd_history(args):
    """Build point-in-time snapshots at quarter ends."""
    conn = db.connect(args.db)
    end = args.to or date.today().isoformat()
    dates = transform.month_ends(args.since, end)
    if not dates:
        sys.exit(f"no quarter ends between {args.since} and {end}")
    print(f"building {len(dates)} vintages ({dates[0]} .. {dates[-1]})")
    transform.build_history(conn, dates, progress=print)
    print(f"done: {len(dates)} vintages in snapshot_history")


def cmd_screen(args):
    conn = db.connect(args.db)
    try:
        rows = screen.run(conn, args.query, order_by=args.order,
                          desc=not args.asc, limit=args.limit,
                          as_of=args.as_of)
    except screen.QueryError as e:
        sys.exit(f"query error: {e}")
    print(screen.format_table(rows))
    if args.as_of:
        print(f"\n{len(rows)} rows as of {args.as_of} "
              f"(only filings that existed on that date)")
    else:
        print(f"\n{len(rows)} rows")


def cmd_serve(args):
    try:
        import uvicorn
    except ImportError:
        sys.exit("pip install fastapi uvicorn jinja2")
    os.environ["SCREENER_DB"] = os.path.abspath(args.db)
    print(f"serving {os.environ['SCREENER_DB']} on http://{args.host}:{args.port}")
    # No "server: uvicorn" header: what we run on is nobody's business.
    uvicorn.run("web.app:app", host=args.host, port=args.port, reload=args.reload,
                server_header=False)


def cmd_demo(args):
    """Seed a fully browsable database from fixtures -- no network needed."""
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from tests.make_fixtures import write_all, seed_db

    conn = db.connect(args.db)
    db.init(conn)
    fixtures = os.path.join(os.path.dirname(os.path.abspath(args.db)), "_fixtures")
    write_all(fixtures)
    summary = seed_db(conn, fixtures)
    print("seeded:", ", ".join(f"{k}={v:,}" for k, v in summary.items()))

    dates = transform.month_ends("2021-06-30", "2025-06-30")
    transform.build_history(conn, dates)
    print(f"built {len(dates)} point-in-time vintages")
    print(f"\nnow run:  python -m screener.cli --db {args.db} serve")


def cmd_company(args):
    conn = db.connect(args.db)
    row = conn.execute(
        "SELECT * FROM snapshot WHERE ticker = ?", (args.ticker.upper(),)
    ).fetchone()
    if not row:
        sys.exit(f"{args.ticker} not in snapshot")
    for k in row.keys():
        print(f"{k:>22}: {screen._fmt(row[k])}")

    print("\nAnnual history")
    hist = conn.execute(
        "SELECT period_end, metric, val FROM fundamentals "
        "WHERE cik=? AND period_type='FY' AND metric IN "
        "('revenue','operating_income','net_income','eps_diluted') "
        "ORDER BY period_end DESC LIMIT 40",
        (row["cik"],),
    ).fetchall()
    by_year = {}
    for h in hist:
        by_year.setdefault(h["period_end"][:4], {})[h["metric"]] = h["val"]
    for year in sorted(by_year, reverse=True):
        vals = by_year[year]
        print(f"  {year}  " + "  ".join(
            f"{m}={screen._fmt(vals.get(m))}"
            for m in ("revenue", "operating_income", "net_income", "eps_diluted")
        ))


def main(argv=None):
    p = argparse.ArgumentParser(prog="screener", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", default=os.environ.get("SCREENER_DB", "screener.db"))
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init").set_defaults(func=cmd_init)
    sub.add_parser("tickers").set_defaults(func=cmd_tickers)

    g = sub.add_parser("ingest", help="load XBRL facts")
    g.add_argument("--limit", type=int)
    g.add_argument("--tickers", help="comma-separated tickers, e.g. AAPL,MSFT (overrides --limit)")
    g.add_argument("--refresh", action="store_true", help="re-fetch already-ingested filers")
    g.add_argument("--zip", help="path to SEC companyfacts.zip (bulk load)")
    g.add_argument("--dir", help="directory of companyfacts JSON files")
    g.set_defaults(func=cmd_ingest)

    g = sub.add_parser("prices")
    g.add_argument("--limit", type=int)
    g.add_argument("--tickers", help="comma-separated tickers, e.g. AAPL,MSFT (overrides --limit)")
    g.add_argument("--provider", choices=["stooq", "eodhd", "yfinance"], default="stooq")
    g.add_argument("--only-ingested", action="store_true", default=True)
    g.add_argument("--unpriced", action="store_true",
                    help="only tickers with no prices yet, ranked by size and "
                         "news (not alphabetical)")
    g.add_argument("--dry-run", action="store_true",
                    help="with --unpriced: show the picks, fetch nothing")
    g.set_defaults(func=cmd_prices)

    sub.add_parser("splits", help="backfill split detection for already-ingested companies") \
       .set_defaults(func=cmd_splits)
    sub.add_parser("census", help="backfill the raw-tag census for /coverage's work queue") \
       .set_defaults(func=cmd_census)
    sub.add_parser("normalize").set_defaults(func=cmd_normalize)
    sub.add_parser("snapshot").set_defaults(func=cmd_snapshot)
    sub.add_parser("sentiment", help="compute + store today's market mood reading") \
       .set_defaults(func=cmd_sentiment)
    sub.add_parser("refresh", help="prices, gauge, new SEC filings, metrics -- what the "
                                   "web app does at startup") \
       .set_defaults(func=cmd_refresh)

    g = sub.add_parser("segments", help="revenue breakdowns (product / type, region) from 10-Ks")
    g.add_argument("tickers", nargs="*", help="only these (default: companies not yet read, "
                                              "biggest first)")
    g.add_argument("--limit", type=int, help="at most this many companies")
    g.add_argument("--filings", type=int, default=4, help="10-Ks per company (default 4, ~6 years)")
    g.add_argument("--redo", action="store_true",
                   help="read filings again; with no tickers, only companies whose stored "
                        "total is smaller than one of its lines")
    g.set_defaults(func=cmd_segments)

    g = sub.add_parser("profiles", help="fetch company logos/profiles not yet cached")
    g.add_argument("--limit", type=int)
    g.set_defaults(func=cmd_profiles)

    g = sub.add_parser("indexes", help="refresh S&P 500 / Nasdaq-100 / Dow 30 membership")
    g.add_argument("--ingest", action="store_true",
                   help="also ingest fundamentals + prices for members not yet covered")
    g.set_defaults(func=cmd_indexes)

    g = sub.add_parser("history", help="build point-in-time vintages")
    g.add_argument("--since", default="2015-01-01")
    g.add_argument("--to", default=None)
    g.set_defaults(func=cmd_history)

    g = sub.add_parser("screen")
    g.add_argument("query", nargs="?", default="")
    g.add_argument("--order", default="market_cap")
    g.add_argument("--asc", action="store_true")
    g.add_argument("--limit", type=int, default=50)
    g.add_argument("--as-of", dest="as_of", default=None,
                   help="replay against a historical vintage, YYYY-MM-DD")
    g.set_defaults(func=cmd_screen)

    g = sub.add_parser("company")
    g.add_argument("ticker")
    g.set_defaults(func=cmd_company)

    g = sub.add_parser("serve", help="run the web app")
    g.add_argument("--host", default="127.0.0.1")
    g.add_argument("--port", type=int, default=8000)
    g.add_argument("--reload", action="store_true")
    g.set_defaults(func=cmd_serve)

    sub.add_parser(
        "demo", help="seed a browsable DB from fixtures, no network"
    ).set_defaults(func=cmd_demo)

    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
