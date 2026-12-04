-- 0005: alerts (ALERT-1, D99 to D107). One row per "Needs a look" item the board has seen (key = area and
-- title with numbers ignored); the title is kept for the page only and never goes into a message.
-- alert_sent keeps the exact text of each message for 7 days.
CREATE TABLE IF NOT EXISTS alert_item (
    key TEXT PRIMARY KEY,
    area TEXT NOT NULL,
    level TEXT NOT NULL,
    title TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    last_sent TEXT,
    muted_until TEXT,
    open INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS alert_sent (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    result TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS alert_sent_at ON alert_sent (at);
