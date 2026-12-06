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
| `mask.py` | Masks values of secret-looking keys (`TOKEN`, `KEY`, `SECRET`, `PASS`, `PWD`, `AUTH`, `COOKIE`, `CREDENTIAL`, `DSN`), `user:pass@` in URLs, user parts in `*_URL` values and bearer tokens. `mask_log` (S6) adds JWT-like strings, e-mail addresses, hex runs of 32 or more and base64-like runs of 32 or more that mix digits with upper and lower case. `find_unmasked` backs the fixture scan test. |
| `run.py` | The only way to start a program: an allow-list in code (absolute path, fixed arguments, a regex per extra argument), argument list, no shell, timeout, minimal environment, output capped at 256 KiB (an entry may set its own cap: the logs entries keep 16 MiB). Three lists: `ALLOWED` (the app), `HELPER_ALLOWED` (ports and apps helpers), `LOGS_ALLOWED` (logs helper). |
| `backup.py` | The daily copy of the store. |
| `collect_host.py` | S1 collector `host`: health of the Pi (see below). |
| `collect_services.py` | S2 collector `services`: units, restarts, memory, timers, merged with the ports file (see below). |
| `collect_databases.py` | S3 collector `databases`: reads `dbs.json`, marks structure changes, samples sizes, works out problems (see below). |
| `db_helper.py` | S3 root helper: metadata of the listed SQLite files, backup folders and not-listed files, written atomically to `dbs.json`. |
| `collect_apps.py` | S4 collector `apps`: apps from your services, version and deploys from `apps.json`, health check, host services (see below). |
| `apps_helper.py` | S4 root helper: each service's working folder and its git metadata or VERSION file, written atomically to `apps.json`. |
| `ports_helper.py` | S2 root helper: listening sockets with owner process and unit, `tailscale serve` entries, crontab line counts; S5 adds established connections, declared Cloudflare routes and the addresses of declared outside services. Written atomically to `ports.json`. |
| `collect_network.py` | S5 collector `network`: entry points, target answers, new and gone marks, connections per service, outside services (see below). |
| `logs_helper.py` | S6 root helper: two `journalctl` calls (`logs-all`, `logs-unit`), levels, traceback joining, grouping and masking, written atomically to `logs.json`. Reads only the `SDO_OWN_UNITS` line of the env file. |
| `collect_logs.py` | S6 collector `logs`: merges the helper's 24-hour groups into 7 days of hourly counts, samples, view and "Needs a look" (see below). |
| `handbook.py` | AG-1: the infrastructure handbook built on request from the latest views (`build`) as sections of blocks, and `to_markdown`; free-port suggestions; reads only the optional house-rules file. |
| `agents.py` | AG-2: agent tokens (SHA-256 hashes), the `/mcp` checks (Origin, lock-out, rate limit) and the call log. |
| `mcp.py` | AG-2: the read-only MCP server (JSON-RPC over POST, no streaming, no session) and its five tools. |
| `alerts.py` | ALERT-1: the alert engine (item keys, fixed message templates, timing, mutes, page data) and the Telegram sender. |
| `guide.py` | GUIDE-1 and GUIDE-1b: plain guidance for each kind of item or page mark (serious, seen, means, check, fix, caution, words), health answers by code, log message patterns, commands shell-quoted. |
| `marks.py` | GUIDE-1b: adds `marks` (kind, label, level, subject, guide) to each marked row of the Services, Apps/Host, Databases, Network and Logs API answers, and `page_marks` for the page itself. |
| `github.py` | PROJ-1 (D133): the board's second outbound call, one function: GET to `api.github.com` only (host fixed in code, no other method), 5 s timeout, no redirects, at most 1 MiB, fixed `Accept` and `User-Agent: SmartDevOps`, the token as a bearer header only when set, `If-None-Match` with the stored ETag. Errors are short reasons without URL or token. A fake opener is injected in tests. |
| `projects.py` | PROJ-1 (D132 to D138): the reader thread (`Reader`), the handover parser, the state rules and the page views. Not imported by `handbook.py`, `alerts.py` or `mcp.py`. |
| `__main__.py` | `serve`, `migrate`, `set-password`, `backup`, `version`, `agent-token`, `alert-test`. |

## Store

| Table | Since | Content |
|---|---|---|
| `schema_version` | 0001 | Applied migrations. |
| `project`, `handover` | 0006 | PROJ-1: one row per GitHub repository shown (what it is, default branch, `pushed_at`, queue count, open pull requests, unmerged `unit/*` branches as JSON, the ETag of its `docs/handover/` listing, read time, last error) and one row per handover file (date, title, sha, parsed sections as JSON, prompt, masked body). Rows of a repository that disappears or is deny-listed are deleted on the next reading. |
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

