"""News thumbnails, served from our own origin.

Publishers' image hosts often refuse a hotlinked request (CNBC's answers
403 to anything without a browser User-Agent), and their pictures are sized
for a 1920px hero, not a 132px card. So a card's image goes through
/news-img: fetched once server-side, shrunk to thumbnail size (when Pillow
is installed), kept on disk, and cached by the browser for a week.

Only URLs this app signed can be fetched -- the route is not an open proxy.
The signing key is random per process unless SCREENER_IMG_KEY is set, so a
restart just means the page asks again with fresh signatures.
"""

import hashlib
import hmac
import ipaddress
import os
import secrets
import socket
import time
import urllib.parse
import urllib.request

CACHE_DIR = os.environ.get("SCREENER_NEWS_IMG_DIR") or os.path.join(
    os.path.dirname(os.path.abspath(os.environ.get("SCREENER_DB", "screener.db"))), "news_img_cache")
MAX_BYTES = 6 * 1024 * 1024          # source picture; bigger is refused
THUMB_PX = 480                       # longest side after shrinking (2x a card)
KEEP_DAYS = 14                       # files older than this are swept
_KEY = (os.environ.get("SCREENER_IMG_KEY") or secrets.token_hex(16)).encode()
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
_last_sweep = [0.0]


def public_https(url):
    """True for an https URL whose host resolves only to public addresses.
    Signed URLs come from news feeds and publishers' pages, which we don't
    control; this keeps one (or a redirect it answers with) from pointing the
    server at localhost, the private network or a cloud metadata address."""
    try:
        parts = urllib.parse.urlsplit(url)
        if parts.scheme != "https" or not parts.hostname:
            return False
        infos = socket.getaddrinfo(parts.hostname, parts.port or 443, proto=socket.IPPROTO_TCP)
    except (OSError, ValueError, UnicodeError):
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global or ip.is_multicast:
            return False
    return bool(infos)


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not public_https(newurl):
            return None                                  # urllib then raises HTTPError
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_CheckedRedirects)


def fetch(url, headers, limit, timeout=10):
    """(content_type, body) of a public https URL, following only redirects
    that stay public https. Raises on anything else."""
    if not public_https(url):
        raise ValueError("not a public https URL")
    req = urllib.request.Request(url, headers=headers)
    with _opener.open(req, timeout=timeout) as r:
        ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        return ctype, r.read(limit)


def sign(url):
    return hmac.new(_KEY, url.encode(), hashlib.sha256).hexdigest()[:20]


def valid(url, sig):
    return bool(url and sig) and hmac.compare_digest(sign(url), sig)


def _path(url):
    return os.path.join(CACHE_DIR, hashlib.sha1(url.encode()).hexdigest() + ".img")


def _shrink(body):
    """JPEG/WebP thumbnail bytes and their content type; the original when
    Pillow is missing or can't read it."""
    try:
        from io import BytesIO
        from PIL import Image
        im = Image.open(BytesIO(body))
        im.thumbnail((THUMB_PX, THUMB_PX))
        if im.mode not in ("RGB", "L"):
            im = im.convert("RGB")
        out = BytesIO()
        im.save(out, "JPEG", quality=82, optimize=True, progressive=True)
        return out.getvalue(), "image/jpeg"
    except Exception:                                    # noqa: BLE001
        return body, None


def _sweep():
    now = time.time()
    if now - _last_sweep[0] < 3600:
        return
    _last_sweep[0] = now
    try:
        for name in os.listdir(CACHE_DIR):
            p = os.path.join(CACHE_DIR, name)
            if now - os.path.getmtime(p) > KEEP_DAYS * 86400:
                os.remove(p)
    except OSError:
        pass


def get(url):
    """(bytes, content_type) for a signed news image, or None. Never raises."""
    if not url.startswith("https://"):
        return None
    path = _path(url)
    if os.path.isfile(path):
        try:
            with open(path, "rb") as f:
                data = f.read()
            ctype, _, body = data.partition(b"\n")
            return body, ctype.decode()
        except OSError:
            pass
    try:
        ctype, body = fetch(url, {"User-Agent": _UA, "Accept": "image/*"}, MAX_BYTES + 1)
    except Exception:                                    # noqa: BLE001
        return None
    if not ctype.startswith("image/") or not body or len(body) > MAX_BYTES:
        return None
    small, small_type = _shrink(body)
    ctype = small_type or ctype
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        tmp = path + ".part"
        with open(tmp, "wb") as f:
            f.write(ctype.encode() + b"\n" + small)
        os.replace(tmp, path)
        _sweep()
    except OSError:
        pass
    return small, ctype
