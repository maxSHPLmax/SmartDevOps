-- 0003: services snapshots (kind = 'services') reuse `snapshot`; restart counts reuse `sample`
-- (metric 'restarts:<unit>'). This index serves the 24-hour restart query.
CREATE INDEX IF NOT EXISTS sample_time ON sample (taken_at);
