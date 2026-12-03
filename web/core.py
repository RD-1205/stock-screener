"""Shared setup every part of the web app uses: paths, .env, the template
engine, site identity and the database connection."""

import os

from fastapi.templating import Jinja2Templates

from screener import db


HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def _load_dotenv(path=None):
    """Minimal .env loader — no python-dotenv dependency.

    Only sets keys that aren't already in the environment, so a real shell
    export always wins. .env is gitignored; used for local Finnhub etc.
    """
    path = path or os.path.join(ROOT, ".env")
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

templates = Jinja2Templates(directory=os.path.join(HERE, "templates"))

SITE_NAME = os.environ.get("SITE_NAME", "us-screener")
SITE_URL = os.environ.get("SITE_URL", "http://127.0.0.1:8000").rstrip("/")


def get_conn():
    return db.connect(os.environ.get("SCREENER_DB", "screener.db"))


def static_version(rel_path):
    """File mtime as a cache-busting query param for a static asset.

    Paired with RevalidatingStaticFiles in app.py: that makes a *server*
    restart always serve fresh bytes; this makes an *already-open tab* pick
    them up too, by changing the URL (and therefore the browser's cache key)
    whenever the file's contents actually change, rather than relying on
    every page load paying a revalidation round trip.
    """
    try:
        return str(int(os.path.getmtime(os.path.join(HERE, "static", rel_path))))
    except OSError:
        return "0"


templates.env.globals["static_version"] = static_version
