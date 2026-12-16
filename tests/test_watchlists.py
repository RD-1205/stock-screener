"""Watchlists against a real Postgres (TEST_DATABASE_URL) and a fixture
market database: first-list auto-create, add/remove, validation, limits,
rename/delete, isolation between users (no IDOR), CSRF, sign-in redirects,
export, account deletion, and no price columns in the public demo.

Skips (passes with a note) when TEST_DATABASE_URL isn't set.
"""

import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests import test_accounts as ta  # noqa: E402  (sets DATABASE_URL, loads .env)

TEST_URL = ta.TEST_URL
DEMO_CHILD = "--demo-child" in sys.argv


def _market_db():
    """A small SQLite market database (the test fixtures) for ticker lookups."""
    from screener import db
    from tests.make_fixtures import write_all, seed_db
    tmp = tempfile.mkdtemp()
    write_all(os.path.join(tmp, "fixtures"))
    path = os.path.join(tmp, "market.db")
    conn = db.connect(path)
    db.init(conn)
    seed_db(conn, os.path.join(tmp, "fixtures"))
    conn.close()
    os.environ["SCREENER_DB"] = path


if TEST_URL:
    _market_db()

from web import userdb  # noqa: E402
from web.personal import watchlists as wl  # noqa: E402

post, signed_up, db, csrf = ta.post, ta.signed_up, ta.db, ta.csrf


def uid(email="ann@example.com"):
    return db("SELECT id FROM users WHERE email = %s", email)[0]["id"]


def first_list(email="ann@example.com"):
    return db("SELECT id FROM watchlists WHERE user_id = %s ORDER BY id", uid(email))[0]["id"]


def other_client(email="bob@example.com"):
    from fastapi.testclient import TestClient
    from web.app import app
    c = TestClient(app, follow_redirects=False)
    c.get("/account/login")
    signed_up(c, email)
    return c


# ---------------------------------------------------------------- tests

def test_first_visit_creates_a_list():
    c = ta.fresh()
    signed_up(c)
    r = c.get("/account/watchlists")
    assert r.status_code == 200 and "My watchlist" in r.text and "This list is empty" in r.text
    assert r.headers["cache-control"] == "no-store"
    assert len(db("SELECT 1 FROM watchlists")) == 1
    c.get("/account/watchlists")
    assert len(db("SELECT 1 FROM watchlists")) == 1, "visiting again must not add lists"
    print("  OK  first visit auto-creates 'My watchlist' once")


def test_add_remove_and_duplicates():
    c = ta.fresh()
    signed_up(c)
    c.get("/account/watchlists")
    lid = first_list()
    r = post(c, "/account/watchlists/add", list_id=lid, ticker="modt")
    assert r.status_code == 303 and r.headers["location"] == f"/account/watchlists?list={lid}"
    post(c, "/account/watchlists/add", list_id=lid, ticker="MODT")
    assert [r["ticker"] for r in db("SELECT ticker FROM watchlist_items")] == ["MODT"], "duplicate is a no-op"
    page = c.get(f"/account/watchlists?list={lid}").text
    assert "/stocks/MODT" in page and "Net margin" in page and "Price" in page
    post(c, "/account/watchlists/remove", list_id=lid, ticker="MODT")
    assert db("SELECT 1 FROM watchlist_items") == []
    print("  OK  add (case-insensitive), duplicate no-op, page shows the row, remove")


def test_unknown_ticker_rejected():
    c = ta.fresh()
    signed_up(c)
    c.get("/account/watchlists")
    lid = first_list()
    for bad in ("NOPE", "", "x" * 40, "A;DROP", "../etc"):
        r = post(c, "/account/watchlists/add", list_id=lid, ticker=bad)
        assert r.status_code == 303 and "e=unknown" in r.headers["location"], (bad, r.headers["location"])
    assert db("SELECT 1 FROM watchlist_items") == []
    assert "don&#39;t have that company" in c.get(f"/account/watchlists?list={lid}&e=unknown").text
    print("  OK  unknown or malformed tickers are refused")


def test_limits():
    c = ta.fresh()
    signed_up(c)
    with userdb.connection() as conn:
        user = uid()
        wl.lists(conn, user)
        for i in range(wl.MAX_LISTS - 1):
            wl.create(conn, user, f"List {i}")
        for bad, code in (("One more", "max_lists"),):
            try:
                wl.create(conn, user, bad)
                raise AssertionError("21st list allowed")
            except wl.WatchlistError as e:
                assert e.code == code
        lid = wl.lists(conn, user)[0]["id"]
        conn.execute("INSERT INTO watchlist_items (watchlist_id, ticker) "
                     "SELECT %s, 'T' || g FROM generate_series(1, %s) g", (lid, wl.MAX_TICKERS))
        try:
            wl.add(conn, user, lid, "MODT")
            raise AssertionError("201st ticker allowed")
        except wl.WatchlistError as e:
            assert e.code == "max_tickers"
        for name in ("", "   ", "x" * 41):
            try:
                wl.create(conn, user, name)
                raise AssertionError(f"name {name!r} allowed")
            except wl.WatchlistError as e:
                assert e.code == "name"
    print("  OK  20 lists, 200 tickers and 1-40 character names are enforced")


