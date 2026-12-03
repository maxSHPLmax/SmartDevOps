# Unit S3b: databases found automatically

**Status: approved for build** (owner: "please implement S3b", 3 Dec 2026; mock 05 approved, D36)

Depends on: S3
Kind: root helper, collector and front end
Migration: no (snapshots keep `kind = 'databases'`)
Branch: unit/s3b-databases-auto
Build record: D37

## Reads first
- `CLAUDE.md`; decisions D24, D26, D32 to D36; mocks `04-databases.html` and `05-databases-auto.html`.
- `db_helper.py`, `collect_databases.py`, `ports_helper.py` (how it maps a pid to a unit), `web/databases.js`, the S3 brief and its open questions.

## Rules
1. **Search** (D36): the helper walks `/var/lib`, `/srv`, `/opt` and `/home/*` (and `/root` is not searched), at most 5 folders deep, without following symlinks and without crossing into another file system. It skips hidden folders (name starts with `.`), folders named `cache`, `Cache`, `tmp`, `node_modules`, `.git`, `__pycache__`, and the system folders in a fixed list in the code (at least `/var/lib/dpkg`, `/var/lib/apt`, `/var/lib/PackageKit`, `/var/lib/snapd`, `/var/lib/wtmpdb`, `/var/lib/systemd`, `/var/lib/smartdevops-*`). A file counts only if its first 16 bytes are the SQLite header; size 0 counts as an empty leftover. A time limit (30 s) and a file limit (2000 candidates) end the walk early and the page says so.
2. **In use by**: the helper reads `/proc/<pid>/fd` links (paths only) and maps the pid to its unit by `/proc/<pid>/cgroup`, as the ports helper does; never the command line or the environment. A database held open by a unit shows that unit; otherwise "not in use".
3. **Database or copy**: a file whose name holds `copy`, `backup`, `bak`, `old`, `orig`, `before`, `pre-update` or a date or time stamp, or that has the same table set as another file found in the same folder and is not held open, is a copy of that database ("Belongs to"). A file in a folder under `/var/lib/<name>` or `/opt/<name>` with no unit of that name any more is a "leftover of a removed app". Copies and leftovers are not opened; they show path, size, time, kind.
4. **Backups**: for each database, files on the backup mount (from `SDO_BACKUP_DIR`'s parent, or the `backup` override) whose name starts with the database's file stem, searched 2 levels deep; newest one's name, size and time and the count. Nothing is opened.
5. **Overrides**: `databases.conf` (D34 format) becomes optional. A listed line sets the name, app and backup folder of that path, or adds a path outside the searched folders; `ignore <path>` hides a file. Discovery runs with or without the file.
6. **New and gone**: the collector marks a database not seen in the previous snapshot as new (`first_seen`, badge for 7 days, one info item in "Needs a look"); a database no longer found stays as "gone" for 7 days, then drops out.
7. Every other S3 rule stays: read-only opens, never `immutable=1`, WAL files without `-wal`/`-shm` not opened, no rows, everything masked.
8. **Page** as mock 05: tiles (New this week replaces Not listed), view buttons All, Problems, New, In use, Not in use; "In use by" column; detail panel "Found" and "Copies" rows; tab "Copies and leftovers" with Belongs to and Kind.

## Acceptance criteria
1. Tests build a synthetic tree (a fake root passed to the helper): app databases in several depths, skipped folders, a non-SQLite `.db` file, copies by name and by same tables, a leftover folder, an empty file, a symlink loop; fake `/proc` entries for "in use by". No test touches the real system.
2. The walk respects the depth, time and file limits.
3. New and gone marking from synthetic snapshots.
4. All S3 tests still pass (no rows read, files unchanged, nothing created next to a database).
5. The page matches mock 05 at 1280 px and 375 px, light and dark.
6. On the Pi (owner checks): every app database shows without a list; copies and leftovers look right; a new SQLite file created by hand in an app folder appears after Refresh.
7. Docs: README (the list file is optional now), architecture, build record D37.

## May touch
`server/smartdevops/db_helper.py`, `collect_databases.py`, `__main__.py` if needed, `web/databases.js`, `web/overview.js`, `web/app.css`, `deploy/` (unit hardening stays; `databases.conf.example` text), `tests/`, `README.md`, `docs/architecture.md`, the D37 row, "Open questions" here.

## Left out
Opening copies or leftovers; deleting or moving any file (the board stays read-only); database servers.

## Open questions
(Claude Code writes here when the brief has a gap and does not decide it.)

- **Q-S3b-1 (builder, 3 Dec 2026): "same table set" copies.** Rule 3 calls a file a copy when it has the same tables as another file in its folder, but also says copies are never opened, and the tables can only be known by opening the file. The build uses the name rule only; an unnamed copy next to a database shows as a database ("not in use"). Owner to decide whether such files may be opened read-only for their table names.
- **Q-S3b-2 (builder): which files are read at all.** The search checks the SQLite header only of files with a database ending (`.db`, `.sqlite`, `.sqlite3`, `.db3`), so no other file in a home folder is opened. An app that uses another ending (for example `.data`) is not found; it can be added in `databases.conf`.
