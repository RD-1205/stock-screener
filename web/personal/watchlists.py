"""Watchlists. Every function takes `conn, user_id` and scopes every query by
user_id, so a list id that belongs to someone else behaves exactly like one
that doesn't exist (NotFound) -- no way to probe or touch another user's list."""

import re

from web.core import get_conn

MAX_LISTS = 20
MAX_TICKERS = 200
DEFAULT_NAME = "My watchlist"

MESSAGES = {
    "name": "Give the list a name of 1 to 40 characters.",
    "dup": "You already have a list with that name.",
    "max_lists": f"You can have up to {MAX_LISTS} lists.",
    "max_tickers": f"A list can hold up to {MAX_TICKERS} companies.",
    "unknown": "We don't have that company. Search by ticker, for example AAPL.",
    "last": "You need at least one list, so this one can't be deleted.",
}


class WatchlistError(Exception):
    def __init__(self, code):
        super().__init__(MESSAGES.get(code, code))
        self.code = code


class NotFound(WatchlistError):
    def __init__(self):
        super().__init__("notfound")


def _lock(conn, user_id):
    """Serialise this user's writes so two tabs can't both slip past a limit."""
    conn.execute("SELECT 1 FROM users WHERE id = %s FOR UPDATE", (user_id,))


def _name(name):
    name = " ".join((name or "").split())
    if not 1 <= len(name) <= 40:
        raise WatchlistError("name")
    return name


def lists(conn, user_id):
    """The user's lists with their ticker counts. The first visit creates one."""
    q = ("SELECT w.id, w.name, w.position, (SELECT count(*) FROM watchlist_items i "
         "WHERE i.watchlist_id = w.id) AS n FROM watchlists w WHERE w.user_id = %s "
         "ORDER BY w.position, w.id")
    rows = conn.execute(q, (user_id,)).fetchall()
    if not rows:
        conn.execute("INSERT INTO watchlists (user_id, name) VALUES (%s, %s) "
                     "ON CONFLICT DO NOTHING", (user_id, DEFAULT_NAME))
        rows = conn.execute(q, (user_id,)).fetchall()
    return rows


def get(conn, user_id, list_id):
    try:
        list_id = int(list_id)
    except (TypeError, ValueError):
        raise NotFound() from None
    row = conn.execute("SELECT id, name FROM watchlists WHERE id = %s AND user_id = %s",
                       (list_id, user_id)).fetchone() if list_id < 2**62 else None
    if not row:
        raise NotFound()
    return row


def create(conn, user_id, name):
    name = _name(name)
    _lock(conn, user_id)
    count, top = conn.execute("SELECT count(*) AS c, coalesce(max(position), 0) AS m "
                              "FROM watchlists WHERE user_id = %s", (user_id,)).fetchone().values()
    if count >= MAX_LISTS:
        raise WatchlistError("max_lists")
    row = conn.execute("INSERT INTO watchlists (user_id, name, position) VALUES (%s, %s, %s) "
                       "ON CONFLICT DO NOTHING RETURNING id", (user_id, name, top + 1)).fetchone()
    if not row:
        raise WatchlistError("dup")
    return row["id"]


def rename(conn, user_id, list_id, name):
    name = _name(name)
    get(conn, user_id, list_id)
    row = conn.execute("UPDATE watchlists SET name = %s WHERE id = %s AND user_id = %s "
                       "AND NOT EXISTS (SELECT 1 FROM watchlists WHERE user_id = %s "
                       "AND lower(name) = lower(%s) AND id <> %s) RETURNING id",
                       (name, list_id, user_id, user_id, name, list_id)).fetchone()
    if not row:
        raise WatchlistError("dup")


def delete(conn, user_id, list_id):
    get(conn, user_id, list_id)
    _lock(conn, user_id)
    if conn.execute("SELECT count(*) AS c FROM watchlists WHERE user_id = %s",
                    (user_id,)).fetchone()["c"] <= 1:
        raise WatchlistError("last")
    conn.execute("DELETE FROM watchlists WHERE id = %s AND user_id = %s", (list_id, user_id))


def tickers(conn, user_id, list_id):
    get(conn, user_id, list_id)
    return [r["ticker"] for r in conn.execute(
        "SELECT ticker FROM watchlist_items WHERE watchlist_id = %s "
        "ORDER BY added_at DESC, ticker", (list_id,))]


def known(ticker):
    """Is it a company in the market database? (Same lookup as /stocks/{ticker}.)"""
    return get_conn().execute("SELECT 1 FROM snapshot WHERE ticker = ?", (ticker,)).fetchone() is not None


def add(conn, user_id, list_id, ticker):
    """True if added, False if it was already there."""
    ticker = (ticker or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9.\-]{1,10}", ticker) or not known(ticker):
        raise WatchlistError("unknown")
    get(conn, user_id, list_id)
    _lock(conn, user_id)
    if conn.execute("SELECT 1 FROM watchlist_items WHERE watchlist_id = %s AND ticker = %s",
                    (list_id, ticker)).fetchone():
        return False
    if conn.execute("SELECT count(*) AS c FROM watchlist_items WHERE watchlist_id = %s",
                    (list_id,)).fetchone()["c"] >= MAX_TICKERS:
        raise WatchlistError("max_tickers")
    conn.execute("INSERT INTO watchlist_items (watchlist_id, ticker) VALUES (%s, %s)",
                 (list_id, ticker))
    return True


def remove(conn, user_id, list_id, ticker):
    get(conn, user_id, list_id)
    conn.execute("DELETE FROM watchlist_items WHERE watchlist_id = %s AND ticker = %s",
                 (list_id, (ticker or "").strip().upper()))


def first_list_id(conn, user_id):
    return lists(conn, user_id)[0]["id"]


def membership(conn, user_id, ticker):
    """For the add-to-watchlist control: the user's lists, plus the ids of
    those that already hold `ticker`."""
    ls = lists(conn, user_id)
    have = {r["watchlist_id"] for r in conn.execute(
        "SELECT i.watchlist_id FROM watchlist_items i JOIN watchlists w ON w.id = i.watchlist_id "
        "WHERE w.user_id = %s AND i.ticker = %s", (user_id, ticker.upper()))}
    return {"lists": ls, "have": have}


def export(conn, user_id):
    out = []
    for w in conn.execute("SELECT id, name, created_at FROM watchlists WHERE user_id = %s "
                          "ORDER BY position, id", (user_id,)).fetchall():
        out.append({"name": w["name"], "created_at": w["created_at"].isoformat(),
                    "tickers": [r["ticker"] for r in conn.execute(
                        "SELECT ticker FROM watchlist_items WHERE watchlist_id = %s "
                        "ORDER BY added_at, ticker", (w["id"],))]})
    return out
