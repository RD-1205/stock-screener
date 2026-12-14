"""
Hardening: rate limits, security headers, production-only lockdowns, and a
guard against inline script creeping back into templates.
Run: python tests/test_security.py
"""

import glob
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from web import security                                      # noqa: E402


def test_rate_limiter_counts_per_client_and_window():
    rl = security.RateLimiter([("api", 3, 60, ("/api/",)), ("static", None, None, ("/static/",))])
    hits = [rl.hit("/api/x", "1.1.1.1", now=10)[0] for _ in range(4)]
    assert hits == [True, True, True, False], hits
    assert rl.hit("/api/x", "2.2.2.2", now=10)[0], "another visitor has their own allowance"
    ok, retry, bucket = rl.hit("/api/x", "1.1.1.1", now=10)
    assert not ok and bucket == "api" and 1 <= retry <= 61
    assert rl.hit("/api/x", "1.1.1.1", now=70)[0], "a new window resets the count"
    assert all(rl.hit("/static/a.css", "1.1.1.1", now=10)[0] for _ in range(50)), "static is never limited"
    print("  OK  per-client fixed windows; static exempt; Retry-After given")


def test_client_ip_only_trusts_proxy_headers_when_configured():
    class R:
        headers = {"cf-connecting-ip": "9.9.9.9", "x-forwarded-for": "8.8.8.8, 10.0.0.1"}
        client = type("C", (), {"host": "127.0.0.1"})()
    orig = security.TRUST_PROXY
    try:
        security.TRUST_PROXY = "none"
        assert security.client_ip(R) == "127.0.0.1", "a forged header must not pick your IP"
        security.TRUST_PROXY = "cloudflare"
        assert security.client_ip(R) == "9.9.9.9"
        security.TRUST_PROXY = "forwarded"
        assert security.client_ip(R) == "8.8.8.8"
    finally:
        security.TRUST_PROXY = orig
    print("  OK  proxy headers only when SCREENER_TRUST_PROXY says so")


def test_no_inline_event_handlers_or_unnonced_scripts_in_templates():
    bad = []
    for path in glob.glob(os.path.join(ROOT, "web", "templates", "**", "*.html"), recursive=True):
        text = open(path, encoding="utf-8").read()
        if re.search(r"\son[a-z]+\s*=\s*[\"']", text):
            bad.append(f"{os.path.relpath(path, ROOT)}: inline on…= handler")
        for tag in re.findall(r"<script\b[^>]*>", text):
            if "src=" not in tag and "nonce=" not in tag and "application/json" not in tag:
                bad.append(f"{os.path.relpath(path, ROOT)}: inline <script> without nonce")
            if re.search(r"src=[\"']https?://", tag):
                bad.append(f"{os.path.relpath(path, ROOT)}: third-party script {tag}")
    assert not bad, "the CSP blocks these -- move them into a static .js file:\n  " + "\n  ".join(bad)
    print("  OK  no inline handlers; the only inline script carries the nonce")


def test_pages_carry_security_headers_and_a_matching_nonce():
    # Own fixture DB, restoring SCREENER_DB after: sharing test_web's client
    # would point it at whichever DB this file happened to set up.
    from fastapi.testclient import TestClient
    from screener import db
    from tests.make_fixtures import seed_db, write_all
    tmp = tempfile.mkdtemp()
    write_all(os.path.join(tmp, "fx"))
    conn = db.connect(os.path.join(tmp, "sec.db"))
    db.init(conn)
    seed_db(conn, os.path.join(tmp, "fx"))
    old = os.environ.get("SCREENER_DB")
    os.environ["SCREENER_DB"] = os.path.join(tmp, "sec.db")
    try:
        from web.app import app
        r = TestClient(app).get("/")
    finally:
        if old is None:
            os.environ.pop("SCREENER_DB", None)
        else:
            os.environ["SCREENER_DB"] = old
    csp = r.headers.get("content-security-policy", "")
    assert "frame-ancestors 'none'" in csp and "object-src 'none'" in csp
    script_src = csp.split("script-src")[1].split(";")[0]
    assert "'unsafe-inline'" not in script_src, "no inline script allowed"
    assert "http" not in script_src, "scripts only from our own origin"
    nonce = re.search(r"'nonce-([^']+)'", csp).group(1)
    assert f'nonce="{nonce}"' in r.text, "the theme script must carry this response's nonce"
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["x-frame-options"] == "DENY"
    print("  OK  CSP, nosniff, frame denial; nonce in header matches the page")