Own store (DB-OWN, D118): the board's store is in WAL mode with short connections, so its `-wal` and `-shm` files exist only while it writes, and the root helper (whose sandbox keeps `/var/lib` read-only) could fail with "unable to open database file". The collector (`own_store` = `config.db_path`, `backup_dir` = `config.backup_dir`) therefore replaces the helper's entry for that path, or adds one, with its own reading: `own_entry` opens the file read-only the normal way (never `immutable`; the app may create `-shm`) with the helper's functions and limits (`structure`, `quick_check` within `CHECK_SECONDS`) and takes the last backup from its own backup folder (`backup_state`). `read_mode` is "by the board itself". The helper is unchanged.

## Collector `apps` (S4, D39 to D43)

**Root helper (D41).** `apps_helper.py` runs `systemctl list-units --type=service` and `systemctl show --property=Id,WorkingDirectory` (its own allow-list entries `helper-service-units` and `workdirs`; no other property). For each absolute working folder it reads, with `O_NOFOLLOW`, regular files only and small size limits: `.git` (a folder, or a file `gitdir:` for a worktree, with `commondir`), `HEAD`, the branch ref (loose or `packed-refs`), tag refs pointing at the commit (lightweight, peeled `^` lines, or the `object` line of a loose annotated tag object, read with `zlib`), and the last 4 KiB of `logs/HEAD`, of which only the old commit, new commit and time of the last line are kept. It tries the start folder, then up to two folders above it that are still an app folder (`ROOTS`: `/home/<user>/<app>`, `/srv/<app>`, `/opt/<app>`, `/var/lib/<app>`), and never reads under `/root` (D45). Besides the start folders it reads `folders`: each `folder` line of `apps.conf` and the folder of each database in `dbs.json`. Without git, the first line of `VERSION` (strict pattern). Every value is checked against a pattern (40 or 64 hex digits, ref names) before it is written, so no other text leaves a folder. Result masked, written atomically to `apps.json`.

**Collector.** Non-root, checks `apps.json` every 60 s, runs when it changed or an hour has passed and on Refresh (D26). Inputs: the latest `services` snapshot (state, restarts, listens, timers), the latest `databases` snapshot, `apps.json`, optional `apps.conf`. Grouping (D40): role words (`ROLE_WORDS`) are stripped from the end of each own unit's name; a key that starts with a shorter key and a dash joins it; timers join by their service or name; `apps.conf` lines `app <name> = <units>` pin units to an app, `health <app> <path|off>` sets the check, `folder <app> <path>` names the version folder. The version comes from, in order: the `folder` line (marked "repo" on the page), a service's start folder or a folder above it, the folder of the app's database (`pick_folder`). Health (D42): one `GET` with `http.client` to `127.0.0.1:<port>` of the first localhost or every-interface TCP socket, paths `/api/health`, `/health`, `/healthz`, `/` until a 2xx or 3xx answer, all within 3 s; at most 4 KiB of the body is read and dropped; redirects are not followed; no answer stops at once. Levels: no answer or 5xx bad, 4xx or over 1 s warning. Host services (D43): `systemctl show` (fixed property list) for the units in `HOST_SERVICES`, listed only when loaded, versions from the allow-listed `dpkg-query -W` with a fixed package list (exit 1 for a missing package is fine), listens from the services snapshot, Tailscale serve counts from `ports.json`.

Snapshot kind `apps` (latest only) holds `apps`, `host`, `deploys`, helper state and `conf_errors`. Deploys: carried over for 30 days; a new one when the reflog shows a new entry for the current commit, or the version text changed (then the reading time, or the VERSION file time). `apps_view` adds per app `state` (running, partial, stopped, failed, timers), `public`, and `problems` (not running, health bad or slow, "not restarted since the deploy" when every service started before it, 3 or more restarts in 24 h), and per deploy whether the services restarted after it. "Needs a look" gets the app problems except failed units (S1) and restarts (S2).

API: `GET /api/apps` (snapshot, counts, age), masked. `POST /api/refresh` also runs `apps`. `/api/overview` gains `apps` (counts and up to four apps, problems first).

## Collector `network` (S5, D46 to D53)

