"""
Market-moving news for the homepage -- macro, geopolitical, and business
headlines, not just company filings (see docs/DESIGN-SPEC.md section 1.1: no
free API covers this comprehensively, and general market news was the
explicit ask, not a filings-first feed).

Same licensing rule as everywhere else third-party content shows up: headline
+ source + timestamp + link only, linking out to the original article. Never
republish article bodies. Uses Finnhub's free tier -- the same key already
used for delayed quotes in quotes.py, same thin-adapter-with-a-fallback
shape: a dead provider means an empty feed, never a broken homepage.
"""

import html
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

FINNHUB_NEWS_URL = "https://finnhub.io/api/v1/news?category={category}&token={key}"

_cache = {}
# Headlines don't need to be fresher than this, and Finnhub's free tier
# (60 req/min) is shared with every other feature using the same key.
CACHE_TTL = 600


def _fetch(category, key, timeout=8):
    url = FINNHUB_NEWS_URL.format(category=urllib.parse.quote(category), key=key)
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read())
    _health("ok")
    return data


def _health(kind, exc=None):
    """One-line health record; can never break a page."""
    try:
        from . import health
        health.ok("news") if kind == "ok" else health.fail_exc("news", exc)
    except Exception:                                  # noqa: BLE001
        pass


def _placeholder(url):
    """True for a stand-in picture that says nothing about the story."""
    u = url or ""
    return "yahoo_finance_en-US" in u or "finnhub.io/file/finnhub/logo" in u


_AGGREGATOR_LINK = re.compile(r"^https://finnhub\.io/api/news\?id=([0-9a-f]{16,128})$")


def outlink(url):
    """The link a visitor gets. Feed links that go through the provider's own
    redirector become /go/news/<id>, which resolves to the publisher on click
    (web/routes/news.py), so pages never show the provider's address."""
    m = _AGGREGATOR_LINK.match(url or "")
    return f"/go/news/{m.group(1)}" if m else url


def resolve_outlink(article_id, timeout=5):
    """Publisher URL behind a /go/news/<id> link, or None."""
    from . import imageproxy
    if not re.fullmatch(r"[0-9a-f]{16,128}", article_id or ""):
        return None
    hit = _resolved.get(article_id)
    if hit:
        return hit

    class _NoFollow(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    opener = urllib.request.build_opener(_NoFollow)
    req = urllib.request.Request(f"https://finnhub.io/api/news?id={article_id}",
                                 headers={"User-Agent": _BROWSER_UA})
    try:
        opener.open(req, timeout=timeout)
        return None                               # no redirect: nothing to send them to
    except urllib.error.HTTPError as e:
        loc = e.headers.get("Location") if e.code in (301, 302, 303, 307, 308) else None
    except Exception:                             # noqa: BLE001
        return None
    if not loc or not imageproxy.public_https(loc) or _AGGREGATOR_LINK.match(loc):
        return None
    if len(_resolved) > 5000:
        _resolved.clear()
    _resolved[article_id] = loc
    return loc


_resolved = {}


def _clean(raw):
    items = []
    for r in raw or []:
        if not r.get("headline") or not r.get("url"):
            continue
        dt = None
        if r.get("datetime"):
            try:
                dt = datetime.fromtimestamp(int(r["datetime"]), tz=timezone.utc)
            except (ValueError, OSError, OverflowError):
                dt = None
        items.append({
            "headline": r["headline"],
            "source": r.get("source") or "",
            "url": outlink(r["url"]),
            "source_url": r["url"],           # for server-side image lookup only
            "datetime": dt,
            # Finnhub's thumbnail, hotlinked from the publisher (not copied).
            # Generic placeholders (Yahoo's banner, Finnhub's Reuters logo)
            # carry no information; drop them.
            "image": None if _placeholder(r.get("image")) else (r.get("image") or None),
        })
    return items


FINNHUB_COMPANY_URL = ("https://finnhub.io/api/v1/company-news"
                       "?symbol={symbol}&from={frm}&to={to}&token={key}")


def company(symbol, frm, to):
    """Headlines Finnhub files under one ticker, newest first. Each item
    carries `related`, the ticker it was filed under -- the one tag that
    doesn't have to be inferred from the headline text."""
    key = os.environ.get("FINNHUB_API_KEY")
    if not key:
        return []
    ck = ("company", symbol, frm, to)
    now = time.monotonic()
    hit = _cache.get(ck)
    if hit and now - hit[0] < CACHE_TTL:
        return hit[1]
    url = FINNHUB_COMPANY_URL.format(symbol=urllib.parse.quote(symbol), frm=frm, to=to, key=key)
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=8) as r:
            raw = json.loads(r.read())
        _health("ok")
    except Exception as e:                             # noqa: BLE001
        _health("fail", e)
        return hit[1] if hit else []
    items = _clean(raw)
    for item, r in zip(items, [x for x in raw if x.get("headline") and x.get("url")]):
        item["related"] = (r.get("related") or symbol).upper()
    _cache[ck] = (now, items)
    return items


FINNHUB_EARNINGS_URL = ("https://finnhub.io/api/v1/calendar/earnings"
                        "?from={frm}&to={to}&token={key}")


