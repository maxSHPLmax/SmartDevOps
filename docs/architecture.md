# SmartDevOps architecture

Read-only board of the Pi it runs on. Python 3.11+ standard library, SQLite, plain JavaScript. This file is kept by the builder; the decision log wins.

## Runtime

| Part | What it is |
|---|---|
| `smartdevops.service` | `python3 -m smartdevops serve` as user `smartdevops` (system user, no login, no home). Hardened unit: `ProtectSystem=strict`, `ProtectHome=read-only`, `NoNewPrivileges`, `PrivateTmp`, `PrivateDevices`, empty capability set. Writes only `/var/lib/smartdevops`. |
| HTTP server | `ThreadingHTTPServer` on loopback only (`config.py` refuses any other address). Published to the tailnet by `tailscale serve`; never on funnel. |
| `smartdevops-backup.timer` | Daily 03:10, `python3 -m smartdevops backup`: SQLite backup API from a read-only connection, integrity check, keeps 14 copies on the backup stick; fails if the folder is missing (stick not mounted). |
| `smartdevops-ports.service` | S2 ports helper, root oneshot: `python3 -m smartdevops.ports_helper`. Hardened (`ProtectSystem=strict`, `ProtectHome=read-only`, `NoNewPrivileges`, `PrivateTmp`, `UMask=0027`); writes only `/var/lib/smartdevops-ports` (mode 0750, group `smartdevops`). Started hourly by `smartdevops-ports.timer` and on Refresh by `smartdevops-ports.path`, which watches `/var/lib/smartdevops/ports.request` (the app touches it). The app never runs anything as root. |
| `smartdevops-dbs.service` | S3 databases helper, root oneshot: `python3 -m smartdevops.db_helper`. Same hardening as the ports helper plus `PrivateNetwork`, `RestrictAddressFamilies=AF_UNIX`, `Nice=10`, idle I/O; writes only `/var/lib/smartdevops-dbs` (mode 0750, group `smartdevops`). Reads the list `/etc/smartdevops/databases.conf`. Started hourly by `smartdevops-dbs.timer` and on Refresh by `smartdevops-dbs.path`, which watches the same request file as the ports helper. |
| `smartdevops-apps.service` | S4 apps helper, root oneshot: `python3 -m smartdevops.apps_helper`. Same hardening as the databases helper (`PrivateNetwork`, `RestrictAddressFamilies=AF_UNIX`, `ProtectHome=read-only`); writes only `/var/lib/smartdevops-apps` (mode 0750, group `smartdevops`). Started hourly by `smartdevops-apps.timer` and on Refresh by `smartdevops-apps.path` (same request file). |
| `/usr/local/bin/smartdevops-set-password` | Root-only wrapper that runs `set-password` as the service user. |

## Modules (`server/smartdevops/`)

| Module | Role |
|---|---|
| `config.py` | Settings from the env file (`SDO_*`). Loopback only. |
| `store.py` | The app's own store, numbered migrations in `migrations/NNNN_name.sql`, `schema_version` table, each migration in its own transaction. |
| `auth.py` | One password (PBKDF2-SHA256, 600 000 iterations, random salt) in `settings`; sessions as SHA-256 of a random token, 14 days; 5 wrong tries lock sign-in for 5 minutes (in memory). Changing the password ends every session. |
| `web.py` | Routes, static files, sign-in, JSON API. Security headers on every response (strict CSP without `unsafe-inline`, `nosniff`, `no-referrer`, `DENY` framing). POST accepts JSON only; the cookie is `HttpOnly; Secure; SameSite=Strict`. Every JSON answer passes through `mask.mask_obj`. Request logs hold method, path and status only. |
| `mask.py` | Masks values of secret-looking keys (`TOKEN`, `KEY`, `SECRET`, `PASS`, `PWD`, `AUTH`, `COOKIE`, `CREDENTIAL`, `DSN`), `user:pass@` in URLs, user parts in `*_URL` values and bearer tokens. `find_unmasked` backs the fixture scan test. |
| `run.py` | The only way to start a program: an allow-list in code (absolute path, fixed arguments, a regex per extra argument), argument list, no shell, timeout, minimal environment, output capped at 256 KiB. |
| `backup.py` | The daily copy of the store. |
| `collect_host.py` | S1 collector `host`: health of the Pi (see below). |
| `collect_services.py` | S2 collector `services`: units, restarts, memory, timers, merged with the ports file (see below). |
| `collect_databases.py` | S3 collector `databases`: reads `dbs.json`, marks structure changes, samples sizes, works out problems (see below). |
| `db_helper.py` | S3 root helper: metadata of the listed SQLite files, backup folders and not-listed files, written atomically to `dbs.json`. |
| `collect_apps.py` | S4 collector `apps`: apps from your services, version and deploys from `apps.json`, health check, host services (see below). |
| `apps_helper.py` | S4 root helper: each service's working folder and its git metadata or VERSION file, written atomically to `apps.json`. |
| `ports_helper.py` | S2 root helper: listening sockets with owner process and unit, `tailscale serve` entries, crontab line counts, written atomically to `ports.json`. |
| `__main__.py` | `serve`, `migrate`, `set-password`, `backup`, `version`. |

