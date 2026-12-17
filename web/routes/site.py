"""Coverage, search, files for crawlers and browsers, and the legal pages.

Included last: it ends with the one-segment /{slug} catch-all, and FastAPI
matches routes in the order they were added."""

import threading
import time
from datetime import date

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response

from screener import coverage, demo
from web import security
from web.catalog import LISTS, SCREENS
from web.collections_catalog import COLLECTIONS
from web.content import legal
from web.core import SITE_NAME, SITE_URL, get_conn, templates

router = APIRouter()


_coverage_cache = {"at": 0.0, "value": None}
_coverage_lock = threading.Lock()
COVERAGE_TTL = 600


def _coverage():
    """(rows, total) from screener/coverage.py. The figures only move when an
    ingest runs, so they are cached for ten minutes; one visitor at a time
    recomputes."""
    now = time.monotonic()
    with _coverage_lock:
        if _coverage_cache["value"] is None or now - _coverage_cache["at"] > COVERAGE_TTL:
            _coverage_cache.update(at=now, value=coverage.report(get_conn()))
        return _coverage_cache["value"]


@router.get("/coverage", response_class=HTMLResponse)
def coverage_page(request: Request):
    """The operator's work queue: how much of the universe resolves for each
    metric, and which unmapped tags the missing companies carry. Local only;
    the public site sends it to /data, which shows the same coverage without
    the work queue."""
    if security.PRODUCTION:
        return RedirectResponse("/data", status_code=301)
    rows, total = _coverage()
    return templates.TemplateResponse(request, "coverage.html", {
        "rows": rows, "total": total, "noindex": True,
    })


@router.get("/data", response_class=HTMLResponse)
def data_points(request: Request, ticker: str = ""):
    """Data points: which raw SEC tags each normalized metric resolves from,
    across the universe and (with ?ticker=) for one company. Linked from the
    footer, deliberately not from every company page."""
    rows, total = _coverage()
    public = [{k: r[k] for k in ("metric", "kind", "got", "total", "pct", "tags")}
              for r in sorted(rows, key=lambda r: r["metric"])]
    t = "".join(ch for ch in ticker.strip().upper() if ch.isalnum() or ch in "-.")[:12]
    company, sources = None, []
    if t:
        conn = get_conn()
        company = conn.execute("SELECT ticker, name, cik FROM snapshot WHERE ticker = ?",
                               (t,)).fetchone()
        if company:
            sources = conn.execute(
                "SELECT DISTINCT metric, source_concept FROM fundamentals "
                "WHERE cik = ? ORDER BY metric", (company["cik"],)).fetchall()
    return templates.TemplateResponse(request, "pages/data.html", {
        "rows": public, "total": total, "ticker": t, "company": company,
        "sources": sources, "noindex": bool(t),
    })


@router.get("/search", response_class=HTMLResponse)
def search(request: Request, q: str = ""):
    """Plain search.

    Deliberately simple. The real ⌘K palette with fuzzy ranking is build step 2
    (R2); this exists so the header button, the 404 page and the hero form all
    have somewhere real to go from day one rather than a dead link.
    """
    rows = []
    term = q.strip()[:100]                  # a company name, not an essay
    if term:
        like = f"%{term}%"
        try:
            size = demo.SIZE_COLUMN          # revenue in the demo: nothing price-derived
            shown = "revenue_ttm, net_margin" if demo.PUBLIC_DEMO else "market_cap, price"
            rows = get_conn().execute(
                f"SELECT ticker, name, sic_description, {shown} "
                f"FROM snapshot WHERE ticker LIKE ? OR name LIKE ? "
                f"ORDER BY CASE WHEN ticker = ? THEN 0 "
                f"WHEN ticker LIKE ? THEN 1 ELSE 2 END, {size} DESC LIMIT 50",
                (like, like, term.upper(), f"{term.upper()}%"),
            ).fetchall()
        except Exception:                               # noqa: BLE001
            rows = []
    return templates.TemplateResponse(request, "pages/search.html", {
        "q": term, "rows": rows, "noindex": True,
    })


# ------------------------------------------------------------ machine routes

@router.get("/robots.txt", response_class=PlainTextResponse, include_in_schema=False)
def robots():
    off = "" if security.PUBLIC_DEMO else "Disallow: /news-img\nDisallow: /go/\n"   # route doesn't exist in the demo
    return (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /api/\n"
        "Disallow: /search\n"
        "Disallow: /account/\n"
        "Disallow: /screener?\n"
        "Disallow: /partials/\n"
        "Disallow: /results\n"
        f"{off}"
        f"\nSitemap: {SITE_URL}/sitemap.xml\n"
    )


@router.get("/sitemap.xml", include_in_schema=False)
def sitemap():
    """Flat sitemap for now. Split into a sitemap index once company pages
    push past 50,000 URLs -- see docs/SITEMAP.md §4."""
    urls = ["/", "/screener", "/stocks", "/screens", "/lists", "/data",
            "/methodology", "/about", "/terms", "/privacy", "/disclaimer"]
    urls += [f"/screens/{slug}" for slug in SCREENS]
    urls += [f"/lists/{slug}" for slug in LISTS]
    urls += [f"/lists/{slug}" for slug in COLLECTIONS]
    try:
        urls += [f"/stocks/{r[0]}" for r in get_conn().execute(
            f"SELECT ticker FROM snapshot WHERE ticker IS NOT NULL "
            f"ORDER BY {demo.SIZE_COLUMN} DESC")]
    except Exception:                                   # noqa: BLE001
        pass

    today = date.today().isoformat()
    body = "".join(
        f"<url><loc>{SITE_URL}{u}</loc><lastmod>{today}</lastmod></url>"
        for u in urls
    )
    return Response(
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{body}</urlset>',
        media_type="application/xml",
    )


@router.get("/opensearch.xml", include_in_schema=False)
def opensearch():
    """Lets a browser add the site as a search engine. Twenty lines, and it
    makes the product feel considerably more finished than it is."""
    return Response(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<OpenSearchDescription xmlns="http://a9.com/-/spec/opensearch/1.1/">'
        f"<ShortName>{SITE_NAME}</ShortName>"
        "<Description>Search US companies by ticker or name</Description>"
        f'<Url type="text/html" template="{SITE_URL}/search?q={{searchTerms}}"/>'
        "</OpenSearchDescription>",
        media_type="application/opensearchdescription+xml",
    )


# ---------------------------------------------------------------- catch-all
# MUST stay last. FastAPI matches routes in declaration order, so a one-segment
# catch-all declared earlier would swallow /healthz, /robots.txt and friends.

@router.get("/{slug}", response_class=HTMLResponse, include_in_schema=False)
def static_page(request: Request, slug: str):
    """Terms, privacy, disclaimer, methodology, about."""
    page = legal.get(slug)
    if not page:
        raise HTTPException(404, "Page not found")
    title, desc, body, updated = page
    return templates.TemplateResponse(request, "pages/legal.html", {
        "page_title": title, "page_desc": desc, "body": body, "updated": updated,
    })
