-- PROJ-1 (D132 to D138): projects and handovers read from GitHub, kept in the board's own store.
CREATE TABLE project (
    repo TEXT PRIMARY KEY,
    private INTEGER NOT NULL DEFAULT 0,
    description TEXT,
    default_branch TEXT,
    pushed_at TEXT,
    what TEXT,
    units INTEGER,
    open_prs INTEGER,
    unmerged TEXT,
    etag TEXT,
    details_at TEXT,
    error TEXT
);

CREATE TABLE handover (
    repo TEXT NOT NULL,
    file TEXT NOT NULL,
    date TEXT,
    title TEXT,
    sha TEXT,
    sections TEXT,
    prompt TEXT,
    body TEXT,
    PRIMARY KEY (repo, file)
);