## Store

| Table | Since | Content |
|---|---|---|
| `schema_version` | 0001 | Applied migrations. |
| `settings` | 0001 | `password_hash` and later app settings. |
| `sessions` | 0001 | `token_hash`, `created_at`, `expires_at`. |
| `snapshot` | 0002 | Latest masked state per collector (`kind`, `taken_at`, `json`); older rows of the same kind are deleted. |
| `sample` | 0002 | Trend values (`taken_at`, `metric`, `value`): `cpu`, `mem`, `temp`, `disk_root`, `disk_root_used`, `disk_backup`, and since S2 `restarts:<unit>` (NRestarts at each run); kept 30 days (D16). Index `sample_time` on `taken_at` since 0003. |

## Collector `host` (S1)

Runs in a thread every 5 minutes and on Refresh (at most once per 30 s). Reads without root:
`/proc/uptime`, `/proc/loadavg`, `/proc/stat` (two reads 0.5 s apart for CPU %), `/proc/meminfo`,
`/sys/class/thermal/thermal_zone0/temp`, `/etc/os-release`, `os.statvfs` of `/` and of the backup stick
(the parent of `SDO_BACKUP_DIR`). Allow-listed commands (`run.py`):

| Name | Command | Why |
|---|---|---|
| `failed-units` | `systemctl list-units --state=failed --plain --no-legend --no-pager` | Failed unit names |
| `service-units` | `systemctl list-units --type=service --all --plain --no-legend --no-pager` | Find `*-backup.service` units |
| `backup-result` | `systemctl show --property=Result,ExecMainStatus,ExecMainExitTimestamp <unit>` | Backup result; **never** `Environment` or `ExecStart` |
| `throttled` | `vcgencmd get_throttled` | Throttling; reported as unknown when the service user cannot open the device (expected under `PrivateDevices=true`) |

Every snapshot passes through `mask.mask_obj` before it is stored.

Thresholds (warn, bad): disk 85 / 95 % used, temperature 75 / 80 °C, memory 90 / 97 % used. A backup unit is flagged
when its last result is not success, when it ended more than 26 hours ago, or when it has not run since boot.
The page turns the snapshot dot amber after 15 minutes and red after 1 hour.

API: `GET /api/overview` (latest snapshot, 24-hour CPU, temperature and memory samples, 7-day SD card growth,
"Needs a look" items, status), `POST /api/refresh` (runs the collector unless it ran in the last 30 s).

## Collector `services` (S2)

Runs in a thread about hourly and on Refresh (at most once per 30 s), D26. Snapshot kind `services`.

| Name | Command | Why |
|---|---|---|
| `service-units` | as in S1 | Unit list with load and active state |
| `service-show` | `systemctl show --property=<fixed list> <unit>...` (up to 100 units, each matched by the unit-name regex) | Details. The list is `SERVICE_PROPERTIES` in `run.py`: Id, Description, LoadState, ActiveState, SubState, ActiveEnterTimestamp, NRestarts, MemoryCurrent, MemoryPeak, User, Restart, Result, ExecMainStatus, ExecMainExitTimestamp, FragmentPath, UnitFileState. Nothing else (unit settings may hold secrets); a test pins the list. |
| `timers` | `systemctl list-timers --all --plain --no-legend --no-pager` | Next and last run; each timer's service result comes from `service-show` |

Units shown: loaded services that are active, activating, reloading or failed, plus every unit in `SDO_OWN_UNITS` whatever its state ("yours", D25; the rest is "system"). Empty `User` means root. Restarts in 24 h are the sum of increases of `restarts:<unit>` samples in the last 24 hours (a drop, for example after a reboot, starts a new count). "Needs a look" on the overview gets a warning for a unit with 3 or more restarts in 24 h; failed units still come from S1.