**Ports helper additions.** One more `HELPER_ALLOWED` entry, `established` = `ss -tnpH state established` (no extra arguments); each connection gets the unit and process name of its owner as listening sockets do, and a scope for the far end (`peer_scope`: loopback; tailnet ranges; LAN = 10/8, 172.16/12, 192.168/16, 169.254/16, fe80::/10, fc00::/7; everything else internet; IPv4-mapped IPv6 is unwrapped). At most 2000 connections. `/etc/smartdevops/network.conf` (`SDO_NETWORK_CONF`) gives Cloudflare routes, `route <hostname>[/path] <service>` (D48); the service is split into scheme, host and port (default ports for http, https, ssh, rdp, smb). `uses` lines of `/etc/smartdevops/apps.conf` (`SDO_APPS_CONF`) give outside services (D47); an IP is kept as it is, a name is looked up with `getaddrinfo` in a daemon thread with a 2 s limit, each name once, at most 50 names. A missing file is no error; an unreadable one is reported and marks that source as not read. The helper needs no new unit rights (`AF_INET`/`AF_INET6` were already allowed, no `PrivateNetwork`).

**Quick tunnel (S5b, D55).** Two more `HELPER_ALLOWED` entries without extra arguments: `quick-tunnel-cmd` = `systemctl show -p ExecStart --value cloudflared.service` and `quick-tunnel-log` = `journalctl -u cloudflared.service -b -o cat --no-pager -n 2000`. This is the one place a start command is read (the S2 guard test allows exactly this entry). `parse_quick_tunnel` takes the `argv[]=` list (or a plain command line); a `cloudflared` command with `tunnel` and `--url` and without `run`, `--token`, `--config` or credentials is a quick tunnel; only the `--url` value is kept and only when its host is a localhost name; everything else is dropped in memory. Only then is the journal read, and only the last `https://*.trycloudflare.com` match is kept. `ports.json` gets `quick_tunnel`: `null`, `{"ok": false, "error"}` when the command failed, or `{"scheme", "port", "service", "address", "address_ok", "ok": true}`. The helper's log line names the port, never the address.

**Collector.** Non-root, checks `ports.json` every 60 s, runs when it changed or an hour has passed and on Refresh. Inputs: `ports.json`, the latest `apps` snapshot (unit to app, health results), `SDO_OWN_UNITS`. Entry points (D49): serve entries (`funnel` public, else `tailnet`), declared routes (`cloudflare`, public; local when the target host is a localhost name or an address the port listens on), and TCP or UDP sockets on every interface or a LAN address (`lan`, one row per protocol and port). LAN levels: a TCP port that is a target of an entry is `bad` ("bypasses the proxy"), one of your services is `warn`, host services none. Target answers (D50): the app's health result when the target is that app's health port, else one `check_health(port, "/")` per port; LAN not checked; a route target elsewhere is "target not on this Pi". New and gone (D51): entries have a stable `id`; `first_seen` is kept, a public entry within 7 days is new, a missing one stays `gone` for 7 days; a snapshot without `marks = 1` is a baseline; a source that was not read (sockets, serve status, network.conf) keeps its previous entries so a failure never looks like removal and return. Connections (D53): per unit, in when the local port is one the unit listens on; a loopback connection whose other end belongs to `tailscaled` or `cloudflared` counts as "via funnel" (target served only by funnel entries), "via tailscale" or "via tunnel" and moves to the internet or tailnet scope; internet peers listed for your services (at most 20), counts only for host services and "other". Outside services: connected when a connection from one of the app's units (services and timers' services) goes to a declared address (and port); `last_seen` and `declared_at` carried; not seen for 24 h after being declared is a warning.

