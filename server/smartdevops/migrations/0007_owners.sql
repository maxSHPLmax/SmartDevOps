-- PROJ-2 (D141): projects from several GitHub owners. The key of a repository becomes 'owner/name' and both tables
-- get an `owner` column. `project` and `handover` are only a cache of what the board read from GitHub: they are
-- dropped and filled again by the next reading (a minute after the start, or Refresh). Nothing else is lost.
-- The cached repository list pages (settings key github_list) were keyed by path only; the reader now keys them by
-- owner and path (two accounts would share /user/repos), so the old copy is dropped too.
DROP TABLE handover;
DROP TABLE project;

CREATE TABLE project (
    repo TEXT PRIMARY KEY,           -- 'owner/name'
    owner TEXT NOT NULL,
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
    repo TEXT NOT NULL,              -- 'owner/name'
    owner TEXT NOT NULL,
    file TEXT NOT NULL,
    date TEXT,
    title TEXT,
    sha TEXT,
    sections TEXT,
    prompt TEXT,
    body TEXT,
    PRIMARY KEY (repo, file)
);

DELETE FROM settings WHERE key = 'github_list';
