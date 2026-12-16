"""Accounts: sign-up, sign-in, sessions, email tokens, password changes.

All account SQL lives here; routes call these functions and never touch the
database themselves. Every function that acts on a user takes the user's
internal id, which only ever comes from a verified session -- never from a
URL or a form.

Secrets:
- passwords: Argon2id (argon2-cffi defaults), never stored or logged in clear;
- session and email tokens: 256 random bits handed to the browser / email,
  only their SHA-256 stored, so a leaked table can't be replayed.
"""

import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from .. import userdb
from ..personal import watchlists

SESSION_DAYS = 30
SESSION_TOUCH = timedelta(minutes=10)         # how often last_seen_at is updated
TOKEN_TTL = {"verify": timedelta(hours=24), "reset": timedelta(hours=1)}
LOCKOUT_FAILS, LOCKOUT_WINDOW = 10, timedelta(minutes=15)
PASSWORD_MIN, PASSWORD_MAX = 10, 128          # the max stops multi-MB "passwords" tying up Argon2

_ph = PasswordHasher()
# Verifying against this when the email doesn't exist makes a wrong email take
# as long as a wrong password, so timing doesn't reveal who has an account.
_DUMMY_HASH = _ph.hash(secrets.token_urlsafe(16))
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")


class AccountError(ValueError):
    """A problem the person can fix; the message is safe to show them."""


def now():
    return datetime.now(timezone.utc)


def _digest(token):
    return hashlib.sha256(token.encode("ascii")).digest()


def new_token():
    return secrets.token_urlsafe(32)


# ------------------------------------------------------------------ validation

def clean_email(email):
    email = (email or "").strip()
    if len(email) > 254 or not EMAIL_RE.match(email):
        raise AccountError("Enter a valid email address.")
    return email


def check_password(password, email=""):
    if len(password or "") < PASSWORD_MIN:
        raise AccountError(f"Use at least {PASSWORD_MIN} characters.")
    if len(password) > PASSWORD_MAX:
        raise AccountError(f"Use at most {PASSWORD_MAX} characters.")
    if email and password.strip().lower() == email.strip().lower():
        raise AccountError("Your password can't be your email address.")
    return password


def public(user):
    """The fields a template may show. Never the hash or internal ids."""
    if not user:
        return None
    return {"public_id": str(user["public_id"]), "email": user["email"],
            "display_name": user.get("display_name") or user["email"].split("@")[0],
            "verified": user.get("email_verified_at") is not None,
            "has_password": user.get("password_hash") is not None,
            "google": user.get("google_sub") is not None,
            "created_at": user.get("created_at")}


# ------------------------------------------------------------------ users

def get_user(conn, user_id):
    return conn.execute("SELECT * FROM users WHERE id = %s", (user_id,)).fetchone()


def find_by_email(conn, email):
    return conn.execute("SELECT * FROM users WHERE email = %s", (email,)).fetchone()


def register(conn, email, password):
    """Create an unverified account. Returns (user, created). When the email
    is already taken nothing is created and created is False; the caller
    shows the same "check your email" page either way, so sign-up can't be
    used to find out who has an account."""
    email = clean_email(email)
    check_password(password, email)
    existing = find_by_email(conn, email)
    if existing:
        return existing, False
    user = conn.execute(
        "INSERT INTO users (email, password_hash) VALUES (%s, %s) RETURNING *",
        (email, _ph.hash(password))).fetchone()
    return user, True


def _recent_failures(conn, email):
    conn.execute("DELETE FROM auth_failures WHERE at < %s", (now() - LOCKOUT_WINDOW,))
    return conn.execute("SELECT COUNT(*) AS n FROM auth_failures WHERE email = %s",
                        (email,)).fetchone()["n"]


def authenticate(conn, email, password):
    """(user, None) or (None, message), one message for every failure (no
    such email, wrong password, Google-only account). Failures are returned,
    not raised, so the transaction commits and the failed attempt is counted:
    raising would roll the count back and the lockout would never trigger."""
    fail = "That email and password don't match."
    try:
        email = clean_email(email)
    except AccountError:
        return None, fail
    if _recent_failures(conn, email) >= LOCKOUT_FAILS:
        return None, "Too many attempts. Wait 15 minutes, or reset your password."
    user = find_by_email(conn, email)
    stored = user["password_hash"] if user and user["password_hash"] else _DUMMY_HASH
    try:
        _ph.verify(stored, (password or "")[:PASSWORD_MAX])
        ok = user is not None and user["password_hash"] is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        ok = False
    if not ok:
        conn.execute("INSERT INTO auth_failures (email) VALUES (%s)", (email,))
        return None, fail
    if _ph.check_needs_rehash(user["password_hash"]):
        conn.execute("UPDATE users SET password_hash = %s WHERE id = %s",
                     (_ph.hash(password), user["id"]))
    conn.execute("DELETE FROM auth_failures WHERE email = %s", (email,))
    conn.execute("UPDATE users SET last_login_at = now() WHERE id = %s", (user["id"],))
    return user, None


def set_password(conn, user_id, password):
    user = get_user(conn, user_id)
    check_password(password, user["email"])
    conn.execute("UPDATE users SET password_hash = %s WHERE id = %s", (_ph.hash(password), user_id))