Ports come from `ports.json` (`SDO_PORTS_FILE`). Scopes: `127.0.0.1`, `::1` = localhost; 100.64.0.0/10, fd7a:115c:a1e0::/48 or bound to `tailscale0` = tailnet; `0.0.0.0`, `::`, `*` = every interface; anything else = LAN. A localhost port that a `tailscale serve` entry proxies to also shows that HTTPS port, as public when funnel is on for it and tailnet otherwise. A missing or broken file makes the page say "ports unknown"; the file age is shown.

The ports helper (`ports_helper.py`, own allow-list `HELPER_ALLOWED`: `ss -ltunpH`, `tailscale serve status --json`) reads per socket owner only `/proc/<pid>/comm` and `/proc/<pid>/cgroup`, never the command line or environment of a process. Host names from the serve status are dropped. Crontabs in `/var/spool/cron/crontabs` are counted (non-comment lines), never copied. The file is written to a temporary file and renamed, mode 0640.

API: `GET /api/services` (snapshot with units, timers, cron counts, ports file state; counts; snapshot age), masked. `POST /api/refresh` also runs `services` and touches the ports request file. `/api/overview` gains `services` (counts and up to four units, failed and restarted first) for the overview tile.

## Collector `databases` (S3, S3b)

**Finding the files (S3b, D36).** The root helper (`db_helper.py`) walks `/var/lib`, `/srv`, `/opt` and `/home` (`ROOTS`), at most 5 folders deep (`MAX_DEPTH`), without following symlinks and without leaving each root's file system. It skips hidden names, folders named like caches (`SKIP_NAMES`) and system folders (`SKIP_PATHS`: dpkg, apt, PackageKit, snapd, wtmpdb, systemd, the helpers' own state and others). A file is a candidate when its name ends in `.db`, `.sqlite`, `.sqlite3` or `.db3` and its first 16 bytes are the SQLite header (empty files with those endings are kept as "empty file"). The walk stops after 30 s or 2000 files and says so. Then:

