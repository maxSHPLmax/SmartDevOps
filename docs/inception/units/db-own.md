# Unit DB-OWN: the board reports its own store

**Status: proposed**   (becomes `approved for build` with the owner's "please implement" and its date)

Depends on: none beyond `main`
Kind: server (small)
Migration: no
Branch: unit/db-own
Build record: D120 (in `decisions-2.md`)

## Why
D118: "smartdevops.sqlite3: cannot read: unable to open database file" is a false problem. The board's store uses WAL with short connections, and the databases helper cannot write `-shm` under its sandbox.

## Reads first
- `CLAUDE.md`; decisions D32 to D38, D118.
- `collect_databases.py` (collector, `problems`, `has_backup`, view), `db_helper.py` (`read_one`, `open_ro`, `wal_files_missing`), `store.py`, `backup.py`, `config.py` (`db_path`, `backup_dir`), `tests/test_databases.py`.

## Rules
1. The databases collector (the app, not root) replaces the helper's entry whose path is the board's own store (`config.db_path`), or adds one if the helper has none, with values it measures itself: size of the file and of `-wal`, `PRAGMA quick_check` through the app's own `Store` connection (read only, within the existing time limits), schema version from `schema_version`, table row counts as for other databases, and the last backup from the newest file in `config.backup_dir` (the app's own folder). `read_mode` says "by the board itself".
2. Any error the helper reported for that path is dropped; an error of the board's own reading is reported as for other databases.
3. The helper, its allow-list and its sandbox do not change.
4. Every earlier rule stays: read-only towards other apps; synthetic data in tests.

## Acceptance criteria
1. A helper entry for the own store with "cannot read" is replaced; no problem is raised for it.
2. Size, integrity, schema version and last backup come from the app's own measurements (test with a temporary store and backup folder).
3. Other databases are untouched.
4. All earlier tests pass.
5. On the Pi (owner checks): after the next databases reading, "smartdevops.sqlite3: cannot read" is gone from "Needs a look".
6. Docs: `docs/architecture.md`, build record D120.

## May touch
`server/smartdevops/collect_databases.py`, `__main__.py` (pass `db_path` and `backup_dir`), `tests/test_databases.py`, `docs/architecture.md`, the D120 row, "Open questions" here.

## Left out
Changing the helper's sandbox; turning WAL off for the store.

## Open questions
(Claude Code writes here when the brief has a gap and does not decide it.)
