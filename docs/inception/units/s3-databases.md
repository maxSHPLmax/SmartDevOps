# Unit S3: databases: size, growth, structure, integrity and backups

**Status: approved for build** (owner: "please implement S3", 3 Dec 2026; mock 04 approved, D32 to D34)

Depends on: S0, S1, S2, UI-1
Kind: server, root helper and front end
Migration: maybe (only if the builder needs an index or table for structure changes; snapshots use `kind = 'databases'`)
Branch: unit/s3-databases
Build record: D35

## Reads first
- `CLAUDE.md`; decisions D11, D16, D24, D26, D30, D32 to D34; mock `docs/inception/mocks/04-databases.html`.
- The S2 helper (`ports_helper.py`, `deploy/smartdevops-ports.*`), `collect_services.py`, `table.js`, `tabs.js`, `services.js`.

## Rules
1. **List** (D34): `/etc/smartdevops/databases.conf`, root-owned, mode 0644. One line per database: `name app path backup-folder-or--`; `ignore <path>`; `#` comments. `install.sh` installs a commented example (synthetic paths) if the file is missing and never overwrites it. The repository holds no real path.
2. **Root helper** (D33): a new module `db_helper.py` run by the same kind of hardened oneshot unit (`smartdevops-dbs.service`, `.timer` hourly, `.path` on the Refresh request file, which now starts both helpers). It writes `/var/lib/smartdevops-ports/dbs.json` (or its own state directory; builder's choice, recorded in the architecture doc) atomically, mode 0640, group `smartdevops`.
   - Opens each file only as `file:<path>?mode=ro` with `uri=True`; a busy or locked file is reported, not retried in a loop. Never `immutable=1`.
   - Reads only: file size and the size of `-wal`; mtime; `page_size`, `page_count`, `journal_mode`, `encoding`, `user_version`; `sqlite_master` (type, name, tbl_name, sql); `table_info`, `index_list`, `index_info`, `foreign_key_list`; `SELECT COUNT(*)` per table under a time limit (progress handler; over the limit the count is "too slow"); the highest value of a known schema-version table (`schema_version`, `alembic_version`, `migrations`, `__migrations`) if present; `PRAGMA quick_check` under a time limit. **Never** a row of an app table.
   - Backups: in each backup folder, the newest file by mtime, its size and the number of files. Nothing is opened.
   - Not listed: in each folder of a listed file (not recursive), files ending in `.db`, `.sqlite`, `.sqlite3` that are not listed and not ignored: path, size, mtime, hint (empty, not changed for 90 days, name looks like a copy).
   - Every text that leaves the helper passes `mask_obj`; CREATE statements and defaults included.
3. **Collector `databases`** (app, non-root): reads `dbs.json` about hourly and on Refresh (D26); stores a snapshot (`kind = 'databases'`); samples `dbsize:<name>` for the 7-day growth (30 days kept); compares the structure with the previous snapshot and marks changed tables and columns.
4. **API**: `GET /api/databases` (masked); `POST /api/refresh` also requests a helper run and reads the file.
5. **Page** (`web/databases.js`), as mock 04 with the UI-1 components: tiles; view buttons All, Problems, With backup, No backup; tabs Databases (table and detail panel), Structure (database picker, tables and views list, columns, indexes, CREATE statement in a fold-out), Backups, Not listed. Cards on a phone. Problems = integrity not ok, backup older than 26 hours, file missing or unreadable.
6. **Overview**: the Databases tile becomes real (count, total size, problems, up to four rows); "Needs a look" gets integrity failures, a missing file and backups older than 26 hours.

## Acceptance criteria
1. Tests with synthetic SQLite files made in the test (WAL and rollback journal, a schema-version table, a view, indexes, foreign keys), a fake backup folder and stray files; no test touches the real system.
2. A test proves no app row is read (a table holding a secret-looking value: it never appears in `dbs.json`) and that the file is not modified (bytes and mtime unchanged, no new `-wal` or `-shm` left behind by the helper).
3. Count and quick-check time limits work on a large synthetic table.
4. Structure change marking from two synthetic snapshots.
5. `/api/databases` refused when signed out; its JSON passes the secret scan.
6. The page matches mock 04 at 1280 px and 375 px, light and dark.
7. On the Pi (owner checks): every listed database shows; backups and stray files look right.
8. Docs: README (the list file and how to fill it), architecture, build record D35.

## May touch
`server/smartdevops/` (new `db_helper.py`, `collect_databases.py`, wiring), migrations, `web/` (new `databases.js`, `pages.js`, `overview.js`, CSS), `deploy/` (new units, `install.sh`, `check.sh`, example list), `tests/`, `README.md`, `docs/architecture.md`, the D35 row, "Open questions" here.

## Left out
Query or browse rows (never); database servers (none on the Pi; a later unit if one comes back); backup jobs themselves (they belong to the apps).

## Open questions
(Claude Code writes here when the brief has a gap and does not decide it.)

- **Q-S3-1 (builder, 3 Dec 2026): WAL databases of a stopped app.** Testing showed that SQLite creates the `-wal` and `-shm` files when it opens a WAL-mode database read-only and those files are absent (the app is stopped). On the Pi the helper's sandbox (`ProtectSystem=strict`, `ProtectHome=read-only`) should block that, but the brief's read-only rule must not depend on it, so the build does not open such a file and shows "not opened: WAL file without its -wal/-shm files (is the app stopped?)". The other way would be `immutable=1` for exactly that case, which the brief forbids. Owner to decide whether the current behaviour is enough. **Answered 3 Dec 2026 (D38):** the owner chose to read such files with `immutable=1` and a before-and-after check.
- **Q-S3-2 (builder): readers in WAL mode on the Pi.** When the app runs, its `-shm` file is owned by the app user; the root helper, inside a read-only file system view, opens it read-only. SQLite supports this since 3.22, but it is not verified on the Pi yet. If a database shows "cannot open read-only" there, paste `sudo bash deploy/check.sh` and the journal line of `smartdevops-dbs`.
