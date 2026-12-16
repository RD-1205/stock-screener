-- Watchlists: several named lists per user, each a set of tickers. Limits
-- (20 lists, 200 tickers) are enforced in web/personal/watchlists.py.

CREATE TABLE watchlists (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id    bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name       text NOT NULL CHECK (length(name) BETWEEN 1 AND 40),
    position   integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX watchlists_user_name ON watchlists (user_id, lower(name));

CREATE TABLE watchlist_items (
    watchlist_id bigint NOT NULL REFERENCES watchlists(id) ON DELETE CASCADE,
    ticker       text NOT NULL CHECK (length(ticker) BETWEEN 1 AND 10 AND ticker = upper(ticker)),
    added_at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (watchlist_id, ticker)
);
