-- 0002: snapshots of collected state and trend samples (S1, D16).
CREATE TABLE IF NOT EXISTS snapshot (
    id       INTEGER PRIMARY KEY,
    taken_at TEXT NOT NULL,
    kind     TEXT NOT NULL,          -- collector name, e.g. host
    json     TEXT NOT NULL           -- masked state as JSON
);
CREATE INDEX IF NOT EXISTS snapshot_kind_time ON snapshot (kind, taken_at);

CREATE TABLE IF NOT EXISTS sample (
    taken_at TEXT NOT NULL,
    metric   TEXT NOT NULL,          -- cpu, mem, disk_root, disk_root_used, disk_backup, temp
    value    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS sample_metric_time ON sample (metric, taken_at);