def change_password(conn, user_id, current, new):
    user = get_user(conn, user_id)
    if user["password_hash"]:
        try:
            _ph.verify(user["password_hash"], (current or "")[:PASSWORD_MAX])
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            raise AccountError("Your current password isn't right.") from None
    set_password(conn, user_id, new)


def delete_user(conn, user_id):
    """Everything the user owns goes with them (ON DELETE CASCADE)."""
    conn.execute("DELETE FROM users WHERE id = %s", (user_id,))


def export(conn, user_id):
    """Everything we hold about a person, for 'download my data'."""
    u = get_user(conn, user_id)
    out = {"account": {k: (v.isoformat() if hasattr(v, "isoformat") else v)
                       for k, v in public(u).items()},
           "sessions": [{"created_at": r["created_at"].isoformat(),
                         "last_seen_at": r["last_seen_at"].isoformat(),
                         "user_agent": r["user_agent"]}
                        for r in conn.execute("SELECT * FROM sessions WHERE user_id = %s "
                                              "ORDER BY created_at", (user_id,))]}
    out["watchlists"] = watchlists.export(conn, user_id)
    return out


# ------------------------------------------------------------------ sessions

def create_session(conn, user_id, user_agent=""):
    """A fresh token at every sign-in, so a token planted before sign-in
    (session fixation) is worthless after it."""
    token = new_token()
    conn.execute("INSERT INTO sessions (token_hash, user_id, expires_at, user_agent) "
                 "VALUES (%s, %s, %s, %s)",
                 (_digest(token), user_id, now() + timedelta(days=SESSION_DAYS),
                  (user_agent or "")[:300]))
    return token


def session_user(conn, token):
    """The signed-in user for a session cookie, or None."""
    if not token or len(token) > 100:
        return None
    row = conn.execute(
        "SELECT s.last_seen_at, s.expires_at, u.* FROM sessions s JOIN users u ON u.id = s.user_id "
        "WHERE s.token_hash = %s", (_digest(token),)).fetchone()
    if not row:
        return None
    if row["expires_at"] <= now():
        conn.execute("DELETE FROM sessions WHERE token_hash = %s", (_digest(token),))
        return None
    if now() - row["last_seen_at"] > SESSION_TOUCH:
        conn.execute("UPDATE sessions SET last_seen_at = now() WHERE token_hash = %s",
                     (_digest(token),))
    return row


def end_session(conn, token):
    if token:
        conn.execute("DELETE FROM sessions WHERE token_hash = %s", (_digest(token),))


def end_all_sessions(conn, user_id, keep_token=None):
    if keep_token:
        conn.execute("DELETE FROM sessions WHERE user_id = %s AND token_hash <> %s",
                     (user_id, _digest(keep_token)))
    else:
        conn.execute("DELETE FROM sessions WHERE user_id = %s", (user_id,))


# ------------------------------------------------------------------ email tokens

def issue_token(conn, user_id, purpose):
    """A single-use link token. Issuing a new one retires older ones of the
    same purpose, so only the latest email's link works."""
    conn.execute("UPDATE email_tokens SET used_at = now() WHERE user_id = %s AND purpose = %s "
                 "AND used_at IS NULL", (user_id, purpose))
    token = new_token()
    conn.execute("INSERT INTO email_tokens (token_hash, user_id, purpose, expires_at) "
                 "VALUES (%s, %s, %s, %s)",
                 (_digest(token), user_id, purpose, now() + TOKEN_TTL[purpose]))
    return token


def consume_token(conn, token, purpose):
    """The user id the token was for, marking it used; None if it's unknown,
    expired, already used or for something else. One UPDATE, so two clicks
    on the same link can't both succeed."""
    if not token or len(token) > 100:
        return None
    row = conn.execute(
        "UPDATE email_tokens SET used_at = now() WHERE token_hash = %s AND purpose = %s "
        "AND used_at IS NULL AND expires_at > now() RETURNING user_id",
        (_digest(token), purpose)).fetchone()
    return row["user_id"] if row else None


def mark_verified(conn, user_id):
    conn.execute("UPDATE users SET email_verified_at = COALESCE(email_verified_at, now()) "
                 "WHERE id = %s", (user_id,))


# ------------------------------------------------------------------ Google

def google_user(conn, sub, email, email_verified, name=""):
    """Sign in with Google: the account already linked to this Google id; or
    an existing account with the same email, linked now -- only when Google
    says it verified that email, so nobody can take over an account by
    creating a Google login for someone else's address; or a new account."""
    user = conn.execute("SELECT * FROM users WHERE google_sub = %s", (sub,)).fetchone()
    if user:
        return user
    if not email_verified:
        raise AccountError("Google hasn't verified that email address, so we can't use it.")
    email = clean_email(email)
    user = find_by_email(conn, email)
    if user:
        return conn.execute(
            "UPDATE users SET google_sub = %s, email_verified_at = COALESCE(email_verified_at, now()) "
            "WHERE id = %s RETURNING *", (sub, user["id"])).fetchone()
    return conn.execute(
        "INSERT INTO users (email, google_sub, email_verified_at, display_name) "
        "VALUES (%s, %s, now(), %s) RETURNING *", (email, sub, (name or "")[:80] or None)).fetchone()
