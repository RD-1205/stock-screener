-- Accounts: users, server-side sessions, single-use email tokens, and the
-- failed sign-in log used to slow down password guessing.

CREATE EXTENSION IF NOT EXISTS citext;          -- case-insensitive email

CREATE TABLE users (
    id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    public_id         uuid NOT NULL UNIQUE DEFAULT gen_random_uuid(),   -- the only id that leaves the server
    email             citext NOT NULL UNIQUE CHECK (length(email) <= 254),
    password_hash     text,                     -- Argon2id; NULL for Google-only accounts
    email_verified_at timestamptz,
    google_sub        text UNIQUE,              -- Google's stable account id
    display_name      text CHECK (length(display_name) <= 80),
    created_at        timestamptz NOT NULL DEFAULT now(),
    last_login_at     timestamptz
);

-- Only SHA-256 of each session token is stored: a copy of this table can't
-- be used to sign in as anyone.
CREATE TABLE sessions (
    token_hash   bytea PRIMARY KEY,
    user_id      bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at   timestamptz NOT NULL DEFAULT now(),
    last_seen_at timestamptz NOT NULL DEFAULT now(),
    expires_at   timestamptz NOT NULL,
    user_agent   text CHECK (length(user_agent) <= 300)
);
CREATE INDEX sessions_user ON sessions (user_id);
CREATE INDEX sessions_expiry ON sessions (expires_at);

CREATE TABLE email_tokens (
    token_hash bytea PRIMARY KEY,
    user_id    bigint NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    purpose    text NOT NULL CHECK (purpose IN ('verify', 'reset')),
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    used_at    timestamptz
);
CREATE INDEX email_tokens_user ON email_tokens (user_id, purpose);

-- One row per failed sign-in, keyed by email (any email, existing or not, so
-- the lockout itself can't reveal which accounts exist). Pruned as it's read.
CREATE TABLE auth_failures (
    email citext NOT NULL,
    at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX auth_failures_email ON auth_failures (email, at);
