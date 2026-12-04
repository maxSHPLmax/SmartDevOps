-- 0004: agent access (AG-2, D88, D90, D93). Tokens are stored only as SHA-256 hashes; the call log keeps
-- time, token name, method, tool, argument names and the result, never answers or argument values.
CREATE TABLE IF NOT EXISTS agent_token (
    name TEXT PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    last_used_at TEXT
);
CREATE TABLE IF NOT EXISTS agent_call (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    token_name TEXT NOT NULL,
    method TEXT,
    tool TEXT,
    args TEXT,
    result TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS agent_call_at ON agent_call (at);