- **In use by**: the targets of `/proc/<pid>/fd/*` links are matched with the candidates; the unit comes from `/proc/<pid>/cgroup` (`ports_helper.unit_of`). Nothing else of a process is read.
- **Copies and leftovers** (never opened): a file not held open whose name holds copy, backup, bak, old, orig, before, pre-update or a date (`COPY_NAME`) is a copy ("copy before an update" or "old copy"), linked to the database in the same folder whose name it starts with; an empty file; a file under `/var/lib/<x>` or `/opt/<x>` not held open when no unit file starting with `<x>` exists in the systemd unit folders is a "leftover of a removed app". The rule "same table set as another file" of the brief is not built (it would need opening the copy; see the brief's open questions).
- **Name and app**: the file name, or `folder/file name` when two databases share a name; the app is the unit holding it open, else the first folder under the root. `app_from` says why: `open file`, `folder` (a unit whose name starts with the folder name exists: apps that open their file per request), `list`, or none ("not in use"). A copy is also recognised by the name of its folder.
- **New and gone marks** carry `marks: 2` in the snapshot; a snapshot without it (older code) does not count, so an upgrade marks nothing as new.
- **Backups by name**: files on the backup drive (`SDO_DBS_BACKUP_ROOT`, written by `install.sh` as a drop-in from the parent of `SDO_BACKUP_DIR`; default `/mnt/backup`), 2 levels deep, whose name starts with the database's file stem: count and newest. No copy found by name is shown but is not a problem.
- **Overrides** (D34 format, optional): a listed path gets the name, app and backup folder from the list (and is included even outside the roots); `ignore <path>` hides a file.

**Reading each database (S3, D33).** Per database:

- the size of the file and of its `-wal` file, and its change time;
- after opening it with `file:<path>?mode=ro` (never `immutable=1`) and `PRAGMA query_only = 1`: `page_size`, `page_count`, `journal_mode`, `encoding`, `user_version`;
- the schema from `sqlite_master` (tables and views with their `CREATE` text), `table_info`, `index_list`, `index_info` and `foreign_key_list` per table;
- `SELECT COUNT(*)` per table under a 5 s limit ("too slow" past it), and `MAX(version)` (or `version_num`, `id`, `name`) of a known version table (`schema_version`, `alembic_version`, `migrations`, `__migrations`, `schema_migrations`);
- `PRAGMA quick_check` under a 30 s limit (a progress handler interrupts the statement);
- for a backup folder set in the list: the number of files and the newest file's name, size and time.

It never reads rows. A WAL-mode file whose `-wal` or `-shm` file is missing (its app opens it per request, or is stopped) would get those files created by any normal open, even read-only, so it is opened with `immutable=1` (D38): no locks, no files, no writes. Its size and change time are compared before and after; if they differ, the result is dropped and the page says "changed while reading; next try in an hour" without an alarm. A writer that starts meanwhile writes to a new `-wal` file, so the main file only changes at a checkpoint, which the check sees. The whole result (`databases`, `copies`, `search`, `errors`) passes `mask_obj` and is written atomically to `dbs.json` (mode 0640). For tests, `SDO_DBS_ROOTS`, `SDO_DBS_PROC` and `SDO_DBS_BACKUP_ROOT` replace the real folders.

The collector (non-root) checks the file every 60 s and runs when it changed or an hour has passed, and on Refresh (at most once per 30 s), D26. Snapshot kind `databases` (only the latest kept); samples `dbsize:<name>` (file plus WAL) for the 7-day growth. A table that is new, or whose columns were added, dropped or changed (type, not null, default, key), gets `changed_at`; changed columns get `changed`. Marks are carried forward for 30 days. Each database gets `first_seen` (none for those present at the first S3b run): "new" for 7 days, with an info item in "Needs a look" that does not change the overview status; a database no longer found stays as `gone` for 7 days. Problems per database: file missing, cannot read, integrity not ok, a listed backup folder unreadable or empty, newest copy older than 26 hours. Each problem is a "Needs a look" item (missing, unreadable or integrity: bad; backups: warning).

API: `GET /api/databases` (snapshot with databases, not-listed files and the helper state; growth and problems per database; counts; age), masked. `POST /api/refresh` also runs `databases`; the request file it touches starts the helper, whose result arrives within a minute. `/api/overview` gains `databases` (counts and up to four databases, problems first) for the overview tile.

## Collector `apps` (S4, D39 to D43)

**Root helper (D41).** `apps_helper.py` runs `systemctl list-units --type=service` and `systemctl show --property=Id,WorkingDirectory` (its own allow-list entries `helper-service-units` and `workdirs`; no other property). For each absolute working folder it reads, with `O_NOFOLLOW`, regular files only and small size limits: `.git` (a folder, or a file `gitdir:` for a worktree, with `commondir`), `HEAD`, the branch ref (loose or `packed-refs`), tag refs pointing at the commit (lightweight, peeled `^` lines, or the `object` line of a loose annotated tag object, read with `zlib`), and the last 4 KiB of `logs/HEAD`, of which only the old commit, new commit and time of the last line are kept. It tries the start folder, then up to two folders above it that are still an app folder (`ROOTS`: `/home/<user>/<app>`, `/srv/<app>`, `/opt/<app>`, `/var/lib/<app>`), and never reads under `/root` (D45). Besides the start folders it reads `folders`: each `folder` line of `apps.conf` and the folder of each database in `dbs.json`. Without git, the first line of `VERSION` (strict pattern). Every value is checked against a pattern (40 or 64 hex digits, ref names) before it is written, so no other text leaves a folder. Result masked, written atomically to `apps.json`.

**Collector.** Non-root, checks `apps.json` every 60 s, runs when it changed or an hour has passed and on Refresh (D26). Inputs: the latest `services` snapshot (state, restarts, listens, timers), the latest `databases` snapshot, `apps.json`, optional `apps.conf`. Grouping (D40): role words (`ROLE_WORDS`) are stripped from the end of each own unit's name; a key that starts with a shorter key and a dash joins it; timers join by their service or name; `apps.conf` lines `app <name> = <units>` pin units to an app, `health <app> <path|off>` sets the check, `folder <app> <path>` names the version folder. The version comes from, in order: the `folder` line (marked "repo" on the page), a service's start folder or a folder above it, the folder of the app's database (`pick_folder`). Health (D42): one `GET` with `http.client` to `127.0.0.1:<port>` of the first localhost or every-interface TCP socket, paths `/api/health`, `/health`, `/healthz`, `/` until a 2xx or 3xx answer, all within 3 s; at most 4 KiB of the body is read and dropped; redirects are not followed; no answer stops at once. Levels: no answer or 5xx bad, 4xx or over 1 s warning. Host services (D43): `systemctl show` (fixed property list) for the units in `HOST_SERVICES`, listed only when loaded, versions from the allow-listed `dpkg-query -W` with a fixed package list (exit 1 for a missing package is fine), listens from the services snapshot, Tailscale serve counts from `ports.json`.

Snapshot kind `apps` (latest only) holds `apps`, `host`, `deploys`, helper state and `conf_errors`. Deploys: carried over for 30 days; a new one when the reflog shows a new entry for the current commit, or the version text changed (then the reading time, or the VERSION file time). `apps_view` adds per app `state` (running, partial, stopped, failed, timers), `public`, and `problems` (not running, health bad or slow, "not restarted since the deploy" when every service started before it, 3 or more restarts in 24 h), and per deploy whether the services restarted after it. "Needs a look" gets the app problems except failed units (S1) and restarts (S2).

API: `GET /api/apps` (snapshot, counts, age), masked. `POST /api/refresh` also runs `apps`. `/api/overview` gains `apps` (counts and up to four apps, problems first).

## Front end (`web/`)

One page shell (`index.html`) and a sign-in page, ES modules without a build step. The look is DMCockpit's look A (mock 03, D30, unit UI-1): top bar (logo, host, snapshot age, Refresh, theme, sign-out), an icon rail with labels that becomes the bottom bar under 760 px, light grey or dark page with white or dark panels, 13 px text. Dark by default; the theme choice is kept in `localStorage` (`sdo-theme`).

| Module | Role |
|---|---|
| `app.js` | Navigation by hash, with an optional tab part (`#/services/timers`); a page with `route()` switches tabs without reloading its data. Theme, sign-out, delegated `data-act` clicks. |
| `api.js`, `dom.js`, `util.js` | JSON calls; elements built without `innerHTML`; shared formatting. |
| `table.js` | Data table: header with separators, fixed layout with ellipsis, a Columns menu (show or hide; the first column always shown; Reset), widths by dragging a header edge, order by dragging a header. Kept per table in `localStorage` under `sdo.cols.<table>` (hidden, order, widths). Its own delegated listeners use `data-tbl`, `data-colcheck` and `data-grip`; Escape closes the menu. |
| `tabs.js` | View buttons (`data-act="view"`) and folder tabs with counts and a "!" mark; tabs are links, so Back and reload keep them. |
| `pages.js` | Page registry; each unit replaces its placeholder. |
| `overview.js` | S1: banner, six health cards with inline SVG sparklines, "Needs a look", Services, Apps and Databases tiles, placeholder tiles for S5 and S6; polls every 60 s. |
| `services.js` | S2: KPI tiles; view buttons All services, Problems, Yours, System; tabs Services (table and detail panel), Timers and cron, Ports (one row per listening socket of a known service, with the `tailscale serve` port that publishes it). Memory and Runs as are hidden by default. Cards instead of tables under 760 px. |
| `databases.js` | S3/S3b: KPI tiles (New this week); view buttons All, Problems, New, In use, Not in use; tabs Databases (table with In use by, new and gone marks; detail panel with how it was found, copies and row counts), Structure (database picker, table list with row counts and change marks, columns with type, key, not null, default and references, indexes, the `CREATE` text), Backups, Copies and leftovers. Re-reads 70 s after Refresh. |
| `apps.js` | S4: KPI tiles (apps, running, health, deploys in 7 days, public); view buttons Yours, Problems, Public; tabs Apps (table with state, restarts, version, last deploy, health, reached at, databases; detail panel with services and timers) and Deploys (last 30 days, "not restarted since"). Re-reads 70 s after Refresh. |
| `host.js` | S4: Host page (D43): KPI tiles; view buttons All, Problems, Remote access, Sharing; table and detail panel with unit, state, version, listens and which apps use it. |
| `app.css` | Tokens and components of mock 03. |

`tests/test_frontend.py` checks that no HTML file has an inline handler, inline script or style attribute, and that no script parses HTML (`innerHTML` and the like) or sets `on*` properties.

## Security summary

Read-only towards the Pi; loopback bind plus tailnet-only publishing; password sign-in on top; masking on every API answer; allow-listed commands without a shell; no real host data in the repository (it is public).