def earnings(frm, to):
    """Earnings reports scheduled or released between two ISO dates.

    [{symbol, date, hour ('bmo' before open / 'amc' after close / ''),
      quarter, year, eps_est, eps, rev_est, rev, reported}] -- `reported`
    once Finnhub has the actual EPS. Same never-raises contract as general().
    """
    key = os.environ.get("FINNHUB_API_KEY")
    if not key:
        return []
    ck = ("earnings", frm, to)
    now = time.monotonic()
    hit = _cache.get(ck)
    if hit and now - hit[0] < CACHE_TTL:
        return hit[1]
    url = FINNHUB_EARNINGS_URL.format(frm=frm, to=to, key=key)
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=8) as r:
            raw = json.loads(r.read()).get("earningsCalendar") or []
    except Exception:                                  # noqa: BLE001
        return hit[1] if hit else []
    items = [{
        "symbol": (e.get("symbol") or "").upper(),
        "date": e.get("date"),
        "hour": e.get("hour") or "",
        "quarter": e.get("quarter"),
        "year": e.get("year"),
        "eps_est": e.get("epsEstimate"),
        "eps": e.get("epsActual"),
        "rev_est": e.get("revenueEstimate"),
        "rev": e.get("revenueActual"),
        "reported": e.get("epsActual") is not None,
    } for e in raw if e.get("symbol")]
    _cache[ck] = (now, items)
    return items


def general(limit=10, fresh=False):
    """Recent market-moving headlines: macro, geopolitical, business.

    Never raises -- a dead provider or a missing key means an empty list,
    which the homepage renders as an honest empty state, not a 500.
    """
    key = os.environ.get("FINNHUB_API_KEY")
    if not key:
        return []

    now = time.monotonic()
    hit = _cache.get("general")
    if hit and not fresh and now - hit[0] < CACHE_TTL:
        return hit[1][:limit]

    try:
        items = _clean(_fetch("general", key))
    except Exception as e:                             # noqa: BLE001
        _health("fail", e)
        stale = _cache.get("general")
        return stale[1][:limit] if stale else []

    _cache["general"] = (now, items)
    return items[:limit]


# ------------------------------------------------------------- article images
# Finnhub carries no picture for most stories (Yahoo's are a generic
# placeholder). The article page itself names its lead image in an
# og:image / twitter:image meta tag -- the same picture a link preview in
# any chat app shows. We read that tag once per article, store only the
# image URL, and the browser loads the picture from the publisher.

_META_RE = re.compile(r"<meta\s[^>]*>", re.IGNORECASE)
_ATTR_RE = re.compile(r"""([a-zA-Z:_-]+)\s*=\s*("([^"]*)"|'([^']*)')""")
IMAGE_KEYS = ("og:image", "og:image:url", "twitter:image", "twitter:image:src")
IMAGE_RETRY_DAYS = 1
_BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")


def og_image_from_html(page):
    """The page's lead image URL from its meta tags, or None."""
    found = {}
    for tag in _META_RE.findall(page):
        attrs = {m.group(1).lower(): html.unescape(m.group(3) if m.group(3) is not None else m.group(4))
                 for m in _ATTR_RE.finditer(tag)}
        key = (attrs.get("property") or attrs.get("name") or "").lower()
        if key in IMAGE_KEYS and attrs.get("content"):
            found.setdefault(key, attrs["content"].strip())
    for k in IMAGE_KEYS:
        url = found.get(k)
        if url and url.startswith("https://") and not _placeholder(url):
            return url
    return None


def _fetch_og_image(url, timeout=6):
    """Raises when the page can't be reached (so it isn't cached as 'no image')."""
    from . import imageproxy
    if not imageproxy.public_https(url):
        return None                    # never point the server at a private address
    ctype, body = imageproxy.fetch(url, {"User-Agent": _BROWSER_UA, "Accept": "text/html"},
                                   600_000, timeout=timeout)
    if ctype and "html" not in ctype:
        return None
    return og_image_from_html(body.decode("utf-8", "replace"))


def article_images(conn, urls, fetch=True, workers=6):
    """{url: image url} for articles, from the cache or the article page.

    A page with no image is remembered as such (and asked again after a
    day); a page that couldn't be reached isn't remembered at all.
    """
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime as _dt, timedelta as _td
    urls = [u for u in dict.fromkeys(urls) if u]
    try:                    # the web app doesn't run schema.sql; make sure the table exists
        conn.execute("CREATE TABLE IF NOT EXISTS news_images "
                     "(url TEXT PRIMARY KEY, image TEXT, fetched_at TEXT NOT NULL)")
    except Exception:                                  # noqa: BLE001
        pass
    out, todo = {}, []
    now = _dt.now(timezone.utc)
    for u in urls:
        try:
            row = conn.execute("SELECT image, fetched_at FROM news_images WHERE url = ?", (u,)).fetchone()
        except Exception:                              # noqa: BLE001
            row = None
        if row and (row[0] or now - _dt.fromisoformat(row[1]) < _td(days=IMAGE_RETRY_DAYS)):
            if row[0]:
                out[u] = row[0]
        else:
            todo.append(u)
    if not fetch or not todo:
        return out

    def one(u):
        try:
            return u, _fetch_og_image(u), True
        except Exception:                              # noqa: BLE001
            return u, None, False

    with ThreadPoolExecutor(max_workers=workers) as ex:
        results = list(ex.map(one, todo))
    at = now.isoformat(timespec="seconds")
    for u, img, reached in results:
        if img:
            out[u] = img
        if reached:
            try:
                conn.execute("INSERT OR REPLACE INTO news_images (url, image, fetched_at) VALUES (?, ?, ?)",
                             (u, img, at))
            except Exception:                          # noqa: BLE001
                pass
    try:
        conn.commit()
    except Exception:                                  # noqa: BLE001
        pass
    return out
