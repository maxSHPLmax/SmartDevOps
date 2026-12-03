# SmartDevOps architecture

Read-only board of the Pi it runs on. Python 3.11+ standard library, SQLite, plain JavaScript. This file is kept by the builder; the decision log wins.

## Runtime

| Part | What it is |
|---|---|
| `smartdevops.service` | `python3 -m smartdevops serve` as user `smartdevops` (system user, no login, no home). Hardened unit: `ProtectSystem=strict`, `ProtectHome=read-only`, `NoNewPrivileges`, `PrivateTmp`, `PrivateDevices`, empty capability set. Writes only `/var/lib/smartdevops`. |
| HTTP server | `ThreadingHTTPServer` on loopback only (`config.py` refuses any other address). Published to the tailnet by `tailscale serve`; never on funnel. |
| `smartdevops-backup.timer` | Daily 03:10, `python3 -m smartdevops backup`: SQLite backup API from a read-only connection, integrity check, keeps 14 copies on the backup stick; fails if the folder is missing (stick not mounted). |
| `smartdevops-ports.service` | S2 ports helper, root oneshot: `python3 -m smartdevops.ports_helper`. Hardened (`ProtectSystem=strict`, `ProtectHome=read-only`, `NoNewPrivileges`, `PrivateTmp`, `UMask=0027`); writes only `/var/lib/smartdevops-ports` (mode 0750, group `smartdevops`). Started hourly by `smartdevops-ports.timer` and on Refresh by `smartdevops-ports.path`, which watches `/var/lib/smartdevops/ports.request` (the app touches it). The app never runs anything as root. |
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

## Front end (`web/`)

One page shell (`index.html`) and a sign-in page, ES modules without a build step: `app.js` (navigation by hash, theme, sign-out, delegated `data-act` clicks), `api.js`, `dom.js` (elements built without `innerHTML`), `pages.js` (page registry; each unit replaces its placeholder), `util.js` (shared formatting), `overview.js` (S1: banner, six health cards with inline SVG sparklines, "Needs a look", the Services tile and placeholder tiles for S3 to S6; polls every 60 s), `services.js` (S2, mock 02: counts, filter chips, name filter, table with port chips coloured by scope, detail panel, timers; cards instead of the table under 760 px), `app.css` (from mocks 01 and 02). Sidebar on wide screens, bottom tab bar under 760 px, light and dark theme kept in `localStorage`.

## Security summary

Read-only towards the Pi; loopback bind plus tailnet-only publishing; password sign-in on top; masking on every API answer; allow-listed commands without a shell; no real host data in the repository (it is public).
