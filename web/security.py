"""Production settings, rate limiting and security headers.

Everything that differs between a laptop and the public internet is decided
here, from environment variables, so app.py never branches on "are we live".

  SCREENER_ENV          development (default) | production
  SCREENER_RATE_LIMIT   on | off      default: on in production, off otherwise
  SCREENER_TRUST_PROXY  none (default) | cloudflare | forwarded
                        which header holds the visitor's real IP. Only set it
                        when the app really sits behind that proxy -- the
                        header is trivially forged otherwise.
  SCREENER_IMG_KEY      secret for signed news-image URLs (required in production)
  SCREENER_PUBLIC_DEMO  1 = show SEC data only: no prices, charts, news, logos,
                        analyst or ownership data (see screener/demo.py)
  SITE_URL              public origin, e.g. https://example.com (required in production)
"""

import logging
import os
import re
import secrets
import threading
import time

from screener import demo

ENV = os.environ.get("SCREENER_ENV", "development").strip().lower()
PRODUCTION = ENV == "production"
PUBLIC_DEMO = demo.PUBLIC_DEMO          # read once, in screener/demo.py


def flag(name, default):
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "on", "true", "yes")


RATE_LIMIT = flag("SCREENER_RATE_LIMIT", PRODUCTION)
TRUST_PROXY = os.environ.get("SCREENER_TRUST_PROXY", "none").strip().lower()


def config_problems():
    """Settings a production deploy must not run without. Empty when fine."""
    if not PRODUCTION:
        return []
    out = []
    if not os.environ.get("SCREENER_IMG_KEY"):
        out.append("SCREENER_IMG_KEY is not set: news image links break on every restart")
    site = os.environ.get("SITE_URL", "")
    if not site.startswith("https://"):
        out.append("SITE_URL must be the public https:// origin")
    if os.environ.get("DATABASE_URL"):
        if not os.environ.get("SMTP_HOST"):
            out.append("SMTP_HOST is not set: confirmation and reset emails can't be sent "
                       "(they are dropped, never printed, in production)")
        if os.environ.get("GOOGLE_CLIENT_ID") and len(os.environ.get("SESSION_SECRET", "")) < 32:
            out.append("SESSION_SECRET (32+ characters) is required for Google sign-in")
    if os.environ.get("SCREENER_AUTO_REFRESH", "0") != "0":
        out.append("SCREENER_AUTO_REFRESH is on: data jobs belong in the worker, not the web process")
    return out


# ------------------------------------------------------------------ client IP

def client_ip(request):
    if TRUST_PROXY == "cloudflare":
        ip = request.headers.get("cf-connecting-ip")
        if ip:
            return ip.strip()
    elif TRUST_PROXY == "forwarded":
        fwd = request.headers.get("x-forwarded-for")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


# ------------------------------------------------------------------ rate limits
# (bucket, requests, window seconds), matched by path prefix in order.
# Per process: behind several workers the effective limit is N x this, which
# is fine as a backstop -- the edge (Cloudflare) is the first line.

LIMITS = [
    ("static", None, None, ("/static/",)),
    ("export", 10, 600, ("/results.csv", "/account/export.json")),
    # Sign-in, sign-up, reset: password guessing and email flooding. The
    # per-email lockout in accounts/service.py covers guesses spread over IPs.
    ("auth", 20, 600, ("/account/login", "/account/signup", "/account/forgot",
                       "/account/reset", "/account/verify", "/account/google")),
    ("personal", 60, 60, ("/account/watchlists",)),
    ("api", 60, 60, ("/api/",)),
    ("media", 1500, 60, ("/logo/", "/news-img")),
    ("pages", 300, 60, ("/",)),
]


class RateLimiter:
    """Fixed-window counters per (bucket, client). Thread-safe, in memory."""

    def __init__(self, limits=LIMITS):
        self.limits = limits
        self.counts = {}
        self.lock = threading.Lock()
        self.last_prune = time.monotonic()

    def bucket(self, path):
        for name, limit, window, prefixes in self.limits:
            if any(path.startswith(p) for p in prefixes):
                return name, limit, window
        return None, None, None

    def hit(self, path, client, now=None):
        """(allowed, retry_after_seconds, bucket)."""
        name, limit, window = self.bucket(path)
        if not limit:
            return True, 0, name
        now = time.monotonic() if now is None else now
        slot = int(now // window)
        key = (name, client, slot)
        with self.lock:
            n = self.counts.get(key, 0) + 1
            self.counts[key] = n
            if now - self.last_prune > 60:
                self._prune(now)
        if n > limit:
            return False, int(window - now % window) + 1, name
        return True, 0, name

    def _prune(self, now):
        self.last_prune = now
        live = {}
        for (name, client, slot), n in self.counts.items():
            window = next(w for b, _l, w, _p in self.limits if b == name)
            if slot >= int(now // window) - 1:
                live[(name, client, slot)] = n
        self.counts = live


limiter = RateLimiter()


# ------------------------------------------------------------------ logs

class _RedactTokens(logging.Filter):
    """Blank one-time tokens in access-log lines. Email links carry them in
    the query string (/account/verify?token=..., /account/reset?token=...),
    and a log line is a far easier place to find one than a mailbox."""
    PATTERN = re.compile(r"((?:^|[?&])(?:token|code|state)=)[^&\s]+")

    def filter(self, record):
        if isinstance(record.args, tuple) and len(record.args) >= 3 and isinstance(record.args[2], str):
            args = list(record.args)
            args[2] = self.PATTERN.sub(r"\1REDACTED", args[2])
            record.args = tuple(args)
        return True


def redact_access_log():
    """Attach the filter to uvicorn's access logger (idempotent)."""
    logger = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, _RedactTokens) for f in logger.filters):
        logger.addFilter(_RedactTokens())


# ------------------------------------------------------------------ headers

def new_nonce():
    return secrets.token_urlsafe(16)


def csp(nonce):
    """Content-Security-Policy. Scripts only from our own origin and the
    one nonce'd inline theme script, so an
    injected <script> or on…= attribute cannot run. Styles allow inline
    because templates use style="" attributes and htmx injects its
    indicator styles."""
    return "; ".join([
        "default-src 'self'",
        f"script-src 'self' 'nonce-{nonce}'",
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
        "font-src 'self' https://fonts.gstatic.com",
        "img-src 'self' data:",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ])


def security_headers(nonce):
    h = {
        "Content-Security-Policy": csp(nonce),
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "strict-origin-when-cross-origin",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
        "Cross-Origin-Opener-Policy": "same-origin",
    }
    if PRODUCTION:
        h["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return h
