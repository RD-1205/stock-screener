"""The only module that talks to the user database (Postgres).

Accounts, sessions, watchlists, settings and paper trading live here; market
data stays in the SQLite file. Everything else goes through `connection()`:

    with userdb.connection() as conn:          # commits on success, rolls back on error
        conn.execute("SELECT ... WHERE user_id = %s", (uid,))

  DATABASE_URL   postgresql://user:password@host:5432/dbname   (in .env)

Schema changes are numbered SQL files in migrations/, applied once each, in
order, at start-up (`migrate()`), and recorded in schema_migrations.
"""

import contextlib
import glob
import os
import queue
import threading

import psycopg
from psycopg.rows import dict_row

HERE = os.path.dirname(os.path.abspath(__file__))
MIGRATIONS = os.path.join(os.path.dirname(HERE), "migrations")
POOL_SIZE = int(os.environ.get("USERDB_POOL", "5"))
_MIGRATE_LOCK = 742_115_001                    # pg_advisory_lock key: one migrator at a time


class Unavailable(RuntimeError):
    """No DATABASE_URL, or Postgres isn't answering. Pages that need an
    account show a friendly message instead of a 500."""


def url():
    return os.environ.get("DATABASE_URL", "").strip()


def configured():
    return bool(url())


class _Pool:
    """A few long-lived connections handed out one at a time. Tiny on purpose:
    the site is small, and psycopg's pool package isn't worth a dependency."""

    def __init__(self, dsn, size):
        self.dsn, self.size = dsn, size
        self.free = queue.LifoQueue()
        self.made = 0
        self.lock = threading.Lock()

    def _new(self):
        try:
            return psycopg.connect(self.dsn, row_factory=dict_row, connect_timeout=5)
        except psycopg.OperationalError as e:
            raise Unavailable("user database not reachable") from e

    def get(self):
        try:
            conn = self.free.get_nowait()
        except queue.Empty:
            with self.lock:
                grow = self.made < self.size
                if grow:
                    self.made += 1
            if not grow:
                conn = self.free.get(timeout=10)
            else:
                try:
                    return self._new()
                except Unavailable:
                    with self.lock:
                        self.made -= 1
                    raise
        if conn.closed or conn.broken:
            conn = self._new()
        return conn

    def put(self, conn):
        if conn.closed or conn.broken:
            with self.lock:
                self.made -= 1
            return
        self.free.put(conn)

    def close(self):
        while True:
            try:
                self.free.get_nowait().close()
            except queue.Empty:
                break
        self.made = 0


_pool = None
_pool_lock = threading.Lock()


def _get_pool():
    global _pool
    if _pool is None or _pool.dsn != url():
        if not configured():
            raise Unavailable("DATABASE_URL is not set")
        with _pool_lock:
            if _pool is None or _pool.dsn != url():
                if _pool is not None:
                    _pool.close()
                _pool = _Pool(url(), POOL_SIZE)
    return _pool


@contextlib.contextmanager
def connection():
    """A connection inside one transaction: committed if the block finishes,
    rolled back if it raises."""
    pool = _get_pool()
    conn = pool.get()
    try:
        with conn.transaction():
            yield conn
    finally:
        pool.put(conn)


def reset_pool():
    """Drop pooled connections (tests switch DATABASE_URL between databases)."""
    global _pool
    with _pool_lock:
        if _pool is not None:
            _pool.close()
        _pool = None


def migration_files():
    return sorted(glob.glob(os.path.join(MIGRATIONS, "[0-9][0-9][0-9]_*.sql")))


def migrate(log=print):
    """Apply every migration not yet recorded, each in its own transaction.
    Returns the versions applied. Safe with several processes starting at
    once: an advisory lock lets one migrate while the others wait."""
    applied = []
    with connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (_MIGRATE_LOCK,))
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations ("
                     "version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())")
        done = {r["version"] for r in conn.execute("SELECT version FROM schema_migrations")}
        for path in migration_files():
            version = os.path.basename(path)[:-4]
            if version in done:
                continue
            with open(path, encoding="utf-8") as f:
                sql = f.read()
            with conn.transaction():
                conn.execute(sql)
                conn.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (version,))
            applied.append(version)
            log(f"userdb: applied migration {version}")
    return applied
