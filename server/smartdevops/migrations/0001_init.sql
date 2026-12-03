-- 0001: the store itself. Collector tables come with S1.
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,   -- SHA-256 of the cookie value; the value itself is never stored
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