def test_rename_delete_and_last_list():
    c = ta.fresh()
    signed_up(c)
    c.get("/account/watchlists")
    lid = first_list()
    post(c, "/account/watchlists/new", name="Tech")
    post(c, "/account/watchlists/new", name="tech")
    assert [r["name"] for r in db("SELECT name FROM watchlists ORDER BY id")] == ["My watchlist", "Tech"], "names are unique ignoring case"
    r = post(c, "/account/watchlists/rename", list_id=lid, name="  Core   holdings ")
    assert r.status_code == 303
    assert db("SELECT name FROM watchlists WHERE id = %s", lid)[0]["name"] == "Core holdings"
    r = post(c, "/account/watchlists/rename", list_id=lid, name="TECH")
    assert "e=dup" in r.headers["location"]
    post(c, "/account/watchlists/add", list_id=lid, ticker="MODT")
    post(c, "/account/watchlists/delete", list_id=lid)
    assert len(db("SELECT 1 FROM watchlists")) == 1 and db("SELECT 1 FROM watchlist_items") == []
    r = post(c, "/account/watchlists/delete", list_id=first_list())
    assert "e=last" in r.headers["location"] and len(db("SELECT 1 FROM watchlists")) == 1
    print("  OK  rename, case-insensitive duplicates, delete cascades, last list is kept")


def test_other_users_lists_are_invisible():
    a = ta.fresh()
    signed_up(a)
    a.get("/account/watchlists")
    lid = first_list()
    post(a, "/account/watchlists/add", list_id=lid, ticker="MODT")
    b = other_client()
    b.get("/account/watchlists")
    assert a.get(f"/account/watchlists?list={lid}").status_code == 200
    assert b.get(f"/account/watchlists?list={lid}").status_code == 404
    assert b.get("/account/watchlists?list=999999").status_code == 404
    for path, extra in (("add", {"ticker": "LEGC"}), ("remove", {"ticker": "MODT"}),
                        ("rename", {"name": "Mine now"}), ("delete", {})):
        r = post(b, f"/account/watchlists/{path}", list_id=lid, **extra)
        assert r.status_code == 404, (path, r.status_code)
    assert [r["ticker"] for r in db("SELECT ticker FROM watchlist_items")] == ["MODT"]
    assert db("SELECT name FROM watchlists WHERE id = %s", lid)[0]["name"] == "My watchlist"
    print("  OK  another user's list id is 404 for view, add, remove, rename and delete")


def test_csrf_and_sign_in_required():
    c = ta.fresh()
    signed_up(c)
    c.get("/account/watchlists")
    lid = first_list()
    r = c.post("/account/watchlists/add", data={"list_id": lid, "ticker": "MODT"})
    assert r.status_code == 403 and db("SELECT 1 FROM watchlist_items") == []
    r = c.post("/account/watchlists/new", data={"csrf": "wrong", "name": "x"})
    assert r.status_code == 403
    from fastapi.testclient import TestClient
    from web.app import app
    out = TestClient(app, follow_redirects=False)
    r = out.get("/account/watchlists")
    assert r.status_code == 303 and r.headers["location"].startswith("/account/login?next=")
    out.get("/account/login")
    r = out.post("/account/watchlists/add", data={"csrf": out.cookies.get("csrf"), "list_id": lid, "ticker": "MODT"})
    assert r.status_code == 303 and "/account/login" in r.headers["location"]
    assert db("SELECT 1 FROM watchlist_items") == []
    print("  OK  forms need the CSRF token; signed-out visitors are sent to sign in")


def test_company_page_control():
    c = ta.fresh()
    html = c.get("/stocks/MODT").text
    assert "/account/login?next=/stocks/MODT" in html and "Watch" in html
    signed_up(c)
    html = c.get("/stocks/MODT").text
    assert 'action="/account/watchlists/add"' in html
    post(c, "/account/watchlists/add", ticker="MODT", next="/stocks/MODT")
    assert 'action="/account/watchlists/remove"' in c.get("/stocks/MODT").text
    r = post(c, "/account/watchlists/add", ticker="LEGC", next="//evil.example")
    assert r.headers["location"] == "/", "open redirects are refused"
    assert c.get("/stocks/MODT").headers["cache-control"] == "private, no-cache"
    print("  OK  company page shows sign-in link, add form, then remove; next= is same-site only")


def test_export_and_account_deletion():
    c = ta.fresh()
    signed_up(c)
    c.get("/account/watchlists")
    lid = first_list()
    post(c, "/account/watchlists/add", list_id=lid, ticker="MODT")
    data = c.get("/account/export.json").json()
    assert data["watchlists"] == [{"name": "My watchlist", "created_at": data["watchlists"][0]["created_at"],
                                   "tickers": ["MODT"]}]
    assert post(c, "/account/delete", confirm="delete").status_code == 303
    assert db("SELECT 1 FROM watchlists") == [] and db("SELECT 1 FROM watchlist_items") == []
    print("  OK  export lists the watchlists; deleting the account removes them")


def test_public_demo_has_no_prices():
    env = dict(os.environ, SCREENER_PUBLIC_DEMO="1", SCREENER_DB=os.environ["SCREENER_DB"])
    p = subprocess.run([sys.executable, os.path.abspath(__file__), "--demo-child"],
                       env=env, capture_output=True, text=True, timeout=300)
    assert p.returncode == 0 and "DEMO-OK" in p.stdout, p.stdout[-800:] + p.stderr[-800:]
    print("  OK  public demo: watchlist page has no price or change columns (subprocess)")


def demo_child():
    c = ta.fresh()
    signed_up(c)
    c.get("/account/watchlists")
    post(c, "/account/watchlists/add", list_id=first_list(), ticker="MODT")
    html = c.get("/account/watchlists").text
    assert "/stocks/MODT" in html and "Revenue (TTM)" in html
    for bad in ("<th>Price</th>", "<th>Change</th>", "/logo/", "last close", "Mkt cap"):
        assert bad not in html, bad
    print("DEMO-OK")


if __name__ == "__main__":
    if not TEST_URL:
        print("TEST_DATABASE_URL not set (run scripts/setup_userdb.ps1); skipping.\n\n0/0 passed")
        sys.exit(0)
    if DEMO_CHILD:
        demo_child()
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
