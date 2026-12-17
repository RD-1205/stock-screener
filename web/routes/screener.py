"""The screener, its results partial and CSV export, curated screens and lists."""

from datetime import date

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

from screener import screen
from web.catalog import (EXPORT_MAX, LISTS, PAGE_MAX, SCREENS, SELECT, TABLE_COLS, clamp,
                         results_ctx, run_screen, screen_cards, view_cols)
from web.core import get_conn, templates
from web.collections_catalog import CATEGORIES, COLLECTIONS

router = APIRouter()


@router.get("/screener", response_class=HTMLResponse)
def screener(request: Request,
             q: str = "",
             as_of: str = "",
             order: str = screen.DEFAULT_ORDER,
             dir: str = "desc",
             limit: int = 50,
             index: str = "",
             sector: str = "",
             view: str = "overview"):
    conn = get_conn()
    ctx = results_ctx(conn, q, as_of, order, dir, limit, index, sector, view)
    metrics = [k for _g, keys in screen.METRIC_GROUPS for k in keys]
    ranges = screen.metric_ranges(conn)
    # Everything screener.js needs to draw and compile the filter chips.
    chip_config = {
        "chips": screen.CHIP_METRICS,
        "metrics": {k: {"label": screen.METRIC_LABELS.get(k, k),
                        "format": screen.METRIC_FORMAT.get(k, "num"),
                        "presets": screen.PRESETS.get(k, []),
                        "range": ranges.get(screen.COLUMNS[k])}
                    for k in dict.fromkeys(metrics)},
        "groups": screen.METRIC_GROUPS,
    }
    try:
        sectors = [r[0] for r in conn.execute(
            "SELECT DISTINCT sector FROM gics WHERE sector IS NOT NULL ORDER BY sector")]
    except Exception:                                   # noqa: BLE001
        sectors = []
    return templates.TemplateResponse(request, "index.html", {
        **ctx,
        "vintages": screen.available_vintages(conn),
        "screens": screen_cards(conn),
        "starting_points": screen.STARTING_POINTS,
        "fields": sorted(set(screen.COLUMNS)),
        "count": conn.execute("SELECT COUNT(*) FROM snapshot").fetchone()[0],
        "indexes": screen.INDEXES, "sectors": sectors,
        "chip_config": chip_config,
        # /screener?q=... has unbounded parameter combinations, so only the
        # bare page is indexable. Curated screens live at /screens/{slug}.
        "noindex": bool(q or as_of or index or sector),
        "header_note": None,
    })


@router.get("/results", response_class=HTMLResponse)
def results(request: Request,
            q: str = "",
            as_of: str = "",
            order: str = screen.DEFAULT_ORDER,
            dir: str = "desc",
            limit: int = 50,
            index: str = "",
            sector: str = "",
            view: str = "overview"):
    """HTMX partial -- just the table and its match count."""
    return templates.TemplateResponse(
        request, "_results.html",
        results_ctx(get_conn(), q, as_of, order, dir, limit, index, sector, view))


@router.get("/results.csv")
def results_csv(q: str = "", as_of: str = "", order: str = screen.DEFAULT_ORDER,
                dir: str = "desc", limit: int = 2000, index: str = "", sector: str = "",
                view: str = "overview"):
    """Export the current screen as CSV -- the single most-requested
    feature on screener.in, and cheap: same query engine, same columns as
    the results table, no accounts needed. Capped well above what anyone
    screens for by hand, so one URL can't be used to walk the whole
    snapshot table in a single request."""
    import csv
    import io

    conn = get_conn()
    limit = clamp(limit, EXPORT_MAX)
    try:
        rows = run_screen(conn, q, as_of, order, dir, limit, index, sector)
    except screen.QueryError as e:
        raise HTTPException(400, str(e))

    cols = view_cols(view)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([label for _col, label, _kind in cols])
    for r in rows:
        writer.writerow([r[col] for col, _label, _kind in cols])

    filename = f"us-screener-{as_of or date.today().isoformat()}.csv"
    return Response(
        content=buf.getvalue(), media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/screens", response_class=HTMLResponse)
def screens_index(request: Request):
    """Curated screens gallery. Not in the primary nav (folded into
    /screener directly -- see the "Ready-made screens" section there) but
    still a real page: linked from the footer and home, and each
    /screens/{slug} stays the canonical indexable URL for that screen."""
    return templates.TemplateResponse(request, "pages/screens_index.html",
                                      {"cards": screen_cards(get_conn())})


@router.get("/screens/{slug}", response_class=HTMLResponse)
def screen_detail(request: Request, slug: str,
                  order: str = screen.DEFAULT_ORDER, dir: str = "desc", limit: int = 50):
    """A curated screen, pre-run, at a stable indexable URL.

    Unlike /screener?q=..., this has no arbitrary query parameter, so it's a
    real canonical page search engines can rank -- see docs/SITEMAP.md.
    """
    found = SCREENS.get(slug)
    if not found:
        raise HTTPException(404, "Screen not found")
    label, query = found

    conn = get_conn()
    error, rows = None, []
    limit = clamp(limit, PAGE_MAX)
    try:
        rows = run_screen(conn, query, "", order, dir, limit)
    except screen.QueryError as e:
        error = str(e)

    return templates.TemplateResponse(request, "pages/screen_detail.html", {
        "label": label, "query": query, "slug": slug,
        "rows": rows, "error": error, "cols": TABLE_COLS,
        "q": query, "as_of": "", "order": order, "dir": dir, "limit": limit,
    })


@router.get("/lists", response_class=HTMLResponse)
def lists_index(request: Request, category: str = "all"):
    if category != "all" and category not in CATEGORIES:
        raise HTTPException(404, "List category not found")
    return templates.TemplateResponse(request, "pages/lists_index.html", {
        "active": category, "categories": CATEGORIES, "collections": list(COLLECTIONS.values()),
        "lists": [{"slug": s, **cfg} for s, cfg in LISTS.items()],
    })


@router.get("/lists/{slug}", response_class=HTMLResponse)
def list_detail(request: Request, slug: str):
    if slug in COLLECTIONS:
        item = COLLECTIONS[slug]
        tickers = item["tickers"]
        marks = ",".join("?" for _ in tickers)
        rows = get_conn().execute(
            "SELECT ticker, name, revenue_ttm, net_margin, roe, revenue_cagr_3y "
            f"FROM snapshot WHERE ticker IN ({marks}) LIMIT ?",
            (*tickers, clamp(len(tickers), PAGE_MAX)),
        )
        return templates.TemplateResponse(request, "pages/collection.html", {
            "item": item, "category": CATEGORIES[item["category"]],
            "financials": {row["ticker"]: row for row in rows},
        })
    cfg = LISTS.get(slug)
    if not cfg:
        raise HTTPException(404, "List not found")

    col = cfg["column"]                     # from LISTS, not user input -- safe to interpolate
    where = f"{col} IS NOT NULL" + (f" AND {col} > 0" if cfg["positive"] else "")
    order = "DESC" if cfg["direction"] == "desc" else "ASC"
    rows = get_conn().execute(
        f"SELECT {SELECT} FROM snapshot WHERE {where} ORDER BY {col} {order} LIMIT 50"
    ).fetchall()

    return templates.TemplateResponse(request, "pages/list_detail.html", {
        "cfg": cfg, "slug": slug, "rows": rows, "cols": TABLE_COLS,
    })
