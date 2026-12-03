"""Pictures served from our own origin: news thumbnails and company logos."""

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, Response

from screener import companyinfo, imageproxy
from web.sitewide import _logo_cache, logo_url

router = APIRouter()


@router.get("/news-img", include_in_schema=False)
def news_image(u: str = "", s: str = ""):
    """A news thumbnail fetched, shrunk and cached server-side. Only URLs
    this app signed are served, so this isn't an open proxy."""
    if not imageproxy.valid(u, s):
        raise HTTPException(status_code=404)
    got = imageproxy.get(u)
    if not got:
        raise HTTPException(status_code=404)
    body, ctype = got
    return Response(body, media_type=ctype, headers={"Cache-Control": "public, max-age=604800"})


@router.get("/logo/{ticker}", include_in_schema=False)
def logo_file(ticker: str):
    """A company logo served from our own origin. Downloaded from the
    source once (normally ahead of time by `cli profiles`), then cached by
    the browser for 30 days."""
    t = ticker.upper()
    path = companyinfo.logo_path(t)
    if not path:
        logo_url(t)                                    # make sure the URL map is loaded
        remote = _logo_cache["map"].get(t)
        path = companyinfo.download_logo(t, remote) if remote else None
    if not path:
        raise HTTPException(status_code=404)
    return FileResponse(path, headers={"Cache-Control": "public, max-age=2592000"})