def test_production_mode_hides_internals():
    """Settings are read at import time, so check them in a fresh process."""
    code = r'''
import os, sys, json
sys.path.insert(0, %r)
from fastapi.testclient import TestClient
from web.app import app
from screener import db
from tests.make_fixtures import seed_db, write_all
tmp = os.path.dirname(os.environ["SCREENER_DB"])
write_all(os.path.join(tmp, "fx"))
conn = db.connect(os.environ["SCREENER_DB"]); db.init(conn); seed_db(conn, os.path.join(tmp, "fx")); conn.close()
c = TestClient(app, follow_redirects=False)
home = c.get("/").text
out = {"docs": c.get("/api/docs").status_code, "openapi": c.get("/api/openapi.json").status_code,
       "health": c.get("/healthz").json(), "hsts": "strict-transport-security" in c.get("/healthz").headers,
       "dev_api": {p: c.get(p).status_code for p in ("/api/screen", "/api/company/MODT",
                   "/api/refresh", "/api/vintages", "/api/fields")},
       "page_api": {p: c.get(p).status_code for p in ("/api/quote?symbols=MODT", "/api/chart/MODT")},
       "coverage": [c.get("/coverage").status_code, c.get("/coverage").headers.get("location")],
       "data": c.get("/data").status_code,
       "nav_coverage": 'href="/coverage"' in home, "footer_data": 'href="/data"' in home,
       "api_docs_link": "/api/docs" in home}
from web import security
from web.accounts import mail
out["smtp_flagged"] = any("SMTP_HOST" in p for p in security.config_problems())
mail.send("someone@example.com", "Subject", "https://x/account/reset?token=secret")
out["outbox"] = len(mail.outbox)
print(json.dumps(out))
''' % ROOT
    env = {**os.environ, "SCREENER_ENV": "production", "SCREENER_AUTO_REFRESH": "0",
           "SCREENER_DB": os.path.join(tempfile.mkdtemp(), "prod.db"), "SCREENER_RATE_LIMIT": "off",
           "DATABASE_URL": "", "SMTP_HOST": ""}
    res = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120)
    assert res.returncode == 0, res.stderr[-2000:]
    import json
    out = json.loads(res.stdout.strip().splitlines()[-1])
    assert out["docs"] == 404 and out["openapi"] == 404, out
    assert out["health"] == {"ok": True}, "health check must not report row counts in production"
    assert out["hsts"], "HSTS on in production"
    assert set(out["dev_api"].values()) == {404}, f"JSON API no page uses must be off: {out['dev_api']}"
    assert set(out["page_api"].values()) == {200}, f"endpoints our pages call stay on: {out['page_api']}"
    assert out["coverage"] == [301, "/data"], "the coverage work queue is local only"
    assert out["data"] == 200 and out["footer_data"] and not out["nav_coverage"]
    assert not out["api_docs_link"]
    assert out["outbox"] == 0, "production must never keep or print an unsent email"
    assert "someone@example.com" not in res.stdout and "token=secret" not in res.stdout
    print("  OK  production: no API docs, bare health check, HSTS, dev API off, "
          "/coverage -> /data, unsent mail never printed")


def test_production_flags_missing_smtp():
    code = r'''
import sys; sys.path.insert(0, %r)
from web import security
print(any("SMTP_HOST" in p for p in security.config_problems()))
''' % ROOT
    env = {**os.environ, "SCREENER_ENV": "production", "DATABASE_URL": "postgresql://x/y",
           "SMTP_HOST": ""}
    res = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
    assert res.stdout.strip().endswith("True"), res.stdout + res.stderr[-500:]
    print("  OK  config_problems() flags a production deploy without SMTP_HOST")


def test_access_log_redacts_one_time_tokens():
    import logging
    rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
                            ("1.2.3.4:5", "GET", "/account/reset?token=abc123&x=1", "1.1", 200), None)
    security._RedactTokens().filter(rec)
    assert "abc123" not in rec.getMessage() and "token=REDACTED&x=1" in rec.getMessage(), rec.getMessage()
    security.redact_access_log(); security.redact_access_log()
    n = sum(isinstance(f, security._RedactTokens) for f in logging.getLogger("uvicorn.access").filters)
    assert n == 1, "filter attached once"
    print("  OK  access log lines carry no reset/verify tokens")


def test_image_fetches_refuse_private_addresses():
    from screener import imageproxy
    for url in ("http://example.com/a.jpg", "https://127.0.0.1/a.jpg", "https://localhost/a.jpg",
                "https://169.254.169.254/latest/meta-data", "https://10.0.0.5/x.png",
                "https://[::1]/x.png", "file:///etc/passwd", "https:///nohost"):
        assert not imageproxy.public_https(url), url
    print("  OK  image proxy and logo fetches only reach public https hosts")


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for t in tests:
        print(f"{t.__name__}:")
        try:
            t()
        except AssertionError as e:
            failed += 1
            print(f"  FAIL  {e}")
        except Exception as e:                              # noqa: BLE001
            failed += 1
            print(f"  ERROR {type(e).__name__}: {e}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
