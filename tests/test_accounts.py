"""Accounts against a real Postgres (TEST_DATABASE_URL from .env): sign-up,
email confirmation, sign-in, sessions, CSRF, lockout, reset, settings,
deletion, and the rules that stop account enumeration and takeover.

Skips (passes with a note) when TEST_DATABASE_URL isn't set.
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from web import core  # noqa: E402,F401  loads .env

TEST_URL = os.environ.get("TEST_DATABASE_URL", "")
if TEST_URL:
    os.environ["DATABASE_URL"] = TEST_URL         # never the real user database
os.environ.pop("SMTP_HOST", None)                 # emails land in mail.outbox
os.environ["SCREENER_AUTO_REFRESH"] = "0"

from fastapi.testclient import TestClient  # noqa: E402

from web import userdb  # noqa: E402
from web.accounts import mail, service  # noqa: E402

PW = "correct horse battery"
TABLES = ("watchlist_items", "watchlists", "auth_failures", "email_tokens", "sessions", "users", "schema_migrations")


def fresh():
    """Empty test database, migrations applied, a new client."""
    assert "screener_users_test" in TEST_URL, "tests only run against the _test database"
    userdb.reset_pool()
    with userdb.connection() as conn:
        for t in TABLES:
            conn.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
    userdb.migrate(log=lambda *_: None)
    mail.outbox.clear()
    from web.app import app
    client = TestClient(app, follow_redirects=False)
    client.get("/account/login")                  # picks up the csrf cookie
    return client


def csrf(client):
    return client.cookies.get("csrf")


def post(client, path, **data):
    return client.post(path, data={"csrf": csrf(client), **data})


def link_from(email, path):
    m = re.search(re.escape(path) + r"\?token=([\w-]+)", email["body"])
    assert m, email["body"]
    return m.group(1)


def signed_up(client, email="ann@example.com"):
    post(client, "/account/signup", email=email, password=PW)
    token = link_from(mail.outbox[-1], "/account/verify")
    r = post(client, "/account/verify", token=token)
    assert r.status_code == 303 and r.headers["location"] == "/account?welcome=1", r.text[:300]
    return token


def db(sql, *args):
    with userdb.connection() as conn:
        return conn.execute(sql, args).fetchall()


# ---------------------------------------------------------------- tests

def test_signup_confirm_and_sign_in():
    c = fresh()
    r = post(c, "/account/signup", email="Ann@Example.com", password=PW)
    assert r.status_code == 200 and "Check your email" in r.text
    assert c.get("/account").status_code == 303, "not signed in before confirming"
    token = link_from(mail.outbox[-1], "/account/verify")
    assert "Confirm my email" in c.get(f"/account/verify?token={token}").text
    assert db("SELECT used_at FROM email_tokens")[0]["used_at"] is None, "GET must not use the token"
    assert post(c, "/account/verify", token=token).status_code == 303
    page = c.get("/account")
    assert page.status_code == 200 and "Ann@Example.com" in page.text and "Confirmed" in page.text
    again = post(c, "/account/verify", token=token)
    assert again.status_code == 400 and "expired" in again.text, "a link works once"
    print("  OK  sign up -> email link -> confirm button -> signed in; the link works once")


def test_signup_never_reveals_an_existing_account():
    c = fresh()
    signed_up(c)
    c2 = TestClient(c.app, follow_redirects=False)
    c2.get("/account/login")
    r = post(c2, "/account/signup", email="ANN@example.com", password="another password 1")
    assert r.status_code == 200 and "Check your email" in r.text, "same page as a new sign-up"
    assert "already have one" in mail.outbox[-1]["body"], "the owner is told by email instead"
    assert db("SELECT COUNT(*) AS n FROM users")[0]["n"] == 1
    print("  OK  signing up with a taken email looks the same and emails the owner")


def test_passwords_and_session_tokens_are_never_stored_in_clear():
    c = fresh()
    signed_up(c)
    user = db("SELECT * FROM users")[0]
    assert user["password_hash"].startswith("$argon2id$") and PW not in user["password_hash"]
    raw = c.cookies.get("sid")
    stored = db("SELECT token_hash FROM sessions")[0]["token_hash"]
    assert raw and bytes(stored) != raw.encode() and len(bytes(stored)) == 32, "only SHA-256 is kept"
    print("  OK  Argon2id password hashes; sessions stored as SHA-256 of the cookie")


def test_wrong_email_and_wrong_password_look_identical_then_lock():
    c = fresh()
    signed_up(c)
    c.post("/account/logout", data={"csrf": csrf(c)})
    a = post(c, "/account/login", email="ann@example.com", password="wrong password!")
    b = post(c, "/account/login", email="nobody@example.com", password="wrong password!")
    msg = "That email and password don&#39;t match."
    assert a.status_code == b.status_code == 400 and msg in a.text and msg in b.text
    for _ in range(service.LOCKOUT_FAILS):
        post(c, "/account/login", email="ann@example.com", password="wrong password!")
    locked = post(c, "/account/login", email="ann@example.com", password=PW)
    assert "Too many attempts" in locked.text, "the right password is refused while locked"
    print("  OK  one message for unknown email and wrong password; 10 misses lock for 15 min")


def test_forms_need_the_csrf_token_and_our_origin():
    c = fresh()
    no_token = c.post("/account/login", data={"email": "a@b.co", "password": PW})
    assert no_token.status_code == 403
    cross = c.post("/account/login", data={"csrf": csrf(c), "email": "a@b.co", "password": PW},
                   headers={"Origin": "https://evil.example"})
    assert cross.status_code == 403
    print("  OK  POSTs without the csrf token, or from another origin, are refused")


def test_sign_in_only_redirects_within_the_site():
    c = fresh()
    signed_up(c)
    c.post("/account/logout", data={"csrf": csrf(c)})
    for nxt, want in (("/stocks/AAPL", "/stocks/AAPL"), ("//evil.example", "/"),
                      ("https://evil.example", "/"), ("/\\evil.example", "/")):
        r = post(c, "/account/login", email="ann@example.com", password=PW, next=nxt)
        assert r.status_code == 303 and r.headers["location"] == want, (nxt, r.headers.get("location"))
    print("  OK  ?next= only ever leads to a page on this site")


def test_sign_out_kills_the_session_server_side():
    c = fresh()
    signed_up(c)
    stolen = c.cookies.get("sid")
    c.post("/account/logout", data={"csrf": csrf(c)})
    thief = TestClient(c.app, follow_redirects=False)
    thief.cookies.set("sid", stolen)
    assert thief.get("/account").status_code == 303, "a copied cookie is dead after sign-out"
    print("  OK  signing out deletes the session; a copied cookie stops working")


def test_password_reset_signs_out_everywhere():
    c = fresh()
    signed_up(c)
    other = TestClient(c.app, follow_redirects=False)
    other.get("/account/login")
    post(other, "/account/login", email="ann@example.com", password=PW)
    assert other.get("/account").status_code == 200
    r = post(c, "/account/forgot", email="ann@example.com")
    assert "If an account uses that address" in r.text
    nobody = post(c, "/account/forgot", email="nobody@example.com")
    assert nobody.text == r.text.replace("ann@example.com", "nobody@example.com") or \
        "If an account uses that address" in nobody.text
    token = link_from(mail.outbox[-1], "/account/reset")
    weak = post(c, "/account/reset", token=token, password="short")
    assert weak.status_code == 400
    ok = post(c, "/account/reset", token=token, password="a brand new passphrase")
    assert ok.status_code == 303, "a weak first try didn't use up the link"
    assert other.get("/account").status_code == 303, "the other device was signed out"
    assert post(c, "/account/reset", token=token, password="another new phrase!").status_code == 400
    print("  OK  reset link: weak password retried, then old sessions end; the link works once")


def test_change_password_and_sign_out_other_devices():
    c = fresh()
    signed_up(c)
    other = TestClient(c.app, follow_redirects=False)
    other.get("/account/login")
    post(other, "/account/login", email="ann@example.com", password=PW)
    bad = post(c, "/account/password", current="not it at all", password="a new passphrase")
    assert bad.status_code == 400 and "current password" in bad.text
    good = post(c, "/account/password", current=PW, password="a new passphrase")
    assert good.status_code == 303 and c.get("/account").status_code == 200, "this device stays in"
    assert other.get("/account").status_code == 303, "other devices are out"
    print("  OK  changing the password keeps this device and signs out the rest")


def test_export_and_delete():
    c = fresh()
    signed_up(c)
    data = c.get("/account/export.json").json()
    assert data["account"]["email"] == "ann@example.com"
    assert "password_hash" not in str(data) and "id" not in data["account"]
    refused = post(c, "/account/delete", confirm="nope")
    assert refused.status_code == 400 and db("SELECT COUNT(*) AS n FROM users")[0]["n"] == 1
    gone = post(c, "/account/delete", confirm="DELETE")
    assert gone.status_code == 303
    assert db("SELECT COUNT(*) AS n FROM users")[0]["n"] == 0
    assert db("SELECT COUNT(*) AS n FROM sessions")[0]["n"] == 0, "sessions go with the account"
    print("  OK  data export has no secrets; delete needs 'delete' typed and removes everything")


def test_google_links_only_verified_emails():
    fresh()
    with userdb.connection() as conn:
        mine, _ = service.register(conn, "bo@example.com", PW)
        try:
            service.google_user(conn, "g-attacker", "bo@example.com", False)
            raise AssertionError("an unverified Google email must not link to an account")
        except service.AccountError:
            pass
        linked = service.google_user(conn, "g-123", "bo@example.com", True, "Bo")
        assert linked["id"] == mine["id"] and linked["email_verified_at"] is not None
        assert service.google_user(conn, "g-123", "changed@example.com", True)["id"] == mine["id"]
        new = service.google_user(conn, "g-999", "new@example.com", True, "New")
        assert new["password_hash"] is None and new["id"] != mine["id"]
    print("  OK  Google links an existing account only for a Google-verified email")


def test_account_pages_are_never_cached():
    c = fresh()
    signed_up(c)
    assert c.get("/account").headers.get("cache-control") == "no-store"
    print("  OK  account pages send Cache-Control: no-store")


if __name__ == "__main__":
    if not TEST_URL:
        print("TEST_DATABASE_URL not set (run scripts/setup_userdb.ps1); skipping.\n\n0/0 passed")
        sys.exit(0)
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