Quick tunnel entry (S5b): `id` `quick:<port>`, kind `quick`, public, level `warn` ("public without Cloudflare login, no fixed address", also a "Needs a look" warning), target answers and the LAN bypass check as for a route. The address is the entry's label only, so a new address after a restart keeps the entry and its `first_seen`; when the journal could not be read the previous address is kept; when the start command could not be read (or `ports.json` was written by the S5 helper and has no `quick_tunnel`) the source counts as not read. The first reading that includes the source is its baseline (`quick_read` in the snapshot), so a tunnel that ran before S5b is not new. The Host page's Cloudflare row note starts with "quick tunnel to port N". D57: the Apps page's Reached at gets a `quick tunnel` tag (`via: quick`, scope public, the address without `https://` or "random address") for an app port behind the quick tunnel, and that app is listed under the Cloudflare row's "used by" (not under Tailscale's).

Tunnel state (S5c, D59): `metrics_socket` picks cloudflared's TCP socket on `127.0.0.1` or `::1` (unit `cloudflared.service`, or process `cloudflared` without a unit; the lowest port); `tunnel_state` sends one `GET /ready` there (`ready_get`: 3 s, no redirect, body at most 4 KiB), keeps only `status` and `readyConnections` (int, 0 to 1000) and gives `up` (HTTP 200, status 200, at least one connection), `down` (any other answer, unexpected body, no answer) or `unknown` (cloudflared has no socket, or no loopback TCP socket). The snapshot holds `tunnel: {state, connections, port, at, note}`; "Cloudflare tunnel down" is a problem in "Needs a look". The Host page's Cloudflare row shows it in place of the TCP count, which never saw QUIC: `apps_view` adds `tunnel_text` (in `collect_apps.py`) of the latest `network` snapshot when the page is read, not when the apps reading is taken, because the apps collector runs before the network collector (at start and on Refresh) and would always show the previous state.

Snapshot kind `network` (latest only) holds `entries`, `connections`, `outside`, `undeclared_peers`, route and `uses` errors and the helper state. Samples: `conn:<unit>` (count per reading) and `uses:<app>:<name>` (1 or 0), 30 days; addresses never go into `sample`. `network_view` adds `new` per entry and `reads_24h` per outside service, and counts. "Needs a look": a new public entry (warning), a port that bypasses its proxy (problem), an outside service not seen in 24 h (warning).

API: `GET /api/network`, masked. `POST /api/refresh` also runs `network` (on the current file; the helper's new file is picked up when written). `/api/overview` gains `network` (counts and up to four entries, new and public first) for the Exposure tile. The Apps page's Reached at gets a `cloudflare` tag for a declared route to one of the app's ports (`via: cloudflare`, counted as public); the Host page's Cloudflare Tunnel row shows the declared routes and its connections (D52).

## Collector `logs` (S6, D61 to D69)

The root logs helper (`logs_helper.py`, `smartdevops-logs.service` with `.timer` about hourly and `.path` on the shared `ports.request` file) runs `logs-all` (`journalctl --priority=warning --since=-24h -o json --output-fields=PRIORITY,_SYSTEMD_UNIT,_SYSTEMD_USER_UNIT,USER_UNIT,SYSLOG_IDENTIFIER,MESSAGE,_TRANSPORT --reverse -n 20000`, output cap 16 MiB, S6b) and, per own service, `logs-unit` (the same at any priority with one `--unit=<name>.service` argument). Lines are de-duplicated by journal cursor; every other field is dropped on parsing. Levels: priority 0 to 3 error, 4 warning; for own services at 5 to 7 a traceback start or the level word `ERROR`/`CRITICAL` (first 80 characters) is an error and `WARNING`/`WARN` a warning, anything else is skipped; `why` says which rule applied. A traceback and the lines of the same unit that follow it within 1 s (at most 30, ending at the first non-indented line) form one entry whose message is the exception line. Groups are keyed by unit, level and the message with paths, IPv4 and IPv6 addresses, hex ids and numbers replaced; each holds a count, first and last time, hourly counts, up to 5 recent times and the latest text (2 KB). Every line goes through `mask_log` before grouping. At most 300 groups. The helper prints counts only. S6b (D71): a call that returns 20000 lines or is cut at the output cap is named in `limit` ("all units" or the service); the page then says the counts are a lower bound, the tiles say "at least" and the overview tile "lower bound". S6b and S6c (D72, D74): for a line of a user manager (`user@<uid>.service`) the `user_unit` is `_SYSTEMD_USER_UNIT` (the writing process's unit) when it is a valid unit name other than `init.scope`, otherwise `USER_UNIT` (the unit the manager reports on in its own lines, such as "Failed to start …"); names of type service, scope, socket, timer or target are accepted; it is part of the group key, a traceback joins only lines of the same user unit, and such a group is never one of your apps (kind `system`). Samples and By service use `unit/user_unit` for these.

`collect_logs.py` (non-root) reads `logs.json` when it changes or hourly and merges by group id: an hour's count is the larger of the stored and the new value (each run re-reads 24 hours), the newest text wins, hours older than 7 days are dropped and a group with none left goes away. The first reading that works is the baseline: its groups get no first-seen time, so they are not "new". A missing or failed file keeps the previous groups. Text is masked again. Snapshot kind `logs` (latest only) holds `groups` (with `kind` own, host, system or smartdevops, and `app`), `own_units`, `own_apps` and the helper state. Samples `logs:err:<unit>` and `logs:warn:<unit>` (count in the last 24 hours at each reading), 30 days. `logs_view` adds `hours24`, `n24`, `n7` and `new` per group, a per-service summary and counts (including errors per day over 7 days). "Needs a look": an own app with an error in 24 h (warning, one item per app); a kernel message about under-voltage or an out-of-memory kill (problem).

API: `GET /api/logs`, masked. `POST /api/refresh` also runs `logs`. `/api/overview` gains `logs` (counts and the top 3 groups, errors and your apps first) for the "Latest errors" tile.

## Handbook (AG-1, D76 to D84)

`handbook.build(store, handbook_file, now)` calls the existing view functions (host overview, services, databases, apps, network, logs) and returns `{written_at, host, privacy, sections}`: nine sections with fixed ids and titles, each with `as_of` (the snapshot time), `count` and `blocks` (`h3`, `p`, `ul`, `ol`, `table`, `note`, `warn`, `quote`; text may hold backtick code and double-star bold). A missing snapshot gives a "No reading yet." note, so headings never move. Free ports: busy ports are the services' listens plus LAN entries; the local app port follows the step-100 pattern of your apps' ports when they share one, else the next ports above the highest (8000 when none), never below 1024; `tailscale serve` ports from 8443 upward skip 443, 8443, 10000 and used ones; Funnel lists which of 443, 8443, 10000 are free. The "Adding a new app" checklist is fixed text filled with those ports, the backup mount and "x of y apps" counts. The house-rules file (`SDO_HANDBOOK_FILE`, default `/etc/smartdevops/handbook.md`, at most 20 KB) becomes `quote` blocks. "Needs a look now" combines the same items as the overview. The whole result goes through `mask_obj` and every text through `mask_log`. Nothing is stored and no command runs.

API: `GET /api/handbook` (JSON, plus `lines`) and `GET /api/handbook.md` (`text/markdown`, `Content-Disposition: attachment; filename="handbook-<host>-<date>.md"`, `no-store`), both behind sign-in. `web.Raw` lets a route answer with something other than JSON.

## Agent access (AG-2, D86 to D96)

`POST /mcp` is routed in `web.py` before the cookie check to `mcp.Server.handle(raw, headers)`; `GET /mcp` answers 405. Checks in order: an `Origin` header must be `https://<Host>` or `http://<Host>` (else 403); a lock after 5 bad tokens within a minute (429 for 5 minutes); `Authorization: Bearer <token>` looked up by SHA-256 and compared in constant time (else 401 with `WWW-Authenticate`); at most 60 calls a minute per token (429 with `Retry-After`). The session cookie is never read on `/mcp`, and a bearer token opens nothing else. One JSON-RPC 2.0 message per POST (a batch is -32600, bad JSON -32700); methods `initialize`, `ping`, `tools/list`, `tools/call`, notifications (202, no body); others -32601. Supported revisions `2025-11-25`, `2025-06-18`, `2025-03-26` (D96): `initialize` answers the requested one if known, else the newest; an `MCP-Protocol-Version` header naming another revision gets HTTP 400 with -32022 and the list. Tools read `handbook.gather` (the same views as the handbook) and return one text item starting "As of …" (Markdown for `handbook`, JSON otherwise), masked with `mask_obj` and `mask_log`; bad arguments give `isError`. Migration 0004 adds `agent_token` and `agent_call`; each call is logged with time, token name, method, tool, argument names and result, kept 7 days, and updates the token's `last_used_at`. Tokens are made, listed and removed only by `python3 -m smartdevops agent-token add|remove|list`, run through the root wrapper `/usr/local/bin/smartdevops-agent-token` that `install.sh` writes. `GET /api/agents` (signed in) gives the endpoint as the browser sees it, the tools, the tokens (no hash) and the last 50 calls (the token name is sent as `agent`, because a key named like a secret is masked).

## Alerts (ALERT-1, D99 to D107)

`alerts.Engine.evaluate` runs every 60 s in its own thread. It reads `handbook.gather` and `handbook.attention_items` (the overview's "Needs a look"), keys each bad or warn item by area and title with digit runs as `#`, and keeps `alert_item` (migration 0005: key, area, level, title, first seen, last sent, muted until, open). New problems (or a warning that became one) go out in one message; a problem open 24 h since its last message gets a reminder; a problem that disappears gives "cleared"; at the summary time (default 07:00) a summary goes out once a day when anything is open. Quiet hours (default 23:00-07:00) hold the summary and reminders. At most `alert_max_per_day` messages per local day; a held one is counted into the next ("+k held"). The first evaluation with a channel sends "alerts on" and treats what is open as known. Without `SDO_TELEGRAM_TOKEN` and `SDO_TELEGRAM_CHAT` items are still tracked but nothing is sent. Text comes only from fixed templates (`is_template` is checked again in the sender) with area names from a fixed list. `telegram_send` makes one POST to `api.telegram.org/bot<token>/sendMessage` (5 s, no redirects, 4 KiB read) and returns a short reason without the URL. `alert_sent` keeps time, kind, exact text and result for 7 days. Settings are read through the open connection inside the store lock. `GET /api/alerts` (no token or chat id; item ids are sent as `id`, because a key named like a secret is masked), `POST /api/alerts/mute` `{id, days}` and `/api/alerts/unmute` `{id}` change only the board's store. `alert-test` (wrapper `smartdevops-alert-test`, bot settings passed with `sudo --preserve-env`, never on a command line) sends the test text.

## Projects (PROJ-1, D132 to D138)

`projects.Reader` runs in its own thread (first reading 60 s after the start, then every `SDO_GITHUB_INTERVAL` seconds, at least 300; `POST /api/refresh` also starts a forced reading in the background when the last one is older than 60 s). Settings: `SDO_GITHUB_OWNER` (empty means off), `SDO_GITHUB_TOKEN` (`repr=False`, never stored, logged or shown), `SDO_GITHUB_DENY`, `SDO_GITHUB_INTERVAL`.

**Reading.** The repository list is `GET /user/repos?affiliation=owner&per_page=100` with a token and `GET /users/<owner>/repos` without (up to 5 pages, each conditional on its stored ETag; the cached pages live in the `settings` table). Forks, archived repositories and deny-listed names are skipped. Per repository, only when `pushed_at` changed, the data is older than 6 hours, the last reading failed or Refresh was pressed: `CLAUDE.md` (first paragraph, 300 characters), the `docs/handover/` listing (conditional on its ETag, newest 30 files, each read only when its `sha` is new, at most 64 KiB), `docs/inception/queue.md` (count of unit lines), the `unit/*` branches (at most 10, each compared with the default branch; an answer too large for the 1 MiB limit counts as ahead) and the open pull requests. A 404 is a normal answer. HTTP 401, the rate limit (403 or 429 with no requests left: the reader waits until the reset time), a timeout or no network stop the cycle and keep the old rows; any other HTTP error marks that repository only.

**Masking.** Every text passes `mask_log` plus GitHub token shapes (`ghp_...`, `github_pat_...`) before it is stored and `mask_obj` again before it leaves in an API answer.

**Handover parsing.** The date comes from `handover-YYYY-MM-DD` (a suffix such as `-b` or `b` is allowed; a file with another name gets its commit date and no title), the title from the first `# ` heading, sections from `## ` headings (State; Decisions or "What was decided"; Open items; Next step; the prompt is the first fenced block under the first heading that starts with "Prompt"). Headings inside a fence are not sections. A missing section is an empty list ("not in this handover" on the page).

**State** (first match wins): `proj-unmerged` (a `unit/*` branch is ahead), `proj-handover-old` (the push is more than a day after the end of the newest handover's day), `proj-no-handover`, `proj-quiet` (no push for 30 days or more), `proj-current`. Each has a guide in the GUIDE-1b shape; its commands are marked `where: "pc"` (PowerShell on the owner's PC, `git` read-only commands only). Project states are not in `attention_items`, the overview, the Alerts page, the agent tools or Telegram (D137); the Projects group badge counts the projects that look soon.

**APIs** (signed in, GET): `/api/projects` (tiles, rows with state, pill, marks and guides, the latest handover with its prompt, notice for off or rate limit) and `/api/handovers` (every handover newest first with sections and prompt; `?q=` searches the masked text; `?repo=&file=` adds that handover's full text).

## What to do (GUIDE-1, D110 to D117)

Every "Needs a look" item carries `kind` (a fixed string such as `unit-failed`, `net-bypass`, `db-no-backup`; 30 kinds) and `subject` (the details: unit, port, database, path, app, services), set where the item is raised in the six collectors (database kinds come from `_db_kind` on the problem text, app kinds from `app_problems`). Field names avoid anything the masking treats as secret. `guide.guide(item)` returns `{means, check: [{cmd, note}], fix: [{cmd, note, changes}], caution, page}` or None for an unknown kind; every value in a command goes through `shlex.quote` (ports through `int`), and a fix that starts with `sudo` is marked `changes`. `/api/overview` adds `guide` to each attention item, `alerts.Engine.view` matches open items to the current list by key and adds theirs, and the MCP tool `needs_a_look` adds `kind` and `what_to_do`. `web/guide.js` draws the panel (Copy buttons, "changes the Pi") and keeps which items are open across the overview's minute refresh. `tests/test_guide.py` scans the collectors for every kind they can raise and fails if one has no guidance.

### Plain guidance on every page (GUIDE-1b, D121 to D128)

`guide.guide_for(kind, subject, page)` returns `{serious: {level, label, pill, text}, seen, means, check, fix, caution, page, words}`. `level` is one of `now`, `soon`, `fine`, `info`. `words` lists the terms from `WORDS` that the texts use, with their explanation, found by whole-word matching that skips addresses. `guide(item)` wraps it for attention items. 44 kinds:

- the 30 of GUIDE-1, rewritten;
- `host-not-running`;
- `db-changed-while-reading`, `db-not-opened`, `db-too-slow`, `db-gone`, `db-leftover`, `db-column-changed`;
- `net-lan-own`, `net-answer`, `net-entry-gone`, `net-outside-error`;
- `logs-group`, `logs-line-limit`;
- `helper-error`.

**Answer texts.** `answer_guide` serves both `app-health` and `net-answer`; the text and level depend on the answer: no answer, 404, 401/403, 3xx, 5xx, slow, or another code.

**Log messages.** `logs-group` takes the first matching entry of `LOG_PATTERNS`. Its seriousness depends on four things: the line's level, whether the service is the owner's or the system's, the count in 24 h, and whether the message is new.

**Marks.** `marks.py` turns the stored snapshots into marks on each API request; nothing new is stored. The five page routes in `__main__.py` pass their view through it. The host collector, services collector and logs collector add a few more subject fields (percent, flags, restart count, message) for the texts.

**Front end.** `app.js` handles `copycmd`, `word` (shows a word's explanation in place) and `gmark` (opens a mark in a card, then `page.redraw()`) for every page.

**Tests.** `tests/test_guide.py` checks:

- every kind raised in the collectors and `marks.py` has guidance;
- the new shape;
- the answer texts;
- every log pattern;
- words;
- quoting;
- masking;
- the marks of each page from synthetic views;
- the five page APIs.

## Front end (`web/`)

One page shell (`index.html`) and a sign-in page, ES modules without a build step. The look is DMCockpit's look A (mock 03, D30, unit UI-1): top bar (logo, host, snapshot age, Refresh, theme, sign-out), a rail of four groups (NAV-1, D130, D131) that becomes the bottom bar under 760 px, with the pages of the open group as tabs under the header, light grey or dark page with white or dark panels, 13 px text. Dark by default; the theme choice is kept in `localStorage` (`sdo-theme`).

| Module | Role |
|---|---|
| `app.js` | Navigation by hash, with an optional tab part (`#/services/timers`); a page with `route()` switches tabs without reloading its data. Theme, sign-out, delegated `data-act` clicks. |
| `api.js`, `dom.js`, `util.js` | JSON calls; elements built without `innerHTML`; shared formatting. |
| `table.js` | Data table: header with separators, fixed layout with ellipsis, a Columns menu (show or hide; the first column always shown; Reset), widths by dragging a header edge, order by dragging a header. Kept per table in `localStorage` under `sdo.cols.<table>` (hidden, order, widths). Its own delegated listeners use `data-tbl`, `data-colcheck` and `data-grip`; Escape closes the menu. |
| `tabs.js` | View buttons (`data-act="view"`) and folder tabs with counts and a "!" mark; tabs are links, so Back and reload keep them. |
| `pages.js` | Page registry, one module per page (the "More" page is gone; `#/more` opens the overview). A page may have its own `path` (`projects/continue`, `projects/handovers`), which `app.js` and `groups.js` use for its address. |
| `projects.js` | PROJ-1: the three pages of the group Projects (mocks 15 and 17): Projects (tiles, table or phone cards, detail with the verdict box, State, Open items, Next step, Copy prompt, the state's guide), Where to continue, Handovers (project filter, server-side search, list and reading pane; a back button on a phone; "Show full text" fetches the text on request). Links to GitHub carry `rel="noopener noreferrer"`; the page never calls GitHub itself. |
| `groups.js` | NAV-1: the fixed group registry (`infra`: overview, services, databases, apps, network, host, logs; `projects`: projects, continue, handovers; `alerts`; `docs`: handbook). Every page is in exactly one group (a test checks it); a group with no existing page is not shown, so Projects stays hidden until PROJ-1. Draws the rail (`#nav`, `aria-label="Sections"`) and the tab row (`#tabs`, `aria-label="Pages"`), marks the open group and page with `aria-current`, scrolls the open tab into view. Badges: a page tab shows its "Needs a look" count (overview `attention` items by area: Services and Backup to Services, Pi and Disk to Host; Logs keeps its error-group count); the Infrastructure badge is their sum; Alerts shows `counts.problems` from `/api/alerts` in red; `projectsCount()` is the hook for PROJ-1. Counts are read from the existing overview and alerts payloads (no new API), at most every 30 s and on Refresh. |
| `overview.js` | S1: banner, six health cards with inline SVG sparklines, "Needs a look", Exposure (S5), Services, Apps, Databases and Latest errors (S6) tiles; sets the Logs tab badge; polls every 60 s. |
| `services.js` | S2: KPI tiles; view buttons All services, Problems, Yours, System; tabs Services (table and detail panel), Timers and cron, Ports (one row per listening socket of a known service, with the `tailscale serve` port that publishes it). Memory and Runs as are hidden by default. Cards instead of tables under 760 px. |
| `databases.js` | S3/S3b: KPI tiles (New this week); view buttons All, Problems, New, In use, Not in use; tabs Databases (table with In use by, new and gone marks; detail panel with how it was found, copies and row counts), Structure (database picker, table list with row counts and change marks, columns with type, key, not null, default and references, indexes, the `CREATE` text), Backups, Copies and leftovers. Re-reads 70 s after Refresh. |
| `apps.js` | S4: KPI tiles (apps, running, health, deploys in 7 days, public); view buttons Yours, Problems, Public; tabs Apps (table with state, restarts, version, last deploy, health, reached at, databases; detail panel with services and timers) and Deploys (last 30 days, "not restarted since"). Re-reads 70 s after Refresh. |
| `host.js` | S4: Host page (D43): KPI tiles; view buttons All, Problems, Remote access, Sharing; table and detail panel with unit, state, version, listens and which apps use it. |
| `network.js` | S5: Network page (mock 08): KPI tiles; view buttons All, Public, LAN, Problems; tabs Entry points (banner for a new public entry, table, detail panel), Connections (in, out, scope bar, internet peers), Outside services (connected, last seen, not seen in 24 h). Re-reads 70 s after Refresh. |
| `logs.js` | S6: Logs page (mock 09): KPI tiles (errors and warnings in 24 h, your apps with errors, system, errors per day over 7 days); view buttons All, Errors, Warnings, Your apps, System; tabs Messages (filter box, table, detail panel with hourly bars, the masked latest text, recent times and a `journalctl` command with Copy) and By service. On a phone the list first, then the detail with a back button. The Logs tab shows the count of error groups. Re-reads 70 s after Refresh. |
| `handbook.js` | AG-1 and AG-2: folder tabs Handbook and Agent access (`#/handbook/agents`, mock 11: connect steps with Copy, tools, tokens, recent calls). Handbook tab (mock 10): toolbar with Copy Markdown and Download .md, privacy banner, contents list (a drop-down on a phone) that scrolls to a section, the document drawn from the server's blocks with `h()` (backtick code and bold turned into elements; no HTML or Markdown parsing). |
| `guide.js` | GUIDE-1 and GUIDE-1b: the guidance panel (verdict box, what the board saw, what it means, Copy per command, dotted words), the verdict pill, `markBlock` for detail panes and `marksCard`/`pageMarks` for marks without a detail pane. |
| `alerts.js` | ALERT-1: Alerts page (mock 12): tiles, "Off" banner without settings, open items with Mute 7 d / Unmute, sent messages with exact text, phone preview, rules. |
| `app.css` | Tokens and components of mock 03. |

`tests/test_frontend.py` checks that no HTML file has an inline handler, inline script or style attribute, that no script parses HTML (`innerHTML` and the like) or sets `on*` properties, and (when Node is installed) that every module parses as an ES module.

## Security summary

The board's outbound calls are `api.telegram.org` (ALERT-1, POST, fixed text templates) and `api.github.com` (PROJ-1, GET only); both over HTTPS with a 5 s limit and no redirects, and the service sandbox needs no change for either. Read-only towards the Pi; loopback bind plus tailnet-only publishing; password sign-in on top; masking on every API answer; allow-listed commands without a shell; no real host data in the repository (it is public).
