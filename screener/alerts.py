"""
Immediate email alerts to the site owner (ALERT_EMAIL), through the app's
existing mailer (web/accounts/mail.py: SMTP_HOST etc.).

Triggers (called from health.fail):
  quotes / news  the first AUTH_FAILED after a success (key revoked or invalid)
  prices / refresh  the 2nd consecutive failure

Rate limit: one email per subject per 6 hours, remembered in the health
JSON ("_alerts"). The subject never names a vendor (inbox previews); the
body may, since it only goes to the owner. Never raises.
"""

import threading
from datetime import datetime, timezone

from . import health

RATE_LIMIT_SECS = 6 * 3600
ASYNC = True              # web-process alerts must not block a page on SMTP

KILL_SWITCH = ("Kill switch: set SCREENER_PUBLIC_DEMO=1 in deploy/.env and run "
               "docker compose up -d (see deploy/DEPLOY.md)")

_VENDORS = {"quotes": "live quotes (Finnhub)", "news": "news (Finnhub)",
            "prices": "daily prices (Yahoo / Finnhub)", "refresh": "nightly data refresh"}


def _send(to, subject, body):
    from web.accounts import mail
    if not mail.configured():
        print(f"alert not sent (no SMTP_HOST): {subject}", flush=True)
        return False
    mail.send(to, subject, body)
    return True


def notify(subject, body, now=None):
    """Email ALERT_EMAIL unless this subject went out in the last 6 hours.
    Returns True when an email was handed to the mailer."""
    import os
    try:
        to = os.environ.get("ALERT_EMAIL", "").strip()
        if not to:
            print(f"alert not sent (ALERT_EMAIL unset): {subject}", flush=True)
            return False
        now = now or datetime.now(timezone.utc)
        sent = (health.read().get("_alerts") or {}).get(subject)
        t = health._parse(sent)
        if t and (now - t).total_seconds() < RATE_LIMIT_SECS:
            return False
        health.update_raw(lambda d: d.setdefault("_alerts", {}).__setitem__(subject, health._iso(now)))
        return bool(_send(to, subject, body))
    except Exception as e:                                  # noqa: BLE001
        print(f"alert not sent ({type(e).__name__})", flush=True)
        return False


def _fire(component, code, n):
    now = datetime.now(timezone.utc)
    subject = f"us-screener alert: {component} {code}"
    body = (f"Component: {component} ({_VENDORS.get(component, component)})\n"
            f"Code: {code}\n"
            f"Consecutive failures: {n}\n"
            f"Time (UTC): {health._iso(now)}\n\n"
            f"{KILL_SWITCH}\n")
    notify(subject, body, now)


def on_failure(component, code, consecutive, prev=None):
    """Called by health.fail after it records a failure."""
    if component in ("quotes", "news"):
        trigger = code == "AUTH_FAILED" and prev != "AUTH_FAILED"
    elif component in ("prices", "refresh"):
        trigger = consecutive == 2
    else:
        trigger = False
    if not trigger:
        return
    if ASYNC and component in ("quotes", "news"):
        threading.Thread(target=_fire, args=(component, code, consecutive), daemon=True).start()
    else:
        _fire(component, code, consecutive)
